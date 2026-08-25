# ZenduIT DevScope

Internal tool for auditing Claude Code usage patterns against ZenduIT architecture
standards. Local-only data processing, no external uploads.

Full product definition: [PRD.md](PRD.md).

The **frontend lives in the repository root** — `index.html`, `src/`, `vite.config.js`
and the root `package.json` are the React/Vite dashboard. `backend/` and `collector/`
are Python and have no Node dependency at all.

```
.                        React + Vite dashboard — JavaScript (root package.json)
├── src/                 pages/, components/, lib/
├── backend/             FastAPI, 4-stage scoring pipeline, SQLite — Python
│   ├── app/             config, models, db/, routes/, services/, middleware/
│   │   └── services/llm/  provider abstraction: anthropic or local ollama
│   ├── tests/           provider selection, Ollama failures, pipeline shape
│   ├── seed.py          mock data, no API calls
│   ├── check_ollama.py  synthetic connectivity check for the local provider
│   └── pyproject.toml   dependencies and lint config
├── collector/           local session-log + git collector — Python, stdlib only
└── docker-compose.yml   one container, one SQLite file
```

**The backend is Python** (FastAPI on uvicorn, Python 3.11+). The frontend stays
plain JavaScript. The collector is a single Python file using **only the standard
library** — no `pip install` on a developer machine, and one file to read before
running it.

## Run it locally

Two terminals. Python 3.11+ and Node 20+.

```bash
# 1 — backend (Python)
cd backend
cp .env.example .env          # fill in ANTHROPIC_API_KEY and COLLECTOR_TOKEN
python -m venv .venv
.venv/Scripts/activate        # Windows;  source .venv/bin/activate on macOS/Linux
pip install -e .              # add '.[dev]' for ruff + pytest
python seed.py                # mock data + demo account (needs DEMO_MODE=true)
python -m app.main            # http://localhost:4000

# 2 — frontend (repo root)
npm install
npm run dev                   # http://localhost:5173
```

Backend commands (run from `backend/` with the venv active):

| Command | What it does |
|---|---|
| `python -m app.main` | Start the server — what the container runs too |
| `uvicorn app.main:app --reload` | Same server with auto-reload for development |
| `python seed.py` | Mock data + demo account |
| `python seed.py --reset` | Wipe audit rows first, then seed (passkeys survive) |
| `python check_ollama.py` | Prove the local Ollama path works, with a synthetic prompt |
| `ruff check .` | Lint; the gate to run before committing |
| `ruff format .` | Apply the project's formatting |
| `pytest` | Provider selection, Ollama failure modes, the pipeline's own shape |

`app/db/schema.sql` is read at startup relative to the `app/db` package, so there
is no build step and nothing to copy — the file ships as-is.

The Vite dev server proxies `/api` to `http://localhost:4000`, so the browser only
ever talks to one origin. Point it elsewhere with `DEVSCOPE_BACKEND`.

First visit asks you to enrol a passkey. Enrolment is open while **no** credential
exists; after that every new passkey needs `INVITE_TOKEN` from `backend/.env`.

### Demo account and mock data

Set `DEMO_MODE=true` in `backend/.env`, then `python seed.py` in `backend/`. The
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

`python seed.py` writes six mock developers, each a case leadership has to tell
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

It calls no API and costs nothing. `python seed.py --reset` wipes audit rows
first and leaves enrolled passkeys alone.

## Collect a real session

On a developer's own machine, with the Claude desktop app installed:

```bash
cd collector
python devscope_collect.py --project Zenduone --repo ../zenduone --role feature \
  --server http://localhost:4000 --token "$DEVSCOPE_TOKEN"
```

It needs nothing but Python 3.11+ — no virtualenv, no dependencies to install.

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
`large` beyond that. Change it in `backend/app/routes/upload.py` (`infer_tier`).

## The scoring pipeline

