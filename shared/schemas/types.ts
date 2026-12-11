/**
 * Canonical TypeScript contracts mirrored from shared/schemas/models.py.
 * Keep in sync with Pydantic v2 models before changing API payloads.
 */

export type StoryType =
  | "cover"
  | "comic story"
  | "text story"
  | "text article"
  | "letters page"
  | "advertisement"
  | "pinup"
  | "cover reprint"
  | "cartoon"
  | "credits, title page"
  | "blank page(s)"
  | "promo (ad from the publisher)"
  | "statement of ownership"
  | "illustration"
  | "other";

export type CreditRole =
  | "script"
  | "pencils"
  | "inks"
  | "colors"
  | "letters"
  | "editing";

export type ValidationSeverity = "error" | "warning" | "info";
export type CompletenessStatus = "complete" | "partial" | "skeleton";
export type EffortTier = "quick_win" | "standard" | "deep_index";
export type ExtractorProvider = "local_ocr" | "ollama" | "gemini" | "none";

export type GapCategory =
  | "unindexed"
  | "missing_page_count"
  | "missing_barcode_or_isbn"
  | "missing_publication_date"
  | "missing_price"
  | "missing_indicia_publisher"
  | "unlinked_creators"
  | "missing_story_credits"
  | "missing_synopsis"
  | "missing_characters_or_genre"
  | "page_total_mismatch";

export interface CreditEntry {
  role: CreditRole;
  creator_name: string;
  gcd_creator_id?: number | null;
  is_credited: boolean;
  uncertain: boolean;
  note: string;
}

export interface SequenceDraft {
  sequence_number: number;
  story_type: StoryType;
  title: string;
  title_inferred: boolean;
  feature: string;
  page_count?: number | null;
  page_count_uncertain: boolean;
  script: string;
  pencils: string;
  inks: string;
  colors: string;
  letters: string;
  editing: string;
  no_script: boolean;
  no_pencils: boolean;
  no_inks: boolean;
  no_colors: boolean;
  no_letters: boolean;
  no_editing: boolean;
  linked_credits: CreditEntry[];
  genre: string;
  characters: string;
  job_number: string;
  synopsis: string;
  reprint_notes: string;
  notes: string;
}

export interface IssueDraft {
  draft_id?: string | null;
  gcd_issue_id?: number | null;
  gcd_series_id?: number | null;
  series_name: string;
  publisher_name: string;
  number: string;
  volume: string;
  no_volume: boolean;
  indicia_publisher: string;
  brand: string;
  publication_date: string;
  key_date: string;
  indicia_frequency: string;
  price: string;
  page_count?: number | null;
  page_count_uncertain: boolean;
  editing: string;
  no_editing: boolean;
  barcode: string;
  no_barcode: boolean;
  isbn: string;
  no_isbn: boolean;
  on_sale_date: string;
  notes: string;
  sequences: SequenceDraft[];
  updated_at?: string | null;
}

export interface ValidationIssue {
  rule_id: string;
  severity: ValidationSeverity;
  field_path: string;
  message: string;
  coach_tip: string;
  example_fix: string;
  doc_reference: string;
}

export interface ValidationReport {
  is_valid: boolean;
  error_count: number;
  warning_count: number;
  info_count: number;
  issues: ValidationIssue[];
}

export interface FieldGapMetric {
  category: GapCategory;
  label: string;
  missing_count: number;
  applicable_total: number;
  missing_pct: number;
}

export interface DimensionBreakdown {
  dimension: "publisher" | "decade" | "country" | "language" | "series";
  key: string;
  label: string;
  total_issues: number;
  complete_issues: number;
  partial_issues: number;
  skeleton_issues: number;
  completeness_pct: number;
  top_missing_category?: GapCategory | null;
}

export type PriorityMode = "backlog" | "precision";

export interface GcdIndexStatusBreakdown {
  full_index_10: number;
  partial_no_pages_2: number;
  partial_ten_percent_3: number;
  cover_only_1: number;
  skeleton_0: number;
  gcd_full_index_pct: number;
  gcd_partial_pct: number;
  gcd_skeleton_pct: number;
}

