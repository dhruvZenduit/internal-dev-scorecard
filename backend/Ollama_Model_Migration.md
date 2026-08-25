# DevScope — Integrate Local Ollama/Qwen3:4B LLM Provider

You are modifying the existing **ZenduIT DevScope** repository.

DevScope is an internal tool for auditing Claude Code usage patterns against ZenduIT architecture standards.

## Primary objective

Integrate **local Ollama + `qwen3:4b`** as an LLM provider for the existing DevScope scoring pipeline.

The goal is:

```text
Claude Code session
        ↓
collector/
        ↓
POST /api/upload
        ↓
FastAPI backend
        ↓
backend/app/services/scoring.py
        ↓
LLM provider abstraction
        ↓
Ollama running on developer host
        ↓
qwen3:4b
        ↓
validated structured output
        ↓
existing 4-stage scoring pipeline
        ↓
SQLite
        ↓
React/Vite dashboard
```

The local deployment must keep session data on the local/company-controlled machine when `LLM_PROVIDER=ollama`.

Do NOT redesign DevScope. Do NOT rewrite the frontend. Do NOT rewrite the collector. Make the smallest clean architectural changes necessary.

---

# 1. IMPORTANT: inspect the repository first

Before changing anything:

1. Inspect the complete repository structure.
2. Read:

   * `README.md`
   * `PRD.md`
   * `docker-compose.yml`
   * `backend/pyproject.toml`
   * `backend/.env.example`
   * `backend/app/services/scoring.py`
   * `backend/app/services/prompts.py`
   * `backend/app/config/*`
   * `backend/app/models.py`
   * `backend/app/routes/upload.py`
   * relevant database/store files
3. Determine exactly how the existing Anthropic client is implemented.
4. Determine how structured JSON/schema output is currently validated.
5. Determine how the four scoring stages communicate with each other.
6. Determine how configuration is currently loaded.

Do not assume the existing implementation matches the README perfectly.

Before editing, create a short internal implementation plan based on the actual repository.

---

# 2. Preserve the existing scoring architecture

The existing pipeline must remain conceptually:

```text
1. Session Narrative Analyzer
2. Narrative Merge
3. Decision Classifier
4. Episode Scoring
```

Do NOT remove or merge these stages.

Do NOT change the scoring weights:

```text
Direction      0.25
Code Quality   0.25
Planning       0.20
Efficiency     0.15
User Focus     0.15
```

Do NOT change:

* calibration rules
* role-aware scoring
* evidence requirements
* passive-vs-genuine decision logic
* architecture standards
* audit trail
* SQLite schema
* upload idempotency
* authentication
* frontend behavior

unless a change is strictly required for the provider abstraction.

---

# 3. Create an LLM provider abstraction

The current scoring implementation should not be tightly coupled to Anthropic.

Create a clean provider abstraction appropriate for the existing Python/FastAPI architecture.

For example, use a structure similar to:

```text
backend/app/services/llm/
    __init__.py
    provider.py
    ollama.py
    anthropic.py
```

Use the actual project conventions if another structure is more appropriate.

The scoring pipeline should depend on an abstract provider interface rather than directly depending on Anthropic.

Conceptually:

```python
provider.generate_structured(...)
```

rather than:

```python
anthropic_client.messages.create(...)
```

The provider must support the needs of all four scoring stages.

---

# 4. Preserve Anthropic support

Do NOT delete the existing Anthropic integration.

Support:

```env
LLM_PROVIDER=ollama
```

and:

```env
LLM_PROVIDER=anthropic
```

The provider should be selected from configuration.

For example:

```env
LLM_PROVIDER=ollama
```

should use Ollama.

```env
LLM_PROVIDER=anthropic
```

should use the existing Anthropic implementation.

The existing Anthropic behavior should remain available as a fallback/alternative.

Do not silently switch providers.

---

# 5. Add Ollama configuration

Add appropriate configuration values to the existing configuration system.

Use:

```env
LLM_PROVIDER=ollama
OLLAMA_BASE_URL=http://host.docker.internal:11434
OLLAMA_MODEL=qwen3:4b
OLLAMA_THINKING=false
```

For local backend execution outside Docker, `localhost` should also work.

Do not hard-code these values into scoring.py.

Configuration must come from the existing settings/configuration mechanism.

Update `.env.example` with safe example values.

Never place real API keys or secrets into source control.

---

# 6. Ollama integration

Implement the Ollama provider using its local HTTP API.

The default endpoint is:

```text
http://host.docker.internal:11434
```

The provider should call the Ollama chat/generation API appropriately.

Use:

```text
stream=false
```

for scoring requests unless there is a strong reason not to.

The provider must:

1. send system instructions
2. send the user/pipeline prompt
3. specify the configured model
4. request structured JSON output where supported
5. parse the returned JSON
6. validate the result using the existing project validation/model layer
7. return the same logical structure expected by the scoring pipeline

Do not return raw prose to the scoring pipeline when structured output is expected.

---

# 7. Structured output is critical

The existing DevScope pipeline relies on validated structured output.

