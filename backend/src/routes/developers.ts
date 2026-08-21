import { Router } from 'express';
import { all, one, parseCoachingNotes } from '../services/db.js';
import { requireAuth } from '../middleware/auth.js';
import { AXIS_KEYS } from '../types.js';
import type {
  AxisKey,
  Confidence,
  DecisionKind,
  DeveloperRow,
  NullableAxes,
  ProjectRow,
  RoleType,
  TaskTier,
  UploadStatus,
} from '../types.js';

export const dataRouter: Router = Router();
dataRouter.use(requireAuth);

const round1 = (n: number | null | undefined): number | null =>
  n === null || n === undefined ? null : Math.round(n * 10) / 10;

function axesOf(row: Partial<NullableAxes>): NullableAxes {
  return Object.fromEntries(AXIS_KEYS.map((a) => [a, round1(row[a])])) as NullableAxes;
}

/** A scores row joined onto its session — the shape most queries here return. */
interface ScoredSessionRow extends NullableAxes {
  session_id: number;
  session_date: string;
  task_tier: TaskTier | null;
  overall_score: number | null;
  confidence: Confidence | null;
  coaching_notes: string | null;
}

/** GET /api/developers — one card per developer, latest score + trend. */
dataRouter.get('/developers', (req, res) => {
  const devs = all<DeveloperRow>('SELECT * FROM developers ORDER BY name COLLATE NOCASE');

  const rows = devs.map((d) => {
    const scored = all<ScoredSessionRow>(
      `SELECT s.id AS session_id, s.session_date, s.task_tier, sc.*
         FROM sessions s JOIN scores sc ON sc.session_id = s.id
        WHERE s.developer_id = ?
        ORDER BY s.session_date DESC`,
      d.id
    );

    const latest = scored[0];
    const previous = scored[1];
    const overallValues = scored
      .map((r) => r.overall_score)
      .filter((v): v is number => v !== null);
    const average = overallValues.length
      ? overallValues.reduce((a, b) => a + b, 0) / overallValues.length
      : null;

    // "Needs a coaching conversation" is a flag, not a ranking: it fires on a
    // low latest score or a clear downward move, and it is what leadership acts on.
    const trend =
      latest?.overall_score !== null &&
      latest?.overall_score !== undefined &&
      previous?.overall_score !== null &&
      previous?.overall_score !== undefined
        ? round1(latest.overall_score - previous.overall_score)
        : null;

    const flagged =
      latest?.overall_score !== null &&
      latest?.overall_score !== undefined &&
      (latest.overall_score < 6.5 || (trend !== null && trend <= -1));

    return {
      id: d.id,
      name: d.name,
      email: d.email,
      role_type: d.role_type,
      sessions_scored: scored.length,
      latest: latest
        ? {
            session_id: latest.session_id,
            session_date: latest.session_date,
            task_tier: latest.task_tier,
            overall_score: round1(latest.overall_score),
            confidence: latest.confidence,
            axes: axesOf(latest),
          }
        : null,
      average_overall: round1(average),
      trend,
      flagged: Boolean(flagged),
      coaching_points: latest ? parseCoachingNotes(latest.coaching_notes).length : 0,
    };
  });

  res.json({ developers: rows, viewer: req.user });
});

interface ProfileSessionRow extends NullableAxes {
  id: number;
  session_date: string;
  task_tier: TaskTier | null;
  git_commit_ref: string | null;
  transcript_summary: string | null;
  project_name: string | null;
  overall_score: number | null;
  confidence: Confidence | null;
  coaching_notes: string | null;
}

interface DecisionJoinRow {
  session_id: number;
  kind: DecisionKind;
  category: string | null;
  summary: string;
  evidence: string | null;
}

