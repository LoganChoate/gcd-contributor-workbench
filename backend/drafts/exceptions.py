"""Modular exceptions for saved IssueDraft persistence in workbench.db."""

from __future__ import annotations

from typing import Any


class DraftError(Exception):
    """Base exception for saved draft validation and SQLite persistence errors."""

    def __init__(
        self,
        message: str,
        *,
        code: str = "DRAFT_ERROR",
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.code = code
        self.details = details or {}


class DraftNotFoundError(DraftError):
    """Raised when a requested draft_id does not exist in workbench.db."""

    def __init__(
        self,
        message: str,
        *,
        code: str = "DRAFT_NOT_FOUND",
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message, code=code, details=details)
