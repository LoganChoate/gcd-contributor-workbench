"""Canonical Pydantic v2 contracts shared across all backend modules and API routes.

LOCKED CONTRACT: Update this file and shared/schemas/types.ts together before
changing payload shapes across parallel worker modules.
"""

from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Literal

from pydantic import BaseModel, Field


# ---------------------------------------------------------------------------
# Core GCD Enums
# ---------------------------------------------------------------------------


class StoryType(str, Enum):
    COVER = "cover"
    COMIC_STORY = "comic story"
    TEXT_STORY = "text story"
    TEXT_ARTICLE = "text article"
    LETTERS_PAGE = "letters page"
    ADVERTISEMENT = "advertisement"
    PINUP = "pinup"
    COVER_REPRINT = "cover reprint"
    CARTOON = "cartoon"
    CREDITS_TITLE_PAGE = "credits, title page"
    BLANK_PAGES = "blank page(s)"
    PROMO = "promo (ad from the publisher)"
    STATEMENT_OF_OWNERSHIP = "statement of ownership"
    ILLUSTRATION = "illustration"
    OTHER = "other"


class CreditRole(str, Enum):
    SCRIPT = "script"
    PENCILS = "pencils"
    INKS = "inks"
    COLORS = "colors"
    LETTERS = "letters"
    EDITING = "editing"


class ValidationSeverity(str, Enum):
    ERROR = "error"
    WARNING = "warning"
    INFO = "info"


class CompletenessStatus(str, Enum):
    COMPLETE = "complete"
    PARTIAL = "partial"
    SKELETON = "skeleton"


class GapCategory(str, Enum):
    UNINDEXED = "unindexed"
    MISSING_PAGE_COUNT = "missing_page_count"
    MISSING_BARCODE_OR_ISBN = "missing_barcode_or_isbn"
    MISSING_PUBLICATION_DATE = "missing_publication_date"
    MISSING_PRICE = "missing_price"
    MISSING_INDICIA_PUBLISHER = "missing_indicia_publisher"
    UNLINKED_CREATORS = "unlinked_creators"
    MISSING_STORY_CREDITS = "missing_story_credits"
    MISSING_SYNOPSIS = "missing_synopsis"
    MISSING_CHARACTERS_OR_GENRE = "missing_characters_or_genre"
    PAGE_TOTAL_MISMATCH = "page_total_mismatch"


class EffortTier(str, Enum):
    QUICK_WIN = "quick_win"  # e.g., barcode, page count, creator link (< 2 min)
    STANDARD = "standard"  # e.g., partial sequence cleanup (5-15 min)
    DEEP_INDEX = "deep_index"  # e.g., full issue sequence-by-sequence indexing


class ExtractorProvider(str, Enum):
    LOCAL_OCR = "local_ocr"
    OLLAMA = "ollama"
    GEMINI = "gemini"
    NONE = "none"


# ---------------------------------------------------------------------------
# Indexing Drafts (Issue + Sequences)
# ---------------------------------------------------------------------------


class CreditEntry(BaseModel):
    role: CreditRole
    creator_name: str = Field(..., description="Display or credited name as entered")
    gcd_creator_id: int | None = Field(
        default=None, description="Resolved gcd_creator.id when linked"
    )
    is_credited: bool = True
    uncertain: bool = False
    note: str = ""


class SequenceDraft(BaseModel):
    sequence_number: int = Field(..., ge=0)
    story_type: StoryType = StoryType.COMIC_STORY
    title: str = ""
    title_inferred: bool = False
    feature: str = ""
    page_count: float | None = Field(default=None, ge=0)
    page_count_uncertain: bool = False

    # Flat GCD TSV credit strings (plus structured links where resolved)
    script: str = ""
    pencils: str = ""
    inks: str = ""
    colors: str = ""
    letters: str = ""
    editing: str = ""
    no_script: bool = False
    no_pencils: bool = False
    no_inks: bool = False
    no_colors: bool = False
    no_letters: bool = False
    no_editing: bool = False
    linked_credits: list[CreditEntry] = Field(default_factory=list)

    genre: str = ""
    characters: str = ""
    job_number: str = ""
    synopsis: str = ""
    reprint_notes: str = ""
    notes: str = ""


