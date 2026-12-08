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
