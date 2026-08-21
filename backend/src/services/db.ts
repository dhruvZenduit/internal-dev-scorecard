import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import Database from 'better-sqlite3';
import type { Database as DatabaseType, RunResult, Statement } from 'better-sqlite3';
import { config } from '../config.js';
import type {
  CoachingNote,
  DecisionRow,
  DeveloperRow,
  ScoreInput,
  ProjectRow,
  RoleType,
  StageName,
  TaskTier,
} from '../types.js';

const here = path.dirname(fileURLToPath(import.meta.url));
// Resolves to src/db/schema.sql when run with tsx, and dist/db/schema.sql after a
// build — scripts/copy-assets.mjs puts it there.
const SCHEMA_PATH = path.join(here, '..', 'db', 'schema.sql');

fs.mkdirSync(path.dirname(config.dbFile), { recursive: true });

export const db: DatabaseType = new Database(config.dbFile);
db.pragma('journal_mode = WAL');
db.pragma('foreign_keys = ON');
db.exec(fs.readFileSync(SCHEMA_PATH, 'utf8'));

// --------------------------------------------------------------- typed helpers

export type SqlParam = string | number | bigint | Buffer | null;

/**
 * better-sqlite3 returns `unknown` rows, so every query in this codebase goes
 * through these three helpers and names the row type it expects. Statements are
 * cached because the same SQL is prepared on every request.
 */
const statementCache = new Map<string, Statement>();

function prepare(sql: string): Statement {
  let stmt = statementCache.get(sql);
  if (!stmt) {
    stmt = db.prepare(sql);
    statementCache.set(sql, stmt);
  }
  return stmt;
}

export function one<T>(sql: string, ...params: SqlParam[]): T | undefined {
  return prepare(sql).get(...params) as T | undefined;
}

export function all<T>(sql: string, ...params: SqlParam[]): T[] {
  return prepare(sql).all(...params) as T[];
}

export function run(sql: string, ...params: SqlParam[]): RunResult {
  return prepare(sql).run(...params);
}

// ------------------------------------------------------------------- entities

/** Find-or-create a developer by email. Email is the stable identity. */
export function upsertDeveloper(input: {
  name?: string;
  email: string;
  roleType?: RoleType | null;
}): DeveloperRow {
  const existing = one<DeveloperRow>('SELECT * FROM developers WHERE email = ?', input.email);
  if (existing) {
    // A collector run may carry a corrected name or a re-classified role.
    const nameChanged = Boolean(input.name) && input.name !== existing.name;
    const roleChanged = Boolean(input.roleType) && input.roleType !== existing.role_type;
    if (nameChanged || roleChanged) {
      run(
        'UPDATE developers SET name = ?, role_type = ? WHERE id = ?',
        input.name || existing.name,
        input.roleType || existing.role_type,
        existing.id
      );
      return one<DeveloperRow>('SELECT * FROM developers WHERE id = ?', existing.id)!;
    }
    return existing;
  }
  const info = run(
    'INSERT INTO developers (name, email, role_type) VALUES (?, ?, ?)',
    input.name || input.email,
    input.email,
    input.roleType || 'mixed'
  );
  return one<DeveloperRow>('SELECT * FROM developers WHERE id = ?', Number(info.lastInsertRowid))!;
}

export function upsertProject(input: { name: string; description?: string | null }): ProjectRow {
  const existing = one<ProjectRow>('SELECT * FROM projects WHERE name = ?', input.name);
  if (existing) return existing;
  const info = run(
    'INSERT INTO projects (name, description) VALUES (?, ?)',
    input.name,
    input.description ?? null
  );
  return one<ProjectRow>('SELECT * FROM projects WHERE id = ?', Number(info.lastInsertRowid))!;
}

export function insertSession(input: {
  developerId: number;
  projectId: number;
  sessionDate: string;
  taskTier: TaskTier;
  gitCommitRef?: string | null;
  transcriptSummary?: string | null;
}): number {
  const info = run(
    `INSERT INTO sessions
       (developer_id, project_id, session_date, task_tier, git_commit_ref, transcript_summary)
     VALUES (?, ?, ?, ?, ?, ?)`,
    input.developerId,
    input.projectId,
    input.sessionDate,
    input.taskTier,
    input.gitCommitRef ?? null,
    input.transcriptSummary ?? null
  );
  return Number(info.lastInsertRowid);
}

export function saveScore(sessionId: number, s: ScoreInput): void {
  run('DELETE FROM scores WHERE session_id = ?', sessionId);
  run(
    `INSERT INTO scores
       (session_id, efficiency, direction, code_quality, user_focus, planning,
        overall_score, confidence, coaching_notes)
     VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)`,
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

export function saveStage(
  sessionId: number,
  stage: StageName,
  data: {
    model?: string | null;
    usage?: { input_tokens?: number; output_tokens?: number } | null;
    output?: unknown;
  }
): void {
  run(
    `INSERT INTO pipeline_stages
       (session_id, stage, model, input_tokens, output_tokens, output_json)
     VALUES (?, ?, ?, ?, ?, ?)`,
    sessionId,
    stage,
    data.model ?? null,
    data.usage?.input_tokens ?? null,
    data.usage?.output_tokens ?? null,
    JSON.stringify(data.output ?? null)
  );
}

export type DecisionInput = Pick<DecisionRow, 'kind' | 'summary'> & {
  category?: string | null;
  evidence?: string | null;
};

export function saveDecisions(sessionId: number, decisions: DecisionInput[] = []): void {
  run('DELETE FROM decisions WHERE session_id = ?', sessionId);
  const stmt = db.prepare(
    'INSERT INTO decisions (session_id, kind, category, summary, evidence) VALUES (?, ?, ?, ?, ?)'
  );
  const tx = db.transaction((rows: DecisionInput[]) => {
    for (const d of rows) {
      stmt.run(sessionId, d.kind, d.category ?? null, d.summary, d.evidence ?? null);
    }
  });
  tx(decisions);
}

/**
 * Mock developers all use `.invalid` emails (RFC 2606), so anything else is a
 * real audited person. This gates the demo account: no passkey-free session may
 * ever read a colleague's audit.
 */
export function realDataPresent(): boolean {
  const row = one<{ n: number }>(
    "SELECT COUNT(*) AS n FROM developers WHERE email NOT LIKE '%.invalid'"
  );
  return (row?.n ?? 0) > 0;
}

/** Coaching notes are stored as a JSON array; tolerate legacy plain text. */
export function parseCoachingNotes(raw: string | null): CoachingNote[] {
  if (!raw) return [];
  try {
    const parsed: unknown = JSON.parse(raw);
    if (Array.isArray(parsed)) {
      return parsed.map((n) => (typeof n === 'string' ? { point: n } : (n as CoachingNote)));
    }
    return [{ point: String(parsed) }];
  } catch {
    return [{ point: raw }];
  }
}