class IssueDraft(BaseModel):
    draft_id: str | None = None
    gcd_issue_id: int | None = None
    gcd_series_id: int | None = None
    series_name: str = ""
    publisher_name: str = ""
    number: str = ""
    volume: str = ""
    no_volume: bool = False
    indicia_publisher: str = ""
    brand: str = ""
    publication_date: str = ""
    key_date: str = ""
    indicia_frequency: str = ""
    price: str = ""
    page_count: float | None = Field(default=None, ge=0)
    page_count_uncertain: bool = False
    editing: str = ""
    no_editing: bool = False
    barcode: str = ""
    no_barcode: bool = False
    isbn: str = ""
    no_isbn: bool = False
    on_sale_date: str = ""
    variant_name: str = ""
    rating: str = ""
    no_rating: bool = False
    indicia_printer_not_printed: bool = False
    notes: str = ""
    sequences: list[SequenceDraft] = Field(default_factory=list)
    updated_at: datetime | None = None


# ---------------------------------------------------------------------------
# Rule Coach & Validation
# ---------------------------------------------------------------------------


class ValidationIssue(BaseModel):
    rule_id: str = Field(..., description="Stable GCD rule identifier, e.g. GCD-PAGE-001")
    severity: ValidationSeverity
    field_path: str = Field(
        ..., description="Dot path, e.g. 'issue.price' or 'sequences[1].pencils'"
    )
    message: str
    coach_tip: str = Field(
        default="", description="Plain-English onboarding tip for new GCD indexers"
    )
    example_fix: str = ""
    doc_reference: str = ""


class ValidationReport(BaseModel):
    is_valid: bool
    error_count: int = 0
    warning_count: int = 0
    info_count: int = 0
    issues: list[ValidationIssue] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Database Completeness & High-Value Gap Analytics
# ---------------------------------------------------------------------------


class FieldGapMetric(BaseModel):
    category: GapCategory
    label: str
    missing_count: int = Field(..., ge=0)
    applicable_total: int = Field(..., ge=0)
    missing_pct: float = Field(..., ge=0.0, le=100.0)


class DimensionBreakdown(BaseModel):
    dimension: Literal["publisher", "decade", "country", "language", "series"]
    key: str
    label: str
    total_issues: int = Field(..., ge=0)
    complete_issues: int = Field(..., ge=0)
    partial_issues: int = Field(..., ge=0)
    skeleton_issues: int = Field(..., ge=0)
    completeness_pct: float = Field(..., ge=0.0, le=100.0)
    top_missing_category: GapCategory | None = None


class GcdIndexStatusBreakdown(BaseModel):
    """Official GCD `gcd_issue.is_indexed` tier distribution."""

    full_index_10: int = Field(..., ge=0)
    partial_no_pages_2: int = Field(..., ge=0)
    partial_ten_percent_3: int = Field(..., ge=0)
    cover_only_1: int = Field(..., ge=0)
    skeleton_0: int = Field(..., ge=0)
    gcd_full_index_pct: float = Field(..., ge=0.0, le=100.0)
    gcd_partial_pct: float = Field(..., ge=0.0, le=100.0)
    gcd_skeleton_pct: float = Field(..., ge=0.0, le=100.0)


class ImpactTarget(BaseModel):
    gcd_issue_id: int
    gcd_series_id: int
    publisher_name: str
    country_code: str = ""
    country_name: str = ""
    series_name: str
    issue_number: str
    publication_date: str = ""
    year: int | None = None
    completeness_status: CompletenessStatus
    gcd_is_indexed: int = 0
    priority_mode: Literal["backlog", "precision"] = "precision"
    missing_categories: list[GapCategory] = Field(default_factory=list)
    series_completeness_pct: float = Field(..., ge=0.0, le=100.0)
    series_total_issues: int = Field(..., ge=0)
    impact_score: float = Field(..., ge=0.0, le=100.0)
    effort_tier: EffortTier
    rationale: str
    comics_org_url: str


