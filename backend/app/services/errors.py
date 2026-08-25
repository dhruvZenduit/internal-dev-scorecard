"""
The scoring failure type, shared by the pipeline and every LLM provider.

It lives in its own module so a provider can raise it without importing
`scoring`, which imports the providers — the cycle that would otherwise force
either a duplicated error type or a late import in a hot path.
"""

from __future__ import annotations

from typing import Literal

ScoringErrorCode = Literal[
    "NO_API_KEY",
    "INPUT_TOO_LARGE",
    "REFUSAL",
    "BAD_OUTPUT",
    "PROVIDER_UNAVAILABLE",
    "MODEL_NOT_FOUND",
    "BAD_CONFIG",
]


class ScoringError(Exception):
    """Raised for conditions the operator can act on, carrying a stable code."""

    def __init__(self, message: str, code: ScoringErrorCode) -> None:
        super().__init__(message)
        self.message = message
        self.code = code
