-- ZenduIT DevScope — SQLite schema
-- Tables 1-4 are the PRD schema verbatim. Everything after the PRD block is
-- additive: auth (passkeys), pipeline audit trail, and collector idempotency.

PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;

-- ---------------------------------------------------------------- PRD tables

CREATE TABLE IF NOT EXISTS developers (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL,
  email TEXT UNIQUE NOT NULL,
  role_type TEXT CHECK(role_type IN ('feature', 'bugfix', 'mixed')),
  created_at DATETIME DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS projects (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL,
  description TEXT
);

CREATE TABLE IF NOT EXISTS sessions (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  developer_id INTEGER REFERENCES developers(id),
  project_id INTEGER REFERENCES projects(id),
  session_date DATETIME NOT NULL,
  task_tier TEXT CHECK(task_tier IN ('small', 'medium', 'large')),
  git_commit_ref TEXT,
  transcript_summary TEXT,
  created_at DATETIME DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS scores (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  session_id INTEGER REFERENCES sessions(id),
  efficiency REAL,
  direction REAL,
  code_quality REAL,
  user_focus REAL,
  planning REAL,
  overall_score REAL,
  confidence TEXT CHECK(confidence IN ('high', 'medium', 'low')),
  coaching_notes TEXT
);

-- ------------------------------------------------------------ additive tables

-- One row per collector submission. source_hash makes re-runs idempotent:
-- the same transcript uploaded twice does not double-score or double-bill.
CREATE TABLE IF NOT EXISTS uploads (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  developer_id INTEGER REFERENCES developers(id),
  project_id INTEGER REFERENCES projects(id),
  session_id INTEGER REFERENCES sessions(id),
  source_hash TEXT UNIQUE NOT NULL,
  collector_version TEXT,
  transcript_turns INTEGER,
  lines_changed INTEGER,
  status TEXT NOT NULL CHECK(status IN ('received', 'scored', 'failed')) DEFAULT 'received',
  error TEXT,
  created_at DATETIME DEFAULT CURRENT_TIMESTAMP
);

-- Audit trail for the 4-stage pipeline: one row per stage per session.
-- Kept so a score can always be traced back to the evidence that produced it.
CREATE TABLE IF NOT EXISTS pipeline_stages (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  session_id INTEGER REFERENCES sessions(id),
  stage TEXT NOT NULL CHECK(stage IN ('narrative', 'merge', 'decisions', 'episode')),
  model TEXT,
  input_tokens INTEGER,
  output_tokens INTEGER,
  output_json TEXT,
  created_at DATETIME DEFAULT CURRENT_TIMESTAMP
);

-- Human decisions found by stage 3, kept queryable for coaching conversations.
CREATE TABLE IF NOT EXISTS decisions (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  session_id INTEGER REFERENCES sessions(id),
  kind TEXT NOT NULL CHECK(kind IN ('genuine', 'passive')),
  category TEXT,
  summary TEXT NOT NULL,
  evidence TEXT
);

-- Dashboard users (leadership / admin). Developers being audited are rows in
-- `developers` and are not dashboard users — they receive coaching notes only.
CREATE TABLE IF NOT EXISTS users (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  email TEXT UNIQUE NOT NULL,
  display_name TEXT NOT NULL,
  viewer_role TEXT NOT NULL CHECK(viewer_role IN ('leadership', 'coach')) DEFAULT 'leadership',
  created_at DATETIME DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS webauthn_credentials (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id INTEGER NOT NULL REFERENCES users(id),
  credential_id TEXT UNIQUE NOT NULL,   -- base64url
  public_key TEXT NOT NULL,             -- base64url
  counter INTEGER NOT NULL DEFAULT 0,
  transports TEXT,
  device_type TEXT,
  backed_up INTEGER DEFAULT 0,
  created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
  last_used_at DATETIME
);

-- Short-lived WebAuthn challenges. Rows are deleted on use and on expiry.
CREATE TABLE IF NOT EXISTS webauthn_challenges (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  email TEXT,
  challenge TEXT NOT NULL,
  kind TEXT NOT NULL CHECK(kind IN ('registration', 'authentication')),
  expires_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS auth_sessions (
  token_hash TEXT PRIMARY KEY,          -- sha256 of the cookie value
  user_id INTEGER NOT NULL REFERENCES users(id),
  created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
  expires_at INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_sessions_developer ON sessions(developer_id, session_date);
CREATE INDEX IF NOT EXISTS idx_sessions_project ON sessions(project_id, session_date);
CREATE INDEX IF NOT EXISTS idx_scores_session ON scores(session_id);
CREATE INDEX IF NOT EXISTS idx_stages_session ON pipeline_stages(session_id, stage);
CREATE INDEX IF NOT EXISTS idx_decisions_session ON decisions(session_id);
