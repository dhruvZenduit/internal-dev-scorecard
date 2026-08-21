/**
 * Mock data so every view can be reviewed before any real developer session is
 * processed. Calls no Claude API and costs nothing.
 *
 *   npm run seed          # add mock rows (idempotent-ish: re-runs add sessions)
 *   npm run seed:reset    # wipe audit rows first, then seed
 *
 * Everything here is deliberately fake: placeholder names, and emails on
 * `.invalid` (RFC 2606, never resolvable). The demo sign-in checks for exactly
 * that — it refuses to work once a non-.invalid developer exists, so the
 * passkey-free door closes the moment real audit data lands.
 */
import { config } from './config.js';
import {
  one,
  run,
  upsertDeveloper,
  upsertProject,
  insertSession,
  saveScore,
  saveStage,
  saveDecisions,
  type DecisionInput,
} from './services/db.js';
import { AXIS_KEYS, AXIS_WEIGHTS } from './types.js';
import type {
  Axes,
  AxisKey,
  CoachingNote,
  Confidence,
  DecisionKind,
  ProjectRow,
  RoleType,
  TaskTier,
  UserRow,
} from './types.js';

/** One mock developer: a distinct story rather than a random score spread. */
interface CastMember {
  name: string;
  email: string;
  roleType: RoleType;
  story: string;
  base: Axes;
  drift: number;
  sessions: number;
  projects: string[];
  noteKeys: string[];
  forceConfidence?: Confidence;
}

const reset = process.argv.includes('--reset');

if (reset) {
  for (const t of ['decisions', 'pipeline_stages', 'scores', 'uploads', 'sessions', 'developers', 'projects']) {
    run(`DELETE FROM ${t}`);
  }
  console.log('Cleared audit data (enrolled passkeys left intact).');
}

// ------------------------------------------------------------------ reference

const projects = [
  { name: 'Zenduone', description: 'Core fleet platform' },
  { name: 'Driver app', description: 'Mobile driver companion' },
  { name: 'Mobile app', description: 'Customer-facing mobile client' },
  { name: 'Geotab integrations', description: 'Telematics ingestion and sync' },
  { name: 'Internal tooling', description: 'Scripts, dashboards, team utilities' },
].map(upsertProject);

const projectByName: Record<string, ProjectRow> = Object.fromEntries(
  projects.map((p) => [p.name, p])
);

/**
 * Each mock developer is a distinct story, so the dashboard shows the cases
 * leadership actually has to tell apart — not six variations of "fine".
 */
