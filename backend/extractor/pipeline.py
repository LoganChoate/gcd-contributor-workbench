"""End-to-end comic photo extraction pipeline (validation, barcode, OCR/VLM, fallback)."""

from __future__ import annotations

from backend.extractor.barcode import decode_barcodes_from_images, extract_barcodes_from_text
from backend.extractor.errors import ProviderUnavailableError
from backend.extractor.providers import (
    BaseExtractorProvider,
    LocalOcrProvider,
    ProviderExtractionOutput,
    build_provider,
)
from backend.extractor.security import (
    ExtractorConfig,
    load_extractor_config,
    redact_secret,
    validate_images_batch,
)
from shared.schemas.models import (
    ExtractionResult,
    ExtractorProvider,
    FieldConfidence,
    IssueDraft,
)


def _dedupe_preserve_order(items: list[str], *secrets: str | None) -> list[str]:
    seen: set[str] = set()
    output: list[str] = []
    for item in items:
        cleaned = redact_secret(item, *secrets).strip()
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            output.append(cleaned)
    return output


def _merge_confidences(
    primary: list[FieldConfidence],
    secondary: list[FieldConfidence],
) -> list[FieldConfidence]:
    by_path: dict[str, FieldConfidence] = {}
    for item in primary:
        by_path[item.field_path] = item
    for item in secondary:
        existing = by_path.get(item.field_path)
        if existing is None or item.confidence > existing.confidence:
            by_path[item.field_path] = item
    return list(by_path.values())


def extract_from_images(
    images: list[tuple[str, bytes]],
    provider: ExtractorProvider | None = None,
    base_draft: IssueDraft | None = None,
    *,
    fallback_on_unavailable: bool = True,
    provider_instance: BaseExtractorProvider | None = None,
    config: ExtractorConfig | None = None,
) -> ExtractionResult:
    """Validate uploaded images, scan barcodes, run OCR/VLM extraction, and return ExtractionResult."""
    cfg = config or load_extractor_config()
    effective_provider = provider if provider is not None else cfg.provider

    validated_images = validate_images_batch(images, max_bytes=cfg.max_image_bytes)
    working_draft = base_draft.model_copy(deep=True) if base_draft is not None else IssueDraft()

    # 1. Deterministic native barcode scan (gracefully warns if zxingcpp/pyzbar/pillow absent).
    native_barcode_res = decode_barcodes_from_images(validated_images)
    if native_barcode_res.primary_barcode and not working_draft.barcode:
        working_draft.barcode = native_barcode_res.primary_barcode
    if native_barcode_res.primary_isbn and not working_draft.isbn:
        working_draft.isbn = native_barcode_res.primary_isbn

    # 2. Run configured or explicit extractor provider with graceful fallback if remote service is absent.
    impl = provider_instance or build_provider(effective_provider, cfg)
    actual_provider = impl.provider_type
    provider_warnings: list[str] = []

    try:
        provider_out: ProviderExtractionOutput = impl.extract(
            validated_images,
            base_draft=working_draft,
        )
    except ProviderUnavailableError as exc:
        if not fallback_on_unavailable or effective_provider not in (
            ExtractorProvider.OLLAMA,
            ExtractorProvider.GEMINI,
        ):
            raise
        safe_reason = redact_secret(str(exc), cfg.gemini_api_key)
        provider_warnings.append(
            f"Provider '{effective_provider.value}' unavailable ({safe_reason}); "
            "fell back to local_ocr."
        )
        fallback_impl = LocalOcrProvider()
        actual_provider = fallback_impl.provider_type
        provider_out = fallback_impl.extract(validated_images, base_draft=working_draft)

    final_draft = provider_out.draft

    # 3. Extract any barcodes/ISBNs from OCR/VLM raw texts as well.
    text_barcode_res = (
        extract_barcodes_from_text("\n".join(provider_out.raw_texts))
        if provider_out.raw_texts
        else None
    )

    detected_barcodes: list[str] = []
    for source_codes in (
        native_barcode_res.detected_barcodes,
        provider_out.detected_barcodes,
        text_barcode_res.detected_barcodes if text_barcode_res else [],
    ):
        for code in source_codes:
            if code and code not in detected_barcodes:
                detected_barcodes.append(code)

    if not final_draft.barcode and text_barcode_res and text_barcode_res.primary_barcode:
        final_draft.barcode = text_barcode_res.primary_barcode
    if not final_draft.isbn and text_barcode_res and text_barcode_res.primary_isbn:
        final_draft.isbn = text_barcode_res.primary_isbn

    extra_barcode_confs = text_barcode_res.confidences if text_barcode_res else []
    merged_confidences = _merge_confidences(
        native_barcode_res.confidences + extra_barcode_confs,
        provider_out.confidences,
    )

    all_warnings = _dedupe_preserve_order(
        native_barcode_res.warnings + provider_warnings + provider_out.warnings,
        cfg.gemini_api_key,
    )

    return ExtractionResult(
        provider=actual_provider,
        draft=final_draft,
        confidences=merged_confidences,
        detected_barcodes=detected_barcodes,
        warnings=all_warnings,
    )
