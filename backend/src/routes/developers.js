import { Router } from 'express';
import { db, parseCoachingNotes } from '../services/db.js';
import { requireAuth } from '../middleware/auth.js';

export const dataRouter = Router();
dataRouter.use(requireAuth);

const AXES = ['efficiency', 'direction', 'code_quality', 'user_focus', 'planning'];

const round1 = (n) => (n === null || n === undefined ? null : Math.round(n * 10) / 10);

function axesOf(row) {
  return Object.fromEntries(AXES.map((a) => [a, round1(row?.[a] ?? null)]));
}

/** GET /api/developers — one card per developer, latest score + trend. */
dataRouter.get('/developers', (req, res) => {
  const devs = db.prepare('SELECT * FROM developers ORDER BY name COLLATE NOCASE').all();

  const rows = devs.map((d) => {
    const scored = db
      .prepare(
        `SELECT s.id AS session_id, s.session_date, s.task_tier, sc.*
           FROM sessions s JOIN scores sc ON sc.session_id = s.id
          WHERE s.developer_id = ?
          ORDER BY s.session_date DESC`
      )
      .all(d.id);

    const latest = scored[0] || null;
    const previous = scored[1] || null;
    const overallValues = scored.map((r) => r.overall_score).filter((v) => v !== null);
    const average = overallValues.length
      ? overallValues.reduce((a, b) => a + b, 0) / overallValues.length
      : null;

    // "Needs a coaching conversation" is a flag, not a ranking: it fires on a
    // low latest score or a clear downward move, and it is what leadership acts on.
    const trend =
      latest && previous && latest.overall_score !== null && previous.overall_score !== null
        ? round1(latest.overall_score - previous.overall_score)
        : null;
    const flagged =
      latest?.overall_score !== undefined &&
      latest?.overall_score !== null &&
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

/** GET /api/developers/:id — full profile: history, per-session detail, decisions. */
dataRouter.get('/developers/:id', (req, res) => {
  const dev = db.prepare('SELECT * FROM developers WHERE id = ?').get(req.params.id);
  if (!dev) return res.status(404).json({ error: 'Unknown developer.' });

  const sessions = db
    .prepare(
      `SELECT s.id, s.session_date, s.task_tier, s.git_commit_ref, s.transcript_summary,
              p.name AS project_name,
              sc.efficiency, sc.direction, sc.code_quality, sc.user_focus, sc.planning,
              sc.overall_score, sc.confidence, sc.coaching_notes
         FROM sessions s
         LEFT JOIN projects p ON p.id = s.project_id
         LEFT JOIN scores sc ON sc.session_id = s.id
        WHERE s.developer_id = ?
        ORDER BY s.session_date ASC`
    )
    .all(dev.id);

  const decisionsBySession = new Map();
  for (const row of db
    .prepare(
      `SELECT d.* FROM decisions d JOIN sessions s ON s.id = d.session_id WHERE s.developer_id = ?`
    )
    .all(dev.id)) {
    if (!decisionsBySession.has(row.session_id)) decisionsBySession.set(row.session_id, []);
    decisionsBySession.get(row.session_id).push({
      kind: row.kind,
      category: row.category,
      summary: row.summary,
      evidence: row.evidence,
    });
  }

  const scored = sessions.filter((s) => s.overall_score !== null);
  const axisAverages = Object.fromEntries(
    AXES.map((a) => {
      const vals = scored.map((s) => s[a]).filter((v) => v !== null);
      return [a, vals.length ? round1(vals.reduce((x, y) => x + y, 0) / vals.length) : null];
    })
  );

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
      decisions: decisionsBySession.get(s.id) || [],
    })),
  });
});

/**
 * GET /api/developers/:id/coaching — the developer-facing artifact.
 * Deliberately carries no scores, no axis values and no comparison: this is the
 * only shape that is safe to forward to the person being audited.
 */
dataRouter.get('/developers/:id/coaching', (req, res) => {
  const dev = db.prepare('SELECT * FROM developers WHERE id = ?').get(req.params.id);
  if (!dev) return res.status(404).json({ error: 'Unknown developer.' });

  const rows = db
    .prepare(
      `SELECT s.session_date, p.name AS project_name, sc.coaching_notes
         FROM sessions s
         JOIN scores sc ON sc.session_id = s.id
         LEFT JOIN projects p ON p.id = s.project_id
        WHERE s.developer_id = ?
        ORDER BY s.session_date DESC`
    )
    .all(dev.id);

  res.json({
    developer: { name: dev.name, email: dev.email },
    coaching: rows.flatMap((r) =>
      parseCoachingNotes(r.coaching_notes).map((n) => ({
        session_date: r.session_date,
        project_name: r.project_name,
        ...(typeof n === 'string' ? { point: n } : n),
      }))
    ),
  });
});