const CAST: CastMember[] = [
  {
    name: 'Demo Alpha',
    email: 'demo.alpha@example.invalid',
    roleType: 'feature',
    story: 'Strong feature developer, steadily improving. Plans before large edits.',
    base: { efficiency: 7.5, direction: 8, code_quality: 8, user_focus: 7.5, planning: 8.5 },
    drift: 0.1,
    sessions: 7,
    projects: ['Zenduone', 'Driver app'],
    noteKeys: ['scope', 'verification'],
  },
  {
    name: 'Demo Bravo',
    email: 'demo.bravo@example.invalid',
    roleType: 'bugfix',
    story:
      'Bug-fixer with a tight reproduce → fix → verify loop. Little written planning, and scored well for it — the role rule at work.',
    base: { efficiency: 8.5, direction: 7.5, code_quality: 7.5, user_focus: 8, planning: 7.5 },
    drift: 0.1,
    sessions: 6,
    projects: ['Zenduone', 'Geotab integrations'],
    noteKeys: ['direction'],
  },
  {
    name: 'Demo Charlie',
    email: 'demo.charlie@example.invalid',
    roleType: 'mixed',
    story: 'Solid and flat. Nothing failing, nothing exceptional — the 7 case.',
    base: { efficiency: 7, direction: 7, code_quality: 7, user_focus: 7, planning: 7 },
    drift: 0,
    sessions: 6,
    projects: ['Mobile app', 'Internal tooling'],
    noteKeys: ['direction', 'scope'],
  },
  {
    name: 'Demo Delta',
    email: 'demo.delta@example.invalid',
    roleType: 'feature',
    story: 'Was fine, now sliding. Accepts large generated diffs unread. Flagged on trend, not on level.',
    base: { efficiency: 7.5, direction: 7.5, code_quality: 7.5, user_focus: 7, planning: 7.5 },
    drift: -0.45,
    sessions: 6,
    projects: ['Zenduone', 'Mobile app'],
    noteKeys: ['unread_diff', 'planning', 'direction'],
  },
  {
    name: 'Demo Echo',
    email: 'demo.echo@example.invalid',
    roleType: 'feature',
    story: 'New joiner, three sessions in. Low scores are an onboarding signal, not a verdict.',
    base: { efficiency: 5.5, direction: 5, code_quality: 5.5, user_focus: 6, planning: 4.5 },
    drift: 0.3,
    sessions: 3,
    projects: ['Driver app'],
    noteKeys: ['planning', 'verification', 'standards'],
  },
  {
    name: 'Demo Foxtrot',
    email: 'demo.foxtrot@example.invalid',
    roleType: 'bugfix',
    story: 'One thin session. Low confidence — too little evidence to conclude anything.',
    base: { efficiency: 7, direction: 6.5, code_quality: 7, user_focus: 7, planning: 7 },
    drift: 0,
    sessions: 1,
    projects: ['Geotab integrations'],
    noteKeys: ['thin_evidence'],
    forceConfidence: 'low',
  },
];

const NOTES: Record<string, CoachingNote> = {
  planning: {
    point:
      'The migration ran before the approach was written down — the first plan in the session appears after the schema had already changed.',
    why_it_matters:
      'A schema change is the hardest thing to walk back, so it is the change that most needs an agreed shape first.',
    next_time: 'Write the migration plan (tables, columns, rollback) into the session before letting any migration run.',
  },
  direction: {
    point:
      'The assistant chose the retry strategy and it was accepted without discussion, then reworked twice over the next twenty minutes.',
    why_it_matters: 'Rework late in a session costs far more than the two minutes it takes to state the constraint up front.',
    next_time: 'State the constraint — max attempts, backoff, what must never be retried — before asking for the implementation.',
  },
  verification: {
    point: 'The fix was accepted on "that should do it": no reproduction beforehand, no check afterwards.',
    why_it_matters: 'Without a before and after, the fix is a guess — and a guess that happens to work still leaves the real cause in place.',
    next_time: 'Reproduce the bug in the session first, then re-run that same reproduction after the change.',
  },
  scope: {
    point: 'A formatting sweep and a dependency bump rode along with the bug fix in one commit.',
    why_it_matters: 'A mixed commit turns a revert into an all-or-nothing choice when the fix turns out to be wrong.',
    next_time: 'Keep the fix in its own commit and raise the cleanup separately.',
  },
  unread_diff: {
    point: 'A 400-line generated diff was accepted about ninety seconds after it appeared, with no comment on any part of it.',
    why_it_matters:
      'Reading generated code is the step that catches the plausible-but-wrong change, and it is the step that gets skipped under time pressure.',
    next_time: 'Ask for the change in two or three smaller pieces so each one is small enough to actually read.',
  },
  standards: {
    point: 'The new query was written directly in the route handler rather than in the data layer.',
    why_it_matters: 'Queries in handlers are the boundary violation that makes later changes ripple across unrelated files.',
    next_time: 'Put the query behind the existing data-layer function and call it from the handler.',
  },
  thin_evidence: {
    point: 'The session is short and mostly tool output, so there is little to draw on beyond the change itself.',
    why_it_matters: 'Thin sessions produce low-confidence audits, which are not much use to you as feedback.',
    next_time: 'Say what you are trying to achieve at the start of a session — one line is enough to make the rest legible.',
  },
  silent_catch: {
    point: 'A catch block that logged and continued was accepted, leaving the caller to carry on with a default value.',
    why_it_matters: 'A swallowed failure surfaces later as wrong data, a long way from where it actually broke.',
    next_time: 'Decide explicitly what the caller should do on failure, and make the code do that.',
  },
};

