export type {
  AuditSnapshotHistoryPoint,
  AuditSnapshotSummary,
  BenchmarkApprovalStatus,
  BenchmarkCreateRequest,
  BenchmarkEntry,
  BenchmarkStatusSource,
  BenchmarkSummary,
  BenchmarkUpdateRequest,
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
  CreatorLinkCandidate,
  CreatorLinkPreviewResponse,
  CreatorLookupEntry,
  CreditEntry,
  CreditRole,
  DimensionBreakdown,
  DiscrepancySeverity,
  DumpReconcileResult,
  EffortTier,
  ExtractedBoundingBox,
  ExtractionResult,
  ExtractorProvider,
  ExtractorStatus,
  FieldConfidence,
  FieldGapMetric,
  ForumVerificationRequest,
  GapCategory,
  GapReportPublisherRow,
  GapReportSourceSummary,
  GcdEmailSyncRequest,
  GcdEmailSyncResult,
  GcdIndexStatusBreakdown,
  GcdSearchResult,
  GlobalGapReport,
  HarvestCacheEntrySummary,
  HarvestCacheOverview,
  HarvestedComicRecord,
  HarvesterSource,
  HarvestJobRequest,
  HarvestJobState,
  HarvestJobStatus,
  HarvestRequest,
  HarvestRunResult,
  ImpactTarget,
  IssueDraft,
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
  draft: import("@shared/schemas/types").IssueDraft;
  images?: UploadedScanImage[];
  confidences?: import("@shared/schemas/types").FieldConfidence[];
  detectedBarcodes?: string[];
  warnings?: string[];
  sourceLabel?: string;
}
