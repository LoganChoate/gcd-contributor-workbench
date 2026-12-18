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
  | "submitted"
  | "approved"
  | "revision_requested";

export interface BenchmarkCreateRequest {
  gcd_issue_id?: number | null;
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
  notes?: string;
}

export interface BenchmarkUpdateRequest {
  approval_status?: BenchmarkApprovalStatus | null;
  changeset_url?: string | null;
  notes?: string | null;
}

export interface BenchmarkEntry {
  benchmark_id: string;
  gcd_issue_id?: number | null;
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
  notes: string;
  created_at: string;
}

export interface BenchmarkSummary {
  total_logged: number;
  approved_count: number;
  submitted_count: number;
  revision_requested_count: number;
  avg_seconds_per_issue: number;
  median_seconds_per_issue: number;
  first_pass_approval_rate_pct: number;
  entries: BenchmarkEntry[];
}