const DECISION_POOL: Record<DecisionKind, Array<Omit<DecisionInput, 'kind'>>> = {
  genuine: [
    { category: 'caught_bug', summary: 'Spotted that the retry wrapper discarded the original error', evidence: '"wait, that catch loses the cause — we need the stack"' },
    { category: 'redirected_approach', summary: 'Rejected a new table in favour of an existing relation', evidence: '"we already have that join, use it instead of a new table"' },
    { category: 'constrained_scope', summary: 'Held the change to the reported bug', evidence: '"leave the formatting alone for now"' },
    { category: 'supplied_domain_knowledge', summary: 'Explained that Geotab sends duplicate events on reconnect', evidence: '"the device replays the last hour when it reconnects, so dedupe on device id + timestamp"' },
    { category: 'demanded_verification', summary: 'Refused the fix until the bug was reproduced', evidence: '"reproduce it first, then fix it"' },
    { category: 'chose_tradeoff', summary: 'Took the slower query to avoid a cache invalidation path', evidence: '"slower is fine here, I do not want another cache to keep correct"' },
    { category: 'rejected_suggestion', summary: 'Turned down an extracted abstraction with one caller', evidence: '"one caller, leave it inline"' },
  ],
  passive: [
    { category: 'passive_agreement', summary: 'Accepted the generated migration without review', evidence: '"looks good, ship it"' },
    { category: 'passive_agreement', summary: 'Re-ran the same request with no change of approach', evidence: '"try again"' },
    { category: 'passive_agreement', summary: 'Approved the diff with no comment', evidence: '"perfect thanks"' },
    { category: 'passive_agreement', summary: 'Pasted the error back with no analysis', evidence: '"[stack trace]"' },
  ],
};

const SUMMARIES: Record<TaskTier, string[]> = {
  small: [
    'Corrected an off-by-one in the pagination helper.',
    'Fixed a timezone conversion in the daily summary job.',
    'Renamed a misleading field in the device payload mapper.',
  ],
  medium: [
    'Traced an intermittent sync failure and fixed the error propagation.',
    'Added filtering to the vehicle list endpoint and its tests.',
    'Reworked the login redirect so deep links survive authentication.',
  ],
  large: [
    'Added a new ingestion path and reworked the retry handling around it.',
    'Split the reporting module out of the monolith behind an interface.',
    'Migrated the events table to partitioning, with a backfill script.',
  ],
};

const TIERS: TaskTier[] = ['small', 'medium', 'large'];

// Deterministic pseudo-random: repeated seeds produce a stable-looking team.
let seedState = 20260820;
const rand = () => {
  seedState = (seedState * 1103515245 + 12345) % 2147483648;
  return seedState / 2147483648;
};
const pick = <T,>(arr: T[]): T => arr[Math.floor(rand() * arr.length)]!;
const half = (n: number): number => Math.round(n * 2) / 2;
// Capped at 9: the scoring prompt calls 9+ exceptional and rare, so mock data
// must not casually sit there and reset everyone's expectations.
const clamp = (n: number): number => Math.min(9, Math.max(1, n));
const jitter = (base: number, spread: number): number =>
  clamp(half(base + (rand() - 0.5) * spread));

// Weights live in types.ts so the seed and the real pipeline cannot disagree.
const overallOf = (axes: Axes): number =>
  Math.round(AXIS_KEYS.reduce((sum, k: AxisKey) => sum + axes[k] * AXIS_WEIGHTS[k], 0) * 10) / 10;

