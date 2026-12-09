"""Modular exception hierarchy for user collection ingestion and GCD parity matching."""

from __future__ import annotations

from typing import Any


class CollectionError(Exception):
    """Base exception for collection parsing, storage, and parity operations."""

    def __init__(self, message: str, *, details: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.details = details or {}


class CollectionParseError(CollectionError):
    """Raised when an uploaded CSV, TSV, XML, or TXT collection cannot be parsed safely."""


class CollectionNotFoundError(CollectionError):
    """Raised when a requested collection_id or item_id does not exist or has expired."""


class UnsupportedFormatError(CollectionError):
    """Raised when an uploaded collection file has an unsupported extension or format."""


class CollectionTooLargeError(CollectionError):
    """Raised when an uploaded collection exceeds the 15 MB size cap."""