class AuditSnapshotSummary(BaseModel):
    snapshot_id: str
    dump_filename: str
    dump_date: str | None = None
    analyzed_at: datetime
    total_publishers: int = Field(..., ge=0)
    total_series: int = Field(..., ge=0)
    total_issues: int = Field(..., ge=0)
    total_stories: int = Field(..., ge=0)
    complete_issues: int = Field(..., ge=0)
    partial_issues: int = Field(..., ge=0)
    skeleton_issues: int = Field(..., ge=0)
    overall_completeness_pct: float = Field(..., ge=0.0, le=100.0)
    gcd_official_status: GcdIndexStatusBreakdown | None = None
    field_gaps: list[FieldGapMetric] = Field(default_factory=list)
    by_publisher: list[DimensionBreakdown] = Field(default_factory=list)
    by_decade: list[DimensionBreakdown] = Field(default_factory=list)
    by_country: list[DimensionBreakdown] = Field(default_factory=list)
    top_impact_targets: list[ImpactTarget] = Field(default_factory=list)
    top_backlog_targets: list[ImpactTarget] = Field(default_factory=list)
    top_precision_targets: list[ImpactTarget] = Field(default_factory=list)


class AuditSnapshotHistoryPoint(BaseModel):
    snapshot_id: str
    dump_date: str | None = None
    analyzed_at: datetime
    total_issues: int
    complete_issues: int
    overall_completeness_pct: float


class ForumVerificationRequest(BaseModel):
    gcd_issue_id: int
    series_name: str
    issue_number: str
    publisher_name: str
    missing_fields: list[str]
    comics_org_url: str
    markdown_post: str
    plain_text_post: str


# ---------------------------------------------------------------------------
# Pluggable Extraction (OCR / Barcode / VLM)
# ---------------------------------------------------------------------------


class ExtractedBoundingBox(BaseModel):
    image_id: str
    x: float = Field(..., ge=0.0, le=1.0)
    y: float = Field(..., ge=0.0, le=1.0)
    width: float = Field(..., ge=0.0, le=1.0)
    height: float = Field(..., ge=0.0, le=1.0)


class FieldConfidence(BaseModel):
    field_path: str
    value: str
    confidence: float = Field(..., ge=0.0, le=1.0)
    source: Literal["barcode", "ocr", "vlm", "gcd_db"]
    needs_review: bool = True
    bbox: ExtractedBoundingBox | None = None


class ExtractionResult(BaseModel):
    provider: ExtractorProvider
    draft: IssueDraft
    confidences: list[FieldConfidence] = Field(default_factory=list)
    detected_barcodes: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class ExtractorStatus(BaseModel):
    """Safe, secret-free readiness diagnostics for deterministic barcode, local OCR, Ollama, and Gemini."""

    default_provider: ExtractorProvider = ExtractorProvider.LOCAL_OCR
    barcode_layer_ready: bool = False
    barcode_backend: str = ""
    local_ocr_ready: bool = False
    ollama_configured: bool = False
    ollama_model: str = ""
    gemini_server_key_configured: bool = False
    gemini_model: str = ""
    gemini_byok_supported: bool = True


# ---------------------------------------------------------------------------
# Search & TSV Export
# ---------------------------------------------------------------------------


class GcdSearchResult(BaseModel):
    entity_type: Literal["publisher", "series", "issue", "creator", "indicia_publisher", "brand"]
    gcd_id: int
    label: str
    subtitle: str = ""
    score: float = 0.0


