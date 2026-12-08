"""Structured exceptions for the GCD validation engine."""

from __future__ import annotations


class ValidationEngineError(Exception):
    """Raised when the validation engine receives invalid input or cannot run."""

    def __init__(
        self,
        message: str,
        *,
        field_path: str | None = None,
        code: str = "VALIDATION_ENGINE_ERROR",
    ) -> None:
        super().__init__(message)
        self.message = message
        self.field_path = field_path
        self.code = code

    def to_dict(self) -> dict[str, str | None]:
        """Return a safe, structured representation without system paths."""
        return {
            "code": self.code,
            "message": self.message,
            "field_path": self.field_path,
        }