/** GET /api/developers/:id — full profile: history, per-session detail, decisions. */
dataRouter.get('/developers/:id', (req, res) => {
  const dev = one<DeveloperRow>('SELECT * FROM developers WHERE id = ?', req.params.id ?? '');
  if (!dev) {
    res.status(404).json({ error: 'Unknown developer.' });
    return;
  }

  const sessions = all<ProfileSessionRow>(
    `SELECT s.id, s.session_date, s.task_tier, s.git_commit_ref, s.transcript_summary,
            p.name AS project_name,
            sc.efficiency, sc.direction, sc.code_quality, sc.user_focus, sc.planning,
            sc.overall_score, sc.confidence, sc.coaching_notes
       FROM sessions s
       LEFT JOIN projects p ON p.id = s.project_id
       LEFT JOIN scores sc ON sc.session_id = s.id
      WHERE s.developer_id = ?
      ORDER BY s.session_date ASC`,
    dev.id
  );

  const decisionsBySession = new Map<number, Array<Omit<DecisionJoinRow, 'session_id'>>>();
  for (const row of all<DecisionJoinRow>(
    `SELECT d.session_id, d.kind, d.category, d.summary, d.evidence
       FROM decisions d JOIN sessions s ON s.id = d.session_id
      WHERE s.developer_id = ?`,
    dev.id
  )) {
    const list = decisionsBySession.get(row.session_id) ?? [];
    list.push({ kind: row.kind, category: row.category, summary: row.summary, evidence: row.evidence });
    decisionsBySession.set(row.session_id, list);
  }

  const scored = sessions.filter((s) => s.overall_score !== null);
  const axisAverages = Object.fromEntries(
    AXIS_KEYS.map((a: AxisKey) => {
      const vals = scored.map((s) => s[a]).filter((v): v is number => v !== null);
      return [a, vals.length ? round1(vals.reduce((x, y) => x + y, 0) / vals.length) : null];
    })
  ) as NullableAxes;

  res.json({
    developer: {
      id: dev.id,
      name: dev.name,
      email: dev.email,
      role_type: dev.role_type,
      created_at: dev.created_at,
    },
    axis_averages: axisAverages,
    sessions: sessions.map((s) => ({
      id: s.id,
      session_date: s.session_date,
      project_name: s.project_name,
      task_tier: s.task_tier,
      git_commit_ref: s.git_commit_ref,
      transcript_summary: s.transcript_summary,
      overall_score: round1(s.overall_score),
      confidence: s.confidence,
      axes: s.overall_score === null ? null : axesOf(s),
      coaching_notes: parseCoachingNotes(s.coaching_notes),
      decisions: decisionsBySession.get(s.id) ?? [],
    })),
  });
});

/**
 * GET /api/developers/:id/coaching — the developer-facing artifact.
 * Deliberately carries no scores, no axis values and no comparison: this is the
 * only shape that is safe to forward to the person being audited.
 */
dataRouter.get('/developers/:id/coaching', (req, res) => {
  const dev = one<DeveloperRow>('SELECT * FROM developers WHERE id = ?', req.params.id ?? '');
  if (!dev) {
    res.status(404).json({ error: 'Unknown developer.' });
    return;
  }

  const rows = all<{ session_date: string; project_name: string | null; coaching_notes: string | null }>(
    `SELECT s.session_date, p.name AS project_name, sc.coaching_notes
       FROM sessions s
       JOIN scores sc ON sc.session_id = s.id
       LEFT JOIN projects p ON p.id = s.project_id
      WHERE s.developer_id = ?
      ORDER BY s.session_date DESC`,
    dev.id
  );

  res.json({
    developer: { name: dev.name, email: dev.email },
    coaching: rows.flatMap((r) =>
      parseCoachingNotes(r.coaching_notes).map((n) => ({
        session_date: r.session_date,
        project_name: r.project_name,
        ...n,
      }))
    ),
  });
});

/** GET /api/projects — list with session counts, for the filter row. */
dataRouter.get('/projects', (_req, res) => {
  res.json({
    projects: all<ProjectRow & { session_count: number }>(
      `SELECT p.id, p.name, p.description, COUNT(s.id) AS session_count
         FROM projects p LEFT JOIN sessions s ON s.project_id = p.id
        GROUP BY p.id ORDER BY p.name COLLATE NOCASE`
    ),
  });
});

interface ProjectSessionRow extends NullableAxes {
  id: number;
  session_date: string;
  task_tier: TaskTier | null;
  git_commit_ref: string | null;
  transcript_summary: string | null;
  developer_id: number;
  developer_name: string;
  role_type: RoleType | null;
  overall_score: number | null;
  confidence: Confidence | null;
}

/** GET /api/projects/:id/sessions — every session for one project. */
dataRouter.get('/projects/:id/sessions', (req, res) => {
  const project = one<ProjectRow>('SELECT * FROM projects WHERE id = ?', req.params.id ?? '');
  if (!project) {
    res.status(404).json({ error: 'Unknown project.' });
    return;
  }

  const sessions = all<ProjectSessionRow>(
    `SELECT s.id, s.session_date, s.task_tier, s.git_commit_ref, s.transcript_summary,
            d.id AS developer_id, d.name AS developer_name, d.role_type,
            sc.overall_score, sc.confidence, sc.efficiency, sc.direction,
            sc.code_quality, sc.user_focus, sc.planning
       FROM sessions s
       JOIN developers d ON d.id = s.developer_id
       LEFT JOIN scores sc ON sc.session_id = s.id
      WHERE s.project_id = ?
      ORDER BY s.session_date DESC`,
    project.id
  );

  res.json({
    project,
    sessions: sessions.map((s) => ({
      ...s,
      overall_score: round1(s.overall_score),
      axes: s.overall_score === null ? null : axesOf(s),
    })),
  });
});

