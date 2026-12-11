"""Upload validation, SSRF protection, and redacted configuration loading."""

from __future__ import annotations

import ipaddress
import os
import re
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Literal
from urllib.parse import quote, urlsplit

from backend.extractor.errors import InvalidImageError, ProviderUnavailableError
from shared.schemas.models import ExtractorProvider

DEFAULT_MAX_IMAGE_BYTES = 15 * 1024 * 1024  # 15 MB
DEFAULT_OLLAMA_BASE_URL = "http://localhost:11434"
DEFAULT_OLLAMA_VISION_MODEL = "qwen2.5vl"
DEFAULT_GEMINI_MODEL = "gemini-3.5-flash-lite"
DEFAULT_REQUEST_TIMEOUT_SECONDS = 60.0

ALLOWED_IMAGE_FORMATS: frozenset[str] = frozenset({"jpeg", "png", "webp"})
ALLOWED_IMAGE_EXTENSIONS: frozenset[str] = frozenset({".jpg", ".jpeg", ".png", ".webp"})
FORMAT_TO_MIME: dict[str, str] = {
    "jpeg": "image/jpeg",
    "png": "image/png",
    "webp": "image/webp",
}
ALLOWED_MIME_TYPES: frozenset[str] = frozenset(
    {"image/jpeg", "image/jpg", "image/png", "image/webp"}
)

_BLOCKED_METADATA_HOSTS: frozenset[str] = frozenset(
    {
        "169.254.169.254",
        "169.254.170.2",
        "metadata.google.internal",
        "metadata",
        "0.0.0.0",
    }
)
_WINDOWS_DRIVE_RE = re.compile(r"^[A-Za-z]:")
_CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]")
_GOOGLE_KEY_PATTERN = re.compile(r"AIza[0-9A-Za-z_\-]{12,}")


@dataclass(frozen=True)
class ValidatedImage:
    """Represents a validated comic scan/photo upload."""

    filename: str
    data: bytes
    image_format: Literal["jpeg", "png", "webp"]
    mime_type: str
    size_bytes: int


def redact_secret(text: str, *secrets: str | None) -> str:
    """Scrub explicit secrets and known Google API key patterns from text."""
    if not text:
        return text
    sanitized = text
    for secret in secrets:
        if not secret:
            continue
        sanitized = sanitized.replace(secret, "[REDACTED]")
        encoded = quote(secret, safe="")
        if encoded and encoded != secret:
            sanitized = sanitized.replace(encoded, "[REDACTED]")
    return _GOOGLE_KEY_PATTERN.sub("[REDACTED]", sanitized)


def validate_filename(filename: str) -> str:
    """Validate an uploaded image filename against path traversal and unsafe characters."""
    if not isinstance(filename, str):
        raise InvalidImageError("Image filename must be a string.")
    cleaned = filename.strip()
    if not cleaned:
        raise InvalidImageError("Image filename must not be empty.")
    if _CONTROL_CHARS_RE.search(cleaned):
        raise InvalidImageError("Image filename contains invalid control characters.")
    if _WINDOWS_DRIVE_RE.match(cleaned) or cleaned.startswith(("/", "\\", "~")):
        raise InvalidImageError("Absolute paths are not allowed in image filenames.")
    if "/" in cleaned or "\\" in cleaned:
        raise InvalidImageError("Directory separators are not allowed in image filenames.")

    # Extra defense against path components even after separator check.
    for path_cls in (PurePosixPath, PureWindowsPath):
        parts = path_cls(cleaned).parts
        if any(part in ("..", ".", "") for part in parts) or len(parts) != 1:
            raise InvalidImageError("Path traversal segments are not allowed in image filenames.")

    suffix = Path(cleaned).suffix.lower()
    if suffix and suffix not in ALLOWED_IMAGE_EXTENSIONS:
        raise InvalidImageError(
            f"Unsupported image file extension '{suffix}'; expected JPEG, PNG, or WEBP."
        )
    return cleaned