export interface ImpactTarget {
  gcd_issue_id: number;
  gcd_series_id: number;
  publisher_name: string;
  country_code: string;
  country_name: string;
  series_name: string;
  issue_number: string;
  publication_date: string;
  year?: number | null;
  completeness_status: CompletenessStatus;
  gcd_is_indexed: number;
  priority_mode: PriorityMode;
  missing_categories: GapCategory[];
  series_completeness_pct: number;
  series_total_issues: number;
  impact_score: number;
  effort_tier: EffortTier;
  rationale: string;
  comics_org_url: string;
}

export interface AuditSnapshotSummary {
  snapshot_id: string;
  dump_filename: string;
  dump_date?: string | null;
  analyzed_at: string;
  total_publishers: number;
  total_series: number;
  total_issues: number;
  total_stories: number;
  complete_issues: number;
  partial_issues: number;
  skeleton_issues: number;
  overall_completeness_pct: number;
  gcd_official_status?: GcdIndexStatusBreakdown | null;
  field_gaps: FieldGapMetric[];
  by_publisher: DimensionBreakdown[];
  by_decade: DimensionBreakdown[];
  by_country: DimensionBreakdown[];
  top_impact_targets: ImpactTarget[];
  top_backlog_targets: ImpactTarget[];
  top_precision_targets: ImpactTarget[];
}

export interface AuditSnapshotHistoryPoint {
  snapshot_id: string;
  dump_date?: string | null;
  analyzed_at: string;
  total_issues: number;
  complete_issues: number;
  overall_completeness_pct: number;
}

export interface ForumVerificationRequest {
  gcd_issue_id: number;
  series_name: string;
  issue_number: string;
  publisher_name: string;
  missing_fields: string[];
  comics_org_url: string;
  markdown_post: string;
  plain_text_post: string;
}

export interface ExtractedBoundingBox {
  image_id: string;
  x: number;
  y: number;
  width: number;
  height: number;
}

export interface FieldConfidence {
  field_path: string;
  value: string;
  confidence: number;
  source: "barcode" | "ocr" | "vlm" | "gcd_db";
  needs_review: boolean;
  bbox?: ExtractedBoundingBox | null;
}

export interface ExtractionResult {
  provider: ExtractorProvider;
  draft: IssueDraft;
  confidences: FieldConfidence[];
  detected_barcodes: string[];
  warnings: string[];
}

export interface ExtractorStatus {
  default_provider: ExtractorProvider;
  barcode_layer_ready: boolean;
  barcode_backend: string;
  local_ocr_ready: boolean;
  ollama_configured: boolean;
  ollama_model: string;
  gemini_server_key_configured: boolean;
  gemini_model: string;
  gemini_byok_supported: boolean;
}

export interface GcdSearchResult {
  entity_type:
    | "publisher"
    | "series"
    | "issue"
    | "creator"
    | "indicia_publisher"
    | "brand";
  gcd_id: number;
  label: string;
  subtitle: string;
  score: number;
}

export interface TsvExportBundle {
  issue_tsv_filename: string;
  sequences_tsv_filename: string;
  issue_tsv_content: string;
  sequences_tsv_content: string;
  encoding: "utf-8";
  validation_report: ValidationReport;
}

export type StructuredExportFormat = "json" | "yaml";

export interface StructuredExportBundle {
  format: StructuredExportFormat;
  issue_filename: string;
  sequences_filename: string;
  issue_content: string;
  sequences_content: string;
  encoding: "utf-8";
  validation_report: ValidationReport;
}

export interface SavedDraftSummary {
  draft_id: string;
  gcd_issue_id?: number | null;
  gcd_series_id?: number | null;
  series_name: string;
  publisher_name: string;
  number: string;
  publication_date: string;
  sequence_count: number;
  error_count: number;
  warning_count: number;
  updated_at: string;
}

export type CollectionSourceFormat =
  | "clz_csv"
  | "clz_xml"
  | "locg_csv"
  | "generic_csv"
  | "tsv"
  | "txt";

export type MatchStatus = "exact" | "likely_verify" | "ambiguous" | "unmatched";

export type MatchTier =
  | "barcode_isbn"
  | "structured_exact"
  | "variant_matched"
  | "fuzzy_fts"
  | "manual_override"
  | "unmatched";

export type DiscrepancySeverity = "info" | "warning" | "action_needed";

export type ParityDiscrepancyField =
  | "publisher"
  | "series"
  | "volume"
  | "issue_number"
  | "variant"
  | "publication_date"
  | "format"
  | "barcode_isbn"
  | "duplicate";

