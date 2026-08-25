"""
Ollama connectivity check.

    python check_ollama.py

Proves the path DevScope needs before any real session is uploaded:

    this process → OLLAMA_BASE_URL → Ollama → the configured model → valid JSON

It uses a synthetic prompt, touches no database, and writes no audit data. Run
it from `backend/` with the venv active, and inside the container with
`docker compose exec devscope python check_ollama.py` to prove the container
itself can reach the host.
"""

from __future__ import annotations

import sys
from typing import Any, Final

from app.config import config
from app.services.errors import ScoringError
from app.services.llm.ollama_provider import OllamaProvider, list_models

PROBE_SCHEMA: Final[dict[str, Any]] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["status"],
    "properties": {"status": {"type": "string", "enum": ["OLLAMA_TEST_PASS"]}},
}

SYSTEM: Final = "You return JSON only. No prose, no markdown, no explanation."
USER: Final = 'Return JSON with exactly: {"status": "OLLAMA_TEST_PASS"}'


def _ok(message: str) -> None:
    print(f"  ok    {message}")


def _fail(message: str) -> None:
    print(f"  FAIL  {message}")


def main() -> int:
    print("DevScope — Ollama connectivity check")
    print(f"  endpoint  {config.ollama_base_url}")
    print(f"  model     {config.ollama_model}")
    print(f"  thinking  {'on' if config.ollama_thinking else 'off'}")
    print(f"  num_ctx   {config.ollama_num_ctx}")
    print()

    if config.llm_provider != "ollama":
        print(
            f"  note: LLM_PROVIDER is {config.llm_provider!r}, so uploads will NOT use Ollama.\n"
            "        This check still verifies the Ollama settings above.\n"
        )

    # 1 — network connectivity, and 2 — model availability.
    try:
        models = list_models()
    except ScoringError as err:
        _fail(f"cannot reach Ollama: {err.message}")
        return 1
    _ok(f"reached Ollama ({len(models)} model(s) pulled)")

    if config.ollama_model not in models:
        _fail(
            f"model {config.ollama_model!r} is not pulled. Run: ollama pull {config.ollama_model}"
        )
        print(f"        pulled: {', '.join(models) or '(none)'}")
        return 1
    _ok(f"model {config.ollama_model} is available")

    # 3 — a valid response, and 4 — structured output that parses and validates.
    try:
        result = OllamaProvider().generate_structured(
            system=SYSTEM, user=USER, schema=PROBE_SCHEMA, stage="narrative"
        )
    except ScoringError as err:
        _fail(f"structured generation failed [{err.code}]: {err.message}")
        return 1

    if result.output != {"status": "OLLAMA_TEST_PASS"}:
        _fail(f"unexpected payload: {result.output!r}")
        return 1

    _ok("structured output parsed and validated against the schema")
    tokens = result.usage or {}
    print(
        f"\nOLLAMA_TEST_PASS — {result.model} answered with valid JSON "
        f"(in {tokens.get('input_tokens')} / out {tokens.get('output_tokens')} tokens)."
    )
    print("No audit data was written.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
