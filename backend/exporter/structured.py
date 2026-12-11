"""Upstream gcd-django structured JSON / YAML issue & sequences codec."""

from __future__ import annotations

import json
from typing import Any, Literal

import yaml

from backend.validator import validate_issue_draft
from shared.schemas.models import (
    IssueDraft,
    SequenceDraft,
    StoryType,
    StructuredExportBundle,
)

from .exceptions import TsvExportError, TsvImportError
from .tsv import (
    MAX_SEQUENCE_ROWS,
    MAX_TSV_BYTES,
    _format_page_count,
    _parse_nullable_flag_field,
    _parse_page_count,
    _parse_sequence_title,
    canonical_upstream_story_type,
)


def _format_structured_flag(value: str, no_flag: bool) -> str:
    if no_flag and not value.strip():
        return "none"
    return value


def _format_structured_title(seq: SequenceDraft) -> str:
    if seq.title_inferred and seq.title:
        if seq.title.startswith("[") and seq.title.endswith("]"):
            return seq.title
        return f"[{seq.title}]"
    return seq.title


def _sequence_to_upstream_dict(seq: SequenceDraft) -> dict[str, str]:
    return {
        "title": _format_structured_title(seq),
        "type": canonical_upstream_story_type(seq.story_type),
        "feature": seq.feature,
        "page_count": _format_page_count(seq.page_count, seq.page_count_uncertain),
        "script": _format_structured_flag(seq.script, seq.no_script),
        "pencils": _format_structured_flag(seq.pencils, seq.no_pencils),
        "inks": _format_structured_flag(seq.inks, seq.no_inks),
        "colors": _format_structured_flag(seq.colors, seq.no_colors),
        "letters": _format_structured_flag(seq.letters, seq.no_letters),
        "editing": _format_structured_flag(seq.editing, seq.no_editing),
        "genre": seq.genre,
        "characters": seq.characters,
        "job_number": seq.job_number,
        "reprint_notes": seq.reprint_notes,
        "synopsis": seq.synopsis,
        "notes": seq.notes,
    }


def _serialize_payload(payload: dict[str, Any], fmt: Literal["json", "yaml"]) -> str:
    if fmt == "json":
        return json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
    return yaml.safe_dump(payload, sort_keys=False, allow_unicode=True)


def export_issue_structured_bundle(
    draft: IssueDraft,
    fmt: Literal["json", "yaml"] = "json",
) -> StructuredExportBundle:
    """Serialize an IssueDraft into upstream gcd-django JSON or YAML payloads."""
    if not isinstance(draft, IssueDraft):
        raise TsvExportError(
            "Invalid draft payload: expected an IssueDraft instance.",
            code="INVALID_DRAFT_TYPE",
        )
    if fmt not in ("json", "yaml"):
        raise TsvExportError(
            f"Unsupported structured export format '{fmt}'. Expected 'json' or 'yaml'.",
            code="UNSUPPORTED_EXPORT_FORMAT",
        )

    ordered_sequences = sorted(draft.sequences, key=lambda seq: seq.sequence_number)
    story_set = [_sequence_to_upstream_dict(seq) for seq in ordered_sequences]

    issue_payload: dict[str, Any] = {
        "number": draft.number,
        "volume": "" if draft.no_volume else draft.volume,
        "indicia_publisher": draft.indicia_publisher,
        "brand_emblem": draft.brand,
        "publication_date": draft.publication_date,
        "key_date": draft.key_date,
        "indicia_frequency": draft.indicia_frequency,
        "price": draft.price,
        "page_count": _format_page_count(draft.page_count, draft.page_count_uncertain),
        "editing": _format_structured_flag(draft.editing, draft.no_editing),
        "isbn": _format_structured_flag(draft.isbn, draft.no_isbn),
        "barcode": _format_structured_flag(draft.barcode, draft.no_barcode),
        "on_sale_date": draft.on_sale_date,
        "notes": draft.notes,
        "story_set": story_set,
    }
    if draft.indicia_printer_not_printed:
        issue_payload["indicia_printer"] = "none"
    if draft.rating.strip() or draft.no_rating:
        issue_payload["rating"] = _format_structured_flag(draft.rating, draft.no_rating)
    sequences_payload: dict[str, Any] = {"story_set": story_set}

    validation_report = validate_issue_draft(draft)

    return StructuredExportBundle(
        format=fmt,
        issue_filename=f"issue.{fmt}",
        sequences_filename=f"sequences.{fmt}",
        issue_content=_serialize_payload(issue_payload, fmt),
        sequences_content=_serialize_payload(sequences_payload, fmt),
        encoding="utf-8",
        validation_report=validation_report,
    )