class TsvExportBundle(BaseModel):
    issue_tsv_filename: str
    sequences_tsv_filename: str
    issue_tsv_content: str
    sequences_tsv_content: str
    encoding: Literal["utf-8"] = "utf-8"
    validation_report: ValidationReport


class StructuredExportBundle(BaseModel):
    """Upstream gcd-django `import_issue_from_file` / `import_sequences_from_file` JSON/YAML payload."""

    format: Literal["json", "yaml"]
    issue_filename: str
    sequences_filename: str
    issue_content: str
    sequences_content: str
    encoding: Literal["utf-8"] = "utf-8"
    validation_report: ValidationReport


class SavedDraftSummary(BaseModel):
    """Summary metadata for a persisted work-in-progress IssueDraft in workbench.db."""

    draft_id: str
    gcd_issue_id: int | None = None
    gcd_series_id: int | None = None
    series_name: str = ""
    publisher_name: str = ""
    number: str = ""
    publication_date: str = ""
    sequence_count: int = Field(default=0, ge=0)
    error_count: int = Field(default=0, ge=0)
    warning_count: int = Field(default=0, ge=0)
    updated_at: datetime


# ---------------------------------------------------------------------------
# User Collection Ingestion, Parity Checking & Cross-Referencing
# ---------------------------------------------------------------------------


class CollectionSourceFormat(str, Enum):
    CLZ_CSV = "clz_csv"
    CLZ_XML = "clz_xml"
    LOCG_CSV = "locg_csv"
    GENERIC_CSV = "generic_csv"
    TSV = "tsv"
    TXT = "txt"


class MatchStatus(str, Enum):
    EXACT = "exact"
    LIKELY_VERIFY = "likely_verify"
    AMBIGUOUS = "ambiguous"
    UNMATCHED = "unmatched"


class MatchTier(str, Enum):
    BARCODE_ISBN = "barcode_isbn"
    STRUCTURED_EXACT = "structured_exact"
    VARIANT_MATCHED = "variant_matched"
    FUZZY_FTS = "fuzzy_fts"
    MANUAL_OVERRIDE = "manual_override"
    UNMATCHED = "unmatched"


class DiscrepancySeverity(str, Enum):
    INFO = "info"
    WARNING = "warning"
    ACTION_NEEDED = "action_needed"


class ParityDiscrepancy(BaseModel):
    """Explicit difference between how an item is listed in the user's file vs. GCD."""

    field: Literal[
        "publisher",
        "series",
        "volume",
        "issue_number",
        "variant",
        "publication_date",
        "format",
        "barcode_isbn",
        "duplicate",
    ]
    collection_value: str = ""
    gcd_value: str = ""
    severity: DiscrepancySeverity = DiscrepancySeverity.INFO
    explanation: str = ""


class MatchCandidate(BaseModel):
    """Alternative GCD issue candidate for human-in-the-loop disambiguation."""

    gcd_issue_id: int
    gcd_series_id: int
    publisher_name: str
    country_code: str = ""
    series_name: str
    series_year_began: int | None = None
    issue_number: str
    variant_name: str = ""
    publication_date: str = ""
    gcd_is_indexed: int = 0
    confidence: float = Field(..., ge=0.0, le=1.0)
    match_reasons: list[str] = Field(default_factory=list)
    discrepancies: list[ParityDiscrepancy] = Field(default_factory=list)
    comics_org_url: str = ""


