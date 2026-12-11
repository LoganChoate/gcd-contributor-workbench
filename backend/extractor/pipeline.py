"""End-to-end comic photo extraction pipeline (validation, barcode, OCR/VLM, fallback)."""

from __future__ import annotations

import importlib
import io
import shutil
from dataclasses import replace
from pathlib import Path

from backend.extractor.barcode import decode_barcodes_from_images, extract_barcodes_from_text
from backend.extractor.errors import (
    ExtractionParseError,
    ProviderAuthError,
    ProviderUnavailableError,
)
from backend.extractor.providers import (
    BaseExtractorProvider,
    LocalOcrProvider,
    ProviderExtractionOutput,
    build_provider,
)
from backend.extractor.security import (
    ExtractorConfig,
    ValidatedImage,
    load_extractor_config,
    redact_secret,
    validate_images_batch,
)
from shared.schemas.models import (
    ExtractionResult,
    ExtractorProvider,
    ExtractorStatus,
    FieldConfidence,
    IssueDraft,
)

_EXIF_ORIENTATION_TAG = 0x0112
_DEFAULT_VLM_MAX_EDGE = 2048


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


def _can_import(module_name: str) -> bool:
    try:
        return importlib.import_module(module_name) is not None
    except ImportError:
        return False


def get_extractor_status(config: ExtractorConfig | None = None) -> ExtractorStatus:
    """Return safe, secret-free readiness diagnostics for barcode, local OCR, Ollama, and Gemini."""
    cfg = config or load_extractor_config()

    pil_ready = _can_import("PIL.Image")
    zxing_ready = pil_ready and _can_import("zxingcpp")
    pyzbar_ready = pil_ready and _can_import("pyzbar.pyzbar")

    if zxing_ready:
        barcode_backend = "zxing-cpp"
    elif pyzbar_ready:
        barcode_backend = "pyzbar"
    else:
        barcode_backend = ""

    local_ocr_ready = (
        pil_ready
        and _can_import("pytesseract")
        and shutil.which("tesseract") is not None
    )

    return ExtractorStatus(
        default_provider=cfg.provider,
        barcode_layer_ready=bool(barcode_backend),
        barcode_backend=barcode_backend,
        local_ocr_ready=local_ocr_ready,
        ollama_configured=bool(cfg.ollama_base_url.strip()),
        ollama_model=cfg.ollama_vision_model,
        gemini_server_key_configured=bool(cfg.gemini_api_key.strip()),
        gemini_model=cfg.gemini_model,
        gemini_byok_supported=True,
    )


def _prepare_images_for_vlm(
    images: list[ValidatedImage],
    max_edge: int = _DEFAULT_VLM_MAX_EDGE,
) -> list[ValidatedImage]:
    """Auto-orient EXIF rotation and downscale large images before sending to VLM providers."""
    try:
        pil_image_mod = importlib.import_module("PIL.Image")
        pil_ops_mod = importlib.import_module("PIL.ImageOps")
    except ImportError:
        return images

    prepared: list[ValidatedImage] = []
    resampling = getattr(getattr(pil_image_mod, "Resampling", pil_image_mod), "LANCZOS")

    for img in images:
        try:
            with pil_image_mod.open(io.BytesIO(img.data)) as pil_img:
                exif = pil_img.getexif() if hasattr(pil_img, "getexif") else None
                orientation = int(exif.get(_EXIF_ORIENTATION_TAG, 1)) if exif else 1
                needs_orient = orientation != 1
                working = pil_ops_mod.exif_transpose(pil_img) if needs_orient else pil_img
                width, height = working.size
                needs_resize = max(width, height) > max_edge

                if not needs_orient and not needs_resize:
                    prepared.append(img)
                    continue

                if needs_resize:
                    scale = max_edge / float(max(width, height))
                    new_size = (max(1, int(round(width * scale))), max(1, int(round(height * scale))))
                    working = working.resize(new_size, resample=resampling)

                if working.mode != "RGB":
                    working = working.convert("RGB")

                out_buf = io.BytesIO()
                working.save(out_buf, format="JPEG", quality=88, optimize=True)
                out_bytes = out_buf.getvalue()
                prepared.append(
                    ValidatedImage(
                        filename=img.filename,
                        data=out_bytes,
                        image_format="jpeg",
                        mime_type="image/jpeg",
                        size_bytes=len(out_bytes),
                    )
                )
        except Exception:
            prepared.append(img)

    return prepared