def _decode_structured_input(raw: str | bytes) -> str:
    if isinstance(raw, bytes):
        if len(raw) > MAX_TSV_BYTES:
            raise TsvImportError(
                f"Structured payload exceeds maximum allowed size of {MAX_TSV_BYTES} bytes.",
                code="PAYLOAD_TOO_LARGE",
            )
        if raw.startswith(b"\xef\xbb\xbf"):
            raise TsvImportError(
                "Structured payload contains a UTF-8 BOM; save as UTF-8 without BOM.",
                code="BOM_NOT_ALLOWED",
            )
        try:
            return raw.decode("utf-8", errors="strict")
        except UnicodeDecodeError as exc:
            raise TsvImportError(
                "Structured payload is not valid UTF-8.",
                code="INVALID_UTF8",
            ) from exc

    if isinstance(raw, str):
        if raw.startswith("\ufeff"):
            raise TsvImportError(
                "Structured payload contains a UTF-8 BOM; save as UTF-8 without BOM.",
                code="BOM_NOT_ALLOWED",
            )
        try:
            encoded = raw.encode("utf-8", errors="strict")
        except UnicodeEncodeError as exc:
            raise TsvImportError(
                "Structured payload contains invalid Unicode characters.",
                code="INVALID_UTF8",
            ) from exc
        if len(encoded) > MAX_TSV_BYTES:
            raise TsvImportError(
                f"Structured payload exceeds maximum allowed size of {MAX_TSV_BYTES} bytes.",
                code="PAYLOAD_TOO_LARGE",
            )
        return raw

    raise TsvImportError(
        "Structured payload must be a UTF-8 string or bytes.",
        code="INVALID_INPUT_TYPE",
    )