interface TierAggregateRow extends NullableAxes {
  tier: TaskTier | null;
  sessions: number;
  overall: number | null;
}

interface DeveloperTierRow {
  developer_id: number;
  developer_name: string;
  role_type: RoleType | null;
  tier: TaskTier | null;
  sessions: number;
  overall: number | null;
}

/**
 * GET /api/tier-comparison — score distribution across small/medium/large tasks.
 * Returns team-wide rows plus a per-developer breakdown so one view serves both.
 */
dataRouter.get('/tier-comparison', (_req, res) => {
  const tiers: TaskTier[] = ['small', 'medium', 'large'];

  const team = all<TierAggregateRow>(
    `SELECT s.task_tier AS tier, COUNT(*) AS sessions,
            AVG(sc.overall_score) AS overall,
            AVG(sc.efficiency) AS efficiency, AVG(sc.direction) AS direction,
            AVG(sc.code_quality) AS code_quality, AVG(sc.user_focus) AS user_focus,
            AVG(sc.planning) AS planning
       FROM sessions s JOIN scores sc ON sc.session_id = s.id
      GROUP BY s.task_tier`
  );

  const perDeveloper = all<DeveloperTierRow>(
    `SELECT d.id AS developer_id, d.name AS developer_name, d.role_type,
            s.task_tier AS tier, COUNT(*) AS sessions, AVG(sc.overall_score) AS overall
       FROM sessions s
       JOIN developers d ON d.id = s.developer_id
       JOIN scores sc ON sc.session_id = s.id
      GROUP BY d.id, s.task_tier
      ORDER BY d.name COLLATE NOCASE`
  );

  const byTier = (rows: TierAggregateRow[]) =>
    tiers.map((tier) => {
      const row = rows.find((r) => r.tier === tier);
      return {
        tier,
        sessions: row?.sessions ?? 0,
        overall: round1(row?.overall ?? null),
        axes: row ? axesOf(row) : axesOf({}),
      };
    });

  const developers = [...new Map(perDeveloper.map((r) => [r.developer_id, r])).values()].map((d) => ({
    developer_id: d.developer_id,
    developer_name: d.developer_name,
    role_type: d.role_type,
    tiers: tiers.map((tier) => {
      const row = perDeveloper.find((r) => r.developer_id === d.developer_id && r.tier === tier);
      return { tier, sessions: row?.sessions ?? 0, overall: round1(row?.overall ?? null) };
    }),
  }));

  res.json({ team: byTier(team), developers });
});

interface AuditTrailRow extends NullableAxes {
  id: number;
  session_date: string;
  developer_id: number;
  developer_name: string;
  role_type: RoleType | null;
  project_name: string | null;
  task_tier: TaskTier | null;
  git_commit_ref: string | null;
  transcript_summary: string | null;
  overall_score: number | null;
  confidence: Confidence | null;
  coaching_notes: string | null;
  upload_status: UploadStatus | null;
  upload_error: string | null;
  genuine_decisions: number;
}

/** GET /api/sessions — the full audit trail behind the Session Log view. */
dataRouter.get('/sessions', (_req, res) => {
  const rows = all<AuditTrailRow>(
    `SELECT s.id, s.session_date, s.task_tier, s.git_commit_ref, s.transcript_summary,
            d.id AS developer_id, d.name AS developer_name, d.role_type,
            p.name AS project_name,
            sc.overall_score, sc.confidence, sc.efficiency, sc.direction,
            sc.code_quality, sc.user_focus, sc.planning, sc.coaching_notes,
            u.status AS upload_status, u.error AS upload_error,
            (SELECT COUNT(*) FROM decisions dd WHERE dd.session_id = s.id AND dd.kind = 'genuine')
              AS genuine_decisions
       FROM sessions s
       JOIN developers d ON d.id = s.developer_id
       LEFT JOIN projects p ON p.id = s.project_id
       LEFT JOIN scores sc ON sc.session_id = s.id
       LEFT JOIN uploads u ON u.session_id = s.id
      ORDER BY s.session_date DESC`
  );

  res.json({
    sessions: rows.map((r) => ({
      id: r.id,
      session_date: r.session_date,
      developer_id: r.developer_id,
      developer_name: r.developer_name,
      role_type: r.role_type,
      project_name: r.project_name,
      task_tier: r.task_tier,
      git_commit_ref: r.git_commit_ref,
      transcript_summary: r.transcript_summary,
      overall_score: round1(r.overall_score),
      confidence: r.confidence,
      axes: r.overall_score === null ? null : axesOf(r),
      coaching_points: parseCoachingNotes(r.coaching_notes).length,
      genuine_decisions: r.genuine_decisions,
      status: r.upload_status ?? (r.overall_score === null ? 'unscored' : 'scored'),
      error: r.upload_error,
    })),
  });
});
