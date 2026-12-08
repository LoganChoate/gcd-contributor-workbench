export type {
  AuditSnapshotHistoryPoint,
  AuditSnapshotSummary,
  CompletenessStatus,
  CreditEntry,
  CreditRole,
  DimensionBreakdown,
  EffortTier,
  ExtractedBoundingBox,
  ExtractionResult,
  ExtractorProvider,
  FieldConfidence,
  FieldGapMetric,
  ForumVerificationRequest,
  GapCategory,
  GcdIndexStatusBreakdown,
  GcdSearchResult,
  ImpactTarget,
  IssueDraft,
  PriorityMode,
  SequenceDraft,
  StoryType,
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