def detect_image_format(data: bytes) -> Literal["jpeg", "png", "webp"]:
    """Inspect magic bytes to verify the image is JPEG, PNG, or WEBP."""
    if len(data) >= 3 and data[:3] == b"\xff\xd8\xff":
        return "jpeg"
    if len(data) >= 8 and data[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    raise InvalidImageError(
        "Invalid or unsupported image magic header; expected JPEG, PNG, or WEBP."
    )


def validate_image_upload(
    filename: str,
    data: bytes,
    *,
    max_bytes: int = DEFAULT_MAX_IMAGE_BYTES,
    declared_mime: str | None = None,
) -> ValidatedImage:
    """Validate filename, byte size, declared MIME type, and magic header for an upload."""
    safe_name = validate_filename(filename)
    if not isinstance(data, (bytes, bytearray)):
        raise InvalidImageError("Image payload must be bytes.")
    raw = bytes(data)
    if not raw:
        raise InvalidImageError(f"Image '{safe_name}' is empty.")
    if len(raw) > max_bytes:
        raise InvalidImageError(
            f"Image '{safe_name}' exceeds maximum allowed size of {max_bytes} bytes."
        )

    image_format = detect_image_format(raw)
    canonical_mime = FORMAT_TO_MIME[image_format]

    if declared_mime is not None:
        normalized_mime = declared_mime.split(";", 1)[0].strip().lower()
        if normalized_mime not in ALLOWED_MIME_TYPES:
            raise InvalidImageError(f"Unsupported MIME type '{normalized_mime}'.")
        expected_aliases = {"image/jpeg", "image/jpg"} if image_format == "jpeg" else {canonical_mime}
        if normalized_mime not in expected_aliases:
            raise InvalidImageError(
                f"Declared MIME type '{normalized_mime}' does not match '{canonical_mime}' magic header."
            )

    return ValidatedImage(
        filename=safe_name,
        data=raw,
        image_format=image_format,
        mime_type=canonical_mime,
        size_bytes=len(raw),
    )


def validate_images_batch(
    images: list[tuple[str, bytes]],
    *,
    max_bytes: int = DEFAULT_MAX_IMAGE_BYTES,
) -> list[ValidatedImage]:
    """Validate a non-empty list of (filename, bytes) image uploads."""
    if not images:
        raise InvalidImageError("At least one image must be provided for extraction.")
    return [validate_image_upload(name, payload, max_bytes=max_bytes) for name, payload in images]


def validate_ollama_base_url(raw_url: str) -> str:
    """Validate OLLAMA_BASE_URL against SSRF schemes and unsafe hosts."""
    if not isinstance(raw_url, str) or not raw_url.strip():
        raise ProviderUnavailableError("OLLAMA_BASE_URL must be a non-empty http/https URL.")
    candidate = raw_url.strip()
    if _CONTROL_CHARS_RE.search(candidate) or any(ch.isspace() for ch in candidate):
        raise ProviderUnavailableError("OLLAMA_BASE_URL contains invalid whitespace or control characters.")

    parsed = urlsplit(candidate)
    if parsed.scheme.lower() not in {"http", "https"}:
        raise ProviderUnavailableError(
            f"Unsupported OLLAMA_BASE_URL scheme '{parsed.scheme}'; only http and https are allowed."
        )
    if not parsed.netloc or not parsed.hostname:
        raise ProviderUnavailableError("OLLAMA_BASE_URL must include a valid host.")
    if parsed.username is not None or parsed.password is not None:
        raise ProviderUnavailableError("OLLAMA_BASE_URL must not contain embedded credentials.")
    if parsed.query or parsed.fragment:
        raise ProviderUnavailableError("OLLAMA_BASE_URL must not contain query parameters or fragments.")

    host = parsed.hostname.lower().rstrip(".")
    if host in _BLOCKED_METADATA_HOSTS:
        raise ProviderUnavailableError(f"Blocked unsafe OLLAMA_BASE_URL host '{host}'.")

    try:
        ip_obj = ipaddress.ip_address(host)
    except ValueError:
        ip_obj = None

    if ip_obj is not None and (ip_obj.is_link_local or ip_obj.is_multicast or ip_obj.is_unspecified):
        raise ProviderUnavailableError(f"Blocked unsafe OLLAMA_BASE_URL address '{host}'.")

    # Validate port range if explicitly given.
    try:
        _ = parsed.port
    except ValueError as exc:
        raise ProviderUnavailableError("OLLAMA_BASE_URL contains an invalid port.") from exc

    return candidate.rstrip("/")


@dataclass(frozen=True)
class ExtractorConfig:
    """Extractor runtime configuration loaded exclusively from environment variables."""

    provider: ExtractorProvider = ExtractorProvider.LOCAL_OCR
    ollama_base_url: str = DEFAULT_OLLAMA_BASE_URL
    ollama_vision_model: str = DEFAULT_OLLAMA_VISION_MODEL
    gemini_api_key: str = field(default="", repr=False)
    gemini_model: str = DEFAULT_GEMINI_MODEL
    max_image_bytes: int = DEFAULT_MAX_IMAGE_BYTES
    request_timeout_seconds: float = DEFAULT_REQUEST_TIMEOUT_SECONDS

    def to_safe_dict(self) -> dict[str, object]:
        """Return a JSON-safe representation with sensitive credentials redacted."""
        return {
            "provider": self.provider.value,
            "ollama_base_url": self.ollama_base_url,
            "ollama_vision_model": self.ollama_vision_model,
            "gemini_api_key": "[REDACTED]" if self.gemini_api_key else "",
            "gemini_model": self.gemini_model,
            "max_image_bytes": self.max_image_bytes,
            "request_timeout_seconds": self.request_timeout_seconds,
        }

    def __repr__(self) -> str:
        safe = self.to_safe_dict()
        return (
            "ExtractorConfig("
            f"provider={safe['provider']!r}, "
            f"ollama_base_url={safe['ollama_base_url']!r}, "
            f"ollama_vision_model={safe['ollama_vision_model']!r}, "
            f"gemini_api_key={safe['gemini_api_key']!r}, "
            f"gemini_model={safe['gemini_model']!r}, "
            f"max_image_bytes={safe['max_image_bytes']!r}, "
            f"request_timeout_seconds={safe['request_timeout_seconds']!r})"
        )

    def __str__(self) -> str:
        return self.__repr__()


def load_extractor_config() -> ExtractorConfig:
    """Load extractor configuration strictly from environment variables."""
    raw_provider = (os.getenv("EXTRACTOR_PROVIDER") or ExtractorProvider.LOCAL_OCR.value).strip().lower()
    try:
        provider = ExtractorProvider(raw_provider)
    except ValueError as exc:
        raise ProviderUnavailableError(
            f"Unknown EXTRACTOR_PROVIDER '{raw_provider}'; expected one of "
            f"{', '.join(item.value for item in ExtractorProvider)}."
        ) from exc

    raw_ollama_url = os.getenv("OLLAMA_BASE_URL") or DEFAULT_OLLAMA_BASE_URL
    ollama_base_url = validate_ollama_base_url(raw_ollama_url)

    ollama_vision_model = (os.getenv("OLLAMA_VISION_MODEL") or DEFAULT_OLLAMA_VISION_MODEL).strip()
    if not ollama_vision_model:
        ollama_vision_model = DEFAULT_OLLAMA_VISION_MODEL

    gemini_api_key = (os.getenv("GEMINI_API_KEY") or "").strip()
    gemini_model = (os.getenv("GEMINI_MODEL") or DEFAULT_GEMINI_MODEL).strip() or DEFAULT_GEMINI_MODEL

    return ExtractorConfig(
        provider=provider,
        ollama_base_url=ollama_base_url,
        ollama_vision_model=ollama_vision_model,
        gemini_api_key=gemini_api_key,
        gemini_model=gemini_model,
    )
