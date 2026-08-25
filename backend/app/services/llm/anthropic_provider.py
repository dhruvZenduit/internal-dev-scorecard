"""
The Anthropic provider — the original scoring path, unchanged in behaviour.

Named `anthropic_provider` rather than `anthropic` so that reading the imports
in this file never raises the question of which `anthropic` is meant.
"""

from __future__ import annotations

import re
from typing import Any, Final

import anthropic

from app.config import config
from app.models import StageName
from app.services.errors import ScoringError
from app.services.llm.provider import ProviderResult, assert_fits, parse_json_object
from app.services.prompts import JsonSchema

# Claude Opus 5 has a 1M-token context. Guard on a character estimate rather
# than truncating a transcript silently — a truncated audit is a wrong audit.
CHAR_BUDGET: Final = 3_200_000  # ~900k tokens at ~3.5 chars/token

MAX_TOKENS: Final = 32000

_client: anthropic.Anthropic | None = None

# Server-side refusal fallbacks are enabled by default (see README). If the
# account or SDK rejects the beta, we drop it once and stay dropped.
_use_fallbacks = True


def _get_client() -> anthropic.Anthropic:
    global _client
    if not config.anthropic_api_key:
        raise ScoringError(
            "ANTHROPIC_API_KEY is not set. The scoring engine cannot run. Set it in backend/.env.",
            "NO_API_KEY",
        )
    if _client is None:
        _client = anthropic.Anthropic(api_key=config.anthropic_api_key)
    return _client


def _is_beta_rejection(err: Exception) -> bool:
    status = getattr(err, "status_code", None)
    return status == 400 and bool(re.search(r"beta|fallback", str(err), re.IGNORECASE))


def _usage_of(message: Any) -> dict[str, int | None] | None:
    usage = getattr(message, "usage", None)
    if usage is None:
        return None
    return {
        "input_tokens": getattr(usage, "input_tokens", None),
        "output_tokens": getattr(usage, "output_tokens", None),
    }


def _text_of(message: Any) -> str:
    return "".join(block.text for block in message.content if block.type == "text").strip()


class AnthropicProvider:
    """Structured scoring calls against the Claude API."""

    name = "anthropic"
    local = False

    def __init__(self) -> None:
        self.model = config.model

    def generate_structured(
        self, *, system: str, user: str, schema: JsonSchema, stage: StageName
    ) -> ProviderResult:
        global _use_fallbacks

        client = _get_client()
        assert_fits(
            label=f'Stage "{stage}" input',
            text=system + user,
            budget=CHAR_BUDGET,
            remedy=(
                "Re-run the collector with a narrower --since window or a single session id "
                "rather than accepting a truncated audit."
            ),
        )

        base: dict[str, Any] = {
            "model": config.model,
            "max_tokens": MAX_TOKENS,
            "system": system,
            "messages": [{"role": "user", "content": user}],
            "thinking": {"type": "adaptive"},
            "output_config": {
                "effort": config.effort,
                "format": {"type": "json_schema", "schema": schema},
            },
        }

        def attempt(with_fallbacks: bool) -> Any:
            params = dict(base)
            if with_fallbacks:
                params["betas"] = ["server-side-fallback-2026-07-01"]
                params["fallbacks"] = "default"
            with client.beta.messages.stream(**params) as stream:
                return stream.get_final_message()

        try:
            message = attempt(_use_fallbacks)
        except anthropic.APIStatusError as err:
            if not _use_fallbacks or not _is_beta_rejection(err):
                raise
            _use_fallbacks = False
            message = attempt(False)

        if message.stop_reason == "refusal":
            category = getattr(message.stop_details, "category", None) or "unknown"
            raise ScoringError(
                f'Scoring stage "{stage}" was declined by the safety classifier ({category}).',
                "REFUSAL",
            )

        return ProviderResult(
            output=parse_json_object(_text_of(message)),
            usage=_usage_of(message),
            model=message.model,
        )
