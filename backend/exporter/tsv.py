"""UTF-8 GCD Issue & Sequences TSV importer and exporter."""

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

ISSUE_FIELDS: tuple[str, ...] = (
    "number",
    "volume",
    "indicia_publisher",
    "brand",
    "publication_date",
    "key_date",
    "indicia_frequency",
    "price",
    "page_count",
    "editing",
    "barcode",
    "isbn",
    "on_sale_date",
    "notes",
)

SEQUENCE_FIELDS: tuple[str, ...] = (
    "sequence_number",
    "type",
    "title",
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
    "synopsis",
    "reprint_notes",
    "notes",
)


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


def _format_sequence_title(seq: SequenceDraft, idx: int) -> str:
    title = _sanitize_export_cell(seq.title, f"sequences[{idx}].title")
    if seq.title_inferred and title:
        if title.startswith("[") and title.endswith("]"):
            return title
        return f"[{title}]"
    return title


def _encode_tsv_rows(header: tuple[str, ...], rows: list[list[str]]) -> str:
    lines = ["\t".join(header)]
    for row in rows:
        lines.append("\t".join(row))
    return "\n".join(lines) + "\n"


def export_issue_tsv_bundle(draft: IssueDraft) -> TsvExportBundle:
    """Serialize an IssueDraft into UTF-8 (no BOM, \\n) GCD issue.tsv and sequences.tsv."""
    if not isinstance(draft, IssueDraft):
        raise TsvExportError(
            "Invalid draft payload: expected an IssueDraft instance.",
            code="INVALID_DRAFT_TYPE",
        )

    issue_row = [
        _sanitize_export_cell(draft.number, "issue.number"),
        _format_nullable_flag_field(draft.volume, draft.no_volume, "issue.volume"),
        _sanitize_export_cell(draft.indicia_publisher, "issue.indicia_publisher"),
        _sanitize_export_cell(draft.brand, "issue.brand"),
        _sanitize_export_cell(draft.publication_date, "issue.publication_date"),
        _sanitize_export_cell(draft.key_date, "issue.key_date"),
        _sanitize_export_cell(draft.indicia_frequency, "issue.indicia_frequency"),
        _sanitize_export_cell(draft.price, "issue.price"),
        _format_page_count(draft.page_count, draft.page_count_uncertain),
        _format_nullable_flag_field(draft.editing, draft.no_editing, "issue.editing"),
        _format_nullable_flag_field(draft.barcode, draft.no_barcode, "issue.barcode"),
        _format_nullable_flag_field(draft.isbn, draft.no_isbn, "issue.isbn"),
        _sanitize_export_cell(draft.on_sale_date, "issue.on_sale_date"),
        _sanitize_export_cell(draft.notes, "issue.notes"),
    ]

    sequence_rows: list[list[str]] = []
    for idx, seq in enumerate(draft.sequences):
        sequence_rows.append(
            [
                str(seq.sequence_number),
                _sanitize_export_cell(seq.story_type.value, f"sequences[{idx}].story_type"),
                _format_sequence_title(seq, idx),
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
                _sanitize_export_cell(seq.synopsis, f"sequences[{idx}].synopsis"),
                _sanitize_export_cell(seq.reprint_notes, f"sequences[{idx}].reprint_notes"),
                _sanitize_export_cell(seq.notes, f"sequences[{idx}].notes"),
            ]
        )

    issue_tsv_content = _encode_tsv_rows(ISSUE_FIELDS, [issue_row])
    sequences_tsv_content = _encode_tsv_rows(SEQUENCE_FIELDS, sequence_rows)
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

    if "\r" in text:
        raise TsvImportError(
            f"{label} contains carriage return (\\r); use Unix (\\n) line endings.",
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

    return text.rstrip("\n").split("\n")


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
    if raw.strip() == "none":
        return "", True
    return raw, False


def _parse_sequence_title(raw: str) -> tuple[str, bool]:
    if len(raw) >= 2 and raw.startswith("[") and raw.endswith("]"):
        return raw[1:-1], True
    return raw, False


def import_tsv_to_draft(
    issue_tsv: str,
    sequences_tsv: str | None = None,
) -> IssueDraft:
    """Parse UTF-8 GCD issue.tsv and optional sequences.tsv into a canonical IssueDraft."""
    issue_lines = _decode_and_guard_tsv(issue_tsv, "issue.tsv")
    if len(issue_lines) < 2:
        raise TsvImportError(
            "issue.tsv must include a header row and exactly one issue data row.",
            code="MISSING_ISSUE_ROW",
        )
    if len(issue_lines) > 2:
        raise TsvImportError(
            "issue.tsv must contain exactly one issue data row.",
            code="MULTIPLE_ISSUE_ROWS",
            row_number=3,
        )

    issue_header = issue_lines[0].split("\t")
    if tuple(issue_header) != ISSUE_FIELDS:
        raise TsvImportError(
            "issue.tsv header columns do not match the GCD issue TSV specification.",
            code="INVALID_HEADER",
            row_number=1,
        )

    issue_cells = issue_lines[1].split("\t")
    if len(issue_cells) != len(ISSUE_FIELDS):
        raise TsvImportError(
            f"issue.tsv row 2 has {len(issue_cells)} columns; expected {len(ISSUE_FIELDS)}.",
            code="MALFORMED_ROW",
            row_number=2,
        )

    issue_map = dict(zip(ISSUE_FIELDS, issue_cells))
    volume, no_volume = _parse_nullable_flag_field(issue_map["volume"])
    editing, no_editing = _parse_nullable_flag_field(issue_map["editing"])
    barcode, no_barcode = _parse_nullable_flag_field(issue_map["barcode"])
    isbn, no_isbn = _parse_nullable_flag_field(issue_map["isbn"])
    issue_page_count, issue_page_uncertain = _parse_page_count(
        issue_map["page_count"], "issue.page_count", 2
    )

    sequences: list[SequenceDraft] = []
    if sequences_tsv is not None and sequences_tsv != "":
        seq_lines = _decode_and_guard_tsv(sequences_tsv, "sequences.tsv")
        if seq_lines:
            seq_header = seq_lines[0].split("\t")
            if tuple(seq_header) != SEQUENCE_FIELDS:
                raise TsvImportError(
                    "sequences.tsv header columns do not match the GCD sequences TSV specification.",
                    code="INVALID_HEADER",
                    row_number=1,
                )
            data_lines = seq_lines[1:]
            if len(data_lines) > MAX_SEQUENCE_ROWS:
                raise TsvImportError(
                    f"sequences.tsv exceeds maximum of {MAX_SEQUENCE_ROWS} sequence rows.",
                    code="TOO_MANY_ROWS",
                )
            for row_idx, line in enumerate(data_lines, start=2):
                cells = line.split("\t")
                if len(cells) != len(SEQUENCE_FIELDS):
                    raise TsvImportError(
                        f"sequences.tsv row {row_idx} has {len(cells)} columns; expected {len(SEQUENCE_FIELDS)}.",
                        code="MALFORMED_ROW",
                        row_number=row_idx,
                    )
                seq_map = dict(zip(SEQUENCE_FIELDS, cells))
                seq_index = row_idx - 2

                try:
                    seq_num = int(seq_map["sequence_number"].strip())
                except ValueError as exc:
                    raise TsvImportError(
                        f"Invalid sequence_number '{seq_map['sequence_number']}' at row {row_idx}.",
                        code="INVALID_SEQUENCE_NUMBER",
                        field_path=f"sequences[{seq_index}].sequence_number",
                        row_number=row_idx,
                    ) from exc
                if seq_num < 0:
                    raise TsvImportError(
                        f"Negative sequence_number {seq_num} at row {row_idx}.",
                        code="INVALID_SEQUENCE_NUMBER",
                        field_path=f"sequences[{seq_index}].sequence_number",
                        row_number=row_idx,
                    )

                try:
                    story_type = StoryType(seq_map["type"].strip())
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
                        sequence_number=seq_num,
                        story_type=story_type,
                        title=title,
                        title_inferred=title_inferred,
                        feature=seq_map["feature"],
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
                        genre=seq_map["genre"],
                        characters=seq_map["characters"],
                        job_number=seq_map["job_number"],
                        synopsis=seq_map["synopsis"],
                        reprint_notes=seq_map["reprint_notes"],
                        notes=seq_map["notes"],
                    )
                )

    return IssueDraft(
        number=issue_map["number"],
        volume=volume,
        no_volume=no_volume,
        indicia_publisher=issue_map["indicia_publisher"],
        brand=issue_map["brand"],
        publication_date=issue_map["publication_date"],
        key_date=issue_map["key_date"],
        indicia_frequency=issue_map["indicia_frequency"],
        price=issue_map["price"],
        page_count=issue_page_count,
        page_count_uncertain=issue_page_uncertain,
        editing=editing,
        no_editing=no_editing,
        barcode=barcode,
        no_barcode=no_barcode,
        isbn=isbn,
        no_isbn=no_isbn,
        on_sale_date=issue_map["on_sale_date"],
        notes=issue_map["notes"],
        sequences=sequences,
    )