def _as_str(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return str(value).lower()
    return str(value)


def import_structured_to_draft(
    raw: str | bytes,
    fmt: Literal["json", "yaml"] = "json",
) -> IssueDraft:
    """Parse upstream gcd-django JSON or YAML issue/sequences payload into an IssueDraft."""
    if fmt not in ("json", "yaml"):
        raise TsvImportError(
            f"Unsupported structured import format '{fmt}'. Expected 'json' or 'yaml'.",
            code="UNSUPPORTED_IMPORT_FORMAT",
        )

    text = _decode_structured_input(raw)
    if not text.strip():
        raise TsvImportError(
            "Structured payload is empty.",
            code="EMPTY_STRUCTURED_PAYLOAD",
        )

    try:
        parsed = json.loads(text) if fmt == "json" else yaml.safe_load(text)
    except (json.JSONDecodeError, yaml.YAMLError) as exc:
        raise TsvImportError(
            f"Failed to parse {fmt.upper()} payload: invalid syntax or unsafe construct.",
            code="INVALID_STRUCTURED_PAYLOAD",
        ) from exc

    if not isinstance(parsed, dict):
        raise TsvImportError(
            f"Structured {fmt.upper()} root must be an object/mapping.",
            code="INVALID_STRUCTURED_PAYLOAD",
        )

    raw_story_set = parsed.get("story_set")
    sequences: list[SequenceDraft] = []
    if raw_story_set is not None:
        if not isinstance(raw_story_set, list):
            raise TsvImportError(
                "'story_set' must be a list of sequence objects.",
                code="INVALID_STORY_SET",
                field_path="sequences",
            )
        if len(raw_story_set) > MAX_SEQUENCE_ROWS:
            raise TsvImportError(
                f"story_set exceeds maximum of {MAX_SEQUENCE_ROWS} sequence rows.",
                code="TOO_MANY_ROWS",
                field_path="sequences",
            )
        for idx, entry in enumerate(raw_story_set):
            if not isinstance(entry, dict):
                raise TsvImportError(
                    f"Sequence entry at index {idx} must be an object/mapping.",
                    code="MALFORMED_SEQUENCE",
                    field_path=f"sequences[{idx}]",
                    row_number=idx + 1,
                )

            raw_seq_num = entry.get("sequence_number")
            if raw_seq_num is None or raw_seq_num == "":
                seq_num = idx
            else:
                try:
                    seq_num = int(raw_seq_num)
                except (TypeError, ValueError) as exc:
                    raise TsvImportError(
                        f"Invalid sequence_number '{raw_seq_num}' at sequence {idx}.",
                        code="INVALID_SEQUENCE_NUMBER",
                        field_path=f"sequences[{idx}].sequence_number",
                        row_number=idx + 1,
                    ) from exc
                if seq_num < 0:
                    raise TsvImportError(
                        f"Negative sequence_number {seq_num} at sequence {idx}.",
                        code="INVALID_SEQUENCE_NUMBER",
                        field_path=f"sequences[{idx}].sequence_number",
                        row_number=idx + 1,
                    )

            raw_type = _as_str(entry.get("type")).strip()
            try:
                story_type = StoryType(raw_type)
            except ValueError as exc:
                raise TsvImportError(
                    f"Invalid story type '{raw_type}' at sequence {idx}.",
                    code="INVALID_STORY_TYPE",
                    field_path=f"sequences[{idx}].story_type",
                    row_number=idx + 1,
                ) from exc

            title, title_inferred = _parse_sequence_title(_as_str(entry.get("title")))
            seq_pages, seq_pages_uncertain = _parse_page_count(
                _as_str(entry.get("page_count")),
                f"sequences[{idx}].page_count",
                idx + 1,
            )
            script, no_script = _parse_nullable_flag_field(_as_str(entry.get("script")))
            pencils, no_pencils = _parse_nullable_flag_field(_as_str(entry.get("pencils")))
            inks, no_inks = _parse_nullable_flag_field(_as_str(entry.get("inks")))
            colors, no_colors = _parse_nullable_flag_field(_as_str(entry.get("colors")))
            letters, no_letters = _parse_nullable_flag_field(_as_str(entry.get("letters")))
            seq_editing, no_seq_editing = _parse_nullable_flag_field(
                _as_str(entry.get("editing"))
            )

            sequences.append(
                SequenceDraft(
                    sequence_number=seq_num,
                    story_type=story_type,
                    title=title,
                    title_inferred=title_inferred,
                    feature=_as_str(entry.get("feature")),
                    page_count=seq_pages,
                    page_count_uncertain=seq_pages_uncertain,
                    script=script,
                    pencils=pencils,
                    inks=inks,
                    colors=colors,
                    letters=letters,
                    editing=seq_editing,
                    no_script=no_script,
                    no_pencils=no_pencils,
                    no_inks=no_inks,
                    no_colors=no_colors,
                    no_letters=no_letters,
                    no_editing=no_seq_editing,
                    genre=_as_str(entry.get("genre")),
                    characters=_as_str(entry.get("characters")),
                    job_number=_as_str(entry.get("job_number")),
                    synopsis=_as_str(entry.get("synopsis")),
                    reprint_notes=_as_str(entry.get("reprint_notes")),
                    notes=_as_str(entry.get("notes")),
                )
            )

    volume, no_volume = _parse_nullable_flag_field(_as_str(parsed.get("volume")))
    editing, no_editing = _parse_nullable_flag_field(_as_str(parsed.get("editing")))
    barcode, no_barcode = _parse_nullable_flag_field(_as_str(parsed.get("barcode")))
    isbn, no_isbn = _parse_nullable_flag_field(_as_str(parsed.get("isbn")))
    indicia_printer_not_printed = _as_str(parsed.get("indicia_printer")).strip().lower() == "none"
    rating, no_rating = _parse_nullable_flag_field(_as_str(parsed.get("rating")))
    issue_page_count, issue_page_uncertain = _parse_page_count(
        _as_str(parsed.get("page_count")),
        "issue.page_count",
        1,
    )
    brand_value = (
        _as_str(parsed.get("brand_emblem"))
        if "brand_emblem" in parsed
        else _as_str(parsed.get("brand"))
    )

    return IssueDraft(
        number=_as_str(parsed.get("number")),
        volume=volume,
        no_volume=no_volume,
        indicia_publisher=_as_str(parsed.get("indicia_publisher")),
        brand=brand_value,
        publication_date=_as_str(parsed.get("publication_date")),
        key_date=_as_str(parsed.get("key_date")),
        indicia_frequency=_as_str(parsed.get("indicia_frequency")),
        price=_as_str(parsed.get("price")),
        page_count=issue_page_count,
        page_count_uncertain=issue_page_uncertain,
        editing=editing,
        no_editing=no_editing,
        barcode=barcode,
        no_barcode=no_barcode,
        isbn=isbn,
        no_isbn=no_isbn,
        on_sale_date=_as_str(parsed.get("on_sale_date")),
        notes=_as_str(parsed.get("notes")),
        rating=rating,
        no_rating=no_rating,
        indicia_printer_not_printed=indicia_printer_not_printed,
        sequences=sequences,
    )
