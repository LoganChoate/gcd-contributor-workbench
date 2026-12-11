"""UTF-8 GCD Issue & Sequences TSV importer and exporter.

Matches upstream GrandComicsDatabase/gcd-django `apps/oi/import_export.py`:
- Headerless tab-separated lines (UTF-8 without BOM).
- `issue.tsv` matches `import_issue_from_file`: line 1 is the issue row
  (10..19 fields; we emit the 14 canonical issue columns), followed by
  optional sequence rows (10..18 fields; we emit 16 canonical sequence columns).
- `sequences.tsv` matches `import_sequences_from_file`: sequence rows only.
- `volume == ""` encodes `no_volume=True` per upstream `_parse_volume`.
- `"none"` encodes `no_<field>=True` for editing, isbn, barcode, and story credits.
"""

from __future__ import annotations

from backend.validator import validate_issue_draft
from shared.schemas.models import (
    IssueDraft,
    SequenceDraft,
    StoryType,
    TsvExportBundle,
)

from .exceptions import TsvExportError, TsvImportError

MAX_TSV_BYTES = 5 * 1024 * 1024  # 5 MiB guard against oversized payloads
MAX_SEQUENCE_ROWS = 2000

MIN_ISSUE_FIELDS = 10
MAX_ISSUE_FIELDS = 19
MIN_SEQUENCE_FIELDS = 10
MAX_SEQUENCE_FIELDS = 18

# Exact upstream column order from GrandComicsDatabase/gcd-django apps/oi/import_export.py
ISSUE_FIELDS: tuple[str, ...] = (
    "number",
    "volume",
    "indicia_publisher",
    "brand_emblem",
    "publication_date",
    "key_date",
    "indicia_frequency",
    "price",
    "page_count",
    "editing",
    "isbn",
    "notes",
    "barcode",
    "on_sale_date",
)

UPSTREAM_ISSUE_EXTENDED_FIELDS: tuple[str, ...] = ISSUE_FIELDS + (
    "title",
    "indicia_printer",
    "rating",
    "reprint_notes",
    "keywords",
)

# Exact upstream column order from GrandComicsDatabase/gcd-django apps/oi/import_export.py
SEQUENCE_FIELDS: tuple[str, ...] = (
    "title",
    "type",
    "feature",
    "page_count",
    "script",
    "pencils",
    "inks",
    "colors",
    "letters",
    "editing",
    "genre",
    "characters",
    "job_number",
    "reprint_notes",
    "synopsis",
    "notes",
)

UPSTREAM_SEQUENCE_EXTENDED_FIELDS: tuple[str, ...] = SEQUENCE_FIELDS + (
    "keywords",
    "first_line",
)

# Canonical upstream `comics.org` gcd_story_type.name mappings for legacy aliases.
UPSTREAM_GCD_STORY_TYPE_MAP: dict[str, str] = {
    "pinup": "illustration",
    "cover reprint": "cover reprint (on interior page)",
    "other": "filler",
}

_IMPORT_STORY_TYPE_ALIASES: dict[str, StoryType] = {
    "cover reprint (on interior page)": StoryType.COVER_REPRINT,
    "filler": StoryType.OTHER,
}


def canonical_upstream_story_type(story_type: StoryType) -> str:
    """Return a story type name guaranteed to exist in upstream comics.org gcd_story_type."""
    return UPSTREAM_GCD_STORY_TYPE_MAP.get(story_type.value, story_type.value)


def _sanitize_export_cell(value: str, field_path: str) -> str:
    if "\t" in value or "\n" in value or "\r" in value or "\x00" in value:
        raise TsvExportError(
            "Field contains raw tab, newline, or NUL character that would corrupt TSV structure.",
            code="TSV_UNSAFE_CHARACTER",
            field_path=field_path,
        )
    return value


def _format_page_count(page_count: float | None, uncertain: bool) -> str:
    if page_count is None:
        return "?" if uncertain else ""
    formatted = f"{page_count:g}"
    return f"{formatted}?" if uncertain else formatted