class CollectionItemRecord(BaseModel):
    """A normalized, deduplicated comic from a user's collection matched against GCD."""

    item_id: str
    collection_id: str
    source_rows: list[int] = Field(default_factory=list)
    copy_count: int = Field(default=1, ge=1)

    # Raw imported fields
    source_item_key: str = ""
    source_series_id: str = ""
    story_title_raw: str = ""
    series_raw: str = ""
    issue_raw: str = ""
    variant_description: str = ""
    publisher_raw: str = ""
    cover_date_raw: str = ""
    release_date_raw: str = ""
    format_raw: str = ""
    added_date_raw: str = ""
    barcode_raw: str = ""
    isbn_raw: str = ""
    country_raw: str = ""
    language_raw: str = ""
    imprint_raw: str = ""
    cover_price_raw: str = ""
    storage_box: str = ""
    grade: str = ""

    # Normalized upfront parsed fields
    base_series: str = ""
    volume_hint: int | None = None
    year_range_hint: str = ""
    base_issue_number: str = ""
    variant_code: str = ""
    legacy_number: str = ""
    parsed_year: int | None = None
    normalized_publisher: str = ""

    # Parity & cross-reference result
    match_status: MatchStatus = MatchStatus.UNMATCHED
    match_tier: MatchTier = MatchTier.UNMATCHED
    match_confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    match_reasons: list[str] = Field(default_factory=list)
    discrepancies: list[ParityDiscrepancy] = Field(default_factory=list)
    candidate_matches: list[MatchCandidate] = Field(default_factory=list)

    # Joined live GCD & gap analytics state (when matched)
    gcd_issue_id: int | None = None
    gcd_series_id: int | None = None
    gcd_publisher_name: str = ""
    gcd_country_code: str = ""
    gcd_series_name: str = ""
    gcd_series_year_began: int | None = None
    gcd_issue_number: str = ""
    gcd_variant_name: str = ""
    gcd_publication_date: str = ""
    gcd_is_indexed: int | None = None
    completeness_status: CompletenessStatus | None = None
    priority_mode: Literal["backlog", "precision"] | None = None
    missing_categories: list[GapCategory] = Field(default_factory=list)
    impact_score: float | None = Field(default=None, ge=0.0, le=100.0)
    effort_tier: EffortTier | None = None
    series_completeness_pct: float | None = Field(default=None, ge=0.0, le=100.0)
    series_total_issues: int | None = Field(default=None, ge=0)
    rationale: str = ""
    comics_org_url: str = ""
    barcode_quick_win: bool = False


class CollectionMatchBreakdown(BaseModel):
    exact_count: int = Field(default=0, ge=0)
    likely_verify_count: int = Field(default=0, ge=0)
    ambiguous_count: int = Field(default=0, ge=0)
    unmatched_count: int = Field(default=0, ge=0)
    barcode_isbn_count: int = Field(default=0, ge=0)
    structured_exact_count: int = Field(default=0, ge=0)
    variant_matched_count: int = Field(default=0, ge=0)
    fuzzy_fts_count: int = Field(default=0, ge=0)
    manual_override_count: int = Field(default=0, ge=0)


class CollectionGapBreakdown(BaseModel):
    gcd_full_index_10: int = Field(default=0, ge=0)
    gcd_partial_1_2_3: int = Field(default=0, ge=0)
    gcd_skeleton_0: int = Field(default=0, ge=0)
    workbench_complete: int = Field(default=0, ge=0)
    workbench_partial: int = Field(default=0, ge=0)
    workbench_skeleton: int = Field(default=0, ge=0)
    backlog_actionable: int = Field(default=0, ge=0)
    precision_actionable: int = Field(default=0, ge=0)
    quick_win_count: int = Field(default=0, ge=0)
    barcode_quick_win_count: int = Field(default=0, ge=0)
    missing_barcode_count: int = Field(default=0, ge=0)
    unlinked_creators_count: int = Field(default=0, ge=0)
    missing_page_count: int = Field(default=0, ge=0)


class CollectionSummary(BaseModel):
    collection_id: str
    name: str
    filename: str
    source_format: CollectionSourceFormat
    ephemeral: bool = False
    created_at: datetime
    expires_at: datetime | None = None
    total_rows: int = Field(default=0, ge=0)
    unique_items: int = Field(default=0, ge=0)
    duplicate_copies: int = Field(default=0, ge=0)
    matched_items: int = Field(default=0, ge=0)
    match_rate_pct: float = Field(default=0.0, ge=0.0, le=100.0)
    match_breakdown: CollectionMatchBreakdown = Field(
        default_factory=CollectionMatchBreakdown
    )
    gap_breakdown: CollectionGapBreakdown = Field(
        default_factory=CollectionGapBreakdown
    )
    discrepancy_counts: dict[str, int] = Field(default_factory=dict)
    publisher_counts: dict[str, int] = Field(default_factory=dict)
    format_counts: dict[str, int] = Field(default_factory=dict)
    warnings: list[str] = Field(default_factory=list)
    top_actionable_items: list[CollectionItemRecord] = Field(default_factory=list)


