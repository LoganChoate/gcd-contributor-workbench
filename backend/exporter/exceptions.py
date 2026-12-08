"""Structured exceptions for the GCD TSV exporter and importer."""

from __future__ import annotations


class _BaseTsvError(Exception):
    """Base exception for TSV export/import errors with structured metadata."""

    def __init__(
        self,
        message: str,
        *,
        code: str,
        field_path: str | None = None,
        row_number: int | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.code = code
        self.field_path = field_path
        self.row_number = row_number

    def to_dict(self) -> dict[str, str | int | None]:
        """Return a safe, structured error dictionary without system paths."""
        return {
            "code": self.code,
            "message": self.message,
            "field_path": self.field_path,
            "row_number": self.row_number,
        }


class TsvExportError(_BaseTsvError):
    """Raised when an IssueDraft cannot be serialized to a valid GCD TSV bundle."""

    def __init__(
        self,
        message: str,
        *,
        code: str = "TSV_EXPORT_ERROR",
        field_path: str | None = None,
        row_number: int | None = None,
    ) -> None:
        super().__init__(message, code=code, field_path=field_path, row_number=row_number)


class TsvImportError(_BaseTsvError):
    """Raised when an uploaded GCD TSV payload is malformed, unsafe, or invalid."""

    def __init__(
        self,
        message: str,
        *,
        code: str = "TSV_IMPORT_ERROR",
        field_path: str | None = None,
        row_number: int | None = None,
    ) -> None:
        super().__init__(message, code=code, field_path=field_path, row_number=row_number)
