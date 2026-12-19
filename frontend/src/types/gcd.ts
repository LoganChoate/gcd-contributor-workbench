import type { IssueDraft as SharedIssueDraft } from "@shared/schemas/types";

export interface IssueDraft extends SharedIssueDraft {
  variant_name?: string;
  rating?: string;
  no_rating?: boolean;
  indicia_printer_not_printed?: boolean;
}

export type {
  AuditSnapshotHistoryPoint,
  AuditSnapshotSummary,
  CollectionConfirmMatchRequest,
  CollectionConfirmSeriesRequest,
  CollectionConfirmSeriesResponse,
  CollectionGapBreakdown,
  CollectionItemRecord,
  CollectionItemsPage,
  CollectionMatchBreakdown,
  CollectionSourceFormat,
  CollectionSummary,
  CollectionSyncResult,
  CompletenessStatus,
  CreditEntry,
  CreditRole,
  DimensionBreakdown,
  DiscrepancySeverity,
  EffortTier,
  ExtractedBoundingBox,
  ExtractionResult,
  ExtractorProvider,
  ExtractorStatus,
  FieldConfidence,
  FieldGapMetric,
  ForumVerificationRequest,
  GapCategory,
  GcdIndexStatusBreakdown,
  GcdSearchResult,
  ImpactTarget,
  MatchCandidate,
  MatchStatus,
  MatchTier,
  ParityDiscrepancy,
  ParityDiscrepancyField,
  PriorityMode,
  SavedDraftSummary,
  SequenceDraft,
  StoryType,
  StructuredExportBundle,
  StructuredExportFormat,
  TsvExportBundle,
  ValidationIssue,
  ValidationReport,
  ValidationSeverity,
} from "@shared/schemas/types";

export interface HealthResponse {
  status: string;
  gcd_dump_loaded: boolean;
  dump_filename: string | null;
}

export interface DumpStatusResponse {
  dump_loaded: boolean;
  dump_filename: string | null;
  dump_path?: string | null;
  fts_ready?: boolean;
  job_status: "idle" | "ingesting" | "auditing" | "completed" | "failed";
  progress_pct: number;
  message: string;
  schema_warnings: string[];
  last_updated?: string | null;
  dump_date?: string | null;
  age_days?: number | null;
  update_due?: boolean;
  download_url?: string;
  freshness_message?: string;
}

export interface AuditTargetsQuery {
  publisher?: string;
  decade?: string;
  country?: string;
  category?: string;
  effort?: string;
  mode?: "all" | import("@shared/schemas/types").PriorityMode;
  collection_id?: string;
  limit?: number;
  offset?: number;
}

export interface CollectionItemsQuery {
  match_status?: string;
  priority_mode?: string;
  effort?: string;
  discrepancy_field?: string;
  publisher?: string;
  q?: string;
  barcode_ready?: boolean;
  limit?: number;
  offset?: number;
}

export type CaptureSlotId = "cover" | "barcode" | "indicia" | "credits";

export interface UploadedScanImage {
  id: string;
  slot?: CaptureSlotId;
  name: string;
  url: string;
  file?: File;
}

export interface WorkbenchLaunchPayload {
  draft: IssueDraft;
  images?: UploadedScanImage[];
  confidences?: import("@shared/schemas/types").FieldConfidence[];
  detectedBarcodes?: string[];
  warnings?: string[];
  sourceLabel?: string;
}

export interface CreatorLinkCandidate {
  creator_name_detail_id: number;
  creator_id: number;
  name: string;
  birth_year?: number | null;
  exact: boolean;
}

export interface CreatorLookupEntry {
  field_path: string;
  raw_credit: string;
  parsed_name: string;
  role_qualifier: string;
  status: "exact" | "ambiguous" | "unmatched" | "skipped";
  candidates: CreatorLinkCandidate[];
  suggested_name: string;
}

export interface CreatorLinkPreviewResponse {
  dump_loaded: boolean;
  total_credits: number;
  exact_matches: number;
  ambiguous_matches: number;
  unmatched_count: number;
  entries: CreatorLookupEntry[];
}

export type BenchmarkApprovalStatus =
  | "draft"
  | "exported"
  | "submitted"
  | "pending_review"
  | "under_review"
  | "revision_requested"
  | "approved";

export type BenchmarkStatusSource =
  | "auto_timer"
  | "auto_export"
  | "email_sync"
  | "dump_reconcile"
  | "gcd_api"
  | "manual";

export interface BenchmarkCreateRequest {
  gcd_issue_id?: number | null;
  changeset_id?: number | null;
  series_name?: string;
  number?: string;
  publisher_name?: string;
  photo_count?: number;
  provider?: string;
  elapsed_seconds: number;
  validation_errors?: number;
  validation_warnings?: number;
  approval_status?: BenchmarkApprovalStatus;
  changeset_url?: string;
  approver_name?: string;
  latest_editor_comment?: string;
  status_source?: BenchmarkStatusSource;
  notes?: string;
  upsert_by_issue?: boolean;
}