const start = new Date('2026-05-04T09:15:00Z').getTime();
const DAY = 86_400_000;

// ---------------------------------------------------------------------- build

let dayCursor = 0;
const created = { sessions: 0, scored: 0, unscored: 0, failed: 0, inflight: 0 };

for (const person of CAST) {
  const dev = upsertDeveloper({ name: person.name, email: person.email, roleType: person.roleType });

  for (let i = 0; i < person.sessions; i += 1) {
    const project = projectByName[pick(person.projects)];
    const tier = pick(TIERS);
    dayCursor += 1 + Math.floor(rand() * 4);
    const sessionDate = new Date(start + dayCursor * DAY).toISOString();
    const summary = pick(SUMMARIES[tier]);

    const sessionId = insertSession({
      developerId: dev.id,
      projectId: project.id,
      sessionDate,
      taskTier: tier,
      gitCommitRef: Math.floor(rand() * 0xfffffff).toString(16).padStart(7, '0'),
      transcriptSummary: summary,
    });
    created.sessions += 1;

    // Two sessions in the whole set are deliberately not scored, so the Session
    // Log shows what an in-flight run and a failed run look like.
    const isFailed = person.email.startsWith('demo.charlie') && i === person.sessions - 1;
    const isInflight = person.email.startsWith('demo.echo') && i === person.sessions - 1;

    run(
      `INSERT INTO uploads
         (developer_id, project_id, session_id, source_hash, collector_version,
          transcript_turns, lines_changed, status, error)
       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)`,
      dev.id,
      project.id,
      sessionId,
      `mock-${sessionId}`,
      '0.1.0',
      tier === 'small' ? 8 + Math.floor(rand() * 8) : tier === 'medium' ? 20 + Math.floor(rand() * 25) : 55 + Math.floor(rand() * 60),
      tier === 'small' ? 15 + Math.floor(rand() * 40) : tier === 'medium' ? 90 + Math.floor(rand() * 280) : 450 + Math.floor(rand() * 900),
      isFailed ? 'failed' : isInflight ? 'received' : 'scored',
      isFailed ? 'Stage "episode" hit a rate limit after 3 retries. The transcript is kept; re-run scoring.' : null
    );

    if (isFailed) {
      created.failed += 1;
      created.unscored += 1;
      continue;
    }
    if (isInflight) {
      created.inflight += 1;
      created.unscored += 1;
      continue;
    }

    const drift = person.drift * i;
    const roleBonus = person.roleType === 'bugfix' ? 0.5 : 0; // light planning is fine for bug fixes
    const axes: Axes = {
      efficiency: jitter(person.base.efficiency + drift, 1.2),
      direction: jitter(person.base.direction + drift, 1.2),
      code_quality: jitter(person.base.code_quality + drift, 1.2),
      user_focus: jitter(person.base.user_focus + drift, 1.2),
      planning: jitter(person.base.planning + drift + roleBonus, 1.2),
    };
    const overall = overallOf(axes);

    const confidence: Confidence =
      person.forceConfidence ??
      (tier === 'small' && rand() < 0.35 ? 'medium' : rand() < 0.8 ? 'high' : 'medium');

    // Weaker sessions carry more coaching points, capped at three.
    const noteCount = overall < 6 ? 3 : overall < 7.2 ? 2 : 1;
    const keys = [...person.noteKeys, 'silent_catch', 'scope'];
    const notes: CoachingNote[] = [];
    for (let k = 0; k < noteCount; k += 1) notes.push(NOTES[keys[(i + k) % keys.length]!]!);

    saveScore(sessionId, { ...axes, overall_score: overall, confidence, coaching_notes: notes });

    // Genuine decisions track Direction; passive agreement fills the rest.
    const genuineCount = Math.max(0, Math.round((axes.direction - 5) / 1.1));
    const passiveCount = Math.max(1, 6 - genuineCount);
    const decisions: DecisionInput[] = [
      ...DECISION_POOL.genuine.slice(0, genuineCount).map((d) => ({ ...d, kind: 'genuine' as const })),
      ...DECISION_POOL.passive
        .slice(0, Math.min(passiveCount, DECISION_POOL.passive.length))
        .map((d) => ({ ...d, kind: 'passive' as const })),
    ];
    saveDecisions(sessionId, decisions);

    // Audit trail: what each stage returned. Shaped like the real pipeline
    // output so the trail is inspectable, with mock token counts.
    saveStage(sessionId, 'narrative', {
      model: 'mock-seed',
      usage: { input_tokens: 12000 + Math.floor(rand() * 40000), output_tokens: 900 + Math.floor(rand() * 600) },
      output: {
        task_summary: summary,
        human_actions: decisions
          .filter((d) => d.kind === 'genuine')
          .map((d) => ({ action: d.summary, evidence: d.evidence })),
        assistant_actions: [
          { action: 'Wrote the implementation', supervised: axes.code_quality >= 7 },
          { action: 'Added or updated tests', supervised: axes.code_quality >= 7.5 },
        ],
        observations: notes.map((n) => n.point),
        inferred_work_type: person.roleType,
        evidence_quality: confidence,
      },
    });
    saveStage(sessionId, 'decisions', {
      model: 'mock-seed',
      usage: { input_tokens: 12000 + Math.floor(rand() * 40000), output_tokens: 500 + Math.floor(rand() * 400) },
      output: { decisions, genuine_count: genuineCount, passive_count: decisions.length - genuineCount },
    });
    saveStage(sessionId, 'episode', {
      model: 'mock-seed',
      usage: { input_tokens: 6000 + Math.floor(rand() * 9000), output_tokens: 1100 + Math.floor(rand() * 700) },
      output: {
        ...axes,
        overall_score: overall,
        confidence,
        coaching_notes: notes,
        axis_reasoning: Object.fromEntries(
          AXIS_KEYS.map((k: AxisKey) => [k, `Mock reasoning for ${k.replace('_', ' ')} at ${axes[k]}.`])
        ),
        standards_adherence: [
          { standard: 'Module boundaries', verdict: axes.code_quality >= 7 ? 'followed' : 'violated', evidence: 'mock' },
          { standard: 'Verification', verdict: overall >= 7 ? 'followed' : 'no_evidence', evidence: 'mock' },
          { standard: 'Scope discipline', verdict: axes.user_focus >= 7 ? 'followed' : 'violated', evidence: 'mock' },
        ],
      },
    });
    created.scored += 1;
  }
}

