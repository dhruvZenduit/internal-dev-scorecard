import Anthropic from '@anthropic-ai/sdk';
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
} from './prompts.js';

/**
 * The 4-stage scoring pipeline. Runs server-side only — the API key never
 * leaves this process, which is why the collector uploads instead of scoring.
 */

let client = null;
function getClient() {
  if (!config.anthropicApiKey) {
    const err = new Error(
      'ANTHROPIC_API_KEY is not set. The scoring engine cannot run. Set it in backend/.env.'
    );
    err.code = 'NO_API_KEY';
    throw err;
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

function assertFits(label, text) {
  if (text.length > CHAR_BUDGET) {
    const err = new Error(
      `${label} is ${text.length.toLocaleString()} characters, which exceeds the safe context budget ` +
        `(${CHAR_BUDGET.toLocaleString()}). Re-run the collector with a narrower --since window or a single ` +
        `session id rather than accepting a truncated audit.`
    );
    err.code = 'INPUT_TOO_LARGE';
    throw err;
  }
}

function extractJson(message) {
  const text = message.content
    .filter((b) => b.type === 'text')
    .map((b) => b.text)
    .join('')
    .trim();
  if (!text) throw new Error('Model returned no text content.');
  try {
    return JSON.parse(text);
  } catch {
    // Structured outputs should make this unreachable; salvage the outer object
    // rather than losing a whole scoring run to a stray wrapper.
    const start = text.indexOf('{');
    const end = text.lastIndexOf('}');
    if (start !== -1 && end > start) return JSON.parse(text.slice(start, end + 1));
    throw new Error(`Model response was not JSON: ${text.slice(0, 200)}`);
  }
}

async function callClaude({ system, user, schema, stage }) {
  const c = getClient();
  assertFits(`Stage "${stage}" input`, system + user);

  const base = {
    model: config.model,
    max_tokens: 32000,
    system,
    messages: [{ role: 'user', content: user }],
    thinking: { type: 'adaptive' },
    output_config: {
      effort: config.effort,
      format: { type: 'json_schema', schema },
    },
  };

  const attempt = async (withFallbacks) => {
    const params = withFallbacks
      ? { ...base, betas: ['server-side-fallback-2026-07-01'], fallbacks: 'default' }
      : base;
    const stream = c.beta.messages.stream(params);
    return stream.finalMessage();
  };

  let message;
  try {
    message = await attempt(useFallbacks);
  } catch (err) {
    const rejectedBeta =
      useFallbacks &&
      err?.status === 400 &&
      /beta|fallback/i.test(err?.message || '');
    if (!rejectedBeta) throw err;
    useFallbacks = false;
    message = await attempt(false);
  }

  if (message.stop_reason === 'refusal') {
    const err = new Error(
      `Scoring stage "${stage}" was declined by the safety classifier (${message.stop_details?.category ?? 'unknown'}).`
    );
    err.code = 'REFUSAL';
    throw err;
  }

  return { output: extractJson(message), usage: message.usage, model: message.model };
}

/** Stage 1 — one call per raw session. */
export function runNarrative({ session, transcript, git }) {
  const { system, user } = narrativePrompt({ session, transcript, git });
  return callClaude({ system, user, schema: NARRATIVE_SCHEMA, stage: 'narrative' });
}

/** Stage 2 — only when the episode spans more than one session. */
export function runMerge({ narratives, roleType, projectName }) {
  const { system, user } = mergePrompt({ narratives, roleType, projectName });
  return callClaude({ system, user, schema: MERGE_SCHEMA, stage: 'merge' });
}

/** Stage 3 — decision classification over the raw transcript. */
export function runDecisions({ transcript, roleType }) {
  const { system, user } = decisionsPrompt({ transcript, roleType });
  return callClaude({ system, user, schema: DECISIONS_SCHEMA, stage: 'decisions' });
}

/** Stage 4 — the only stage that emits scores or coaching notes. */
export function runEpisode({ narrative, decisions, session, git }) {
  const { system, user } = episodePrompt({ narrative, decisions, session, git });
  return callClaude({ system, user, schema: EPISODE_SCHEMA, stage: 'episode' });
}

/**
 * Full pipeline for one upload.
 * `sessions` is an array of { transcript, git } — more than one entry means the
 * developer's work spanned sessions and stage 2 runs.
 */
export async function scoreEpisode({ meta, sessions, onStage }) {
  const narratives = [];
  for (const s of sessions) {
    const res = await runNarrative({ session: meta, transcript: s.transcript, git: s.git });
    narratives.push(res.output);
    onStage?.('narrative', res);
  }

  let narrative = narratives[0];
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