Do NOT replace this with regex-based parsing.

Preferred flow:

```text
Prompt
   ↓
Ollama
   ↓
structured JSON
   ↓
Pydantic/model validation
   ↓
pipeline stage
```

If Ollama supports the required JSON/schema constraint in the installed API/model configuration, use it.

If full JSON Schema is not supported exactly the same way as Anthropic, implement the closest robust structured-output mechanism available and validate the final response locally.

If validation fails:

1. log the failure safely
2. perform at most one controlled retry/correction attempt
3. validate again
4. fail the pipeline stage cleanly if still invalid

Do not create infinite retries.

---

# 8. Thinking mode

The local development machine is running:

```text
31 GB RAM
Intel integrated graphics
approximately 2 GB graphics memory
```

`qwen3:4b` works, but Qwen thinking substantially slows generation.

Therefore:

```env
OLLAMA_THINKING=false
```

should be the default for DevScope's local Ollama provider.

Do not rely on hidden chain-of-thought being returned or stored.

DevScope should score using explicit evidence and structured model outputs, not by storing model reasoning traces.

---

# 9. Optimize for DevScope throughput

Do not unnecessarily send enormous prompts repeatedly.

Preserve the PRD requirement that the Decision Classifier can inspect the raw transcript.

However, avoid duplicating unnecessarily large context across stages where the existing intermediate structured representation is sufficient.

Do not change semantics just to optimize tokens.

The goal is:

```text
raw session
   ↓
Stage 1 evidence extraction
   ↓
structured intermediate representation
   ↓
Stage 2 merge where required
   ↓
Stage 3 raw transcript + relevant context
   ↓
Stage 4 scoring evidence
```

Keep the existing behavior unless the actual code shows a safer optimization.

---

# 10. Architecture standards

Keep:

```text
backend/standards/architecture-standards.md
```

as the source of ZenduIT architecture standards.

Do not move those standards into the model.

Do not hard-code them into the Ollama provider.

The provider should receive the same effective scoring context that the existing provider receives.

---

# 11. Security requirements

This integration is specifically intended to enable a **local-only scoring mode**.

When:

```env
LLM_PROVIDER=ollama
```

the application must NOT call Anthropic.

Verify this in code.

The data path should be:

```text
Claude logs
    ↓
collector
    ↓
DevScope backend
    ↓
Ollama on local/company-controlled host
    ↓
qwen3:4b
```

No external LLM request should occur.

Do not send:

* Claude transcripts
* source code
* developer information
* prompts
* scores
* architecture standards

to external services in Ollama mode.

Do not add telemetry.

Do not add analytics.

Do not introduce new third-party SaaS dependencies.

---

# 12. Docker networking

The DevScope container must be able to reach Ollama running on the Windows/Mac host.

For Docker Desktop, use:

```text
http://host.docker.internal:11434
```

Do NOT install Ollama inside the DevScope Docker container.

Do NOT add a second Ollama Docker container.

The intended architecture is:

```text
Host machine
├── Ollama
│   └── qwen3:4b
│
└── Docker Desktop
    └── DevScope container
```

Update `docker-compose.yml` only where required.

Pass configuration through environment variables.

---

# 13. Health endpoint

The existing:

```text
GET /api/health
```

should expose enough information to determine the configured scoring provider.

For example:

```json
{
  "status": "ok",
  "llm_provider": "ollama",
  "llm_model": "qwen3:4b",
  "llm_local": true
}
```

Do not expose:

* API keys
* secrets
* tokens
* raw prompts
* session data

If Ollama is unavailable, the health response should make the provider problem diagnosable without leaking sensitive information.

Follow the existing health endpoint conventions.

---

# 14. Add an Ollama connectivity test

Create a safe mechanism to verify:

```text
DevScope container
        ↓
host.docker.internal
        ↓
Ollama
        ↓
qwen3:4b
```

Do NOT use a real developer session for the first test.

The test should use a synthetic prompt such as:

```text
Return JSON with exactly:
{
  "status": "OLLAMA_TEST_PASS"
}
```

The test must verify:

1. network connectivity
2. model availability
3. valid response
4. structured output parsing

Do not store the synthetic test as real audit data.

If the project already has a test framework, add automated tests there.

---

# 15. Add automated tests

Add tests for:

### Provider selection

```text
LLM_PROVIDER=ollama
→ OllamaProvider
```

```text
LLM_PROVIDER=anthropic
→ existing Anthropic provider
```

### Ollama request

Mock the HTTP request.

Do not require Ollama to be running for normal unit tests.

Test:

* successful response
* malformed JSON
* schema validation failure
* HTTP failure
* timeout
* model-not-found response
* retry behavior

### Security

Verify that when:

```env
LLM_PROVIDER=ollama
```

the Anthropic client is not invoked.

### Existing scoring behavior

Run the existing tests and ensure the four-stage pipeline still passes.

---

# 16. Error handling

The application must fail safely.

Examples:

```text
Ollama unavailable
→ clear scoring failure/status
→ no crash of FastAPI
→ upload remains auditable
```