class CollectionConfirmMatchRequest(BaseModel):
    gcd_issue_id: int = Field(..., ge=1)


class CollectionConfirmSeriesRequest(BaseModel):
    series_raw: str = Field(..., min_length=1)


class CollectionConfirmSeriesResponse(BaseModel):
    collection_id: str
    series_raw: str
    confirmed_count: int = Field(default=0, ge=0)


class CollectionSyncResult(BaseModel):
    summary: CollectionSummary
    added_count: int = Field(default=0, ge=0)
    removed_count: int = Field(default=0, ge=0)
    unchanged_count: int = Field(default=0, ge=0)
    preserved_overrides_count: int = Field(default=0, ge=0)


class CollectionItemsPage(BaseModel):
    collection_id: str
    total: int = Field(default=0, ge=0)
    limit: int = Field(default=50, ge=1)
    offset: int = Field(default=0, ge=0)
    items: list[CollectionItemRecord] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Creator Auto-Linking Preview
# ---------------------------------------------------------------------------


class CreatorLinkCandidate(BaseModel):
    creator_name_detail_id: int
    creator_id: int
    name: str
    birth_year: int | None = None
    exact: bool = True


class CreatorLookupEntry(BaseModel):
    field_path: str
    raw_credit: str
    parsed_name: str
    role_qualifier: str = ""
    status: Literal["exact", "ambiguous", "unmatched", "skipped"]
    candidates: list[CreatorLinkCandidate] = Field(default_factory=list)
    suggested_name: str = ""


class CreatorLinkPreviewResponse(BaseModel):
    dump_loaded: bool = True
    total_credits: int = Field(default=0, ge=0)
    exact_matches: int = Field(default=0, ge=0)
    ambiguous_matches: int = Field(default=0, ge=0)
    unmatched_count: int = Field(default=0, ge=0)
    entries: list[CreatorLookupEntry] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Session Benchmark Logger
# ---------------------------------------------------------------------------


BenchmarkApprovalStatus = Literal[
    "draft",
    "exported",
    "submitted",
    "pending_review",
    "under_review",
    "revision_requested",
    "approved",
]

BenchmarkStatusSource = Literal[
    "auto_timer",
    "auto_export",
    "email_sync",
    "dump_reconcile",
    "gcd_api",
    "manual",
]


class BenchmarkCreateRequest(BaseModel):
    gcd_issue_id: int | None = None
    changeset_id: int | None = None
    series_name: str = ""
    number: str = ""
    publisher_name: str = ""
    photo_count: int = Field(default=0, ge=0)
    provider: str = ""
    elapsed_seconds: float = Field(..., ge=0.0)
    validation_errors: int = Field(default=0, ge=0)
    validation_warnings: int = Field(default=0, ge=0)
    approval_status: BenchmarkApprovalStatus = "draft"
    changeset_url: str = ""
    approver_name: str = ""
    latest_editor_comment: str = ""
    status_source: BenchmarkStatusSource = "manual"
    notes: str = ""
    upsert_by_issue: bool = False


class BenchmarkUpdateRequest(BaseModel):
    approval_status: BenchmarkApprovalStatus | None = None
    changeset_id: int | None = None
    changeset_url: str | None = None
    approver_name: str | None = None
    latest_editor_comment: str | None = None
    status_source: BenchmarkStatusSource | None = None
    notes: str | None = None


