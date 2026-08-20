import crypto from 'node:crypto';
import { Router } from 'express';
import {
  db,
  upsertDeveloper,
  upsertProject,
  insertSession,
  saveScore,
  saveStage,
  saveDecisions,
} from '../services/db.js';
import { scoreEpisode } from '../services/scoring.js';
import { requireCollector } from '../middleware/auth.js';

export const uploadRouter = Router();

/** Task size when the collector did not classify it. Documented in the README. */
function inferTier({ turns, linesChanged }) {
  if (turns <= 15 && linesChanged <= 50) return 'small';
  if (turns <= 50 && linesChanged <= 400) return 'medium';
  return 'large';
}

// Scoring runs one episode at a time: several concurrent uploads would otherwise
// fire a dozen Claude calls at once on a single-machine internal tool.
let queue = Promise.resolve();
function enqueue(job) {
  queue = queue.then(job, job);
  return queue;
}

function normalise(body) {
  const errors = [];
  const email = String(body?.developer?.email || '').trim().toLowerCase();
  const name = String(body?.developer?.name || '').trim();
  const roleType = body?.developer?.role_type;
  const projectName = String(body?.project?.name || '').trim();

  if (!email) errors.push('developer.email is required');
  if (!projectName) errors.push('project.name is required');
  if (roleType && !['feature', 'bugfix', 'mixed'].includes(roleType)) {
    errors.push("developer.role_type must be 'feature', 'bugfix' or 'mixed'");
  }

  const rawSessions = Array.isArray(body?.sessions) && body.sessions.length
    ? body.sessions
    : body?.transcript
      ? [{ transcript: body.transcript, git: body.git || {}, session_date: body?.session?.session_date }]
      : [];

  if (!rawSessions.length) errors.push('sessions[] (or transcript) is required');

  const sessions = rawSessions.map((s) => ({
    transcript: String(s.transcript || ''),
    git: s.git || {},
    sessionDate: s.session_date || new Date().toISOString(),
  }));
  if (sessions.some((s) => !s.transcript.trim())) errors.push('every session needs a non-empty transcript');

  const turns = Number(body?.metrics?.transcript_turns) || sessions.reduce(
    (n, s) => n + (s.transcript.match(/^### /gm)?.length || 0),
    0
  );
  const linesChanged = Number(body?.metrics?.lines_changed) || sessions.reduce(
    (n, s) => n + (Number(s.git?.lines_changed) || 0),
    0
  );

  const taskTier = ['small', 'medium', 'large'].includes(body?.session?.task_tier)
    ? body.session.task_tier
    : inferTier({ turns, linesChanged });

  return {
    errors,
    payload: {
      collectorVersion: String(body?.collector_version || 'unknown'),
      developer: { name, email, roleType },
      project: { name: projectName, description: body?.project?.description },
      sessions,
      taskTier,
      turns,
      linesChanged,
      gitCommitRef:
        body?.session?.git_commit_ref ||
        sessions[sessions.length - 1]?.git?.head ||
        null,
    },
  };
}

uploadRouter.post('/upload', requireCollector, async (req, res, next) => {
  try {
    const { errors, payload } = normalise(req.body);
    if (errors.length) return res.status(400).json({ error: 'Invalid payload', details: errors });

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

    const existing = db.prepare('SELECT * FROM uploads WHERE source_hash = ?').get(sourceHash);
    if (existing) {
      return res.status(200).json({
        duplicate: true,
        upload_id: existing.id,
        session_id: existing.session_id,
        status: existing.status,
        message: 'This transcript was already submitted; the existing result stands.',
      });
    }

    const developer = upsertDeveloper(payload.developer);
    const project = upsertProject(payload.project);
    const sessionId = insertSession({
      developerId: developer.id,
      projectId: project.id,
      sessionDate: payload.sessions[payload.sessions.length - 1].sessionDate,
      taskTier: payload.taskTier,
      gitCommitRef: payload.gitCommitRef,
      transcriptSummary: null,
    });

    const uploadInfo = db
      .prepare(
        `INSERT INTO uploads
           (developer_id, project_id, session_id, source_hash, collector_version,
            transcript_turns, lines_changed, status)
         VALUES (?, ?, ?, ?, ?, ?, ?, 'received')`
      )
      .run(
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
    enqueue(async () => {
      try {
        const result = await scoreEpisode({
          meta: {
            roleType: developer.role_type || 'mixed',
            projectName: project.name,
            taskTier: payload.taskTier,
            developerName: developer.name,
          },
          sessions: payload.sessions,
          onStage: (stage, res2) =>
            saveStage(sessionId, stage, {
              model: res2.model,
              usage: res2.usage,
              output: res2.output,
            }),
        });

        db.prepare('UPDATE sessions SET transcript_summary = ? WHERE id = ?').run(
          result.narrative?.task_summary || null,
          sessionId
        );
        saveDecisions(sessionId, result.decisions?.decisions || []);
        saveScore(sessionId, result.episode);
        db.prepare("UPDATE uploads SET status = 'scored', error = NULL WHERE id = ?").run(uploadId);
      } catch (err) {
        console.error(`[scoring] upload ${uploadId} failed:`, err.message);
        db.prepare("UPDATE uploads SET status = 'failed', error = ? WHERE id = ?").run(
          err.message,
          uploadId
        );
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
  const row = db
    .prepare('SELECT id, session_id, status, error, created_at FROM uploads WHERE id = ?')
    .get(req.params.id);
  if (!row) return res.status(404).json({ error: 'Unknown upload.' });
  res.json(row);
});
