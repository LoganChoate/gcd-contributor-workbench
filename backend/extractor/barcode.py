"""Deterministic UPC/EAN/ISBN barcode decoding and OCR regex fallback."""

from __future__ import annotations

import importlib
import io
import re
from dataclasses import dataclass, field

from backend.extractor.security import ValidatedImage
from shared.schemas.models import FieldConfidence

# Regex patterns for barcodes and ISBNs embedded in OCR/indicia text.
_ISBN_LABELED_RE = re.compile(
    r"(?i)\bISBN(?:-1[03])?\s*[:#]?\s*([0-9][0-9\-\s]{8,16}[0-9Xx])\b"
)
_UPC_LABELED_RE = re.compile(
    r"(?i)\b(?:UPC|BARCODE|DIRECT\s+EDITION)\s*[:#]?\s*([0-9][0-9\-\s]{10,22}[0-9])\b"
)
_BARE_DIGITS_17_RE = re.compile(
    r"(?<!\d)(\d{1}[\s-]?\d{5}[\s-]?\d{5}[\s-]?\d{1}[\s-]?\d{5})(?!\d)"
)
_BARE_DIGITS_14_RE = re.compile(
    r"(?<!\d)(\d{1}[\s-]?\d{5}[\s-]?\d{5}[\s-]?\d{1}[\s-]?\d{2})(?!\d)"
)
_BARE_EAN13_RE = re.compile(r"(?<!\d)(\d{13})(?!\d)")
_BARE_EAN13_GROUPED_RE = re.compile(
    r"(?<!\d)(97[89][\s-]?\d{1,5}[\s-]?\d{1,7}[\s-]?\d{1,7}[\s-]?\d)(?!\d)"
)
_BARE_UPC12_RE = re.compile(
    r"(?<!\d)(\d[\s-]?\d{5}[\s-]?\d{5}[\s-]?\d)(?!\d)"
)


@dataclass
class BarcodeDecodeResult:
    """Normalized barcode and ISBN decode output."""

    detected_barcodes: list[str] = field(default_factory=list)
    primary_barcode: str = ""
    primary_isbn: str = ""
    confidences: list[FieldConfidence] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def _normalize_code(raw: str) -> str:
    return re.sub(r"[\s\-]+", "", raw).upper()


def is_valid_upc_a(digits: str) -> bool:
    """Verify 12-digit UPC-A check digit."""
    if len(digits) != 12 or not digits.isdigit():
        return False
    odd_sum = sum(int(digits[i]) for i in range(0, 11, 2))
    even_sum = sum(int(digits[i]) for i in range(1, 11, 2))
    total = odd_sum * 3 + even_sum
    check = (10 - (total % 10)) % 10
    return check == int(digits[11])


def is_valid_ean13(digits: str) -> bool:
    """Verify 13-digit EAN-13 / ISBN-13 check digit."""
    if len(digits) != 13 or not digits.isdigit():
        return False
    total = sum(int(digits[i]) * (1 if i % 2 == 0 else 3) for i in range(12))
    check = (10 - (total % 10)) % 10
    return check == int(digits[12])


def is_valid_isbn10(code: str) -> bool:
    """Verify 10-character ISBN-10 check digit."""
    if len(code) != 10:
        return False
    if not code[:9].isdigit():
        return False
    if not (code[9].isdigit() or code[9] == "X"):
        return False
    total = sum((10 - i) * int(code[i]) for i in range(9))
    last = 10 if code[9] == "X" else int(code[9])
    total += last
    return total % 11 == 0


def classify_barcode_candidate(raw: str) -> tuple[str, str] | None:
    """Classify and checksum-validate a barcode/ISBN candidate.

    Returns ("isbn", normalized) or ("barcode", normalized) or None if invalid.
    """
    norm = _normalize_code(raw)
    if not norm:
        return None
    if len(norm) == 10 and is_valid_isbn10(norm):
        return ("isbn", norm)
    if len(norm) == 13 and is_valid_ean13(norm):
        if norm.startswith(("978", "979")):
            return ("isbn", norm)
        return ("barcode", norm)
    if len(norm) == 12 and is_valid_upc_a(norm):
        return ("barcode", norm)
    if len(norm) in (14, 17) and norm.isdigit() and is_valid_upc_a(norm[:12]):
        # Comic UPC-A + 2-digit or 5-digit issue/variant add-on.
        return ("barcode", norm)
    if len(norm) == 18 and norm.isdigit() and is_valid_ean13(norm[:13]):
        # EAN-13 + 5-digit add-on.
        return ("barcode", norm)
    return None


