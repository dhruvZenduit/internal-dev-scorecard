# ZenduIT DevScope

Internal tool for auditing Claude Code usage patterns against ZenduIT architecture
standards. Local-only data processing, no external uploads.

Full product definition: [PRD.md](PRD.md).

The **frontend lives in the repository root** — `index.html`, `src/`, `vite.config.js`
and the root `package.json` are the React/Vite dashboard. `backend/` and `collector/`
are separate subprojects with their own `package.json`.

```
.                        React + Vite dashboard — JavaScript (root package.json)
├── src/                 pages/, components/, lib/
├── backend/             Express API, 4-stage scoring pipeline, SQLite — TypeScript
│   ├── src/             *.ts sources (types.ts holds every row + pipeline shape)
│   └── dist/            compiled output, gitignored — what production runs
├── collector/           local session-log + git collector — JavaScript, no dependencies
└── docker-compose.yml   one container, one SQLite file
```

**The backend is TypeScript** (strict mode, ESM, `NodeNext` resolution). The
frontend and the collector stay plain JavaScript: the collector deliberately has
zero dependencies and no build step, so a developer can read the one file that
runs on their machine before running it.

## Run it locally

Two terminals. Node 20+.

```bash
# 1 — backend (TypeScript)
cd backend
cp .env.example .env          # fill in ANTHROPIC_API_KEY and COLLECTOR_TOKEN
npm install
npm run seed                  # mock data + demo account (needs DEMO_MODE=true)
npm run dev                   # tsx watch — http://localhost:4000

# 2 — frontend (repo root)
npm install
npm run dev                   # http://localhost:5173
```

Backend scripts:

| Script | What it does |
|---|---|
| `npm run dev` | `tsx watch src/app.ts` — runs the TypeScript directly, restarts on change |
| `npm run typecheck` | `tsc --noEmit`; the gate to run before committing |
| `npm run build` | `tsc` into `dist/`, then copies `db/schema.sql` beside the output |
| `npm start` | `node dist/app.js` — what the container runs; needs a build first |
| `npm run seed` / `seed:reset` | mock data via `tsx` (`seed:prod` runs the compiled copy) |
| `npm run clean` | removes `dist/` |

`schema.sql` is read at runtime relative to the running module, so
`scripts/copy-assets.mjs` places it in `dist/db/` during the build — that one
copy step is why `npm start` needs `npm run build` first.

The Vite dev server proxies `/api` to `http://localhost:4000`, so the browser only
ever talks to one origin. Point it elsewhere with `DEVSCOPE_BACKEND`.

First visit asks you to enrol a passkey. Enrolment is open while **no** credential
exists; after that every new passkey needs `INVITE_TOKEN` from `backend/.env`.

### Demo account and mock data

Set `DEMO_MODE=true` in `backend/.env`, then `npm run seed` in `backend/`. The
login screen grows a **"Continue with the demo account"** button — no passkey, no
authenticator, nothing to enrol — and the dashboard carries a standing banner
saying the data is invented.

The demo door is deliberately narrow:

- Off unless `DEMO_MODE=true`. Default is off, including in `.env.example`.
- Set `DEMO_ACCESS_CODE` to require a shared code (use this if you expose the
  demo over the Cloudflare Tunnel).
- It stores no credential of any kind — no password, no hash, no passkey.
- **It disables itself the moment real audit data exists.** Every mock developer
  uses an `@example.invalid` address (RFC 2606, never resolvable), so the server
  treats any other address as a real audited person: `/api/auth/demo` then
  returns 403, *and* any demo session already open is revoked on its next
  request. A passkey-free login can never read a colleague's audit.

`npm run seed` writes six mock developers, each a case leadership has to tell
apart rather than six variants of "fine":

| Mock developer | Role | What it shows |
|---|---|---|
| Demo Alpha | feature | Strong and improving, plans before large edits |
| Demo Bravo | bugfix | Tight reproduce → fix → verify loop, little written planning, **scored well for it** — the role rule working |
| Demo Charlie | mixed | Solid and flat: the 7 case |
| Demo Delta | feature | Sliding, accepts large diffs unread — flagged on *trend*, not level |
| Demo Echo | feature | New joiner, three sessions, flagged as an onboarding signal |
| Demo Foxtrot | bugfix | One thin session, low confidence — not enough evidence to conclude |

