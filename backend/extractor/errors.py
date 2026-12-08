"""Typed exception hierarchy for the GCD extraction pipeline."""

from __future__ import annotations


class ExtractorError(Exception):
    """Base exception for all OCR, barcode, and VLM extraction errors."""


class InvalidImageError(ExtractorError):
    """Raised when an uploaded image fails filename, size, or magic-header validation."""


class ProviderUnavailableError(ExtractorError):
    """Raised when a configured extraction provider or service cannot be reached."""


class ProviderAuthError(ExtractorError):
    """Raised when a configured extraction provider fails authentication or lacks credentials."""


class ExtractionParseError(ExtractorError):
    """Raised when provider output cannot be parsed into structured GCD fields."""