def _append_unique(items: list[str], value: str) -> None:
    if value and value not in items:
        items.append(value)


def extract_barcodes_from_text(text: str) -> BarcodeDecodeResult:
    """Extract checksum-verified UPC, EAN, and ISBN identifiers from OCR/indicia text."""
    result = BarcodeDecodeResult()
    if not text or not text.strip():
        return result

    found_barcodes: list[str] = []
    found_isbns: list[str] = []

    # 1. Explicitly labeled ISBNs first.
    for match in _ISBN_LABELED_RE.finditer(text):
        classified = classify_barcode_candidate(match.group(1))
        if classified:
            kind, code = classified
            if kind == "isbn":
                _append_unique(found_isbns, code)
                _append_unique(result.detected_barcodes, code)
            else:
                _append_unique(found_barcodes, code)
                _append_unique(result.detected_barcodes, code)

    # 2. Explicitly labeled UPC / barcodes.
    for match in _UPC_LABELED_RE.finditer(text):
        classified = classify_barcode_candidate(match.group(1))
        if classified:
            kind, code = classified
            if kind == "isbn":
                _append_unique(found_isbns, code)
            else:
                _append_unique(found_barcodes, code)
            _append_unique(result.detected_barcodes, code)

    # 3. Bare UPC-A + 5-digit or 2-digit comic add-ons, EAN-13, and UPC-A.
    bare_patterns = (
        _BARE_DIGITS_17_RE,
        _BARE_DIGITS_14_RE,
        _BARE_EAN13_GROUPED_RE,
        _BARE_EAN13_RE,
        _BARE_UPC12_RE,
    )
    for pattern in bare_patterns:
        for match in pattern.finditer(text):
            classified = classify_barcode_candidate(match.group(1))
            if not classified:
                continue
            kind, code = classified
            # Avoid duplicating a 12-digit UPC base if its 17-digit add-on is already captured.
            if kind == "barcode" and len(code) == 12 and any(
                existing.startswith(code) and len(existing) > 12 for existing in found_barcodes
            ):
                continue
            if kind == "isbn":
                _append_unique(found_isbns, code)
            else:
                _append_unique(found_barcodes, code)
            _append_unique(result.detected_barcodes, code)

    if found_barcodes:
        result.primary_barcode = found_barcodes[0]
        result.confidences.append(
            FieldConfidence(
                field_path="issue.barcode",
                value=result.primary_barcode,
                confidence=0.88,
                source="ocr",
                needs_review=False,
            )
        )
    if found_isbns:
        result.primary_isbn = found_isbns[0]
        result.confidences.append(
            FieldConfidence(
                field_path="issue.isbn",
                value=result.primary_isbn,
                confidence=0.90,
                source="ocr",
                needs_review=False,
            )
        )

    return result


def _optional_import(module_name: str):
    try:
        return importlib.import_module(module_name)
    except ImportError:
        return None