```text
Model not installed
→ clear error
→ no infinite retry
```

```text
Malformed model output
→ validation failure
→ one retry
→ stage failure if still invalid
```

Do not silently fall back from Ollama to Anthropic.

That could violate the local-only security requirement.

If fallback is desired, it must be explicitly configured.

For example:

```env
LLM_FALLBACK_PROVIDER=none
```

should be the safe default.

---

# 17. Logging

Logs must be useful for debugging without exposing sensitive session content.

Allowed:

```text
LLM provider: ollama
LLM model: qwen3:4b
Stage: decision_classifier
Duration: 14.2s
Result: validation_success
```

Do NOT log:

* full Claude transcripts
* source code
* complete prompts
* complete model responses
* authentication tokens
* API keys

Follow existing logging conventions.

---

# 18. Documentation

Update the README with a section:

```text
Local Ollama / Qwen Scoring
```

Explain:

1. Install Ollama.
2. Pull the model.
3. Start the model.
4. Configure `.env`.
5. Start DevScope.
6. Verify `/api/health`.
7. Run a synthetic scoring test.
8. Run demo/mock data.
9. Only then process a real session.

Use:

```bash
ollama pull qwen3:4b
```

and:

```bash
ollama run qwen3:4b
```

Document the Docker networking requirement:

```text
http://host.docker.internal:11434
```

Clearly state:

```text
LLM_PROVIDER=ollama
```

means scoring remains local to the host/network running DevScope and Ollama.

Also clearly distinguish this from:

```text
LLM_PROVIDER=anthropic
```

which uses the external Anthropic API.

---

# 19. Do not weaken existing security controls

Do not remove or weaken:

* passkeys
* collector authentication
* collector confirmation
* rate limits
* CSP
* security headers
* body limits
* non-root Docker user
* `no-new-privileges`
* loopback binding
* demo-mode restrictions
* upload idempotency
* audit trail

The Ollama integration must fit into the existing security model.

---

# 20. Do not modify the frontend unless necessary

The React/Vite frontend should continue to work without changes.

Only make frontend changes if there is a concrete reason to expose provider status.

If you do add provider information to the UI, keep it minimal and do not expose sensitive configuration.

---

# 21. Validation sequence

After implementation, run:

### Backend tests

```bash
cd backend
ruff check .
pytest
```

Also run the project's formatting/checking commands according to its existing configuration.

### Frontend tests/build

Run the existing npm test/build/lint commands defined by the repository.

### Docker build

```bash
docker compose build
```

### Start

```bash
docker compose up -d
```

### Logs

```bash
docker compose logs -f devscope
```

### Health

Verify:

```text
GET /api/health
```

reports:

```text
provider = ollama
model = qwen3:4b
```

### Connectivity

Run the synthetic Ollama test.

### Demo

Run:

```bash
python seed.py --reset
```

with:

```env
DEMO_MODE=true
LLM_PROVIDER=ollama
```

Do NOT assume seed data needs the LLM. Determine from the actual implementation whether seeding bypasses scoring.

### Real scoring

Only after all previous tests pass, upload one synthetic/non-sensitive session.

Do not process real employee/Claude Code session data during the initial validation.

---

# 22. Acceptance criteria

The implementation is complete only when ALL of the following are true:

* [ ] DevScope starts normally.
* [ ] Existing frontend still works.
* [ ] Existing collector still works.
* [ ] Anthropic provider remains available.
* [ ] Ollama provider works.
* [ ] `qwen3:4b` is configurable.
* [ ] Ollama runs outside the DevScope container.
* [ ] Docker can reach host Ollama.
* [ ] Structured output is validated.
* [ ] Invalid model output is handled safely.
* [ ] No infinite retries exist.
* [ ] Ollama mode does not invoke Anthropic.
* [ ] Four-stage scoring pipeline remains intact.
* [ ] Architecture standards remain intact.
* [ ] Existing scoring weights remain intact.
* [ ] Audit trail remains intact.
* [ ] SQLite schema remains compatible.
* [ ] `/api/health` exposes safe provider/model status.
* [ ] Unit tests cover provider selection.
* [ ] Unit tests cover Ollama failures.
* [ ] Security-sensitive information is not logged.
* [ ] Docker build succeeds.
* [ ] Existing tests pass.
* [ ] README documents local Ollama setup.
* [ ] No unnecessary dependencies are introduced.

---

# 23. Critical instruction

**Do not blindly implement this specification.**

First inspect the actual repository and adapt the implementation to the existing code.

Do not overwrite working architecture simply because the example structure above differs from the repository.

Prefer:

```text
smallest safe change
+
existing project conventions
+
provider abstraction
+
strong validation
```

over a large refactor.

At the end, report:

1. files changed
2. files added
3. exact configuration changes
4. how Ollama is reached from Docker
5. how structured output is validated
6. how Anthropic remains available
7. tests executed
8. test results
9. any remaining issues
10. exact commands I should run locally

Do not claim success for anything you did not actually test.