def _best_rapidfuzz_match(
    query_name: str,
    candidates: list[str],
    threshold: float = 80.0,
) -> str | None:
    cleaned_query = query_name.strip()
    if not cleaned_query or not candidates:
        return None

    lowered_query = cleaned_query.lower()
    for candidate in candidates:
        if candidate.strip().lower() == lowered_query:
            return candidate

    try:
        fuzz = importlib.import_module("rapidfuzz.fuzz")
    except ImportError:
        return None

    best_name: str | None = None
    best_score = 0.0
    for candidate in candidates:
        score = float(fuzz.token_sort_ratio(lowered_query, candidate.strip().lower()))
        if score >= threshold and score > best_score:
            best_score = score
            best_name = candidate
    return best_name


def _fetch_gcd_scoped_names(
    conn,
    tables: set[str],
    get_table_columns,
    table_name: str,
    scope_col: str,
    publisher_id: int | None,
    *,
    via_brand_group: bool = False,
) -> list[str]:
    if table_name not in tables:
        return []
    cols = set(get_table_columns(conn, table_name))
    if "name" not in cols:
        return []

    deleted_clause = "deleted = 0" if "deleted" in cols else "1 = 1"

    if publisher_id is not None and scope_col in cols:
        rows = conn.execute(
            f'SELECT DISTINCT name FROM "{table_name}" '
            f'WHERE "{scope_col}" = ? AND {deleted_clause} AND name != ""',
            (publisher_id,),
        ).fetchall()
        scoped = [str(row["name"]).strip() for row in rows if str(row["name"]).strip()]
        if scoped:
            return scoped

        if via_brand_group and "gcd_brand_group" in tables:
            bg_cols = set(get_table_columns(conn, "gcd_brand_group"))
            if "parent_id" in bg_cols and "id" in bg_cols:
                bg_deleted = "bg.deleted = 0" if "deleted" in bg_cols else "1 = 1"
                b_deleted = "b.deleted = 0" if "deleted" in cols else "1 = 1"
                rows = conn.execute(
                    f'SELECT DISTINCT b.name FROM "{table_name}" b '
                    'JOIN gcd_brand_group bg ON b.group_id = bg.id '
                    f'WHERE bg.parent_id = ? AND {bg_deleted} AND {b_deleted} AND b.name != ""',
                    (publisher_id,),
                ).fetchall()
                bg_scoped = [str(row["name"]).strip() for row in rows if str(row["name"]).strip()]
                if bg_scoped:
                    return bg_scoped

    rows = conn.execute(
        f'SELECT DISTINCT name FROM "{table_name}" WHERE {deleted_clause} AND name != ""'
    ).fetchall()
    return [str(row["name"]).strip() for row in rows if str(row["name"]).strip()]


