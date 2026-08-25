"""
The Ollama provider: request shape, structured output, and every failure the
operator can actually hit.

Nothing here needs Ollama running.
"""

from __future__ import annotations

import json
from typing import Any

import pytest

from app.services.errors import ScoringError
from app.services.llm import ollama_provider
from app.services.llm.ollama_provider import OUTPUT_TOKEN_RESERVE, OllamaProvider
from tests.conftest import chat_response, connection_refused, http_error

SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["score", "note"],
    "properties": {
        "score": {"type": "number", "minimum": 1, "maximum": 10},
        "note": {"type": "string"},
    },
}

VALID = {"score": 7, "note": "solid and unremarkable"}


def call(**kwargs: Any) -> Any:
    return OllamaProvider().generate_structured(
        system=kwargs.pop("system", "system prompt"),
        user=kwargs.pop("user", "user prompt"),
        schema=kwargs.pop("schema", SCHEMA),
        stage=kwargs.pop("stage", "episode"),
    )


def test_successful_response_is_parsed_and_returned(ollama_config: Any, fake_ollama: Any) -> None:
    sent = fake_ollama(chat_response(VALID))
    result = call()

    assert result.output == VALID
    assert result.model == "qwen3:4b"
    assert result.usage == {"input_tokens": 1200, "output_tokens": 340}
    assert len(sent) == 1


def test_request_shape_matches_what_scoring_needs(ollama_config: Any, fake_ollama: Any) -> None:
    sent = fake_ollama(chat_response(VALID))
    call(system="SYS", user="USR")

    payload = sent[0]["payload"]
    assert payload["model"] == "qwen3:4b"
    assert payload["stream"] is False
    # The schema is handed to Ollama, not just checked afterwards.
    assert payload["format"] == SCHEMA
    assert payload["think"] is False
    assert payload["options"] == {
        "temperature": 0,
        "num_ctx": 32768,
        "num_predict": OUTPUT_TOKEN_RESERVE,
    }
    assert payload["messages"] == [
        {"role": "system", "content": "SYS"},
        {"role": "user", "content": "USR"},
    ]
    assert sent[0]["timeout"] == 900


def test_thinking_is_sent_when_explicitly_enabled(ollama_config: Any, fake_ollama: Any) -> None:
    ollama_config(ollama_thinking=True)
    sent = fake_ollama(chat_response(VALID))
    call()
    assert sent[0]["payload"]["think"] is True


def test_thinking_block_is_stripped_before_parsing(ollama_config: Any, fake_ollama: Any) -> None:
    """A model that thinks anyway must not take the JSON parse down with it."""
    fake_ollama(chat_response(f"<think>weighing the axes</think>\n{json.dumps(VALID)}"))
    assert call().output == VALID


def test_older_ollama_rejecting_think_is_retried_without_it(
    ollama_config: Any, fake_ollama: Any
) -> None:
    sent = fake_ollama(
        http_error(400, {"error": "unknown field think"}),
        chat_response(VALID),
    )
    assert call().output == VALID

    assert "think" in sent[0]["payload"]
    assert "think" not in sent[1]["payload"]
    assert ollama_provider._send_think is False


def test_malformed_json_gets_exactly_one_retry(ollama_config: Any, fake_ollama: Any) -> None:
    sent = fake_ollama(chat_response("Here you go: not actually JSON"), chat_response(VALID))
    assert call().output == VALID

    assert len(sent) == 2
    # The retry carries the correction turn, not a fresh blind attempt.
    messages = sent[1]["payload"]["messages"]
    assert [m["role"] for m in messages] == ["system", "user", "assistant", "user"]
    assert "did not match the required JSON schema" in messages[-1]["content"]


def test_json_fenced_in_markdown_is_salvaged(ollama_config: Any, fake_ollama: Any) -> None:
    fake_ollama(chat_response(f"```json\n{json.dumps(VALID)}\n```"))
    assert call().output == VALID


def test_schema_violation_gets_one_retry_then_fails(ollama_config: Any, fake_ollama: Any) -> None:
    """Well-formed JSON that is the wrong shape is still a failed stage."""
    wrong = {"score": 42, "note": "out of range"}
    sent = fake_ollama(chat_response(wrong), chat_response(wrong))

    with pytest.raises(ScoringError) as err:
        call()

    assert err.value.code == "BAD_OUTPUT"
    assert "one corrective retry" in err.value.message
    assert len(sent) == 2  # never a third


def test_missing_required_property_is_caught(ollama_config: Any, fake_ollama: Any) -> None:
    fake_ollama(chat_response({"score": 7}), chat_response(VALID))
    assert call().output == VALID


def test_model_not_found_is_reported_with_the_pull_command(
    ollama_config: Any, fake_ollama: Any
) -> None:
    fake_ollama(http_error(404, {"error": 'model "qwen3:4b" not found'}))

    with pytest.raises(ScoringError) as err:
        call()
    assert err.value.code == "MODEL_NOT_FOUND"
    assert "ollama pull qwen3:4b" in err.value.message


def test_connection_refused_is_reported_as_unavailable(
    ollama_config: Any, fake_ollama: Any
) -> None:
    fake_ollama(connection_refused())

    with pytest.raises(ScoringError) as err:
        call()
    assert err.value.code == "PROVIDER_UNAVAILABLE"
    assert "host.docker.internal" in err.value.message


def test_timeout_is_reported_as_unavailable(ollama_config: Any, fake_ollama: Any) -> None:
    fake_ollama(TimeoutError("timed out"))

    with pytest.raises(ScoringError) as err:
        call()
    assert err.value.code == "PROVIDER_UNAVAILABLE"
    assert "OLLAMA_TIMEOUT_SECONDS" in err.value.message


def test_server_error_is_reported_as_unavailable(ollama_config: Any, fake_ollama: Any) -> None:
    fake_ollama(http_error(500, {"error": "llama runner process has terminated"}))

    with pytest.raises(ScoringError) as err:
        call()
    assert err.value.code == "PROVIDER_UNAVAILABLE"
    assert "500" in err.value.message


def test_oversized_input_is_refused_before_any_request(
    ollama_config: Any, fake_ollama: Any
) -> None:
    """Ollama would silently drop the overflow; a truncated audit is a wrong audit."""
    sent = fake_ollama()  # any request at all would fail the test
    ollama_config(ollama_num_ctx=8192)

    with pytest.raises(ScoringError) as err:
        call(user="x" * 200_000)

    assert err.value.code == "INPUT_TOO_LARGE"
    assert "OLLAMA_NUM_CTX" in err.value.message
    assert sent == []


def test_char_budget_tracks_the_configured_context_window(ollama_config: Any) -> None:
    ollama_config(ollama_num_ctx=32768)
    assert OllamaProvider().char_budget == int((32768 - OUTPUT_TOKEN_RESERVE) * 3.5)


def test_empty_content_is_a_bad_output(ollama_config: Any, fake_ollama: Any) -> None:
    fake_ollama(chat_response(""), chat_response(""))

    with pytest.raises(ScoringError) as err:
        call()
    assert err.value.code == "BAD_OUTPUT"


def test_list_models_reads_the_tags_endpoint(ollama_config: Any, fake_ollama: Any) -> None:
    sent = fake_ollama({"models": [{"name": "qwen3:4b"}, {"name": "llama3:8b"}]})
    assert ollama_provider.list_models() == ["qwen3:4b", "llama3:8b"]
    assert sent[0]["url"].endswith("/api/tags")