def _format_nullable_flag_field(value: str, no_flag: bool, field_path: str) -> str:
    cleaned = _sanitize_export_cell(value, field_path)
    if no_flag and not cleaned.strip():
        return "none"
    return cleaned


def _format_volume_field(volume: str, no_volume: bool) -> str:
    cleaned = _sanitize_export_cell(volume, "issue.volume")
    # Upstream gcd-django `_parse_volume`: empty string sets no_volume=True.
    if no_volume and not cleaned.strip():
        return ""
    return cleaned


def _format_sequence_title(seq: SequenceDraft, idx: int) -> str:
    title = _sanitize_export_cell(seq.title, f"sequences[{idx}].title")
    if seq.title_inferred and title:
        if title.startswith("[") and title.endswith("]"):
            return title
        return f"[{title}]"
    return title


def _encode_headerless_rows(rows: list[list[str]]) -> str:
    if not rows:
        return ""
    return "\n".join("\t".join(row) for row in rows) + "\n"


def export_issue_tsv_bundle(draft: IssueDraft) -> TsvExportBundle:
    """Serialize an IssueDraft into upstream-compatible UTF-8 (no BOM) GCD TSVs."""
    if not isinstance(draft, IssueDraft):
        raise TsvExportError(
            "Invalid draft payload: expected an IssueDraft instance.",
            code="INVALID_DRAFT_TYPE",
        )

    issue_row = [
        _sanitize_export_cell(draft.number, "issue.number"),
        _format_volume_field(draft.volume, draft.no_volume),
        _sanitize_export_cell(draft.indicia_publisher, "issue.indicia_publisher"),
        _sanitize_export_cell(draft.brand, "issue.brand"),
        _sanitize_export_cell(draft.publication_date, "issue.publication_date"),
        _sanitize_export_cell(draft.key_date, "issue.key_date"),
        _sanitize_export_cell(draft.indicia_frequency, "issue.indicia_frequency"),
        _sanitize_export_cell(draft.price, "issue.price"),
        _format_page_count(draft.page_count, draft.page_count_uncertain),
        _format_nullable_flag_field(draft.editing, draft.no_editing, "issue.editing"),
        _format_nullable_flag_field(draft.isbn, draft.no_isbn, "issue.isbn"),
        _sanitize_export_cell(draft.notes, "issue.notes"),
        _format_nullable_flag_field(draft.barcode, draft.no_barcode, "issue.barcode"),
        _sanitize_export_cell(draft.on_sale_date, "issue.on_sale_date"),
    ]
    if draft.rating.strip() or draft.no_rating or draft.indicia_printer_not_printed:
        issue_row.extend(
            [
                "",  # col 14: title
                "none" if draft.indicia_printer_not_printed else "",  # col 15: indicia_printer
                _format_nullable_flag_field(draft.rating, draft.no_rating, "issue.rating"),  # col 16: rating
            ]
        )

    ordered_sequences = sorted(draft.sequences, key=lambda s: s.sequence_number)
    sequence_rows: list[list[str]] = []
    for idx, seq in enumerate(ordered_sequences):
        sequence_rows.append(
            [
                _format_sequence_title(seq, idx),
                _sanitize_export_cell(
                    canonical_upstream_story_type(seq.story_type),
                    f"sequences[{idx}].story_type",
                ),
                _sanitize_export_cell(seq.feature, f"sequences[{idx}].feature"),
                _format_page_count(seq.page_count, seq.page_count_uncertain),
                _format_nullable_flag_field(seq.script, seq.no_script, f"sequences[{idx}].script"),
                _format_nullable_flag_field(seq.pencils, seq.no_pencils, f"sequences[{idx}].pencils"),
                _format_nullable_flag_field(seq.inks, seq.no_inks, f"sequences[{idx}].inks"),
                _format_nullable_flag_field(seq.colors, seq.no_colors, f"sequences[{idx}].colors"),
                _format_nullable_flag_field(seq.letters, seq.no_letters, f"sequences[{idx}].letters"),
                _format_nullable_flag_field(seq.editing, seq.no_editing, f"sequences[{idx}].editing"),
                _sanitize_export_cell(seq.genre, f"sequences[{idx}].genre"),
                _sanitize_export_cell(seq.characters, f"sequences[{idx}].characters"),
                _sanitize_export_cell(seq.job_number, f"sequences[{idx}].job_number"),
                _sanitize_export_cell(seq.reprint_notes, f"sequences[{idx}].reprint_notes"),
                _sanitize_export_cell(seq.synopsis, f"sequences[{idx}].synopsis"),
                _sanitize_export_cell(seq.notes, f"sequences[{idx}].notes"),
            ]
        )

    # Upstream comics.org `import_issue_from_file` expects line 1 = issue, lines 2+ = sequences.
    issue_tsv_content = _encode_headerless_rows([issue_row, *sequence_rows])
    # Upstream comics.org `import_sequences_from_file` expects sequence lines only (no header).
    sequences_tsv_content = _encode_headerless_rows(sequence_rows)
    validation_report = validate_issue_draft(draft)

    return TsvExportBundle(
        issue_tsv_filename="issue.tsv",
        sequences_tsv_filename="sequences.tsv",
        issue_tsv_content=issue_tsv_content,
        sequences_tsv_content=sequences_tsv_content,
        encoding="utf-8",
        validation_report=validation_report,
    )