It also writes 5 projects, 29 sessions, ~150 classified decisions (genuine vs
passive), the per-stage audit trail in `pipeline_stages`, and two deliberately
unscored sessions — one `failed` with an error message, one still `received` — so
the Session Log shows those states. No mock score exceeds 9, because the scoring
prompt calls 9+ exceptional and rare and the demo should not teach otherwise.

It calls no API and costs nothing. `npm run seed:reset` wipes audit rows first
and leaves enrolled passkeys alone.

## Collect a real session

On a developer's own machine, with the Claude desktop app installed:

```bash
cd collector
node collect.js --project Zenduone --repo ../zenduone --role feature \
  --server http://localhost:4000 --token "$DEVSCOPE_TOKEN"
```

- `--dry-run` writes the exact payload to a file and sends nothing. Use it the
  first time on any machine so the developer can see precisely what leaves it.
- The collector prints a summary and asks for confirmation before uploading
  (`--yes` skips the prompt).
- It holds **no** Anthropic API key. Scoring happens server-side only.
- Re-uploading the same transcript is a no-op: `uploads.source_hash` makes it
  idempotent, so nobody gets double-scored or double-billed.
- Log directory is auto-detected (`~/.claude/projects` and the platform
  equivalents); override with `--logs`.

**Task size** is taken from `--session`/payload if supplied, otherwise inferred:
`small` ≤ 15 turns and ≤ 50 changed lines, `medium` ≤ 50 turns and ≤ 400 lines,
`large` beyond that. Change it in `backend/src/routes/upload.ts` (`inferTier`).

## The scoring pipeline

`backend/src/services/scoring.ts` runs the four stages from the PRD against
`claude-opus-5` with adaptive thinking and structured (`json_schema`) output, so
every stage returns validated JSON rather than prose to parse:

1. **Session Narrative Analyzer** — separates what the developer decided from what
   Claude did autonomously. Every claim needs a quotable fragment.
2. **Narrative Merge** — only runs when the upload carries more than one session.
3. **Decision Classifier** — walks the raw transcript (not the summary) and splits
   genuine decisions from passive agreement. "Looks good, ship it" is recorded as
   passive.
4. **Episode Scoring** — the only stage that emits scores or coaching notes.

Prompts live in `backend/src/services/prompts.ts`; the calibration rules (7 is
solid and unremarkable, 9+ is rare, no halo across axes) and the role-aware rules
(feature work expects visible planning, bug fixes do not) are in that file.

`overall_score` is a stated weighting, computed by the model and re-computable by
hand: Direction 0.25, Code Quality 0.25, Planning 0.20, Efficiency 0.15,
User Focus 0.15.

Server-side refusal fallbacks are enabled by default; if the account rejects that
beta the code drops it once and continues.

**Architecture standards** are a plain markdown file —
`backend/standards/architecture-standards.md` — read into the scoring prompt at
startup. Edit it without touching code or rebuilding the image (compose mounts it
read-only). It is currently a **placeholder**: PRD open question 5 needs Andre and
Ankita to confirm it before the first real audit.

Every stage's raw output is kept in `pipeline_stages`, so any score can be traced
back to the evidence that produced it.

## Score visibility

- `GET /api/developers`, `/api/developers/:id`, `/api/tier-comparison`,
  `/api/sessions` — internal views, numbers included, passkey required.
- `GET /api/developers/:id/coaching` — the **developer-facing** shape: coaching
  points only, no scores, no axis values, no ranking. This is the only endpoint
  whose output is safe to forward to the person audited.
- The Profile view has a "Coaching view (no scores)" toggle that renders exactly
  that shape on screen for a coaching conversation.

## API

