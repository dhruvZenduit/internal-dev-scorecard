import Anthropic from '@anthropic-ai/sdk';
import type { BetaMessage, BetaMessageStreamParams } from '@anthropic-ai/sdk/resources/beta/messages/messages';
import { config } from '../config.js';
import {
  NARRATIVE_SCHEMA,
  MERGE_SCHEMA,
  DECISIONS_SCHEMA,
  EPISODE_SCHEMA,
  narrativePrompt,
  mergePrompt,
  decisionsPrompt,
  episodePrompt,
  type JsonSchema,
} from './prompts.js';
import type {
  CollectedSession,
  DecisionsOutput,
  EpisodeMeta,
  EpisodeOutput,
  GitMetadata,
  NarrativeOutput,
  RoleType,
  StageName,
  StageResult,
} from '../types.js';

/**
 * The 4-stage scoring pipeline. Runs server-side only — the API key never
 * leaves this process, which is why the collector uploads instead of scoring.
 */

/** Thrown for conditions the operator can act on, carrying a stable code. */
export class ScoringError extends Error {
  constructor(
    message: string,
    readonly code: 'NO_API_KEY' | 'INPUT_TOO_LARGE' | 'REFUSAL' | 'BAD_OUTPUT'
  ) {
    super(message);
    this.name = 'ScoringError';
  }
}

let client: Anthropic | null = null;

function getClient(): Anthropic {
  if (!config.anthropicApiKey) {
    throw new ScoringError(
      'ANTHROPIC_API_KEY is not set. The scoring engine cannot run. Set it in backend/.env.',
      'NO_API_KEY'
    );
  }
  if (!client) client = new Anthropic({ apiKey: config.anthropicApiKey });
  return client;
}

// Server-side refusal fallbacks are enabled by default (see README). If the
// account or SDK rejects the beta, we drop it once and stay dropped.
let useFallbacks = true;

// Claude Opus 5 has a 1M-token context. Guard on a character estimate rather
// than truncating a transcript silently — a truncated audit is a wrong audit.
const CHAR_BUDGET = 3_200_000; // ~900k tokens at ~3.5 chars/token

function assertFits(label: string, text: string): void {
  if (text.length > CHAR_BUDGET) {
    throw new ScoringError(
      `${label} is ${text.length.toLocaleString()} characters, which exceeds the safe context budget ` +
        `(${CHAR_BUDGET.toLocaleString()}). Re-run the collector with a narrower --since window or a single ` +
        `session id rather than accepting a truncated audit.`,
      'INPUT_TOO_LARGE'
    );
  }
}

function extractJson<T>(message: BetaMessage): T {
  const text = message.content
    .filter((b): b is Extract<typeof b, { type: 'text' }> => b.type === 'text')
    .map((b) => b.text)
    .join('')
    .trim();

  if (!text) throw new ScoringError('Model returned no text content.', 'BAD_OUTPUT');

  try {
    return JSON.parse(text) as T;
  } catch {
    // Structured outputs should make this unreachable; salvage the outer object
    // rather than losing a whole scoring run to a stray wrapper.
    const start = text.indexOf('{');
    const end = text.lastIndexOf('}');
    if (start !== -1 && end > start) return JSON.parse(text.slice(start, end + 1)) as T;
    throw new ScoringError(`Model response was not JSON: ${text.slice(0, 200)}`, 'BAD_OUTPUT');
  }
}

function isBetaRejection(err: unknown): boolean {
  if (typeof err !== 'object' || err === null) return false;
  const e = err as { status?: number; message?: string };
  return e.status === 400 && /beta|fallback/i.test(e.message ?? '');
}

