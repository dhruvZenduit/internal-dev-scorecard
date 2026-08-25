"""
The Ollama provider — scoring against a model on the local host.

The only network call is to OLLAMA_BASE_URL, which is the host running DevScope
(or the Docker host bridge). Nothing here reaches an external service, which is
the entire point of this provider: in Ollama mode a transcript never leaves
company hardware.

Implemented on `urllib.request` for the same reason the collector is — one
local HTTP call does not justify a new dependency in the runtime image.
"""

from __future__ import annotations

import json
import logging
import re
import urllib.error
import urllib.request
from typing import Any, Final

from app.config import config
from app.models import StageName
from app.services.errors import ScoringError
from app.services.llm.provider import (
    CHARS_PER_TOKEN,
    ProviderResult,
    assert_fits,
    parse_json_object,
)
from app.services.llm.validate import SchemaError, validate
from app.services.prompts import JsonSchema

log: Final = logging.getLogger("devscope.llm.ollama")

# Room left inside the context window for the model's own answer. The scoring
# schemas are verbose (per-axis reasoning, coaching notes, standards verdicts),
# so this is generous on purpose.
OUTPUT_TOKEN_RESERVE: Final = 8192

# Qwen emits reasoning between these when thinking is on. We ask for it off, but
# a model that ignores that must not take the JSON parse down with it.
_THINK_BLOCK: Final = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)

# Ollama releases before think/no-think support reject the field outright. Drop
# it once and stay dropped, the same way the Anthropic path handles a rejected
# beta.
_send_think = True


def _url(path: str) -> str:
    return f"{config.ollama_base_url.rstrip('/')}{path}"


def _post(path: str, payload: dict[str, Any]) -> dict[str, Any]:
    """One JSON round-trip to Ollama, with every failure mapped to a ScoringError."""
    request = urllib.request.Request(
        _url(path),
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=config.ollama_timeout_seconds) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as err:
        detail = _http_error_detail(err)
        if err.code == 404 or "not found" in detail.lower():
            raise ScoringError(
                f"Ollama does not have model {config.ollama_model!r}. "
                f"Run: ollama pull {config.ollama_model}",
                "MODEL_NOT_FOUND",
            ) from None
        raise ScoringError(
            f"Ollama returned HTTP {err.code}: {detail[:300]}", "PROVIDER_UNAVAILABLE"
        ) from None
    except TimeoutError as err:
        raise ScoringError(
            f"Ollama did not answer within {config.ollama_timeout_seconds}s. A long transcript on "
            "a small machine can exceed this; raise OLLAMA_TIMEOUT_SECONDS or shorten the upload.",
            "PROVIDER_UNAVAILABLE",
        ) from err
    # URLError covers the usual refused/DNS cases; the bare OSError arm catches a
    # socket that dies mid-read, which would otherwise surface as a traceback in
    # the uploads row instead of an explanation.
    except (urllib.error.URLError, OSError) as err:
        reason = getattr(err, "reason", err)
        raise ScoringError(
            f"Cannot reach Ollama at {config.ollama_base_url} ({reason}). Check that Ollama is "
            "running on the host, and that OLLAMA_BASE_URL points at it "
            "(host.docker.internal from inside Docker, localhost otherwise).",
            "PROVIDER_UNAVAILABLE",
        ) from None
    except ValueError as err:
        raise ScoringError(f"Ollama returned a non-JSON response: {err}", "BAD_OUTPUT") from None


def _http_error_detail(err: urllib.error.HTTPError) -> str:
    """The `error` field from Ollama's body, or the raw body, or the status text."""
    try:
        body = err.read().decode("utf-8", errors="replace")
    except Exception:
        return str(err.reason)
    try:
        parsed = json.loads(body)
    except ValueError:
        return body.strip()
    if isinstance(parsed, dict) and isinstance(parsed.get("error"), str):
        return parsed["error"]
    return body.strip()


def _is_think_rejection(err: ScoringError) -> bool:
    return "think" in err.message.lower() and err.code in ("PROVIDER_UNAVAILABLE", "BAD_OUTPUT")


def _content_of(response: dict[str, Any]) -> str:
    message = response.get("message") or {}
    content = message.get("content") or ""
    if not isinstance(content, str):
        raise ScoringError("Ollama response had no text content.", "BAD_OUTPUT")
    return _THINK_BLOCK.sub("", content).strip()


def _usage_of(response: dict[str, Any]) -> dict[str, int | None]:
    return {
        "input_tokens": response.get("prompt_eval_count"),
        "output_tokens": response.get("eval_count"),
    }


