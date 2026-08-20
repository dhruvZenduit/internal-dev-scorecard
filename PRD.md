# PRD — ZenduIT DevScope (Internal Developer Assessment Tool)

**Stack:** JavaScript end-to-end — React, Node.js, Express, SQLite
**Author:** Dhruv Thakar
**Contributors:** Ankita Raj, Vansh Sohi, Aditya
**Status:** Draft — prototype phase
**Last updated:** August 2026

---

## 1. Problem Statement

We currently have no structured way to assess how developers are using Claude Code, whether they're following the architecture standards and skills Andre has established, or where new joiners and underperforming developers need guidance. We looked at Paxel (a third-party Y Combinator tool) for this, but it uploads session snapshots — prompts, code, git history — to external infrastructure that YC admins and stakeholders can access. Given the recent phishing incident, we're not comfortable exposing that data externally.

We've reverse-engineered Paxel's underlying scoring logic. We can replicate the same evaluation approach entirely on our own infrastructure, customized to our own architecture standards, with zero data leaving the company.

## 2. Goal

Build a one-time (not recurring) internal audit tool that evaluates how developers use Claude Code — specifically whether they follow established architecture standards — and produces actionable coaching guidance. This is a coaching tool, not a surveillance or continuous scoring system.

## 3. Non-Goals

- **Not** continuous or recurring monitoring. One audit per developer, a monthly re-check only for those flagged, and a fresh run for every new joiner.
- **Not** a tool that shows raw numerical scores directly to developers. Vansh has direct prior experience with a meeting-scoring system that backfired — the score became the argument, not the improvement.
- **Not** integrated into Zenduone production. Both Vansh and Ankita were firm — this stays fully standalone.
- **Not** a single flat rubric for every developer. Feature developers and bug-fixers have fundamentally different workflows and must be scored against role-appropriate expectations.

## 4. Users

| User | Need |
|---|---|
| Ankita / Joseph / leadership | A clear view of who needs coaching, without scores becoming a political flashpoint |
| Andre | Confidence the audit reflects his actual architecture standards, and that Zenduone is untouched |
| Developers being audited | Constructive, specific guidance — not a public number to defend |
| New joiners | A consistent onboarding audit that catches gaps early |

## 5. Tech Stack

| Layer | Technology | Notes |
|---|---|---|
| **Local collector** | Node.js script | Runs on each developer's machine. Reads local Claude desktop app session logs (JSONL) and local Git metadata via `child_process` |
| **Scoring engine** | Claude API via `@anthropic-ai/sdk` | Runs the reverse-engineered 4-stage scoring pipeline server-side only. API key never touches a developer's machine |
| **Backend** | Node.js + Express | Receives collector payloads, orchestrates scoring, serves the dashboard API |
| **Database** | SQLite (via `better-sqlite3` or `Prisma` with the SQLite provider) | Single-file local database — no separate DB server to run, ideal for a small internal tool on the Mac Mini. Fully local, no cloud dependency |
| **Hosting** | Docker + Docker Compose | Single container running the Express app + bundled SQLite file, on the office Mac Mini |
| **External access (testing)** | Cloudflare Tunnel | Free, no open ports, temporary access while prototyping |
| **Auth** | Passkeys via `@simplewebauthn/server` + `@simplewebauthn/browser` | No plaintext credentials |
| **Frontend** | React (Vite) — **lives in the repository root**, not a `frontend/` subfolder | Four-view dashboard: Team Overview, Profiles, Tier Comparison, Session Log. The root `package.json`, `vite.config.js`, `index.html`, and `src/` belong to the frontend; `collector/` and `backend/` stay as their own subprojects with their own `package.json` |
| **Security testing** | OWASP ZAP | Automated scan before any real developer data is processed |

**Why SQLite specifically:** this is a single-machine, low-concurrency internal tool (a handful of developers, occasional audits, not continuous high-traffic use). SQLite removes the need to run and secure a separate database server, keeps the entire dataset in one portable file that's trivial to back up, and still gives you full SQL querying for the dashboard views. If this tool ever needs to scale to handle many concurrent writes, migrating to Postgres later is a well-supported path since both `Prisma` and `better-sqlite3`-style query patterns translate cleanly.

**Why the frontend sits at the root:** the dashboard is the primary surface of this tool, so `npm install && npm run dev` at the repo root starts it with no directory hopping. The collector and backend are secondary subprojects invoked deliberately, so they keep their own folders.

## 6. How It Works