class BenchmarkEntry(BaseModel):
    benchmark_id: str
    gcd_issue_id: int | None = None
    changeset_id: int | None = None
    series_name: str = ""
    number: str = ""
    publisher_name: str = ""
    photo_count: int = Field(default=0, ge=0)
    provider: str = ""
    elapsed_seconds: float = Field(default=0.0, ge=0.0)
    validation_errors: int = Field(default=0, ge=0)
    validation_warnings: int = Field(default=0, ge=0)
    approval_status: BenchmarkApprovalStatus = "draft"
    changeset_url: str = ""
    approver_name: str = ""
    latest_editor_comment: str = ""
    status_source: BenchmarkStatusSource = "manual"
    last_synced_at: datetime | None = None
    notes: str = ""
    created_at: datetime


class BenchmarkSummary(BaseModel):
    total_logged: int = Field(default=0, ge=0)
    draft_count: int = Field(default=0, ge=0)
    exported_count: int = Field(default=0, ge=0)
    pending_review_count: int = Field(default=0, ge=0)
    under_review_count: int = Field(default=0, ge=0)
    approved_count: int = Field(default=0, ge=0)
    submitted_count: int = Field(default=0, ge=0)
    revision_requested_count: int = Field(default=0, ge=0)
    avg_seconds_per_issue: float = Field(default=0.0, ge=0.0)
    median_seconds_per_issue: float = Field(default=0.0, ge=0.0)
    first_pass_approval_rate_pct: float = Field(default=0.0, ge=0.0, le=100.0)
    entries: list[BenchmarkEntry] = Field(default_factory=list)


class GcdEmailSyncRequest(BaseModel):
    subject: str = ""
    body: str = Field(..., min_length=1)
    sender: str = ""
    received_at: datetime | None = None


class GcdEmailSyncResult(BaseModel):
    matched: bool = False
    created_new: bool = False
    parsed_status: BenchmarkApprovalStatus | None = None
    changeset_id: int | None = None
    changeset_url: str = ""
    approver_name: str = ""
    series_name: str = ""
    number: str = ""
    variant_name: str = ""
    editor_comment: str = ""
    entry: BenchmarkEntry | None = None
    message: str = ""


class DumpReconcileResult(BaseModel):
    checked_count: int = Field(default=0, ge=0)
    reconciled_approved_count: int = Field(default=0, ge=0)
    updated_benchmark_ids: list[str] = Field(default_factory=list)
    message: str = ""


# ---------------------------------------------------------------------------
# Phase 2: National Legal-Deposit Harvesters (NDL Japan, BnF France, DNB Germany)
# ---------------------------------------------------------------------------


HarvesterSource = Literal["ndl_japan", "bnf_france", "dnb_germany"]


class HarvestedComicRecord(BaseModel):
    source: HarvesterSource
    source_record_id: str
    source_url: str = ""
    country_code: str = ""
    language_code: str = ""
    title: str
    title_transcription: str = ""
    title_romaji: str = ""
    title_english: str = ""
    translation_source: Literal["none", "romaji_only", "gemini", "cache"] = "none"
    series_title: str = ""
    volume_or_number: str = ""
    publisher: str = ""
    publication_date: str = ""
    isbn: str = ""
    page_count: float | None = None
    creators: list[str] = Field(default_factory=list)
    in_gcd: bool = False
    matched_gcd_issue_id: int | None = None
    match_method: Literal["isbn", "none"] = "none"


class HarvestRequest(BaseModel):
    source: HarvesterSource
    year: int = Field(default=2025, ge=1950, le=2030)
    month: int | None = Field(default=11, ge=1, le=12)
    limit: int = Field(default=25, ge=1, le=100)
    page: int = Field(default=1, ge=1, le=1000)
    query: str = ""
    translate_titles: bool = False
    use_cache: bool = False
    only_missing: bool = False


