"""Exceptions for the database completeness auditor and impact scorer."""

from __future__ import annotations

from backend.gcd_db.exceptions import GcdDbError


class AuditError(GcdDbError):
    """Raised when completeness auditing, snapshot querying, or verification generation fails."""
