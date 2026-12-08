"""Modular error hierarchy and FastAPI exception handlers.

All API errors return a uniform JSON envelope:
    {"error": {"code": "...", "message": "...", "details": ...}}

Internal stack traces, filesystem paths, and environment secrets are never exposed.
"""

from __future__ import annotations

import logging
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

logger = logging.getLogger("gcd_workbench.errors")


class WorkbenchError(Exception):
    """Base application error rendered as structured JSON by FastAPI."""

    def __init__(
        self,
        status_code: int,
        code: str,
        message: str,
        details: Any = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.details = details

    def to_payload(self) -> dict[str, Any]:
        return {
            "error": {
                "code": self.code,
                "message": self.message,
                "details": self.details,
            }
        }


class BadRequestError(WorkbenchError):
    """Raised when a client request is malformed or semantically invalid."""

    def __init__(
        self,
        message: str,
        code: str = "BAD_REQUEST",
        details: Any = None,
    ) -> None:
        super().__init__(status_code=400, code=code, message=message, details=details)


class PathTraversalError(WorkbenchError):
    """Raised when a user-supplied path attempts to escape an allowed directory."""

    def __init__(
        self,
        message: str = "Path is outside the allowed base directory.",
        details: Any = None,
    ) -> None:
        super().__init__(
            status_code=400,
            code="INVALID_PATH",
            message=message,
            details=details,
        )


class NotFoundError(WorkbenchError):
    """Raised when a requested resource or GCD record does not exist."""

    def __init__(
        self,
        message: str = "Requested resource was not found.",
        code: str = "NOT_FOUND",
        details: Any = None,
    ) -> None:
        super().__init__(status_code=404, code=code, message=message, details=details)


class ServiceUnavailableError(WorkbenchError):
    """Raised when an optional sibling module or external service is unavailable."""

    def __init__(
        self,
        message: str,
        code: str = "SERVICE_UNAVAILABLE",
        details: Any = None,
    ) -> None:
        super().__init__(status_code=503, code=code, message=message, details=details)


class ConfigurationError(WorkbenchError):
    """Raised when server configuration is invalid."""

    def __init__(
        self,
        message: str = "Server configuration error.",
        code: str = "CONFIGURATION_ERROR",
        details: Any = None,
    ) -> None:
        super().__init__(status_code=500, code=code, message=message, details=None)


def map_domain_exception(exc: Exception) -> WorkbenchError | None:
    """Map sibling-package domain exceptions into structured WorkbenchError responses."""
    name = type(exc).__name__
    if name == "DumpNotFoundError":
        return NotFoundError(str(exc), code="DUMP_NOT_FOUND")
    if name == "ProviderAuthError":
        return WorkbenchError(
            status_code=401,
            code="PROVIDER_AUTH_ERROR",
            message="Extractor provider authentication failed.",
        )
    if name == "ProviderUnavailableError":
        return ServiceUnavailableError(str(exc), code="PROVIDER_UNAVAILABLE")
    if name == "UnicodeDecodeError":
        return BadRequestError(
            "Uploaded file must be valid UTF-8 text.",
            code="INVALID_UTF8",
        )
    if name in {
        "GcdDbError",
        "SchemaCompatibilityError",
        "AuditError",
        "ValidationEngineError",
        "TsvExportError",
        "TsvImportError",
        "InvalidImageError",
        "ExtractionParseError",
    }:
        return BadRequestError(str(exc), code=name.upper())
    return None


def register_exception_handlers(app: FastAPI) -> None:
    """Attach global exception handlers that never leak internals."""

    @app.exception_handler(WorkbenchError)
    async def _handle_workbench_error(
        _request: Request, exc: WorkbenchError
    ) -> JSONResponse:
        return JSONResponse(status_code=exc.status_code, content=exc.to_payload())

    @app.exception_handler(RequestValidationError)
    async def _handle_validation_error(
        _request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        sanitized = [
            {
                "loc": [str(part) for part in err.get("loc", ())],
                "msg": str(err.get("msg", "Invalid value")),
                "type": str(err.get("type", "value_error")),
            }
            for err in exc.errors()
        ]
        return JSONResponse(
            status_code=422,
            content={
                "error": {
                    "code": "VALIDATION_ERROR",
                    "message": "Request validation failed.",
                    "details": sanitized,
                }
            },
        )

    @app.exception_handler(HTTPException)
    async def _handle_http_exception(
        _request: Request, exc: HTTPException
    ) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content={
                "error": {
                    "code": "HTTP_ERROR",
                    "message": str(exc.detail) if exc.detail else "Request failed.",
                    "details": None,
                }
            },
        )

    @app.exception_handler(Exception)
    async def _handle_unexpected_exception(
        _request: Request, exc: Exception
    ) -> JSONResponse:
        mapped = map_domain_exception(exc)
        if mapped is not None:
            return JSONResponse(status_code=mapped.status_code, content=mapped.to_payload())
        logger.exception("Unhandled exception: %s", type(exc).__name__)
        return JSONResponse(
            status_code=500,
            content={
                "error": {
                    "code": "INTERNAL_ERROR",
                    "message": "An unexpected internal error occurred.",
                    "details": None,
                }
            },
        )
