import crypto from 'node:crypto';
import { Router } from 'express';
import {
  one,
  run,
  upsertDeveloper,
  upsertProject,
  insertSession,
  saveScore,
  saveStage,
  saveDecisions,
} from '../services/db.js';
import { scoreEpisode } from '../services/scoring.js';
import { requireCollector } from '../middleware/auth.js';
import type {
  CollectedSession,
  GitMetadata,
  RoleType,
  TaskTier,
  UploadRow,
} from '../types.js';

export const uploadRouter: Router = Router();

const ROLE_TYPES: readonly RoleType[] = ['feature', 'bugfix', 'mixed'];
const TASK_TIERS: readonly TaskTier[] = ['small', 'medium', 'large'];

/** Task size when the collector did not classify it. Documented in the README. */
function inferTier(input: { turns: number; linesChanged: number }): TaskTier {
  if (input.turns <= 15 && input.linesChanged <= 50) return 'small';
  if (input.turns <= 50 && input.linesChanged <= 400) return 'medium';
  return 'large';
}

// Scoring runs one episode at a time: several concurrent uploads would otherwise
// fire a dozen Claude calls at once on a single-machine internal tool.
let queue: Promise<unknown> = Promise.resolve();
function enqueue(job: () => Promise<void>): Promise<unknown> {
  queue = queue.then(job, job);
  return queue;
}

/** The wire shape the collector posts. Everything is validated before use. */
interface UploadBody {
  collector_version?: unknown;
  developer?: { name?: unknown; email?: unknown; role_type?: unknown };
  project?: { name?: unknown; description?: unknown };
  session?: { session_date?: unknown; task_tier?: unknown; git_commit_ref?: unknown };
  metrics?: { transcript_turns?: unknown; lines_changed?: unknown };
  sessions?: Array<{ transcript?: unknown; git?: unknown; session_date?: unknown }>;
  transcript?: unknown;
  git?: unknown;
}

interface NormalisedUpload {
  collectorVersion: string;
  developer: { name: string; email: string; roleType: RoleType | undefined };
  project: { name: string; description: string | null };
  sessions: Array<CollectedSession & { sessionDate: string }>;
  taskTier: TaskTier;
  turns: number;
  linesChanged: number;
  gitCommitRef: string | null;
}

