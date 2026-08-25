"""
Which provider answers, and — the security-relevant half — which one does not.
"""

from __future__ import annotations

from typing import Any

import pytest

from app.services.errors import ScoringError
from app.services.llm import generate_structured, get_provider, provider_status
from tests.conftest import chat_response, connection_refused

PROBE_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["status"],
    "properties": {"status": {"type": "string"}},
}


def test_ollama_selected_by_config(ollama_config: Any) -> None:
    provider = get_provider()
    assert provider.name == "ollama"
    assert provider.model == "qwen3:4b"
    assert provider.local is True


def test_anthropic_selected_by_config(set_config: Any) -> None:
    set_config(llm_provider="anthropic", model="claude-opus-5")
    provider = get_provider()
    assert provider.name == "anthropic"
    assert provider.model == "claude-opus-5"
    assert provider.local is False


def test_unknown_provider_is_rejected(set_config: Any) -> None:
    set_config(llm_provider="gpt-at-home")
    with pytest.raises(ScoringError) as err:
        get_provider()
    assert err.value.code == "BAD_CONFIG"


def test_ollama_mode_never_constructs_an_anthropic_client(
    ollama_config: Any, fake_ollama: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The whole point of local mode: no transcript reaches the Claude API."""
    import anthropic

    def explode(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("Ollama mode constructed an Anthropic client")

    monkeypatch.setattr(anthropic, "Anthropic", explode)
    fake_ollama(chat_response({"status": "ok"}))

    result = generate_structured(system="s", user="u", schema=PROBE_SCHEMA, stage="narrative")
    assert result.output == {"status": "ok"}


def test_ollama_requests_go_only_to_the_configured_endpoint(
    ollama_config: Any, fake_ollama: Any
) -> None:
    sent = fake_ollama(chat_response({"status": "ok"}))
    generate_structured(system="s", user="u", schema=PROBE_SCHEMA, stage="narrative")

    assert [r["url"] for r in sent] == ["http://host.docker.internal:11434/api/chat"]


def test_no_fallback_by_default(ollama_config: Any, fake_ollama: Any) -> None:
    """An unreachable Ollama fails the stage; it does not quietly go external."""
    fake_ollama(connection_refused())

    with pytest.raises(ScoringError) as err:
        generate_structured(system="s", user="u", schema=PROBE_SCHEMA, stage="narrative")
    assert err.value.code == "PROVIDER_UNAVAILABLE"


def test_fallback_runs_only_when_configured(
    ollama_config: Any, fake_ollama: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    ollama_config(llm_fallback_provider="anthropic")
    fake_ollama(connection_refused())

    called: list[str] = []

    class StubAnthropic:
        name = "anthropic"
        model = "claude-opus-5"
        local = False

        def generate_structured(self, **kwargs: Any) -> Any:
            called.append(kwargs["stage"])
            return type("R", (), {"output": {"status": "ok"}, "usage": None, "model": "stub"})()

    monkeypatch.setattr(
        "app.services.llm.anthropic_provider.AnthropicProvider", lambda: StubAnthropic()
    )
    result = generate_structured(system="s", user="u", schema=PROBE_SCHEMA, stage="narrative")

    assert called == ["narrative"]
    assert result.output == {"status": "ok"}


def test_fallback_does_not_run_for_a_schema_failure(
    ollama_config: Any, fake_ollama: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Bad output is the model's answer, not an outage — retrying elsewhere would
    send the transcript out for a problem a second host cannot fix."""
    ollama_config(llm_fallback_provider="anthropic")
    fake_ollama(chat_response("not json at all"), chat_response("still not json"))

    def explode() -> None:
        raise AssertionError("fell back to Anthropic on a schema failure")

    monkeypatch.setattr("app.services.llm.anthropic_provider.AnthropicProvider", explode)

    with pytest.raises(ScoringError) as err:
        generate_structured(system="s", user="u", schema=PROBE_SCHEMA, stage="narrative")
    assert err.value.code == "BAD_OUTPUT"


def test_health_status_is_local_and_secret_free(ollama_config: Any) -> None:
    status = provider_status()
    assert status["llm_provider"] == "ollama"
    assert status["llm_model"] == "qwen3:4b"
    assert status["llm_local"] is True
    assert status["scoring_configured"] is True
    assert "sk-ant" not in repr(status)
    assert not any("key" in key.lower() or "token" in key.lower() for key in status)


def test_health_status_for_anthropic_reports_key_presence(set_config: Any) -> None:
    set_config(llm_provider="anthropic", anthropic_api_key="", model="claude-opus-5")
    assert provider_status() == {
        "llm_provider": "anthropic",
        "llm_model": "claude-opus-5",
        "llm_local": False,
        "llm_fallback_provider": "none",
        "scoring_configured": False,
    }