`backend/app/services/scoring.py` runs the four stages from the PRD, each one
returning validated JSON rather than prose to parse. Which model answers is a
configuration decision, not the pipeline's concern: every stage goes through the
provider abstraction in `backend/app/services/llm/`, which is either
`claude-opus-5` with adaptive thinking and `json_schema` output, or a local model
via Ollama (see [Local Ollama / Qwen scoring](#local-ollama--qwen-scoring)).

1. **Session Narrative Analyzer** — separates what the developer decided from what
   Claude did autonomously. Every claim needs a quotable fragment.
2. **Narrative Merge** — only runs when the upload carries more than one session.
3. **Decision Classifier** — walks the raw transcript (not the summary) and splits
   genuine decisions from passive agreement. "Looks good, ship it" is recorded as
   passive.
4. **Episode Scoring** — the only stage that emits scores or coaching notes.

Prompts live in `backend/app/services/prompts.py`; the calibration rules (7 is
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

## Local Ollama / Qwen scoring

Scoring can run against a model on the machine itself instead of the Claude API.
`LLM_PROVIDER` picks which, and nothing infers it:

| `LLM_PROVIDER` | Where scoring happens | What leaves the host |
|---|---|---|
| `anthropic` (default) | Claude API | The transcript, to Anthropic |
| `ollama` | Ollama on this host | Nothing |

In `ollama` mode the Anthropic SDK is never even imported — `app/services/llm/__init__.py`
is the whole of the decision, and `tests/test_provider_selection.py` asserts it.

**Ollama runs on the host, never inside the DevScope container.**

```
Host machine
├── Ollama ── qwen3:4b
└── Docker Desktop ── DevScope container ──> host.docker.internal:11434
```

### Setup

```bash
# 1 — on the host
ollama pull qwen3:4b
ollama run qwen3:4b        # or just leave the Ollama service running

# 2 — backend/.env
LLM_PROVIDER=ollama
OLLAMA_BASE_URL=http://host.docker.internal:11434   # localhost outside Docker
OLLAMA_MODEL=qwen3:4b
OLLAMA_THINKING=false
OLLAMA_NUM_CTX=32768
OLLAMA_TIMEOUT_SECONDS=900

# 3 — start DevScope
docker compose up -d --build

# 4 — confirm the provider
curl -s localhost:4000/api/health     # llm_provider=ollama, llm_local=true

# 5 — prove the container can reach the model, with a synthetic prompt
docker compose exec devscope python check_ollama.py
```

`check_ollama.py` verifies connectivity, model availability, a valid response and
structured-output parsing. It writes no audit data. Run it from `backend/` with
the venv active to test the same path outside Docker.

Then look at mock data (`DEMO_MODE=true` and `python seed.py` — seeding calls no
model at all, under either provider), and only after that upload a real session.

### What to expect

`OLLAMA_THINKING=false` is the default because Qwen thinks by default and it is
slow on modest hardware. DevScope scores from quoted evidence, not from a
reasoning trace, so nothing is lost by turning it off.

A 4B model on integrated graphics is still slow: on the reference machine (31 GB
RAM, Intel integrated graphics) a single stage on a ~400-token input took about
4½ minutes. A real four-stage episode takes considerably longer, and
`OLLAMA_TIMEOUT_SECONDS` is per stage — raise it before scoring anything large.

`OLLAMA_NUM_CTX` is the context window asked of Ollama. The backend refuses an
upload whose prompt would not fit rather than letting Ollama drop the overflow
silently: a truncated transcript still scores, it just scores the wrong thing.
The fix is a narrower `--since` or fewer `--max-sessions` on the collector, or a
larger window if the host has the memory.

Structured output is constrained by handing Ollama the same JSON Schema the
Claude path uses, and then validated locally (`app/services/llm/validate.py`)
before the result reaches the pipeline. Output that does not match gets exactly
one corrective retry, then the stage fails and the upload is marked `failed`
with the reason. There is no silent fallback to Anthropic: `LLM_FALLBACK_PROVIDER`
defaults to `none`, and anything else has to be set deliberately.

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

SQLite via the standard-library `sqlite3` module, one file at
`backend/data/devscope.sqlite` (`/data/devscope.sqlite` in the container). The
PRD's four tables are in `backend/app/db/schema.sql` verbatim; everything else is
additive — `uploads` (idempotency + status), `pipeline_stages` (audit trail),
`decisions`, and the auth tables (`users`, `webauthn_credentials`,
`webauthn_challenges`, `auth_sessions`).

Domain shapes live in `backend/app/models.py` and mirror `schema.sql` one-for-one
— a shape there that drifts from the SQL is a bug, so change both together. Every
query goes through the `one()` / `all_rows()` / `run()` helpers in
`app/db/store.py`, which share one connection behind one lock: SQLite is happy
with that, and it keeps writes serialised whether they come from a request
thread, the scoring worker, or the seed script.

The schema is unchanged from the TypeScript build this replaced, so an existing
`devscope.sqlite` keeps working — including `uploads.source_hash`, which is
computed the same way, so transcripts uploaded before the rewrite still
deduplicate.

Back it up by copying the one file. It is gitignored.

## Deploy on the Mac Mini

```bash
cp backend/.env.example backend/.env     # fill it in; set RP_ID/ORIGIN to the real host
docker compose up -d --build
docker compose logs -f devscope
```

The image is built in three stages: the root frontend (Node), the Python
dependencies into a virtualenv, then a slim runtime stage that copies just that
virtualenv, `backend/app`, the standards file, and the built frontend. **No Node
toolchain and no build tools ship in the runtime image**, and it runs as a
non-root user.

The container binds to `127.0.0.1:4000` only. For remote access while
prototyping, run Cloudflare Tunnel against `http://localhost:4000` and set
`RP_ID` to the tunnel hostname and `ORIGIN` to `https://<that hostname>` —
passkeys are bound to the origin, so a mismatch fails verification.

## Security posture

- Nothing leaves company infrastructure. The collector's only network call is to
  the internal backend; the backend's only outbound call is to the Claude API for
  scoring — and with `LLM_PROVIDER=ollama` there is no outbound call at all, only
  a request to Ollama on the host.
- `ANTHROPIC_API_KEY` lives in `backend/.env` (gitignored) and never reaches a
  developer machine.
- Passkeys only — no password field exists. Session cookies are `httpOnly`,
  `SameSite=Lax`, and `Secure` outside localhost.
- A self-only CSP plus the usual hardening headers, sliding-window rate limits
  (20/min on `/api/auth`, 30/min on the rest of `/api`), a 64 MB body cap,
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