export interface ParityDiscrepancy {
  field: ParityDiscrepancyField;
  collection_value: string;
  gcd_value: string;
  severity: DiscrepancySeverity;
  explanation: string;
}

export interface MatchCandidate {
  gcd_issue_id: number;
  gcd_series_id: number;
  publisher_name: string;
  country_code: string;
  series_name: string;
  series_year_began?: number | null;
  issue_number: string;
  variant_name: string;
  publication_date: string;
  gcd_is_indexed: number;
  confidence: number;
  match_reasons: string[];
  discrepancies: ParityDiscrepancy[];
  comics_org_url: string;
}

export interface CollectionItemRecord {
  item_id: string;
  collection_id: string;
  source_rows: number[];
  copy_count: number;
  source_item_key?: string;
  source_series_id?: string;
  story_title_raw?: string;
  series_raw: string;
  issue_raw: string;
  variant_description: string;
  publisher_raw: string;
  cover_date_raw?: string;
  release_date_raw: string;
  format_raw: string;
  added_date_raw: string;
  barcode_raw: string;
  isbn_raw: string;
  country_raw?: string;
  language_raw?: string;
  imprint_raw?: string;
  cover_price_raw?: string;
  storage_box: string;
  grade: string;
  base_series: string;
  volume_hint?: number | null;
  year_range_hint: string;
  base_issue_number: string;
  variant_code: string;
  legacy_number: string;
  parsed_year?: number | null;
  normalized_publisher: string;
  match_status: MatchStatus;
  match_tier: MatchTier;
  match_confidence: number;
  match_reasons: string[];
  discrepancies: ParityDiscrepancy[];
  candidate_matches: MatchCandidate[];
  gcd_issue_id?: number | null;
  gcd_series_id?: number | null;
  gcd_publisher_name: string;
  gcd_country_code: string;
  gcd_series_name: string;
  gcd_series_year_began?: number | null;
  gcd_issue_number: string;
  gcd_variant_name: string;
  gcd_publication_date: string;
  gcd_is_indexed?: number | null;
  completeness_status?: CompletenessStatus | null;
  priority_mode?: PriorityMode | null;
  missing_categories: GapCategory[];
  impact_score?: number | null;
  effort_tier?: EffortTier | null;
  series_completeness_pct?: number | null;
  series_total_issues?: number | null;
  rationale: string;
  comics_org_url: string;
  barcode_quick_win?: boolean;
}

export interface CollectionMatchBreakdown {
  exact_count: number;
  likely_verify_count: number;
  ambiguous_count: number;
  unmatched_count: number;
  barcode_isbn_count: number;
  structured_exact_count: number;
  variant_matched_count: number;
  fuzzy_fts_count: number;
  manual_override_count: number;
}

export interface CollectionGapBreakdown {
  gcd_full_index_10: number;
  gcd_partial_1_2_3: number;
  gcd_skeleton_0: number;
  workbench_complete: number;
  workbench_partial: number;
  workbench_skeleton: number;
  backlog_actionable: number;
  precision_actionable: number;
  quick_win_count: number;
  barcode_quick_win_count?: number;
  missing_barcode_count: number;
  unlinked_creators_count: number;
  missing_page_count: number;
}

export interface CollectionSummary {
  collection_id: string;
  name: string;
  filename: string;
  source_format: CollectionSourceFormat;
  ephemeral: boolean;
  created_at: string;
  expires_at?: string | null;
  total_rows: number;
  unique_items: number;
  duplicate_copies: number;
  matched_items: number;
  match_rate_pct: number;
  match_breakdown: CollectionMatchBreakdown;
  gap_breakdown: CollectionGapBreakdown;
  discrepancy_counts: Record<string, number>;
  publisher_counts: Record<string, number>;
  format_counts: Record<string, number>;
  warnings: string[];
  top_actionable_items: CollectionItemRecord[];
}

export interface CollectionConfirmMatchRequest {
  gcd_issue_id: number;
}

export interface CollectionConfirmSeriesRequest {
  series_raw: string;
}

export interface CollectionConfirmSeriesResponse {
  collection_id: string;
  series_raw: string;
  confirmed_count: number;
}

export interface CollectionSyncResult {
  summary: CollectionSummary;
  added_count: number;
  removed_count: number;
  unchanged_count: number;
  preserved_overrides_count: number;
}

export interface CollectionItemsPage {
  collection_id: string;
  total: number;
  limit: number;
  offset: number;
  items: CollectionItemRecord[];
}