def _decode_and_guard_tsv(raw: str | bytes, label: str) -> list[str]:
    if isinstance(raw, bytes):
        if len(raw) > MAX_TSV_BYTES:
            raise TsvImportError(
                f"{label} exceeds maximum allowed size of {MAX_TSV_BYTES} bytes.",
                code="PAYLOAD_TOO_LARGE",
            )
        if raw.startswith(b"\xef\xbb\xbf"):
            raise TsvImportError(
                f"{label} contains a UTF-8 BOM; save as UTF-8 without BOM.",
                code="BOM_NOT_ALLOWED",
            )
        try:
            text = raw.decode("utf-8", errors="strict")
        except UnicodeDecodeError as exc:
            raise TsvImportError(
                f"{label} is not valid UTF-8.",
                code="INVALID_UTF8",
            ) from exc
    elif isinstance(raw, str):
        if raw.startswith("\ufeff"):
            raise TsvImportError(
                f"{label} contains a UTF-8 BOM; save as UTF-8 without BOM.",
                code="BOM_NOT_ALLOWED",
            )
        try:
            encoded = raw.encode("utf-8", errors="strict")
        except UnicodeEncodeError as exc:
            raise TsvImportError(
                f"{label} contains invalid Unicode characters.",
                code="INVALID_UTF8",
            ) from exc
        if len(encoded) > MAX_TSV_BYTES:
            raise TsvImportError(
                f"{label} exceeds maximum allowed size of {MAX_TSV_BYTES} bytes.",
                code="PAYLOAD_TOO_LARGE",
            )
        text = raw
    else:
        raise TsvImportError(
            f"{label} must be a UTF-8 string or bytes.",
            code="INVALID_INPUT_TYPE",
        )

    # Upstream comics.org `export_issue_to_file` emits CRLF (`\r\n`); normalize cleanly,
    # while still rejecting lone `\r` or other disallowed control characters.
    text = text.replace("\r\n", "\n")
    if "\r" in text:
        raise TsvImportError(
            f"{label} contains stray carriage return (\\r); use standard line endings.",
            code="INVALID_LINE_ENDING",
        )

    for ch in text:
        if ch in ("\t", "\n"):
            continue
        code = ord(ch)
        if code < 32 or code == 127 or (0x80 <= code <= 0x9F):
            raise TsvImportError(
                f"{label} contains disallowed control characters.",
                code="CONTROL_CHAR_CORRUPTION",
            )

    if not text.strip():
        return []

    lines = text.rstrip("\n").split("\n")
    for idx, line in enumerate(lines, start=1):
        if not line.strip():
            raise TsvImportError(
                f"{label} contains an embedded empty line at row {idx}.",
                code="EMPTY_LINE",
                row_number=idx,
            )
    return lines