export interface BenchmarkUpdateRequest {
  approval_status?: BenchmarkApprovalStatus | null;
  changeset_id?: number | null;
  changeset_url?: string | null;
  approver_name?: string | null;
  latest_editor_comment?: string | null;
  status_source?: BenchmarkStatusSource | null;
  notes?: string | null;
}

export interface BenchmarkEntry {
  benchmark_id: string;
  gcd_issue_id?: number | null;
  changeset_id?: number | null;
  series_name: string;
  number: string;
  publisher_name: string;
  photo_count: number;
  provider: string;
  elapsed_seconds: number;
  validation_errors: number;
  validation_warnings: number;
  approval_status: BenchmarkApprovalStatus;
  changeset_url: string;
  approver_name: string;
  latest_editor_comment: string;
  status_source: BenchmarkStatusSource;
  last_synced_at?: string | null;
  notes: string;
  created_at: string;
}

export interface BenchmarkSummary {
  total_logged: number;
  draft_count?: number;
  exported_count?: number;
  pending_review_count?: number;
  under_review_count?: number;
  approved_count: number;
  submitted_count: number;
  revision_requested_count: number;
  avg_seconds_per_issue: number;
  median_seconds_per_issue: number;
  first_pass_approval_rate_pct: number;
  entries: BenchmarkEntry[];
}

export interface GcdEmailSyncRequest {
  subject?: string;
  body: string;
  sender?: string;
  received_at?: string | null;
}

export interface GcdEmailSyncResult {
  matched: boolean;
  created_new: boolean;
  parsed_status?: BenchmarkApprovalStatus | null;
  changeset_id?: number | null;
  changeset_url: string;
  approver_name: string;
  series_name: string;
  number: string;
  variant_name: string;
  editor_comment: string;
  entry?: BenchmarkEntry | null;
  message: string;
}

export interface DumpReconcileResult {
  checked_count: number;
  reconciled_approved_count: number;
  updated_benchmark_ids: string[];
  message: string;
}

export type HarvesterSource = "ndl_japan" | "bnf_france";

export interface HarvestedComicRecord {
  source: HarvesterSource;
  source_record_id: string;
  source_url: string;
  country_code: string;
  language_code: string;
  title: string;
  title_transcription: string;
  title_romaji?: string;
  title_english?: string;
  translation_source?: "none" | "romaji_only" | "gemini" | "cache";
  series_title: string;
  volume_or_number: string;
  publisher: string;
  publication_date: string;
  isbn: string;
  page_count?: number | null;
  creators: string[];
  in_gcd: boolean;
  matched_gcd_issue_id?: number | null;
  match_method: "isbn" | "none";
}

export interface HarvestRequest {
  source: HarvesterSource;
  year: number;
  month?: number | null;
  limit: number;
  page?: number;
  query?: string;
  translate_titles?: boolean;
  use_cache?: boolean;
  only_missing?: boolean;
}

export interface HarvestRunResult {
  source: HarvesterSource;
  source_label: string;
  query_description: string;
  total_available_at_source: number;
  fetched_count: number;
  already_in_gcd_count: number;
  missing_from_gcd_count: number;
  missing_pct: number;
  gcd_dump_loaded: boolean;
  harvested_at: string;
  page?: number;
  page_size?: number;
  total_pages?: number;
  has_next_page?: boolean;
  has_prev_page?: boolean;
  query?: string;
  from_cache?: boolean;
  translations_applied?: number;
  translation_provider?: string;
  warnings: string[];
  records: HarvestedComicRecord[];
}

export type HarvestJobState =
  | "queued"
  | "running"
  | "completed"
  | "cancelled"
  | "failed";

export interface HarvestJobRequest {
  source: HarvesterSource;
  year: number;
  page_size?: number;
  max_records?: number | null;
}

export interface HarvestJobStatus {
  job_id: string;
  source: HarvesterSource;
  year: number;
  status: HarvestJobState;
  current_month?: number | null;
  total_estimated: number;
  records_fetched: number;
  pages_fetched: number;
  already_in_gcd_count: number;
  missing_from_gcd_count: number;
  progress_pct: number;
  started_at: string;
  updated_at: string;
  completed_at?: string | null;
  error_message: string;
}

export interface HarvestCacheEntrySummary {
  source: HarvesterSource;
  year: number;
  total_cached: number;
  already_in_gcd_count: number;
  missing_from_gcd_count: number;
  missing_pct: number;
  translated_count: number;
  last_harvested_at?: string | null;
}

export interface HarvestCacheOverview {
  entries: HarvestCacheEntrySummary[];
  active_jobs: HarvestJobStatus[];
}