function normalise(body: UploadBody | undefined): {
  errors: string[];
  payload: NormalisedUpload;
} {
  const errors: string[] = [];
  const email = String(body?.developer?.email ?? '').trim().toLowerCase();
  const name = String(body?.developer?.name ?? '').trim();
  const rawRole = body?.developer?.role_type;
  const projectName = String(body?.project?.name ?? '').trim();

  if (!email) errors.push('developer.email is required');
  if (!projectName) errors.push('project.name is required');

  let roleType: RoleType | undefined;
  if (rawRole !== undefined && rawRole !== null && rawRole !== '') {
    if (ROLE_TYPES.includes(rawRole as RoleType)) {
      roleType = rawRole as RoleType;
    } else {
      errors.push("developer.role_type must be 'feature', 'bugfix' or 'mixed'");
    }
  }

  const rawSessions =
    Array.isArray(body?.sessions) && body.sessions.length
      ? body.sessions
      : body?.transcript
        ? [{ transcript: body.transcript, git: body.git ?? {}, session_date: body?.session?.session_date }]
        : [];

  if (!rawSessions.length) errors.push('sessions[] (or transcript) is required');

  const sessions = rawSessions.map((s) => ({
    transcript: String(s.transcript ?? ''),
    git: (s.git ?? {}) as GitMetadata,
    sessionDate: s.session_date ? String(s.session_date) : new Date().toISOString(),
  }));
  if (sessions.some((s) => !s.transcript.trim())) {
    errors.push('every session needs a non-empty transcript');
  }

  const turns =
    Number(body?.metrics?.transcript_turns) ||
    sessions.reduce((n, s) => n + (s.transcript.match(/^### /gm)?.length ?? 0), 0);
  const linesChanged =
    Number(body?.metrics?.lines_changed) ||
    sessions.reduce((n, s) => n + (Number(s.git.lines_changed) || 0), 0);

  const rawTier = body?.session?.task_tier;
  const taskTier = TASK_TIERS.includes(rawTier as TaskTier)
    ? (rawTier as TaskTier)
    : inferTier({ turns, linesChanged });

  const lastSession = sessions[sessions.length - 1];

  return {
    errors,
    payload: {
      collectorVersion: String(body?.collector_version ?? 'unknown'),
      developer: { name, email, roleType },
      project: {
        name: projectName,
        description: body?.project?.description ? String(body.project.description) : null,
      },
      sessions,
      taskTier,
      turns,
      linesChanged,
      gitCommitRef:
        (body?.session?.git_commit_ref ? String(body.session.git_commit_ref) : null) ??
        lastSession?.git.head ??
        null,
    },
  };
}

uploadRouter.post('/upload', requireCollector, async (req, res, next) => {
  try {
    const { errors, payload } = normalise(req.body as UploadBody | undefined);
    if (errors.length) {
      res.status(400).json({ error: 'Invalid payload', details: errors });
      return;
    }

    // Same transcripts uploaded twice must not re-score or re-bill.
    const sourceHash = crypto
      .createHash('sha256')
      .update(
        JSON.stringify({
          e: payload.developer.email,
          p: payload.project.name,
          t: payload.sessions.map((s) => s.transcript),
        })
      )
      .digest('hex');

    const existing = one<UploadRow>('SELECT * FROM uploads WHERE source_hash = ?', sourceHash);
    if (existing) {
      res.status(200).json({
        duplicate: true,
        upload_id: existing.id,
        session_id: existing.session_id,
        status: existing.status,
        message: 'This transcript was already submitted; the existing result stands.',
      });
      return;
    }

    const developer = upsertDeveloper(payload.developer);
    const project = upsertProject(payload.project);
    const lastSession = payload.sessions[payload.sessions.length - 1]!;

    const sessionId = insertSession({
      developerId: developer.id,
      projectId: project.id,
      sessionDate: lastSession.sessionDate,
      taskTier: payload.taskTier,
      gitCommitRef: payload.gitCommitRef,
      transcriptSummary: null,
    });

    const uploadInfo = run(
      `INSERT INTO uploads
         (developer_id, project_id, session_id, source_hash, collector_version,
          transcript_turns, lines_changed, status)
       VALUES (?, ?, ?, ?, ?, ?, ?, 'received')`,
      developer.id,
      project.id,
      sessionId,
      sourceHash,
      payload.collectorVersion,
      payload.turns,
      payload.linesChanged
    );
    const uploadId = Number(uploadInfo.lastInsertRowid);

    // Scoring takes minutes; answer now and let the collector poll.
    void enqueue(async () => {
      try {
        const result = await scoreEpisode({
          meta: {
            roleType: developer.role_type ?? 'mixed',
            projectName: project.name,
            taskTier: payload.taskTier,
            developerName: developer.name,
          },
          sessions: payload.sessions,
          onStage: (stage, stageResult) =>
            saveStage(sessionId, stage, {
              model: stageResult.model,
              usage: stageResult.usage,
              output: stageResult.output,
            }),
        });

        run(
          'UPDATE sessions SET transcript_summary = ? WHERE id = ?',
          result.narrative.task_summary ?? null,
          sessionId
        );
        saveDecisions(sessionId, result.decisions.decisions ?? []);
        saveScore(sessionId, result.episode);
        run("UPDATE uploads SET status = 'scored', error = NULL WHERE id = ?", uploadId);
      } catch (err) {
        const message = err instanceof Error ? err.message : String(err);
        console.error(`[scoring] upload ${uploadId} failed:`, message);
        run("UPDATE uploads SET status = 'failed', error = ? WHERE id = ?", message, uploadId);
      }
    });

    res.status(202).json({
      upload_id: uploadId,
      session_id: sessionId,
      developer_id: developer.id,
      project_id: project.id,
      task_tier: payload.taskTier,
      status: 'received',
      poll: `/api/upload/${uploadId}`,
    });
  } catch (err) {
    next(err);
  }
});

/** Collector polls this until status is 'scored' or 'failed'. */
uploadRouter.get('/upload/:id', requireCollector, (req, res) => {
  const row = one<Pick<UploadRow, 'id' | 'session_id' | 'status' | 'error' | 'created_at'>>(
    'SELECT id, session_id, status, error, created_at FROM uploads WHERE id = ?',
    req.params.id ?? ''
  );
  if (!row) {
    res.status(404).json({ error: 'Unknown upload.' });
    return;
  }
  res.json(row);
});
