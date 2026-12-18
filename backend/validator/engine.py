"""GCD Style-Guide Rule Engine & New-Indexer Rule Coach."""

from __future__ import annotations

import re
from typing import Iterable

from shared.schemas.models import (
    CreditRole,
    IssueDraft,
    StoryType,
    ValidationIssue,
    ValidationReport,
    ValidationSeverity,
)

from .exceptions import ValidationEngineError

_PRICE_PART_RE = re.compile(r"^\d+(?:\.\d{1,2})?\s+[A-Z]{3}$")
_KEY_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_ISBN10_RE = re.compile(r"^\d{9}[\dXx]$")
_ISBN13_RE = re.compile(r"^(?:978|979)\d{10}$")
_SMART_QUOTES = frozenset({"\u2018", "\u2019", "\u201c", "\u201d"})
_VALID_BARCODE_LENGTHS = frozenset({12, 13, 17, 18})
_WHOLE_ISSUE_DESIGN_CREDIT_RE = re.compile(
    r"\b(production\s+design|book\s+design|art\s+direction|logo\s+design|publication\s+design|graphic\s+design)\b",
    re.IGNORECASE,
)
_PAREN_QUALIFIER_RE = re.compile(r"\([^)]*\)")


def _extract_credit_names(raw: str) -> set[str]:
    names: set[str] = set()
    for token in raw.split(";"):
        cleaned = _PAREN_QUALIFIER_RE.sub("", token).strip().lower()
        if cleaned and cleaned not in {"?", "none"}:
            names.add(cleaned)
    return names

_ISSUE_STRING_FIELDS = (
    "series_name",
    "publisher_name",
    "number",
    "volume",
    "indicia_publisher",
    "brand",
    "publication_date",
    "key_date",
    "indicia_frequency",
    "price",
    "editing",
    "barcode",
    "isbn",
    "on_sale_date",
    "notes",
)