### 6.1 Data Collection
- Requires the **Claude desktop app** installed locally — session logs live in the local Claude directory
- **Known limitation:** not every developer currently uses the desktop app (e.g. Kartik on Linux, Andre generally doesn't). Must be resolved — either universal desktop app adoption, or an alternate log source — before full team rollout.
- Confirmed there is no centralized log-extraction path via Claude's admin console today — only aggregate analytics are exposed there, not session-level detail.
- **v1 accepts the trust-based risk** of developers running the collector locally themselves rather than blocking on a fully centralized extraction mechanism.
- Current manual process takes 10–30 minutes per machine; the collector script should bring this down significantly.

### 6.2 Audit Scope
- Runs at the **project** level (e.g. Zenduone, driver app, mobile app, Geotab integrations, smaller team-specific projects) — not at the individual repo level, since there are an estimated 100–200 repos, making repo-level audits impractical.
- **Open item:** confirm exact project count and boundaries with Andre before finalizing the schema.
- **Future (not v1):** secondary audit mode filtered by a specific ClickUp-tracked feature/module, to assess a single deliverable independent of a developer's overall profile.

### 6.3 Scoring Model
- Four-stage pipeline, reverse-engineered from Paxel and customized to our own architecture standards:
  1. **Session Narrative Analyzer** — extracts what the developer actually decided vs. what Claude did autonomously, with strict anti-flattery rules requiring evidence for every claim
  2. **Narrative Merge** — combines notes when a developer's work spans multiple sessions
  3. **Decision Classifier** — walks the transcript and identifies genuine human decisions (redirecting approach, catching a missed bug) vs. passive agreement ("looks good, ship it" does not count)
  4. **Episode Scoring** — scores five axes (renamed for plain-language clarity: Efficiency, Direction, Code Quality, User Focus, Planning) using calibration rules that prevent halo-effect inflation — a 7 is the solid, unremarkable score, not the default
- **Role-aware scoring is mandatory.** The scoring prompts must explicitly differentiate feature-development workflows (heavier planning-mode usage expected) from bug-fixing workflows (lighter planning-mode usage is normal, not a deficiency). This must be defined and tested before the first real audit runs.
- **Scores are never shown raw to the developer being audited.** Only specific, actionable coaching points are surfaced to them directly. Leadership may see the underlying score as an internal trend metric.

### 6.4 Workflow
1. Developer installs Claude desktop app (if not already installed)
2. Developer runs the local Node.js collector script against a selected project
3. Collector packages the session transcript + Git metadata, sends to the Express backend
4. Backend calls the Claude API through the four-stage scoring pipeline
5. Results written to the local SQLite database
6. Leadership reviews results via the dashboard, identifies coaching priorities
7. Flagged developers get a monthly re-check cycle
8. New joiners run the audit once as a standard onboarding step

### 6.5 Explicitly Deferred (v2+)
Fully automated coaching emails sent directly to developers, automatic monthly rescoring with no human review, and automated summary emails to leadership. Ankita was explicit that she wants to review and control coaching guidance manually before any of this becomes automatic — this is a future consideration, not part of v1.

## 7. Database Schema (SQLite)

```sql
CREATE TABLE developers (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL,
  email TEXT UNIQUE NOT NULL,
  role_type TEXT CHECK(role_type IN ('feature', 'bugfix', 'mixed')),
  created_at DATETIME DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE projects (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL,
  description TEXT
);

CREATE TABLE sessions (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  developer_id INTEGER REFERENCES developers(id),
  project_id INTEGER REFERENCES projects(id),
  session_date DATETIME NOT NULL,
  task_tier TEXT CHECK(task_tier IN ('small', 'medium', 'large')),
  git_commit_ref TEXT,
  transcript_summary TEXT,
  created_at DATETIME DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE scores (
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
```

## 8. API Endpoints (Express)

| Method | Route | Purpose |
|---|---|---|
| `POST` | `/api/upload` | Collector submits a session payload (transcript + git metadata) |
| `GET` | `/api/developers` | List all developers with their latest overall score |
| `GET` | `/api/developers/:id` | Full profile: score history, session log for one developer |
| `GET` | `/api/projects/:id/sessions` | All sessions for a given project |
| `GET` | `/api/tier-comparison` | Score distribution across small/medium/large tasks |
| `POST` | `/api/auth/passkey/register` | Passkey registration flow |
| `POST` | `/api/auth/passkey/login` | Passkey login flow |

## 9. Frontend — Dashboard Views (React)

1. **Team Overview** — grid of developer cards, overall score, trend indicator, mini five-axis view
2. **Profiles** — individual developer's full score breakdown over time, session history
3. **Tier Comparison** — score distribution across small/medium/large tasks, per developer or team-wide
4. **Session Log** — full audit trail, sortable table, all scored sessions

Labeling convention across all views: use plain-language axis names (Efficiency, Direction, Code Quality, User Focus, Planning), spell out task sizes fully ("Small tasks" not "T1"), and avoid any terminology that requires knowing the scoring methodology to understand at a glance.

## 10. Project Structure

The React/Vite frontend lives directly in the repository root — there is no `frontend/` folder. The root `package.json` is the frontend's, and `npm run dev` at the root starts the dashboard.

```
zenduit-devscope/
├── index.html                    # Vite entry (frontend, root-level)
├── package.json                  # frontend deps + scripts (React, Vite)
├── vite.config.js                # dev-server proxy: /api → backend
├── src/                          # frontend source
│   ├── pages/
│   │   ├── TeamOverview.jsx
│   │   ├── Profile.jsx
│   │   ├── TierComparison.jsx
│   │   └── SessionLog.jsx
│   ├── App.jsx
│   └── main.jsx
├── collector/
│   ├── collect.js
│   └── package.json
├── backend/
│   ├── src/
│   │   ├── routes/
│   │   │   ├── upload.js
│   │   │   ├── developers.js
│   │   │   └── auth.js
│   │   ├── services/
│   │   │   ├── scoring.js        # Claude API calls, 4-stage pipeline
│   │   │   └── db.js             # SQLite connection (better-sqlite3)
│   │   ├── db/
│   │   │   └── schema.sql
│   │   └── app.js
│   ├── data/
│   │   └── devscope.sqlite       # the actual database file, gitignored
│   ├── Dockerfile                # build context = repo root (see below)
│   └── package.json
├── docker-compose.yml
├── .gitignore
├── .env                          # ANTHROPIC_API_KEY, gitignored
├── LICENSE
├── PRD.md
└── README.md
```

**Knock-on effects of the root-level frontend:**
- **Docker build context is the repo root**, not `backend/`. `docker-compose.yml` sets `build.context: .` with `build.dockerfile: backend/Dockerfile`, so the image can build the root frontend (`npm ci && npm run build`) and copy `dist/` into the container for Express to serve as static files.
- **`.gitignore` must cover both trees** — root `node_modules/` and root `dist/`, plus `backend/node_modules/`, `backend/data/*.sqlite`, `collector/node_modules/`, and `.env`.
- **Dev loop:** `npm run dev` at the root (Vite, port 5173) proxies `/api` to the Express backend started separately from `backend/`. In production only Express is exposed, and it serves the built frontend.
- **Root scripts are frontend scripts.** Backend and collector commands run from their own directories, so no root-level script names collide.

## 11. Security Requirements

Given the recent phishing incident, security is the top priority, not a secondary concern.

- All data stays local — no external upload, no third-party proxy, nothing touches YC/Paxel infrastructure
- Passkey authentication, no plaintext credentials
- SQLite database file stored locally on the Mac Mini, never in a cloud bucket
- MVP goes through an OWASP ZAP scan before any real developer data is processed
- No integration with Zenduone production — zero risk to a stable working system
- `.env` file for the `ANTHROPIC_API_KEY` and any secrets, excluded from Git via `.gitignore`

## 12. Open Questions (must resolve before full build)

1. **Project count and boundaries** — confirm with Andre exactly how many distinct projects exist
2. **Zenduone integration** — confirm standalone is the final agreed path with Andre directly
3. **Claude desktop app coverage gap** — resolve how to handle developers who can't install it
4. **Data integrity for local execution** — accept the v1 trust-based risk, or require a centralized log-pull mechanism first
5. **Role-based scoring rubric specifics** — define the exact criteria differentiating feature vs. bug-fix workflows with Andre/Ankita before the first real audit

## 13. Implementation Plan

### Phase 1 — Core Pipeline
- Build the Node.js collector script (local log + git metadata extraction)
- Build the Express backend with the `/api/upload` route
- Integrate `@anthropic-ai/sdk` and implement the 4-stage scoring pipeline
- Set up SQLite with the schema above via `better-sqlite3`

### Phase 2 — Security
- Implement passkey auth (`@simplewebauthn`)
- Run OWASP ZAP scan against the prototype
- Confirm `.env` secrets handling and `.gitignore` coverage (root + `backend/` + `collector/`)

### Phase 3 — Role-Aware Scoring
- Incorporate Andre's specific architecture standards into the scoring prompts
- Build and test the feature-vs-bug-fix differentiation logic against real sample sessions

### Phase 4 — Dashboard
- Scaffold the React/Vite app at the repository root (`index.html`, `src/`, root `package.json`)
- Build the four React views (Team Overview, Profiles, Tier Comparison, Session Log)
- Wire to the Express API via the Vite `/api` dev proxy; serve the built `dist/` from Express in the container
- Apply plain-language naming throughout

### Phase 5 — First Real Audit
- Run against the confirmed project scope
- Deliver coaching guidance (not raw scores) to flagged developers
- Set up the monthly re-check cadence

### Phase 6 — Onboarding Integration
- Package the collector + audit flow as a standard step for new joiners

## 14. Success Criteria

- Audit distinguishes real architecture-standard adherence from surface-level metrics like prompt length
- Feature developers and bug-fixers are scored fairly against role-appropriate expectations
- No data leaves company infrastructure at any point
- Developers receive constructive, specific guidance rather than a bare number
- Andre confirms zero risk introduced to Zenduone production
- Entire stack runs on a single Docker container + one SQLite file, with no ongoing hosting cost beyond the Claude API usage
