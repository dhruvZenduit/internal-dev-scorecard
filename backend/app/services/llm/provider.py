"""
The interface the scoring pipeline talks to, plus the helpers every provider
needs.

The pipeline asks for one thing — a validated JSON object matching a schema —
so that is the whole interface. Anything provider-specific (betas, thinking
modes, context windows) stays behind it.
"""

from __future__ import annotations

import json
from typing import Any, NamedTuple, Protocol

from app.models import StageName
from app.services.errors import ScoringError
from app.services.prompts import JsonSchema

# Rough characters-per-token used to turn a model's context window into a
# character budget. Deliberately conservative: over-estimating tokens refuses an
# oversized input, under-estimating it truncates an audit silently.
CHARS_PER_TOKEN = 3.5


class ProviderResult(NamedTuple):
    """What a stage call returns, whatever produced it."""

    output: Any
    usage: dict[str, int | None] | None
    # The model that actually answered, recorded in pipeline_stages.model.
    model: str


class LLMProvider(Protocol):
    """One scoring stage in, one validated JSON object out."""

    # Identifiers surfaced by /api/health; never secrets.
    name: str
    model: str
    #: True when no request leaves the host running DevScope.
    local: bool

    def generate_structured(
        self, *, system: str, user: str, schema: JsonSchema, stage: StageName
    ) -> ProviderResult: ...


def assert_fits(*, label: str, text: str, budget: int, remedy: str) -> None:
    """Refuse an oversized input rather than letting the model truncate it.

    A truncated transcript still scores — it just scores the wrong thing, and
    nothing downstream can tell. Failing the upload is the honest outcome.
    """
    if len(text) > budget:
        raise ScoringError(
            f"{label} is {len(text):,} characters, which exceeds the safe context budget "
            f"({budget:,}). {remedy}",
            "INPUT_TOO_LARGE",
        )


def parse_json_object(text: str) -> Any:
    """Parse a model response that is supposed to be a single JSON object.

    Structured output should make the salvage path unreachable; it exists
    because losing a whole scoring run to a stray ``` wrapper is worse than
    reading the outermost object.
    """
    text = text.strip()
    if not text:
        raise ScoringError("Model returned no text content.", "BAD_OUTPUT")

    try:
        return json.loads(text)
    except ValueError:
        start = text.find("{")
        end = text.rfind("}")
        if start != -1 and end > start:
            try:
                return json.loads(text[start : end + 1])
            except ValueError:
                pass
        raise ScoringError(f"Model response was not JSON: {text[:200]}", "BAD_OUTPUT") from None
