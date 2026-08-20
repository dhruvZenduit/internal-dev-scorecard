import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import Database from 'better-sqlite3';
import { config } from '../config.js';

const here = path.dirname(fileURLToPath(import.meta.url));
const SCHEMA_PATH = path.join(here, '..', 'db', 'schema.sql');

fs.mkdirSync(path.dirname(config.dbFile), { recursive: true });

export const db = new Database(config.dbFile);
db.pragma('journal_mode = WAL');
db.pragma('foreign_keys = ON');
db.exec(fs.readFileSync(SCHEMA_PATH, 'utf8'));

/** Find-or-create a developer by email. Email is the stable identity. */
export function upsertDeveloper({ name, email, roleType }) {
  const existing = db.prepare('SELECT * FROM developers WHERE email = ?').get(email);
  if (existing) {
    // A collector run may carry a corrected name or a re-classified role.
    if ((name && name !== existing.name) || (roleType && roleType !== existing.role_type)) {
      db.prepare('UPDATE developers SET name = ?, role_type = ? WHERE id = ?')
        .run(name || existing.name, roleType || existing.role_type, existing.id);
      return db.prepare('SELECT * FROM developers WHERE id = ?').get(existing.id);
    }
    return existing;
  }
  const info = db
    .prepare('INSERT INTO developers (name, email, role_type) VALUES (?, ?, ?)')
    .run(name || email, email, roleType || 'mixed');
  return db.prepare('SELECT * FROM developers WHERE id = ?').get(info.lastInsertRowid);
}

export function upsertProject({ name, description }) {
  const existing = db.prepare('SELECT * FROM projects WHERE name = ?').get(name);
  if (existing) return existing;
  const info = db
    .prepare('INSERT INTO projects (name, description) VALUES (?, ?)')
    .run(name, description || null);
  return db.prepare('SELECT * FROM projects WHERE id = ?').get(info.lastInsertRowid);
}

export function insertSession({ developerId, projectId, sessionDate, taskTier, gitCommitRef, transcriptSummary }) {
  const info = db
    .prepare(
      `INSERT INTO sessions
         (developer_id, project_id, session_date, task_tier, git_commit_ref, transcript_summary)
       VALUES (?, ?, ?, ?, ?, ?)`
    )
    .run(developerId, projectId, sessionDate, taskTier, gitCommitRef || null, transcriptSummary || null);
  return Number(info.lastInsertRowid);
}

export function saveScore(sessionId, s) {
  db.prepare('DELETE FROM scores WHERE session_id = ?').run(sessionId);
  db.prepare(
    `INSERT INTO scores
       (session_id, efficiency, direction, code_quality, user_focus, planning,
        overall_score, confidence, coaching_notes)
     VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)`
  ).run(
    sessionId,
    s.efficiency,
    s.direction,
    s.code_quality,
    s.user_focus,
    s.planning,
    s.overall_score,
    s.confidence,
    JSON.stringify(s.coaching_notes ?? [])
  );
}

export function saveStage(sessionId, stage, { model, usage, output }) {
  db.prepare(
    `INSERT INTO pipeline_stages
       (session_id, stage, model, input_tokens, output_tokens, output_json)
     VALUES (?, ?, ?, ?, ?, ?)`
  ).run(
    sessionId,
    stage,
    model || null,
    usage?.input_tokens ?? null,
    usage?.output_tokens ?? null,
    JSON.stringify(output ?? null)
  );
}

export function saveDecisions(sessionId, decisions = []) {
  db.prepare('DELETE FROM decisions WHERE session_id = ?').run(sessionId);
  const stmt = db.prepare(
    'INSERT INTO decisions (session_id, kind, category, summary, evidence) VALUES (?, ?, ?, ?, ?)'
  );
  const tx = db.transaction((rows) => {
    for (const d of rows) {
      stmt.run(sessionId, d.kind, d.category || null, d.summary, d.evidence || null);
    }
  });
  tx(decisions);
}

/**
 * Mock developers all use `.invalid` emails (RFC 2606), so anything else is a
 * real audited person. This gates the demo account: no passkey-free session may
 * ever read a colleague's audit.
 */
export function realDataPresent() {
  return (
    db.prepare("SELECT COUNT(*) AS n FROM developers WHERE email NOT LIKE '%.invalid'").get().n > 0
  );
}

/** Coaching notes are stored as a JSON array; tolerate legacy plain text. */
export function parseCoachingNotes(raw) {
  if (!raw) return [];
  try {
    const parsed = JSON.parse(raw);
    return Array.isArray(parsed) ? parsed : [String(parsed)];
  } catch {
    return [raw];
  }
}