def _parse_page_count(raw: str, field_path: str, row_number: int) -> tuple[float | None, bool]:
    val = raw.strip()
    if not val:
        return None, False
    if val == "?":
        return None, True
    uncertain = val.endswith("?")
    num_str = val[:-1].strip() if uncertain else val
    try:
        parsed = float(num_str)
    except ValueError as exc:
        raise TsvImportError(
            f"Invalid page_count value '{raw}' at row {row_number}.",
            code="INVALID_PAGE_COUNT",
            field_path=field_path,
            row_number=row_number,
        ) from exc
    if parsed < 0:
        raise TsvImportError(
            f"Negative page_count '{raw}' is not allowed at row {row_number}.",
            code="INVALID_PAGE_COUNT",
            field_path=field_path,
            row_number=row_number,
        )
    return parsed, uncertain


def _parse_nullable_flag_field(raw: str) -> tuple[str, bool]:
    if raw.strip().lower() == "none":
        return "", True
    return raw.strip(), False


def _parse_volume_field(raw: str) -> tuple[str, bool]:
    cleaned = raw.strip()
    if not cleaned or cleaned.lower() == "none":
        return "", True
    return cleaned, False


def _parse_sequence_title(raw: str) -> tuple[str, bool]:
    cleaned = raw.strip()
    if len(cleaned) >= 2 and cleaned.startswith("[") and cleaned.endswith("]"):
        return cleaned[1:-1], True
    return cleaned, False


def _parse_sequence_lines(
    data_lines: list[str],
    label: str,
    start_row_number: int = 1,
) -> list[SequenceDraft]:
    if len(data_lines) > MAX_SEQUENCE_ROWS:
        raise TsvImportError(
            f"{label} exceeds maximum of {MAX_SEQUENCE_ROWS} sequence rows.",
            code="TOO_MANY_ROWS",
        )

    sequences: list[SequenceDraft] = []
    for seq_index, line in enumerate(data_lines):
        row_idx = start_row_number + seq_index
        cells = line.split("\t")
        if not (MIN_SEQUENCE_FIELDS <= len(cells) <= MAX_SEQUENCE_FIELDS):
            raise TsvImportError(
                f"{label} row {row_idx} has {len(cells)} columns; expected between {MIN_SEQUENCE_FIELDS} and {MAX_SEQUENCE_FIELDS}.",
                code="MALFORMED_ROW",
                row_number=row_idx,
            )
        padded = cells + [""] * (MAX_SEQUENCE_FIELDS - len(cells))
        seq_map = dict(zip(UPSTREAM_SEQUENCE_EXTENDED_FIELDS, padded))

        raw_type = seq_map["type"].strip().lower()
        if raw_type in _IMPORT_STORY_TYPE_ALIASES:
            story_type = _IMPORT_STORY_TYPE_ALIASES[raw_type]
        else:
            try:
                story_type = StoryType(raw_type)
            except ValueError as exc:
                raise TsvImportError(
                    f"Invalid story type '{seq_map['type']}' at row {row_idx}.",
                    code="INVALID_STORY_TYPE",
                    field_path=f"sequences[{seq_index}].story_type",
                    row_number=row_idx,
                ) from exc

        title, title_inferred = _parse_sequence_title(seq_map["title"])
        seq_pages, seq_pages_uncertain = _parse_page_count(
            seq_map["page_count"], f"sequences[{seq_index}].page_count", row_idx
        )
        script, no_script = _parse_nullable_flag_field(seq_map["script"])
        pencils, no_pencils = _parse_nullable_flag_field(seq_map["pencils"])
        inks, no_inks = _parse_nullable_flag_field(seq_map["inks"])
        colors, no_colors = _parse_nullable_flag_field(seq_map["colors"])
        letters, no_letters = _parse_nullable_flag_field(seq_map["letters"])
        seq_editing, no_seq_editing = _parse_nullable_flag_field(seq_map["editing"])

        sequences.append(
            SequenceDraft(
                sequence_number=seq_index,
                story_type=story_type,
                title=title,
                title_inferred=title_inferred,
                feature=seq_map["feature"].strip(),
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
                genre=seq_map["genre"].strip(),
                characters=seq_map["characters"].strip(),
                job_number=seq_map["job_number"].strip(),
                reprint_notes=seq_map["reprint_notes"].strip(),
                synopsis=seq_map["synopsis"].strip(),
                notes=seq_map["notes"].strip(),
            )
        )
    return sequences