def _snap_indicia_and_brand_to_gcd(
    draft: IssueDraft,
    gcd_dump_path: Path | str | None,
    confidences: list[FieldConfidence],
) -> list[str]:
    """Snap extracted indicia_publisher and brand to canonical GCD SQLite names read-only."""
    if gcd_dump_path is None:
        return []
    if not draft.indicia_publisher.strip() and not draft.brand.strip():
        return []

    dump_path = Path(gcd_dump_path)
    if not dump_path.is_file():
        return []

    try:
        conn_mod = importlib.import_module("backend.gcd_db.connection")
        open_gcd_readonly = conn_mod.open_gcd_readonly
        list_tables = conn_mod.list_tables
        get_table_columns = conn_mod.get_table_columns
    except ImportError:
        return []

    notes: list[str] = []
    try:
        conn = open_gcd_readonly(dump_path)
    except Exception:
        return []

    try:
        tables = list_tables(conn)
        publisher_id: int | None = None

        if draft.gcd_series_id is not None and "gcd_series" in tables:
            series_cols = set(get_table_columns(conn, "gcd_series"))
            if "publisher_id" in series_cols:
                del_clause = "AND deleted = 0" if "deleted" in series_cols else ""
                row = conn.execute(
                    f"SELECT publisher_id FROM gcd_series WHERE id = ? {del_clause}",
                    (draft.gcd_series_id,),
                ).fetchone()
                if row is not None and row["publisher_id"] is not None:
                    publisher_id = int(row["publisher_id"])

        if publisher_id is None and draft.publisher_name.strip() and "gcd_publisher" in tables:
            pub_cols = set(get_table_columns(conn, "gcd_publisher"))
            if "id" in pub_cols and "name" in pub_cols:
                del_clause = "deleted = 0" if "deleted" in pub_cols else "1 = 1"
                pub_rows = conn.execute(
                    f'SELECT id, name FROM gcd_publisher WHERE {del_clause} AND name != ""'
                ).fetchall()
                pub_map = {str(r["name"]).strip(): int(r["id"]) for r in pub_rows if str(r["name"]).strip()}
                matched_pub = _best_rapidfuzz_match(
                    draft.publisher_name,
                    list(pub_map.keys()),
                    threshold=85.0,
                )
                if matched_pub is not None:
                    publisher_id = pub_map[matched_pub]

        if draft.indicia_publisher.strip():
            indicia_candidates = _fetch_gcd_scoped_names(
                conn,
                tables,
                get_table_columns,
                "gcd_indicia_publisher",
                "parent_id",
                publisher_id,
            )
            matched_indicia = _best_rapidfuzz_match(
                draft.indicia_publisher,
                indicia_candidates,
                threshold=80.0,
            )
            if matched_indicia and matched_indicia != draft.indicia_publisher:
                old_val = draft.indicia_publisher
                draft.indicia_publisher = matched_indicia
                for conf in confidences:
                    if conf.field_path == "issue.indicia_publisher":
                        conf.value = matched_indicia
                notes.append(
                    f"Normalized indicia_publisher '{old_val}' -> GCD exact '{matched_indicia}'."
                )

        if draft.brand.strip():
            brand_candidates = _fetch_gcd_scoped_names(
                conn,
                tables,
                get_table_columns,
                "gcd_brand",
                "group_id",
                publisher_id,
                via_brand_group=True,
            )
            matched_brand = _best_rapidfuzz_match(
                draft.brand,
                brand_candidates,
                threshold=80.0,
            )
            if matched_brand and matched_brand != draft.brand:
                old_val = draft.brand
                draft.brand = matched_brand
                for conf in confidences:
                    if conf.field_path == "issue.brand":
                        conf.value = matched_brand
                notes.append(
                    f"Normalized brand '{old_val}' -> GCD exact '{matched_brand}'."
                )
    except Exception:
        return notes
    finally:
        conn.close()

    return notes