async function callClaude<T>(args: {
  system: string;
  user: string;
  schema: JsonSchema;
  stage: StageName;
}): Promise<StageResult<T>> {
  const c = getClient();
  assertFits(`Stage "${args.stage}" input`, args.system + args.user);

  const base: BetaMessageStreamParams = {
    model: config.model,
    max_tokens: 32000,
    system: args.system,
    messages: [{ role: 'user', content: args.user }],
    thinking: { type: 'adaptive' },
    output_config: {
      effort: config.effort,
      format: { type: 'json_schema', schema: args.schema },
    },
  };

  const attempt = async (withFallbacks: boolean): Promise<BetaMessage> => {
    const params: BetaMessageStreamParams = withFallbacks
      ? { ...base, betas: ['server-side-fallback-2026-07-01'], fallbacks: 'default' }
      : base;
    return c.beta.messages.stream(params).finalMessage();
  };

  let message: BetaMessage;
  try {
    message = await attempt(useFallbacks);
  } catch (err) {
    if (!useFallbacks || !isBetaRejection(err)) throw err;
    useFallbacks = false;
    message = await attempt(false);
  }

  if (message.stop_reason === 'refusal') {
    throw new ScoringError(
      `Scoring stage "${args.stage}" was declined by the safety classifier ` +
        `(${message.stop_details?.category ?? 'unknown'}).`,
      'REFUSAL'
    );
  }

  return {
    output: extractJson<T>(message),
    usage: message.usage,
    model: message.model,
  };
}

/** Stage 1 — one call per raw session. */
export function runNarrative(args: {
  session: EpisodeMeta;
  transcript: string;
  git: GitMetadata;
}): Promise<StageResult<NarrativeOutput>> {
  const { system, user } = narrativePrompt(args);
  return callClaude<NarrativeOutput>({ system, user, schema: NARRATIVE_SCHEMA, stage: 'narrative' });
}

/** Stage 2 — only when the episode spans more than one session. */
export function runMerge(args: {
  narratives: NarrativeOutput[];
  roleType: RoleType;
  projectName: string;
}): Promise<StageResult<NarrativeOutput>> {
  const { system, user } = mergePrompt(args);
  return callClaude<NarrativeOutput>({ system, user, schema: MERGE_SCHEMA, stage: 'merge' });
}

/** Stage 3 — decision classification over the raw transcript. */
export function runDecisions(args: {
  transcript: string;
  roleType: RoleType;
}): Promise<StageResult<DecisionsOutput>> {
  const { system, user } = decisionsPrompt(args);
  return callClaude<DecisionsOutput>({ system, user, schema: DECISIONS_SCHEMA, stage: 'decisions' });
}

/** Stage 4 — the only stage that emits scores or coaching notes. */
export function runEpisode(args: {
  narrative: NarrativeOutput;
  decisions: DecisionsOutput;
  session: EpisodeMeta;
  git: GitMetadata | GitMetadata[];
}): Promise<StageResult<EpisodeOutput>> {
  const { system, user } = episodePrompt(args);
  return callClaude<EpisodeOutput>({ system, user, schema: EPISODE_SCHEMA, stage: 'episode' });
}

export interface ScoredEpisode {
  narrative: NarrativeOutput;
  decisions: DecisionsOutput;
  episode: EpisodeOutput;
}

export type StageObserver = (stage: StageName, result: StageResult<unknown>) => void;

/**
 * Full pipeline for one upload.
 * More than one entry in `sessions` means the developer's work spanned sessions
 * and stage 2 runs.
 */
export async function scoreEpisode(args: {
  meta: EpisodeMeta;
  sessions: CollectedSession[];
  onStage?: StageObserver;
}): Promise<ScoredEpisode> {
  const { meta, sessions, onStage } = args;

  const narratives: NarrativeOutput[] = [];
  for (const s of sessions) {
    const res = await runNarrative({ session: meta, transcript: s.transcript, git: s.git });
    narratives.push(res.output);
    onStage?.('narrative', res);
  }

  let narrative = narratives[0];
  if (!narrative) throw new ScoringError('No sessions to score.', 'BAD_OUTPUT');

  if (narratives.length > 1) {
    const merged = await runMerge({
      narratives,
      roleType: meta.roleType,
      projectName: meta.projectName,
    });
    narrative = merged.output;
    onStage?.('merge', merged);
  }

  // Stage 3 reads the raw transcripts, not the narrative — passive agreement is
  // exactly the kind of detail a summary smooths away.
  const combinedTranscript = sessions.map((s) => s.transcript).join('\n\n--- NEXT SESSION ---\n\n');
  const decisions = await runDecisions({
    transcript: combinedTranscript,
    roleType: meta.roleType,
  });
  onStage?.('decisions', decisions);

  const episode = await runEpisode({
    narrative,
    decisions: decisions.output,
    session: meta,
    git: sessions.map((s) => s.git),
  });
  onStage?.('episode', episode);

  return {
    narrative,
    decisions: decisions.output,
    episode: episode.output,
  };
}