def decode_barcodes_from_images(
    images: list[ValidatedImage],
    ocr_texts: list[str] | None = None,
) -> BarcodeDecodeResult:
    """Decode barcodes natively using zxingcpp/pyzbar when available, plus OCR text regex."""
    result = BarcodeDecodeResult()
    pil_image_mod = _optional_import("PIL.Image")
    zxingcpp_mod = _optional_import("zxingcpp")
    pyzbar_mod = _optional_import("pyzbar.pyzbar")

    native_available = pil_image_mod is not None and (
        zxingcpp_mod is not None or pyzbar_mod is not None
    )

    if not native_available:
        missing_parts: list[str] = []
        if zxingcpp_mod is None and pyzbar_mod is None:
            missing_parts.append("zxingcpp/pyzbar")
        if pil_image_mod is None:
            missing_parts.append("pillow")
        result.warnings.append(
            f"Optional native barcode dependencies ({', '.join(missing_parts)}) are not installed; "
            "native image barcode decoding was skipped."
        )
    else:
        for image in images:
            try:
                pil_img = pil_image_mod.open(io.BytesIO(image.data))
            except Exception as exc:  # pragma: no cover - defensive around corrupt headers
                result.warnings.append(
                    f"Could not open image '{image.filename}' for native barcode decoding: {exc}"
                )
                continue

            raw_candidates: list[str] = []
            if zxingcpp_mod is not None:
                try:
                    read_kwargs: dict[str, object] = {}
                    ean_add_on_enum = getattr(zxingcpp_mod, "EanAddOnSymbol", None)
                    if ean_add_on_enum is not None and hasattr(ean_add_on_enum, "Read"):
                        read_kwargs["ean_add_on_symbol"] = ean_add_on_enum.Read
                    for hit in zxingcpp_mod.read_barcodes(pil_img, **read_kwargs):
                        text_val = getattr(hit, "text", None)
                        if text_val:
                            raw_candidates.append(str(text_val))
                except Exception as exc:
                    result.warnings.append(
                        f"zxingcpp failed on '{image.filename}': {exc}"
                    )

            if not raw_candidates and pyzbar_mod is not None:
                try:
                    for hit in pyzbar_mod.decode(pil_img):
                        raw_bytes = getattr(hit, "data", b"")
                        if raw_bytes:
                            raw_candidates.append(raw_bytes.decode("utf-8", errors="ignore"))
                except Exception as exc:
                    result.warnings.append(
                        f"pyzbar failed on '{image.filename}': {exc}"
                    )

            for raw_code in raw_candidates:
                normalized_raw = _normalize_code(raw_code)
                if (
                    len(normalized_raw) in (13, 15, 18)
                    and normalized_raw.startswith("0")
                    and is_valid_upc_a(normalized_raw[1:13])
                ):
                    # zxing-cpp emits UPC-A as EAN-13 with a leading '0'; restore 12-digit (+add-on) UPC-A.
                    normalized_raw = normalized_raw[1:]
                classified = classify_barcode_candidate(normalized_raw)
                normalized = classified[1] if classified else normalized_raw
                if not normalized:
                    continue
                _append_unique(result.detected_barcodes, normalized)
                if classified and classified[0] == "isbn":
                    if not result.primary_isbn:
                        result.primary_isbn = normalized
                        result.confidences.append(
                            FieldConfidence(
                                field_path="issue.isbn",
                                value=normalized,
                                confidence=0.98,
                                source="barcode",
                                needs_review=False,
                            )
                        )
                else:
                    should_upgrade = (
                        bool(result.primary_barcode)
                        and len(normalized) > len(result.primary_barcode)
                        and normalized.startswith(result.primary_barcode)
                    )
                    if not result.primary_barcode or should_upgrade:
                        result.primary_barcode = normalized
                        updated_conf = False
                        for conf in result.confidences:
                            if conf.field_path == "issue.barcode":
                                conf.value = normalized
                                updated_conf = True
                                break
                        if not updated_conf:
                            result.confidences.append(
                                FieldConfidence(
                                    field_path="issue.barcode",
                                    value=normalized,
                                    confidence=0.98,
                                    source="barcode",
                                    needs_review=False,
                                )
                            )

    if ocr_texts:
        combined_text = "\n".join(t for t in ocr_texts if t)
        text_result = extract_barcodes_from_text(combined_text)
        for code in text_result.detected_barcodes:
            _append_unique(result.detected_barcodes, code)
        if not result.primary_barcode and text_result.primary_barcode:
            result.primary_barcode = text_result.primary_barcode
            result.confidences.extend(
                c for c in text_result.confidences if c.field_path == "issue.barcode"
            )
        if not result.primary_isbn and text_result.primary_isbn:
            result.primary_isbn = text_result.primary_isbn
            result.confidences.extend(
                c for c in text_result.confidences if c.field_path == "issue.isbn"
            )

    return result