class HarvestRunResult(BaseModel):
    source: HarvesterSource
    source_label: str
    query_description: str
    total_available_at_source: int = Field(default=0, ge=0)
    fetched_count: int = Field(default=0, ge=0)
    already_in_gcd_count: int = Field(default=0, ge=0)
    missing_from_gcd_count: int = Field(default=0, ge=0)
    missing_pct: float = Field(default=0.0, ge=0.0, le=100.0)
    gcd_dump_loaded: bool = False
    harvested_at: datetime
    page: int = Field(default=1, ge=1)
    page_size: int = Field(default=25, ge=1, le=100)
    total_pages: int = Field(default=1, ge=1)
    has_next_page: bool = False
    has_prev_page: bool = False
    query: str = ""
    from_cache: bool = False
    translations_applied: int = Field(default=0, ge=0)
    translation_provider: str = ""
    warnings: list[str] = Field(default_factory=list)
    records: list[HarvestedComicRecord] = Field(default_factory=list)


HarvestJobState = Literal["queued", "running", "completed", "cancelled", "failed"]


class HarvestJobRequest(BaseModel):
    source: HarvesterSource
    year: int = Field(default=2025, ge=1950, le=2030)
    page_size: int = Field(default=100, ge=25, le=100)
    max_records: int | None = Field(default=None, ge=1, le=50000)


class HarvestJobStatus(BaseModel):
    job_id: str
    source: HarvesterSource
    year: int
    status: HarvestJobState = "queued"
    current_month: int | None = None
    total_estimated: int = Field(default=0, ge=0)
    records_fetched: int = Field(default=0, ge=0)
    pages_fetched: int = Field(default=0, ge=0)
    already_in_gcd_count: int = Field(default=0, ge=0)
    missing_from_gcd_count: int = Field(default=0, ge=0)
    progress_pct: float = Field(default=0.0, ge=0.0, le=100.0)
    started_at: datetime
    updated_at: datetime
    completed_at: datetime | None = None
    error_message: str = ""


class HarvestCacheEntrySummary(BaseModel):
    source: HarvesterSource
    year: int
    total_cached: int = Field(default=0, ge=0)
    already_in_gcd_count: int = Field(default=0, ge=0)
    missing_from_gcd_count: int = Field(default=0, ge=0)
    missing_pct: float = Field(default=0.0, ge=0.0, le=100.0)
    translated_count: int = Field(default=0, ge=0)
    last_harvested_at: datetime | None = None


class HarvestCacheOverview(BaseModel):
    entries: list[HarvestCacheEntrySummary] = Field(default_factory=list)
    active_jobs: list[HarvestJobStatus] = Field(default_factory=list)


class GapReportPublisherRow(BaseModel):
    publisher: str
    total_cached: int = Field(default=0, ge=0)
    in_gcd_count: int = Field(default=0, ge=0)
    missing_count: int = Field(default=0, ge=0)
    missing_pct: float = Field(default=0.0, ge=0.0, le=100.0)


class GapReportSourceSummary(BaseModel):
    source: HarvesterSource
    source_label: str
    country_code: str
    year: int
    total_cached: int = Field(default=0, ge=0)
    in_gcd_count: int = Field(default=0, ge=0)
    missing_count: int = Field(default=0, ge=0)
    missing_pct: float = Field(default=0.0, ge=0.0, le=100.0)
    owned_in_collection_count: int = Field(default=0, ge=0)
    top_publishers: list[GapReportPublisherRow] = Field(default_factory=list)


class GlobalGapReport(BaseModel):
    generated_at: datetime
    year: int | None = None
    gcd_dump_loaded: bool = False
    collection_id: str | None = None
    total_cached_records: int = Field(default=0, ge=0)
    total_in_gcd: int = Field(default=0, ge=0)
    total_missing: int = Field(default=0, ge=0)
    overall_missing_pct: float = Field(default=0.0, ge=0.0, le=100.0)
    owned_missing_overlap_count: int = Field(default=0, ge=0)
    sources: list[GapReportSourceSummary] = Field(default_factory=list)