_SEQUENCE_STRING_FIELDS = (
    "title",
    "feature",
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


def _has_disallowed_control_chars(value: str) -> bool:
    for ch in value:
        code = ord(ch)
        if ch in ("\t", "\n", "\r"):
            continue
        if code < 32 or code == 127 or (0x80 <= code <= 0x9F):
            return True
    return False


def _has_smart_quotes(value: str) -> bool:
    return any(ch in _SMART_QUOTES for ch in value)


def _check_tsv_string_field(
    field_path: str,
    value: str,
    issues: list[ValidationIssue],
) -> None:
    if "\t" in value:
        issues.append(
            ValidationIssue(
                rule_id="GCD-TSV-001",
                severity=ValidationSeverity.ERROR,
                field_path=field_path,
                message="Field contains a raw tab character (\\t), which breaks TSV column alignment.",
                coach_tip="Replace tab characters with regular spaces before exporting to GCD TSV.",
                example_fix=value.replace("\t", " "),
                doc_reference="https://docs.comics.org/wiki/Offline_Indexing",
            )
        )
    if "\n" in value or "\r" in value:
        issues.append(
            ValidationIssue(
                rule_id="GCD-TSV-002",
                severity=ValidationSeverity.ERROR,
                field_path=field_path,
                message="Field contains a raw newline character, which splits a TSV row across lines.",
                coach_tip="Keep TSV fields single-line; replace line breaks with spaces or semicolons.",
                example_fix=" ".join(value.splitlines()),
                doc_reference="https://docs.comics.org/wiki/Offline_Indexing",
            )
        )
    if _has_smart_quotes(value) or _has_disallowed_control_chars(value):
        issues.append(
            ValidationIssue(
                rule_id="GCD-TSV-003",
                severity=ValidationSeverity.WARNING,
                field_path=field_path,
                message="Field contains smart quotes or non-printable control characters.",
                coach_tip="Use plain ASCII quotes (' or \") and remove hidden control characters for clean GCD imports.",
                example_fix=(
                    value.replace("\u2018", "'")
                    .replace("\u2019", "'")
                    .replace("\u201c", '"')
                    .replace("\u201d", '"')
                ),
                doc_reference="https://docs.comics.org/wiki/Offline_Indexing",
            )
        )


def _validate_tsv_hygiene(draft: IssueDraft, issues: list[ValidationIssue]) -> None:
    for field_name in _ISSUE_STRING_FIELDS:
        _check_tsv_string_field(f"issue.{field_name}", getattr(draft, field_name), issues)

    for idx, seq in enumerate(draft.sequences):
        for field_name in _SEQUENCE_STRING_FIELDS:
            _check_tsv_string_field(
                f"sequences[{idx}].{field_name}",
                getattr(seq, field_name),
                issues,
            )


def _is_valid_price(price: str) -> bool:
    stripped = price.strip()
    if stripped == "none":
        return True
    parts = [part.strip() for part in stripped.split(";")]
    return bool(parts) and all(bool(_PRICE_PART_RE.match(part)) for part in parts)


def _validate_issue_metadata(draft: IssueDraft, issues: list[ValidationIssue]) -> None:
    if not draft.number.strip():
        issues.append(
            ValidationIssue(
                rule_id="GCD-ISSUE-001",
                severity=ValidationSeverity.ERROR,
                field_path="issue.number",
                message="Issue number is required.",
                coach_tip="Enter the issue number as printed on the cover or indicia, or '[nn]' if unnumbered.",
                example_fix="1",
                doc_reference="https://docs.comics.org/wiki/Issue_Number",
            )
        )

    if draft.gcd_series_id is None and not draft.series_name.strip():
        issues.append(
            ValidationIssue(
                rule_id="GCD-ISSUE-002",
                severity=ValidationSeverity.WARNING,
                field_path="issue.series_name",
                message="Series name or GCD series ID is missing.",
                coach_tip="Link this draft to a GCD series ID or enter the series name so it matches the target series.",
                example_fix="Cosmic Rangers",
                doc_reference="https://docs.comics.org/wiki/Series",
            )
        )

    if not draft.publication_date.strip():
        issues.append(
            ValidationIssue(
                rule_id="GCD-ISSUE-003",
                severity=ValidationSeverity.ERROR,
                field_path="issue.publication_date",
                message="Publication date is required.",
                coach_tip="Enter the cover or indicia date as printed (e.g., 'May 1985' or '[1985]' if inferred).",
                example_fix="May 1985",
                doc_reference="https://docs.comics.org/wiki/Publication_Date",
            )
        )

    if not draft.price.strip():
        issues.append(
            ValidationIssue(
                rule_id="GCD-ISSUE-004",
                severity=ValidationSeverity.ERROR,
                field_path="issue.price",
                message="Issue price is required.",
                coach_tip="Enter the cover price with a 3-letter ISO currency code (e.g., '0.75 USD'), or 'none' if free.",
                example_fix="0.75 USD",
                doc_reference="https://docs.comics.org/wiki/Price",
            )
        )
    elif not _is_valid_price(draft.price):
        issues.append(
            ValidationIssue(
                rule_id="GCD-ISSUE-005",
                severity=ValidationSeverity.ERROR,
                field_path="issue.price",
                message=f"Price '{draft.price}' does not match GCD currency format.",
                coach_tip="Use '<amount> <3-letter ISO currency>' (no '$' symbol), separated by ';' for multiple prices, or 'none'.",
                example_fix="0.75 USD",
                doc_reference="https://docs.comics.org/wiki/Price",
            )
        )

    if draft.page_count is None and not draft.page_count_uncertain:
        issues.append(
            ValidationIssue(
                rule_id="GCD-ISSUE-006",
                severity=ValidationSeverity.ERROR,
                field_path="issue.page_count",
                message="Issue page_count is required unless marked uncertain.",
                coach_tip="Count all pages including front and back covers, or enable page_count_uncertain if unknown.",
                example_fix="36",
                doc_reference="https://docs.comics.org/wiki/Page_Count",
            )
        )

    barcode = draft.barcode.strip()
    if draft.no_barcode and barcode:
        issues.append(
            ValidationIssue(
                rule_id="GCD-ISSUE-007",
                severity=ValidationSeverity.ERROR,
                field_path="issue.barcode",
                message="Barcode cannot be set when no_barcode is True.",
                coach_tip="Clear the barcode field or uncheck no_barcode.",
                example_fix="",
                doc_reference="https://docs.comics.org/wiki/Barcode",
            )
        )
    elif barcode:
        digits = barcode.replace("-", "").replace(" ", "")
        if not digits.isdigit() or len(digits) not in _VALID_BARCODE_LENGTHS:
            issues.append(
                ValidationIssue(
                    rule_id="GCD-ISSUE-007",
                    severity=ValidationSeverity.ERROR,
                    field_path="issue.barcode",
                    message=f"Barcode '{draft.barcode}' must be 12, 13, 17, or 18 digits (UPC/EAN).",
                    coach_tip="Enter the full UPC/EAN barcode digits without extra text.",
                    example_fix="75960602450600111",
                    doc_reference="https://docs.comics.org/wiki/Barcode",
                )
            )

    isbn = draft.isbn.strip()
    if draft.no_isbn and isbn:
        issues.append(
            ValidationIssue(
                rule_id="GCD-ISSUE-008",
                severity=ValidationSeverity.ERROR,
                field_path="issue.isbn",
                message="ISBN cannot be set when no_isbn is True.",
                coach_tip="Clear the ISBN field or uncheck no_isbn.",
                example_fix="",
                doc_reference="https://docs.comics.org/wiki/ISBN",
            )
        )
    elif isbn:
        compact_isbn = isbn.replace("-", "").replace(" ", "")
        if not (_ISBN10_RE.match(compact_isbn) or _ISBN13_RE.match(compact_isbn)):
            issues.append(
                ValidationIssue(
                    rule_id="GCD-ISSUE-008",
                    severity=ValidationSeverity.ERROR,
                    field_path="issue.isbn",
                    message=f"ISBN '{draft.isbn}' is not a valid ISBN-10 or ISBN-13 format.",
                    coach_tip="Enter a valid 10-character ISBN or 13-digit ISBN starting with 978 or 979.",
                    example_fix="978-0-7851-0000-3",
                    doc_reference="https://docs.comics.org/wiki/ISBN",
                )
            )

    key_date = draft.key_date.strip()
    if key_date and not _KEY_DATE_RE.match(key_date):
        issues.append(
            ValidationIssue(
                rule_id="GCD-ISSUE-009",
                severity=ValidationSeverity.WARNING,
                field_path="issue.key_date",
                message=f"Key date '{draft.key_date}' should use YYYY-MM-DD format.",
                coach_tip="Use YYYY-MM-DD (with '00' for unknown month or day, e.g., '1985-05-00').",
                example_fix="1985-05-00",
                doc_reference="https://docs.comics.org/wiki/Key_Date",
            )
        )

    notes_text = draft.notes.strip()
    design_match = _WHOLE_ISSUE_DESIGN_CREDIT_RE.search(notes_text) if notes_text else None
    if design_match:
        role_label = re.sub(r"\s+", " ", design_match.group(1)).lower()
        issues.append(
            ValidationIssue(
                rule_id="GCD-EDIT-002",
                severity=ValidationSeverity.WARNING,
                field_path="issue.notes",
                message=(
                    f"Whole-issue '{role_label}' credit found in issue.notes; "
                    "move it to issue.editing."
                ),
                coach_tip=(
                    "GCD treats whole-issue creative/design work (production design, book design, "
                    "art direction, logo design) as an Issue Editing credit with a lowercase "
                    "role description rather than an Issue Note."
                ),
                example_fix=f"Erika Schnatz ({role_label})",
                doc_reference="https://docs.comics.org/wiki/Editing",
            )
        )


def _validate_sequences(draft: IssueDraft, issues: list[ValidationIssue]) -> None:
    if not draft.sequences:
        issues.append(
            ValidationIssue(
                rule_id="GCD-SEQ-001",
                severity=ValidationSeverity.ERROR,
                field_path="sequences",
                message="Issue must contain at least one sequence.",
                coach_tip="Add sequence 0 for the cover and sequence 1+ for interior stories or features.",
                example_fix="Sequence 0 (cover), Sequence 1 (comic story)",
                doc_reference="https://docs.comics.org/wiki/Sequence",
            )
        )
        return

    issue_editors = _extract_credit_names(draft.editing) if draft.editing.strip() else set()
    seen_numbers: set[int] = set()
    for idx, seq in enumerate(draft.sequences):
        if issue_editors and seq.editing.strip():
            seq_editors = _extract_credit_names(seq.editing)
            if seq_editors and seq_editors.issubset(issue_editors):
                issues.append(
                    ValidationIssue(
                        rule_id="GCD-EDIT-003",
                        severity=ValidationSeverity.WARNING,
                        field_path=f"sequences[{idx}].editing",
                        message="Sequence editing duplicates issue-level editing credits.",
                        coach_tip=(
                            "Per GCD standards, only enter sequence-level editing when a sequence has a "
                            "DIFFERENT editor from the whole issue. Otherwise clear sequence editing and check no_editing=True."
                        ),
                        example_fix="none",
                        doc_reference="https://docs.comics.org/wiki/Editing",
                    )
                )
        if seq.story_type not in StoryType:
            issues.append(
                ValidationIssue(
                    rule_id="GCD-SEQ-009",
                    severity=ValidationSeverity.ERROR,
                    field_path=f"sequences[{idx}].story_type",
                    message=f"Invalid story type '{seq.story_type}'.",
                    coach_tip="Choose one of the standard GCD story types such as 'cover' or 'comic story'.",
                    example_fix=StoryType.COMIC_STORY.value,
                    doc_reference="https://docs.comics.org/wiki/Sequence_Type",
                )
            )

        if seq.sequence_number in seen_numbers:
            issues.append(
                ValidationIssue(
                    rule_id="GCD-SEQ-002",
                    severity=ValidationSeverity.ERROR,
                    field_path=f"sequences[{idx}].sequence_number",
                    message=f"Duplicate sequence_number {seq.sequence_number}.",
                    coach_tip="Each sequence in an issue must have a unique sequence_number starting at 0.",
                    example_fix=str(idx),
                    doc_reference="https://docs.comics.org/wiki/Sequence",
                )
            )
        else:
            seen_numbers.add(seq.sequence_number)
            if seq.sequence_number != idx:
                issues.append(
                    ValidationIssue(
                        rule_id="GCD-SEQ-003",
                        severity=ValidationSeverity.WARNING,
                        field_path=f"sequences[{idx}].sequence_number",
                        message=f"Sequence number {seq.sequence_number} is out of order (expected {idx}).",
                        coach_tip="Number sequences consecutively starting at 0 (0 for cover, 1, 2, ...).",
                        example_fix=str(idx),
                        doc_reference="https://docs.comics.org/wiki/Sequence",
                    )
                )

        if seq.page_count is None and not seq.page_count_uncertain:
            issues.append(
                ValidationIssue(
                    rule_id="GCD-SEQ-007",
                    severity=ValidationSeverity.WARNING,
                    field_path=f"sequences[{idx}].page_count",
                    message="Sequence page_count is missing and not marked uncertain.",
                    coach_tip="Record the page count for every sequence so the issue total reconciles.",
                    example_fix="1",
                    doc_reference="https://docs.comics.org/wiki/Page_Count",
                )
            )

        if seq.story_type in (StoryType.CREDITS_TITLE_PAGE, StoryType.BLANK_PAGES) and seq.feature.strip():
            issues.append(
                ValidationIssue(
                    rule_id="GCD-SEQ-008",
                    severity=ValidationSeverity.ERROR,
                    field_path=f"sequences[{idx}].feature",
                    message=f"Sequence type '{seq.story_type.value}' cannot have a feature on comics.org.",
                    coach_tip=(
                        "Clear the Feature field on credits/title pages and blank pages — "
                        "comics.org rejects submissions if feature is populated on those sequence types."
                    ),
                    example_fix="",
                    doc_reference="https://docs.comics.org/wiki/Feature",
                )
            )

        if seq.story_type in (StoryType.COMIC_STORY, StoryType.COVER) and not seq.feature.strip():
            issues.append(
                ValidationIssue(
                    rule_id="GCD-SEQ-004",
                    severity=ValidationSeverity.WARNING,
                    field_path=f"sequences[{idx}].feature",
                    message="Feature is blank on cover or comic story sequence.",
                    coach_tip="Enter the recurring series or character feature name (e.g., 'Cosmic Rangers').",
                    example_fix=draft.series_name or "Cosmic Rangers",
                    doc_reference="https://docs.comics.org/wiki/Feature",
                )
            )

        if seq.story_type == StoryType.COMIC_STORY:
            if not seq.genre.strip():
                issues.append(
                    ValidationIssue(
                        rule_id="GCD-SEQ-005",
                        severity=ValidationSeverity.WARNING,
                        field_path=f"sequences[{idx}].genre",
                        message="Genre is blank on comic story sequence.",
                        coach_tip="Add one or more GCD genres separated by semicolons (e.g., 'superhero; science fiction').",
                        example_fix="science fiction",
                        doc_reference="https://docs.comics.org/wiki/Genre",
                    )
                )
            if not seq.characters.strip():
                issues.append(
                    ValidationIssue(
                        rule_id="GCD-SEQ-006",
                        severity=ValidationSeverity.WARNING,
                        field_path=f"sequences[{idx}].characters",
                        message="Characters field is blank on comic story sequence.",
                        coach_tip="List the main characters appearing in the story, separated by semicolons.",
                        example_fix="Captain Nova; Commander Vance",
                        doc_reference="https://docs.comics.org/wiki/Characters",
                    )
                )


def _validate_credits(draft: IssueDraft, issues: list[ValidationIssue]) -> None:
    if draft.no_editing and draft.editing.strip():
        issues.append(
            ValidationIssue(
                rule_id="GCD-CREDIT-002",
                severity=ValidationSeverity.ERROR,
                field_path="issue.editing",
                message="Issue editing cannot be populated when no_editing is True.",
                coach_tip="Either clear issue.editing or uncheck no_editing.",
                example_fix="",
                doc_reference="https://docs.comics.org/wiki/Credits",
            )
        )

    for idx, seq in enumerate(draft.sequences):
        for role in CreditRole:
            role_name = role.value
            val = getattr(seq, role_name).strip()
            no_flag = bool(getattr(seq, f"no_{role_name}"))
            has_linked = any(
                c.role == role and c.creator_name.strip() for c in seq.linked_credits
            )
            field_path = f"sequences[{idx}].{role_name}"

            if (val or has_linked) and no_flag:
                issues.append(
                    ValidationIssue(
                        rule_id="GCD-CREDIT-002",
                        severity=ValidationSeverity.ERROR,
                        field_path=field_path,
                        message=f"Cannot specify both a {role_name} credit and no_{role_name}=True.",
                        coach_tip=f"Remove the {role_name} text or uncheck no_{role_name}.",
                        example_fix="",
                        doc_reference="https://docs.comics.org/wiki/Credits",
                    )
                )
                continue

            if val == "?":
                issues.append(
                    ValidationIssue(
                        rule_id="GCD-CREDIT-003",
                        severity=ValidationSeverity.INFO,
                        field_path=field_path,
                        message=f"Credit for {role_name} is marked '?' (unknown).",
                        coach_tip="Using '?' is valid when the creator is unknown; update it if you identify them later.",
                        example_fix="Alex Rivera",
                        doc_reference="https://docs.comics.org/wiki/Credits",
                    )
                )

            if seq.story_type == StoryType.COMIC_STORY:
                if not val and not no_flag and not has_linked:
                    issues.append(
                        ValidationIssue(
                            rule_id="GCD-CREDIT-001",
                            severity=ValidationSeverity.ERROR,
                            field_path=field_path,
                            message=f"Comic story sequence is missing required '{role_name}' credit.",
                            coach_tip=(
                                f"Enter the {role_name} creator name, '?' if unknown, or set no_{role_name}=True "
                                "if this role does not apply (never leave blank)."
                            ),
                            example_fix="?" if role_name != "colors" else "no_colors=True",
                            doc_reference="https://docs.comics.org/wiki/Credits",
                        )
                    )
            elif seq.story_type == StoryType.COVER and role == CreditRole.PENCILS:
                if not val and not no_flag and not has_linked:
                    issues.append(
                        ValidationIssue(
                            rule_id="GCD-CREDIT-004",
                            severity=ValidationSeverity.WARNING,
                            field_path=field_path,
                            message="Cover sequence is missing 'pencils' credit.",
                            coach_tip="Enter the cover penciller, '?' if unknown, or set no_pencils=True for photo/text covers.",
                            example_fix="Samira Chen",
                            doc_reference="https://docs.comics.org/wiki/Cover",
                        )
                    )


def _validate_page_reconciliation(draft: IssueDraft, issues: list[ValidationIssue]) -> None:
    if draft.page_count_uncertain:
        issues.append(
            ValidationIssue(
                rule_id="GCD-PAGE-002",
                severity=ValidationSeverity.WARNING,
                field_path="issue.page_count",
                message="Issue page_count is marked uncertain.",
                coach_tip="Verify the total page count (including covers) against a physical or digital copy.",
                example_fix="36",
                doc_reference="https://docs.comics.org/wiki/Page_Count",
            )
        )

    for idx, seq in enumerate(draft.sequences):
        if seq.page_count_uncertain:
            issues.append(
                ValidationIssue(
                    rule_id="GCD-PAGE-002",
                    severity=ValidationSeverity.WARNING,
                    field_path=f"sequences[{idx}].page_count",
                    message="Sequence page_count is marked uncertain.",
                    coach_tip="Confirm the exact page count for this sequence when possible.",
                    example_fix="1",
                    doc_reference="https://docs.comics.org/wiki/Page_Count",
                )
            )

    if draft.page_count is not None and draft.sequences:
        seq_total = sum(
            seq.page_count for seq in draft.sequences if seq.page_count is not None
        )
        if abs(seq_total - draft.page_count) > 1e-6:
            issues.append(
                ValidationIssue(
                    rule_id="GCD-PAGE-001",
                    severity=ValidationSeverity.WARNING,
                    field_path="issue.page_count",
                    message=(
                        f"Sum of sequence page counts ({seq_total:g}) does not match "
                        f"issue page_count ({draft.page_count:g})."
                    ),
                    coach_tip="Sequence page counts (including covers and ads) should add up to the total issue page count.",
                    example_fix=f"{seq_total:g}",
                    doc_reference="https://docs.comics.org/wiki/Page_Count",
                )
            )


def _build_report(issues: Iterable[ValidationIssue]) -> ValidationReport:
    issue_list = list(issues)
    error_count = sum(1 for item in issue_list if item.severity == ValidationSeverity.ERROR)
    warning_count = sum(1 for item in issue_list if item.severity == ValidationSeverity.WARNING)
    info_count = sum(1 for item in issue_list if item.severity == ValidationSeverity.INFO)
    return ValidationReport(
        is_valid=(error_count == 0),
        error_count=error_count,
        warning_count=warning_count,
        info_count=info_count,
        issues=issue_list,
    )


def validate_issue_draft(draft: IssueDraft) -> ValidationReport:
    """Validate an IssueDraft against GCD style-guide rules and TSV hygiene checks."""
    if not isinstance(draft, IssueDraft):
        raise ValidationEngineError(
            "Invalid draft payload: expected an IssueDraft instance.",
            code="INVALID_DRAFT_TYPE",
        )

    issues: list[ValidationIssue] = []
    _validate_tsv_hygiene(draft, issues)
    _validate_issue_metadata(draft, issues)
    _validate_sequences(draft, issues)
    _validate_credits(draft, issues)
    _validate_page_reconciliation(draft, issues)
    return _build_report(issues)