def import_tsv_to_draft(
    issue_tsv: str,
    sequences_tsv: str | None = None,
) -> IssueDraft:
    """Parse upstream headerless UTF-8 GCD issue.tsv (and optional sequences.tsv) into IssueDraft."""
    issue_lines = _decode_and_guard_tsv(issue_tsv, "issue.tsv")
    if not issue_lines:
        raise TsvImportError(
            "issue.tsv must contain an issue data row.",
            code="MISSING_ISSUE_ROW",
        )

    issue_cells = issue_lines[0].split("\t")
    if not (MIN_ISSUE_FIELDS <= len(issue_cells) <= MAX_ISSUE_FIELDS):
        raise TsvImportError(
            f"issue.tsv row 1 has {len(issue_cells)} columns; expected between {MIN_ISSUE_FIELDS} and {MAX_ISSUE_FIELDS}.",
            code="MALFORMED_ROW",
            row_number=1,
        )

    padded_issue = issue_cells + [""] * (MAX_ISSUE_FIELDS - len(issue_cells))
    issue_map = dict(zip(UPSTREAM_ISSUE_EXTENDED_FIELDS, padded_issue))

    volume, no_volume = _parse_volume_field(issue_map["volume"])
    editing, no_editing = _parse_nullable_flag_field(issue_map["editing"])
    isbn, no_isbn = _parse_nullable_flag_field(issue_map["isbn"])
    barcode, no_barcode = _parse_nullable_flag_field(issue_map["barcode"])
    indicia_printer_not_printed = issue_map["indicia_printer"].strip().lower() == "none"
    rating, no_rating = _parse_nullable_flag_field(issue_map["rating"])
    issue_page_count, issue_page_uncertain = _parse_page_count(
        issue_map["page_count"], "issue.page_count", 1
    )

    if sequences_tsv is not None and sequences_tsv.strip() != "":
        seq_lines = _decode_and_guard_tsv(sequences_tsv, "sequences.tsv")
        sequences = _parse_sequence_lines(seq_lines, "sequences.tsv", start_row_number=1)
    elif len(issue_lines) > 1:
        sequences = _parse_sequence_lines(issue_lines[1:], "issue.tsv", start_row_number=2)
    else:
        sequences = []

    return IssueDraft(
        number=issue_map["number"].strip(),
        volume=volume,
        no_volume=no_volume,
        indicia_publisher=issue_map["indicia_publisher"].strip(),
        brand=issue_map["brand_emblem"].strip(),
        publication_date=issue_map["publication_date"].strip(),
        key_date=issue_map["key_date"].strip(),
        indicia_frequency=issue_map["indicia_frequency"].strip(),
        price=issue_map["price"].strip(),
        page_count=issue_page_count,
        page_count_uncertain=issue_page_uncertain,
        editing=editing,
        no_editing=no_editing,
        isbn=isbn,
        no_isbn=no_isbn,
        notes=issue_map["notes"].strip(),
        barcode=barcode,
        no_barcode=no_barcode,
        on_sale_date=issue_map["on_sale_date"].strip(),
        rating=rating,
        no_rating=no_rating,
        indicia_printer_not_printed=indicia_printer_not_printed,
        sequences=sequences,
    )