| Method | Route | Auth | Purpose |
|---|---|---|---|
| `POST` | `/api/upload` | collector token | Submit a session payload; returns `202` and a poll URL |
| `GET` | `/api/upload/:id` | collector token | Scoring status for one upload |
| `GET` | `/api/developers` | passkey | Cards: latest score, trend, coaching flag |
| `GET` | `/api/developers/:id` | passkey | Profile: history, per-session axes, decisions |
| `GET` | `/api/developers/:id/coaching` | passkey | Coaching points only, no scores |
| `GET` | `/api/projects` | passkey | Projects with session counts |
| `GET` | `/api/projects/:id/sessions` | passkey | All sessions for one project |
| `GET` | `/api/tier-comparison` | passkey | Distribution across small/medium/large |
| `GET` | `/api/sessions` | passkey | Full audit trail |
| `POST` | `/api/auth/passkey/register/options` · `/register` | bootstrap or invite | Passkey enrolment |
| `POST` | `/api/auth/passkey/login/options` · `/login` | — | Passkey sign-in |
| `POST` | `/api/auth/demo` | env-gated | Passkey-free demo sign-in (mock data only) |
| `GET` | `/api/auth/me` | — | Session state for the frontend |
| `POST` | `/api/auth/logout` | passkey | End the session |
| `GET` | `/api/health` | — | Liveness + whether scoring/collector are configured |

Uploads run one at a time in a server-side queue: concurrent submissions would
otherwise fire a dozen Claude calls at once on a single-machine tool.

## Database

SQLite via `better-sqlite3`, one file at `backend/data/devscope.sqlite`
(`/data/devscope.sqlite` in the container). The PRD's four tables are in
`backend/src/db/schema.sql` verbatim; everything else is additive — `uploads`
(idempotency + status), `pipeline_stages` (audit trail), `decisions`, and the auth
tables (`users`, `webauthn_credentials`, `webauthn_challenges`, `auth_sessions`).

Row types live in `backend/src/types.ts` and mirror `schema.sql` one-for-one — a
type there that drifts from the SQL is a bug, so change both together.
`better-sqlite3` hands back `unknown`, so every query goes through the typed
`one<T>()` / `all<T>()` / `run()` helpers in `services/db.ts` and names the row
shape it expects; those helpers also cache prepared statements.

Back it up by copying the one file. It is gitignored.

## Deploy on the Mac Mini

```bash
cp backend/.env.example backend/.env     # fill it in; set RP_ID/ORIGIN to the real host
docker compose up -d --build
docker compose logs -f devscope
```

The image is built in four stages: the root frontend, `tsc` for the backend, a
production-only `npm install`, then a runtime stage that copies just
`backend/dist`, production `node_modules`, the standards file, and the built
frontend. **No TypeScript, `tsc`, or `tsx` ships in the runtime image.**

The container binds to `127.0.0.1:4000` only. For remote access while
prototyping, run Cloudflare Tunnel against `http://localhost:4000` and set
`RP_ID` to the tunnel hostname and `ORIGIN` to `https://<that hostname>` —
passkeys are bound to the origin, so a mismatch fails verification.

## Security posture

- Nothing leaves company infrastructure. The collector's only network call is to
  the internal backend; the backend's only outbound call is to the Claude API for
  scoring.
- `ANTHROPIC_API_KEY` lives in `backend/.env` (gitignored) and never reaches a
  developer machine.
- Passkeys only — no password field exists. Session cookies are `httpOnly`,
  `SameSite=Lax`, and `Secure` outside localhost.
- Helmet with a self-only CSP, rate limits on auth and upload routes,
  `no-new-privileges` on the container, non-root user, loopback-only port.
- The collector shows the payload and asks before sending.
- The demo account is off by default, stores no credential, and revokes itself
  (including live sessions) as soon as a real developer exists in the database.
- **Before real developer data**: run the OWASP ZAP scan (PRD Phase 2). It has not
  been run yet.

## Known gaps (from the PRD, still open)

1. Project count and boundaries need confirming with Andre.
2. Standalone-vs-Zenduone needs confirming with Andre directly.
3. Developers who cannot install the Claude desktop app have no log source yet.
4. v1 accepts the trust-based risk of developers running the collector themselves.
5. The architecture standards file and the feature-vs-bugfix rubric are drafts
   until Andre and Ankita sign off.
6. OWASP ZAP scan not yet run.
