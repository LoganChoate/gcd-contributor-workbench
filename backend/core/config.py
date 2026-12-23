"""Centralized configuration and strict credential/path isolation."""

from __future__ import annotations

import os
from dataclasses import dataclass, field, fields
from functools import lru_cache
from pathlib import Path
from typing import Any, Sequence

from backend.core.errors import PathTraversalError

REDACTED_VALUE = "***REDACTED***"
_SENSITIVE_MARKERS = ("key", "token", "secret", "password")


def _parse_bool(value: str | None, default: bool = False) -> bool:
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _parse_int(value: str | None, default: int) -> int:
    if value is None or not value.strip():
        return default
    return int(value.strip())


def _parse_origins(value: str | None) -> tuple[str, ...]:
    if not value or not value.strip():
        return (
            "http://localhost:5173",
            "http://127.0.0.1:5173",
            "http://localhost:4173",
        )
    parts = [item.strip() for item in value.split(",") if item.strip()]
    return tuple(parts) if parts else ("http://localhost:5173",)


def _parse_dotenv_file(env_path: Path) -> dict[str, str]:
    """Parse key=value pairs from a local .env file without mutating os.environ."""
    if not env_path.is_file():
        return {}
    parsed: dict[str, str] = {}
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in {'"', "'"}:
            val = val[1:-1]
        if key:
            parsed[key] = val
    return parsed


def resolve_safe_path(
    user_path: str | Path,
    allowed_base_dirs: Sequence[Path],
) -> Path:
    """Resolve user_path and ensure it stays within one of allowed_base_dirs."""
    raw = str(user_path)
    if not raw or "\x00" in raw:
        raise PathTraversalError("Invalid or empty path.")

    candidate = Path(raw)
    if not candidate.is_absolute():
        # Anchor relative paths to the first allowed base directory if not already
        # relative to current working directory.
        resolved = candidate.resolve()
    else:
        resolved = candidate.resolve()

    for base_dir in allowed_base_dirs:
        resolved_base = base_dir.resolve()
        if resolved == resolved_base or resolved.is_relative_to(resolved_base):
            return resolved

    raise PathTraversalError("Access outside allowed data directories is forbidden.")


def _is_sensitive_field(field_name: str) -> bool:
    lowered = field_name.lower()
    return any(marker in lowered for marker in _SENSITIVE_MARKERS)


