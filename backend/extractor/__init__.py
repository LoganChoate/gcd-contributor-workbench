"""Pluggable barcode, local OCR, and VLM extraction pipeline (Worker 5)."""

from __future__ import annotations

from backend.extractor.barcode import (
    BarcodeDecodeResult,
    decode_barcodes_from_images,
    extract_barcodes_from_text,
)
from backend.extractor.errors import (
    ExtractionParseError,
    ExtractorError,
    InvalidImageError,
    ProviderAuthError,
    ProviderUnavailableError,
)
from backend.extractor.indicia_parser import (
    IndiciaParseResult,
    parse_indicia_and_credits,
)
from backend.extractor.pipeline import extract_from_images, get_extractor_status
from backend.extractor.providers import (
    BaseExtractorProvider,
    GeminiVisionProvider,
    LocalOcrProvider,
    NoOpProvider,
    OllamaVisionProvider,
    ProviderExtractionOutput,
    build_provider,
)
from backend.extractor.security import (
    DEFAULT_MAX_IMAGE_BYTES,
    ExtractorConfig,
    ValidatedImage,
    load_extractor_config,
    redact_secret,
    validate_image_upload,
    validate_ollama_base_url,
)

__all__ = [
    "BarcodeDecodeResult",
    "BaseExtractorProvider",
    "DEFAULT_MAX_IMAGE_BYTES",
    "ExtractionParseError",
    "ExtractorConfig",
    "ExtractorError",
    "GeminiVisionProvider",
    "IndiciaParseResult",
    "InvalidImageError",
    "LocalOcrProvider",
    "NoOpProvider",
    "OllamaVisionProvider",
    "ProviderAuthError",
    "ProviderExtractionOutput",
    "ProviderUnavailableError",
    "ValidatedImage",
    "build_provider",
    "decode_barcodes_from_images",
    "extract_barcodes_from_text",
    "extract_from_images",
    "get_extractor_status",
    "load_extractor_config",
    "parse_indicia_and_credits",
    "redact_secret",
    "validate_image_upload",
    "validate_ollama_base_url",
]
