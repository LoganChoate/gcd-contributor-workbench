"""Core configuration and structured error handling for the GCD Contributor Workbench."""

from backend.core.config import Settings, get_settings, resolve_safe_path
from backend.core.errors import (
    BadRequestError,
    ConfigurationError,
    NotFoundError,
    PathTraversalError,
    ServiceUnavailableError,
    WorkbenchError,
    register_exception_handlers,
)

__all__ = [
    "BadRequestError",
    "ConfigurationError",
    "NotFoundError",
    "PathTraversalError",
    "ServiceUnavailableError",
    "Settings",
    "WorkbenchError",
    "get_settings",
    "register_exception_handlers",
    "resolve_safe_path",
]
