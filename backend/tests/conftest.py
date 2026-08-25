"""
Shared fixtures.

`config` is built once at import time, which is right for a server and awkward
for tests, so the fixtures here set attributes on that single instance and put
them back afterwards. Nothing in these tests requires Ollama or the Claude API
to be running: every HTTP call is stubbed.
"""

from __future__ import annotations

import io
import json
import urllib.error
from collections.abc import Iterator
from typing import Any

import pytest

from app.config import config
from app.services.llm import ollama_provider

OLLAMA_DEFAULTS = {
    "llm_provider": "ollama",
    "llm_fallback_provider": None,
    "ollama_base_url": "http://host.docker.internal:11434",
    "ollama_model": "qwen3:4b",
    "ollama_thinking": False,
    "ollama_num_ctx": 32768,
    "ollama_timeout_seconds": 900,
}


@pytest.fixture
def set_config() -> Iterator[Any]:
    """Temporarily override configuration values."""
    saved: dict[str, Any] = {}

    def apply(**values: Any) -> None:
        for key, value in values.items():
            if key not in saved:
                saved[key] = getattr(config, key)
            setattr(config, key, value)

    yield apply

    for key, value in saved.items():
        setattr(config, key, value)


@pytest.fixture
def ollama_config(set_config: Any) -> Any:
    """Ollama selected, with the documented defaults."""
    set_config(**OLLAMA_DEFAULTS)
    # This module-level latch is sticky by design; a test that trips it must not
    # change what the next test sees.
    ollama_provider._send_think = True
    yield set_config
    ollama_provider._send_think = True


class FakeResponse:
    """The subset of an http.client.HTTPResponse that the provider touches."""

    def __init__(self, payload: Any) -> None:
        self._body = payload if isinstance(payload, bytes) else json.dumps(payload).encode()

    def read(self) -> bytes:
        return self._body

    def __enter__(self) -> FakeResponse:
        return self

    def __exit__(self, *_exc: object) -> None:
        return None


def chat_response(content: Any, *, model: str = "qwen3:4b") -> dict[str, Any]:
    """An Ollama /api/chat body carrying `content` as the message text."""
    text = content if isinstance(content, str) else json.dumps(content)
    return {
        "model": model,
        "message": {"role": "assistant", "content": text},
        "done": True,
        "prompt_eval_count": 1200,
        "eval_count": 340,
    }


def connection_refused() -> urllib.error.URLError:
    """What urlopen actually raises when nothing is listening on the port."""
    return urllib.error.URLError(ConnectionRefusedError(61, "Connection refused"))


def http_error(code: int, body: Any) -> urllib.error.HTTPError:
    payload = body if isinstance(body, bytes) else json.dumps(body).encode()
    return urllib.error.HTTPError(
        url="http://host.docker.internal:11434/api/chat",
        code=code,
        msg="error",
        hdrs=None,  # type: ignore[arg-type]
        fp=io.BytesIO(payload),
    )


@pytest.fixture
def fake_ollama(monkeypatch: pytest.MonkeyPatch) -> Any:
    """Stub urlopen with a scripted sequence, recording every request sent."""

    def install(*results: Any) -> list[dict[str, Any]]:
        sent: list[dict[str, Any]] = []
        queue = list(results)

        def fake_urlopen(request: Any, timeout: float | None = None) -> FakeResponse:
            body = request.data.decode() if request.data else "{}"
            sent.append({"url": request.full_url, "payload": json.loads(body), "timeout": timeout})
            if not queue:
                raise AssertionError("the provider made more requests than the test scripted")
            result = queue.pop(0)
            if isinstance(result, Exception):
                raise result
            return FakeResponse(result)

        monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
        return sent

    return install