/** GET /api/projects — list with session counts, for the filter row. */
dataRouter.get('/projects', (_req, res) => {
  res.json({
    projects: db
      .prepare(
        `SELECT p.id, p.name, p.description, COUNT(s.id) AS session_count
           FROM projects p LEFT JOIN sessions s ON s.project_id = p.id
          GROUP BY p.id ORDER BY p.name COLLATE NOCASE`
      )
      .all(),
  });
});

/** GET /api/projects/:id/sessions — every session for one project. */
dataRouter.get('/projects/:id/sessions', (req, res) => {
  const project = db.prepare('SELECT * FROM projects WHERE id = ?').get(req.params.id);
  if (!project) return res.status(404).json({ error: 'Unknown project.' });

  const sessions = db
    .prepare(
      `SELECT s.id, s.session_date, s.task_tier, s.git_commit_ref, s.transcript_summary,
              d.id AS developer_id, d.name AS developer_name, d.role_type,
              sc.overall_score, sc.confidence, sc.efficiency, sc.direction,
              sc.code_quality, sc.user_focus, sc.planning
         FROM sessions s
         JOIN developers d ON d.id = s.developer_id
         LEFT JOIN scores sc ON sc.session_id = s.id
        WHERE s.project_id = ?
        ORDER BY s.session_date DESC`
    )
    .all(project.id);

  res.json({
    project,
    sessions: sessions.map((s) => ({
      ...s,
      overall_score: round1(s.overall_score),
      axes: s.overall_score === null ? null : axesOf(s),
    })),
  });
});

/**
 * GET /api/tier-comparison — score distribution across small/medium/large tasks.
 * Returns team-wide rows plus a per-developer breakdown so one view serves both.
 */
dataRouter.get('/tier-comparison', (_req, res) => {
  const tiers = ['small', 'medium', 'large'];

  const team = db
    .prepare(
      `SELECT s.task_tier AS tier, COUNT(*) AS sessions,
              AVG(sc.overall_score) AS overall,
              AVG(sc.efficiency) AS efficiency, AVG(sc.direction) AS direction,
              AVG(sc.code_quality) AS code_quality, AVG(sc.user_focus) AS user_focus,
              AVG(sc.planning) AS planning
         FROM sessions s JOIN scores sc ON sc.session_id = s.id
        GROUP BY s.task_tier`
    )
    .all();

  const perDeveloper = db
    .prepare(
      `SELECT d.id AS developer_id, d.name AS developer_name, d.role_type,
              s.task_tier AS tier, COUNT(*) AS sessions, AVG(sc.overall_score) AS overall
         FROM sessions s
         JOIN developers d ON d.id = s.developer_id
         JOIN scores sc ON sc.session_id = s.id
        GROUP BY d.id, s.task_tier
        ORDER BY d.name COLLATE NOCASE`
    )
    .all();

  const byTier = (rows) =>
    tiers.map((tier) => {
      const row = rows.find((r) => r.tier === tier);
      return {
        tier,
        sessions: row?.sessions || 0,
        overall: round1(row?.overall ?? null),
        axes: row
          ? Object.fromEntries(AXES.map((a) => [a, round1(row[a])]))
          : Object.fromEntries(AXES.map((a) => [a, null])),
      };
    });

  const developers = [...new Map(perDeveloper.map((r) => [r.developer_id, r])).values()].map((d) => ({
    developer_id: d.developer_id,
    developer_name: d.developer_name,
    role_type: d.role_type,
    tiers: tiers.map((tier) => {
      const row = perDeveloper.find((r) => r.developer_id === d.developer_id && r.tier === tier);
      return { tier, sessions: row?.sessions || 0, overall: round1(row?.overall ?? null) };
    }),
  }));

  res.json({ team: byTier(team), developers });
});

/** GET /api/sessions — the full audit trail behind the Session Log view. */
dataRouter.get('/sessions', (_req, res) => {
  const rows = db
    .prepare(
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
    )
    .all();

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
      status: r.upload_status || (r.overall_score === null ? 'unscored' : 'scored'),
      error: r.upload_error,
    })),
  });
});