def list_models() -> list[str]:
    """Model names Ollama currently has pulled. Used by the connectivity check."""
    request = urllib.request.Request(_url("/api/tags"), method="GET")
    timeout = min(config.ollama_timeout_seconds, 30)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            body = json.loads(response.read().decode("utf-8"))
    except TimeoutError as err:
        raise ScoringError(
            f"Ollama did not answer /api/tags within {timeout}s at {config.ollama_base_url}.",
            "PROVIDER_UNAVAILABLE",
        ) from err
    except (urllib.error.URLError, OSError) as err:
        raise ScoringError(
            f"Cannot reach Ollama at {config.ollama_base_url} ({getattr(err, 'reason', err)}).",
            "PROVIDER_UNAVAILABLE",
        ) from None
    except ValueError as err:
        raise ScoringError(f"Ollama /api/tags returned non-JSON: {err}", "BAD_OUTPUT") from None
    models = body.get("models") or []
    return [m.get("name", "") for m in models if isinstance(m, dict)]


class OllamaProvider:
    """Structured scoring calls against a model on the local host."""

    name = "ollama"
    local = True

    def __init__(self) -> None:
        self.model = config.ollama_model

    @property
    def char_budget(self) -> int:
        """Prompt characters that fit the configured context window.

        Ollama silently drops whatever runs past `num_ctx`, so the guard has to
        live here: a quietly truncated transcript would score the wrong session.
        """
        usable_tokens = max(config.ollama_num_ctx - OUTPUT_TOKEN_RESERVE, 1024)
        return int(usable_tokens * CHARS_PER_TOKEN)

    def generate_structured(
        self, *, system: str, user: str, schema: JsonSchema, stage: StageName
    ) -> ProviderResult:
        assert_fits(
            label=f'Stage "{stage}" input',
            text=system + user,
            budget=self.char_budget,
            remedy=(
                f"Either raise OLLAMA_NUM_CTX (currently {config.ollama_num_ctx}, and a larger "
                "window costs memory on the host), or re-run the collector with a narrower "
                "--since window or fewer --max-sessions."
            ),
        )

        messages = [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ]
        response = self._chat(messages, schema)
        output, response = self._validated(response, schema, messages, stage)

        return ProviderResult(
            output=output,
            usage=_usage_of(response),
            model=response.get("model") or self.model,
        )

    def _validated(
        self,
        response: dict[str, Any],
        schema: JsonSchema,
        messages: list[dict[str, str]],
        stage: StageName,
    ) -> tuple[Any, dict[str, Any]]:
        """Parse and schema-check, allowing exactly one corrective retry."""
        text = _content_of(response)
        try:
            output = parse_json_object(text)
            validate(output, schema)
            return output, response
        except (ScoringError, SchemaError) as first_error:
            reason = _reason(first_error)

        log.warning(
            "stage=%s provider=ollama model=%s result=validation_failed reason=%s retry=1",
            stage,
            self.model,
            reason,
        )
        # Exactly one corrective attempt. A model that cannot produce the shape
        # twice will not produce it on the tenth try, and an upload stuck in a
        # retry loop is worse than one marked failed.
        retried = self._chat(messages + _correction(text, reason), schema)
        text = _content_of(retried)
        try:
            output = parse_json_object(text)
            validate(output, schema)
        except (ScoringError, SchemaError) as second_error:
            raise ScoringError(
                f'Stage "{stage}" output from {self.model} did not match the required schema '
                f"after one corrective retry: {_reason(second_error)}",
                "BAD_OUTPUT",
            ) from None
        return output, retried

    def _chat(self, messages: list[dict[str, str]], schema: JsonSchema) -> dict[str, Any]:
        global _send_think

        payload: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            # Scoring is a single structured answer; there is nothing to stream to.
            "stream": False,
            # Constrain generation to the same schema Anthropic enforces server-side.
            "format": schema,
            "options": {
                # Scores must not move between runs of the same transcript.
                "temperature": 0,
                "num_ctx": config.ollama_num_ctx,
                "num_predict": OUTPUT_TOKEN_RESERVE,
            },
        }
        if _send_think:
            payload["think"] = config.ollama_thinking

        try:
            return _post("/api/chat", payload)
        except ScoringError as err:
            if not _send_think or not _is_think_rejection(err):
                raise
            # This build of Ollama predates the think field; carry on without it.
            log.info("ollama rejected the 'think' field; sending requests without it.")
            _send_think = False
            payload.pop("think", None)
            return _post("/api/chat", payload)


def _reason(err: Exception) -> str:
    """A short, loggable reason. Never the model's full response."""
    message = getattr(err, "message", None) or str(err)
    return message[:200]


def _correction(previous: str, reason: str) -> list[dict[str, str]]:
    """The one retry turn: what came back, what was wrong, what to return."""
    return [
        {"role": "assistant", "content": previous[:4000]},
        {
            "role": "user",
            "content": (
                "That response did not match the required JSON schema.\n"
                f"Problem: {reason}\n\n"
                "Return the corrected result as a single JSON object matching the schema "
                "exactly. No prose, no markdown fences, no explanation, no reasoning — the "
                "JSON object only. Keep the same findings and the same evidence quotes; fix "
                "only the structure."
            ),
        },
    ]