def extract_from_images(
    images: list[tuple[str, bytes]],
    provider: ExtractorProvider | None = None,
    base_draft: IssueDraft | None = None,
    *,
    fallback_on_unavailable: bool = True,
    provider_instance: BaseExtractorProvider | None = None,
    config: ExtractorConfig | None = None,
    api_key_override: str | None = None,
    image_labels: list[str] | None = None,
    gcd_dump_path: Path | str | None = None,
) -> ExtractionResult:
    """Validate uploaded images, scan barcodes, run OCR/VLM extraction, and return ExtractionResult."""
    base_cfg = config or load_extractor_config()
    override_key = api_key_override.strip() if isinstance(api_key_override, str) else ""
    cfg = (
        replace(base_cfg, gemini_api_key=override_key)
        if override_key
        else base_cfg
    )
    secrets_to_redact = (base_cfg.gemini_api_key, override_key)
    effective_provider = provider if provider is not None else cfg.provider

    validated_images = validate_images_batch(images, max_bytes=cfg.max_image_bytes)
    working_draft = base_draft.model_copy(deep=True) if base_draft is not None else IssueDraft()

    # 1. Deterministic native barcode scan on FULL-RESOLUTION originals FIRST.
    native_barcode_res = decode_barcodes_from_images(validated_images)
    if native_barcode_res.primary_barcode and (
        not working_draft.barcode
        or (
            len(native_barcode_res.primary_barcode) > len(working_draft.barcode)
            and native_barcode_res.primary_barcode.startswith(working_draft.barcode)
        )
    ):
        working_draft.barcode = native_barcode_res.primary_barcode
    if native_barcode_res.primary_isbn and not working_draft.isbn:
        working_draft.isbn = native_barcode_res.primary_isbn

    # 2. Run configured or explicit extractor provider with EXIF/resized VLM images & fallback.
    impl = provider_instance or build_provider(effective_provider, cfg)
    actual_provider = impl.provider_type
    provider_warnings: list[str] = []

    provider_images = (
        _prepare_images_for_vlm(validated_images)
        if actual_provider in (ExtractorProvider.OLLAMA, ExtractorProvider.GEMINI)
        else validated_images
    )

    try:
        provider_out: ProviderExtractionOutput = impl.extract(
            provider_images,
            base_draft=working_draft,
            image_labels=image_labels,
        )
    except ProviderUnavailableError as exc:
        if not fallback_on_unavailable or effective_provider not in (
            ExtractorProvider.OLLAMA,
            ExtractorProvider.GEMINI,
        ):
            raise ProviderUnavailableError(
                redact_secret(str(exc), *secrets_to_redact)
            ) from exc
        safe_reason = redact_secret(str(exc), *secrets_to_redact)
        provider_warnings.append(
            f"Provider '{effective_provider.value}' unavailable ({safe_reason}); "
            "fell back to local_ocr."
        )
        fallback_impl = LocalOcrProvider()
        actual_provider = fallback_impl.provider_type
        provider_out = fallback_impl.extract(
            validated_images,
            base_draft=working_draft,
            image_labels=image_labels,
        )
    except ProviderAuthError as exc:
        raise ProviderAuthError(redact_secret(str(exc), *secrets_to_redact)) from exc
    except ExtractionParseError as exc:
        raise ExtractionParseError(redact_secret(str(exc), *secrets_to_redact)) from exc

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

    if text_barcode_res and text_barcode_res.primary_barcode and (
        not final_draft.barcode
        or (
            len(text_barcode_res.primary_barcode) > len(final_draft.barcode)
            and text_barcode_res.primary_barcode.startswith(final_draft.barcode)
        )
    ):
        final_draft.barcode = text_barcode_res.primary_barcode
    if not final_draft.isbn and text_barcode_res and text_barcode_res.primary_isbn:
        final_draft.isbn = text_barcode_res.primary_isbn

    extra_barcode_confs = text_barcode_res.confidences if text_barcode_res else []
    merged_confidences = _merge_confidences(
        native_barcode_res.confidences + extra_barcode_confs,
        provider_out.confidences,
    )

    gcd_snap_notes = _snap_indicia_and_brand_to_gcd(
        final_draft,
        gcd_dump_path,
        merged_confidences,
    )

    all_warnings = _dedupe_preserve_order(
        native_barcode_res.warnings + provider_warnings + provider_out.warnings + gcd_snap_notes,
        *secrets_to_redact,
    )

    return ExtractionResult(
        provider=actual_provider,
        draft=final_draft,
        confidences=merged_confidences,
        detected_barcodes=detected_barcodes,
        warnings=all_warnings,
    )