// The demo dashboard user, so the passkey-free sign-in has an account to land on.
if (config.demoMode) {
  const existing = one<UserRow>('SELECT * FROM users WHERE email = ?', config.demoEmail);
  if (!existing) {
    run(
      'INSERT INTO users (email, display_name, viewer_role) VALUES (?, ?, ?)',
      config.demoEmail,
      config.demoName,
      'coach'
    );
  }
  console.log(`Demo account ready: ${config.demoEmail} (DEMO_MODE is on — no passkey needed).`);
} else {
  console.log('DEMO_MODE is off, so no demo account was created. Set DEMO_MODE=true in backend/.env to enable it.');
}

const counts = one<Record<string, number>>(
  `SELECT (SELECT COUNT(*) FROM developers) AS developers,
            (SELECT COUNT(*) FROM projects) AS projects,
            (SELECT COUNT(*) FROM sessions) AS sessions,
            (SELECT COUNT(*) FROM scores) AS scores,
            (SELECT COUNT(*) FROM decisions) AS decisions,
            (SELECT COUNT(*) FROM pipeline_stages) AS pipeline_stages`
);

console.log('Seeded mock data:', counts);
console.log(
  `  ${created.scored} scored · ${created.unscored} unscored ` +
    `(${created.failed} failed, ${created.inflight} still scoring)`
);
