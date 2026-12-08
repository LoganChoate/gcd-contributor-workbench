"""Modular exception hierarchy for GCD SQLite dump access and schema validation."""

from __future__ import annotations

from typing import Any


class GcdDbError(Exception):
    """Base exception for GCD database operations."""

    def __init__(self, message: str, *, details: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.details = details or {}


class DumpNotFoundError(GcdDbError):
    """Raised when a GCD SQLite dump, workbench DB, or requested entity does not exist."""


class SchemaCompatibilityError(GcdDbError):
    """Raised when a GCD SQLite dump is missing required tables or key columns."""

    def __init__(self, message: str, *, report: dict[str, Any] | None = None) -> None:
        super().__init__(message, details=report or {})
        self.report = report or {}