@dataclass(frozen=True)
class Settings:
    """Application settings loaded from environment variables and optional .env."""

    app_env: str = "development"
    app_host: str = "0.0.0.0"
    app_port: int = 8000
    data_dir: Path = Path("./data")
    gcd_sqlite_path: Path = Path("./data/gcd.db")
    workbench_db_path: Path = Path("./data/workbench.db")
    gcd_dump_watch_dir: Path = Path("./data/dumps")
    user_uploads_dir: Path = Path("./data/uploads")
    extractor_provider: str = "local_ocr"
    ollama_base_url: str = "http://localhost:11434"
    ollama_vision_model: str = "qwen2.5vl"
    gemini_api_key: str = field(default="", repr=False)
    gemini_model: str = "gemini-3.5-flash"
    gcd_sync_enabled: bool = False
    admin_api_token: str = field(default="", repr=False)
    max_dump_upload_mb: int = 8192
    rate_limit_enabled: bool = True
    rate_limit_extract_per_min: int = 20
    rate_limit_harvester_per_min: int = 30
    rate_limit_upload_per_min: int = 20
    trust_proxy_headers: bool = False
    allowed_origins: tuple[str, ...] = (
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "http://localhost:4173",
    )

    @classmethod
    def from_env(cls, env_file: Path | str | None = None) -> Settings:
        """Load settings from os.environ, falling back to an optional .env file."""
        dotenv_values: dict[str, str] = {}
        if env_file is not None:
            dotenv_values = _parse_dotenv_file(Path(env_file))
        else:
            default_env = Path(".env")
            if default_env.is_file():
                dotenv_values = _parse_dotenv_file(default_env)

        def get_var(name: str, default: str | None = None) -> str | None:
            if name in os.environ:
                return os.environ[name]
            if name in dotenv_values:
                return dotenv_values[name]
            return default

        return cls(
            app_env=get_var("APP_ENV", "development") or "development",
            app_host=get_var("APP_HOST", "0.0.0.0") or "0.0.0.0",
            app_port=_parse_int(get_var("APP_PORT"), 8000),
            data_dir=Path(get_var("DATA_DIR", "./data") or "./data"),
            gcd_sqlite_path=Path(get_var("GCD_SQLITE_PATH", "./data/gcd.db") or "./data/gcd.db"),
            workbench_db_path=Path(
                get_var("WORKBENCH_DB_PATH", "./data/workbench.db") or "./data/workbench.db"
            ),
            gcd_dump_watch_dir=Path(
                get_var("GCD_DUMP_WATCH_DIR", "./data/dumps") or "./data/dumps"
            ),
            user_uploads_dir=Path(
                get_var("USER_UPLOADS_DIR", "./data/uploads") or "./data/uploads"
            ),
            extractor_provider=get_var("EXTRACTOR_PROVIDER", "local_ocr") or "local_ocr",
            ollama_base_url=get_var("OLLAMA_BASE_URL", "http://localhost:11434")
            or "http://localhost:11434",
            ollama_vision_model=get_var("OLLAMA_VISION_MODEL", "qwen2.5vl") or "qwen2.5vl",
            gemini_api_key=get_var("GEMINI_API_KEY", "") or "",
            gemini_model=get_var("GEMINI_MODEL", "gemini-3.5-flash")
            or "gemini-3.5-flash",
            gcd_sync_enabled=_parse_bool(get_var("GCD_SYNC_ENABLED"), False),
            admin_api_token=(get_var("ADMIN_API_TOKEN", "") or "").strip(),
            max_dump_upload_mb=max(1, _parse_int(get_var("MAX_DUMP_UPLOAD_MB"), 8192)),
            rate_limit_enabled=_parse_bool(get_var("RATE_LIMIT_ENABLED"), True),
            rate_limit_extract_per_min=max(
                1, _parse_int(get_var("RATE_LIMIT_EXTRACT_PER_MIN"), 20)
            ),
            rate_limit_harvester_per_min=max(
                1, _parse_int(get_var("RATE_LIMIT_HARVESTER_PER_MIN"), 30)
            ),
            rate_limit_upload_per_min=max(
                1, _parse_int(get_var("RATE_LIMIT_UPLOAD_PER_MIN"), 20)
            ),
            trust_proxy_headers=_parse_bool(get_var("TRUST_PROXY_HEADERS"), False),
            allowed_origins=_parse_origins(get_var("ALLOWED_ORIGINS")),
        )

    def to_safe_dict(self) -> dict[str, Any]:
        """Return a dictionary representation with sensitive credentials redacted."""
        safe: dict[str, Any] = {}
        for f in fields(self):
            val = getattr(self, f.name)
            if _is_sensitive_field(f.name):
                safe[f.name] = REDACTED_VALUE if val else ""
            elif isinstance(val, Path):
                safe[f.name] = str(val)
            elif isinstance(val, tuple):
                safe[f.name] = list(val)
            else:
                safe[f.name] = val
        return safe

    def validate_dump_path(self, user_path: str | Path) -> Path:
        """Validate a user-supplied dump path against allowed dump/data directories."""
        return resolve_safe_path(
            user_path,
            [self.gcd_dump_watch_dir, self.data_dir, self.gcd_sqlite_path.parent],
        )

    def validate_upload_path(self, user_path: str | Path) -> Path:
        """Validate a user-supplied upload path against the uploads directory."""
        return resolve_safe_path(user_path, [self.user_uploads_dir])

    def resolve_effective_dump_path(self) -> Path:
        """Return configured gcd_sqlite_path, or newest *.db in gcd_dump_watch_dir."""
        if self.gcd_sqlite_path.is_file():
            return self.gcd_sqlite_path
        if self.gcd_dump_watch_dir.is_dir():
            candidates = [
                p
                for p in self.gcd_dump_watch_dir.glob("*.db")
                if p.is_file()
            ]
            if candidates:
                newest = max(
                    candidates,
                    key=lambda p: (p.stat().st_mtime, p.name),
                )
                return resolve_safe_path(newest, [self.gcd_dump_watch_dir])
        return self.gcd_sqlite_path

    def __repr__(self) -> str:
        items = ", ".join(f"{k}={v!r}" for k, v in self.to_safe_dict().items())
        return f"Settings({items})"

    def __str__(self) -> str:
        return self.__repr__()


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached application settings."""
    return Settings.from_env()
