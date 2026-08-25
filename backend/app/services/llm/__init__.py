"""
Provider selection.

The scoring pipeline asks this package for a structured answer and never names a
vendor. Which provider answers is a configuration decision (LLM_PROVIDER), made
here and nowhere else.

The imports are deliberately lazy: in Ollama mode the Anthropic SDK is never
even imported, so "does local mode touch the API" is answerable by reading this
file rather than by auditing a call graph.
"""

from __future__ import annotations

import logging
from typing import Any, Final

from app.config import ProviderName, config
from app.models import StageName
from app.services.errors import ScoringError
from app.services.llm.provider import LLMProvider, ProviderResult
from app.services.prompts import JsonSchema

log: Final = logging.getLogger("devscope.llm")

# Failures that a differently-configured provider could plausibly survive. A
# schema failure is not one of them: the same prompt would fail the same way.
FALLBACK_CODES: Final = ("PROVIDER_UNAVAILABLE", "MODEL_NOT_FOUND")

__all__ = [
    "LLMProvider",
    "ProviderResult",
    "generate_structured",
    "get_provider",
    "provider_status",
]


def get_provider(name: ProviderName | None = None) -> LLMProvider:
    """The provider for `name`, or the configured one.

    Constructed per call: it holds no connection state worth caching, and
    building it fresh means a test can change configuration without reaching
    into module globals.
    """
    chosen = name or config.llm_provider
    if chosen == "ollama":
        from app.services.llm.ollama_provider import OllamaProvider

        return OllamaProvider()
    if chosen == "anthropic":
        from app.services.llm.anthropic_provider import AnthropicProvider

        return AnthropicProvider()
    raise ScoringError(f"Unknown LLM_PROVIDER {chosen!r}.", "BAD_CONFIG")


def generate_structured(
    *, system: str, user: str, schema: JsonSchema, stage: StageName
) -> ProviderResult:
    """One scoring stage, against the configured provider.

    A fallback runs only when the operator configured one. Silently answering an
    Ollama-mode request with Anthropic would move a transcript off the host,
    which is the one thing this mode exists to prevent.
    """
    provider = get_provider()
    try:
        return provider.generate_structured(system=system, user=user, schema=schema, stage=stage)
    except ScoringError as err:
        fallback = config.llm_fallback_provider
        if fallback is None or err.code not in FALLBACK_CODES:
            raise
        log.warning(
            "stage=%s provider=%s result=%s falling_back_to=%s",
            stage,
            provider.name,
            err.code,
            fallback,
        )
        return get_provider(fallback).generate_structured(
            system=system, user=user, schema=schema, stage=stage
        )


def provider_status() -> dict[str, Any]:
    """Provider facts safe to expose on /api/health. Never secrets."""
    provider = config.llm_provider
    if provider == "ollama":
        return {
            "llm_provider": "ollama",
            "llm_model": config.ollama_model,
            "llm_local": True,
            "llm_endpoint": config.ollama_base_url,
            "llm_fallback_provider": config.llm_fallback_provider or "none",
            # Nothing to configure beyond the endpoint: local scoring needs no key.
            "scoring_configured": True,
        }
    return {
        "llm_provider": "anthropic",
        "llm_model": config.model,
        "llm_local": False,
        "llm_fallback_provider": config.llm_fallback_provider or "none",
        "scoring_configured": bool(config.anthropic_api_key),
    }
