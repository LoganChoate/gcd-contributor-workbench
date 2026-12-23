# REST API Contract (Current Live Routes)

All endpoints live under `/api` on the FastAPI backend (`backend/api/main.py`) and use the canonical models in `shared/schemas/models.py` (mirrored in `shared/schemas/types.ts`).

> **Canonical Schema Source:** FastAPI's live `/openapi.json` is canonical and continuously verified against `shared/schemas/types.ts` and `frontend/src/types/gcd.ts` by `backend/tests/test_schema_drift.py`.

## Auth & Rate Limiting Middleware
- **`ADMIN_API_TOKEN` (Optional Admin Guard):** When configured, destructive/administrative routes marked `(admin)` require header `X-Admin-Token: <token>` or `Authorization: Bearer <token>` (returns `401 ADMIN_AUTH_REQUIRED` when missing or mismatched; unset = local dev mode).
- **`RateLimitMiddleware` (`backend/core/rate_limit.py`):** Per-IP sliding-window middleware guarding expensive endpoints:
  - `extract` bucket: `POST /api/extract`
  - `harvester` bucket: `POST /api/harvesters/run`, `POST /api/harvesters/jobs/start`, `GET /api/harvesters/cache/browse?translate_titles=true`
  - `upload` bucket: `POST /api/collections/import`, `POST /api/collections/{collection_id}/sync`, `POST /api/import/tsv`, `POST /api/import/structured`, `POST /api/dumps/ingest`, `POST /api/dumps/scan`
  Allowed responses include `X-RateLimit-Limit` and `X-RateLimit-Remaining`; exceeded responses return structured JSON `HTTP 429` (`{"error": {"code": "RATE_LIMITED", "message": "..."}}`) with `Retry-After`, `X-RateLimit-Limit`, and `X-RateLimit-Remaining: 0`. `X-Forwarded-For` is trusted only when `TRUST_PROXY_HEADERS=true`.

## Health & Dump Management (`backend/gcd_db`)
- `GET /api/health` -> `{"status": "ok", "gcd_dump_loaded": bool, "dump_filename": str | null}`
- `POST /api/dumps/ingest` *(admin)* -> Mounts/validates a local GCD SQLite dump path (or uploaded `.db`/`.zip`), builds the FTS5 sidecar, and kicks off a background audit snapshot.
- `GET /api/dumps/status` -> Current dump metadata, schema compatibility report, and background job progress.
- `POST /api/dumps/scan` *(admin)* -> Scans `data/dumps/` for newer `.zip`/`.db` GCD SQLite dumps and triggers ingestion if available.

## Completeness & High-Value Gap Analytics (`backend/auditor`)
- `GET /api/audit/latest` -> `AuditSnapshotSummary`
- `GET /api/audit/history` -> `list[AuditSnapshotHistoryPoint]`
- `GET /api/audit/targets?publisher=&decade=&country=&category=&effort=&mode=&limit=50&offset=0` -> `list[ImpactTarget]`
- `POST /api/audit/targets/{gcd_issue_id}/forum-request` -> `ForumVerificationRequest`

## GCD Offline Search, Prefill & Creator Auto-Linking (`backend/gcd_db`)
- `GET /api/gcd/search?q=&entity_type=&limit=20` -> `list[GcdSearchResult]`
- `GET /api/gcd/issues/{gcd_issue_id}/draft` -> `IssueDraft` (pre-populated from local SQLite dump)
- `GET /api/gcd/issues/{gcd_issue_id}/clone-previous` -> `IssueDraft` (clones recurring credits/features from prior issue in series)
- `POST /api/creators/preview` (body: `IssueDraft`) -> `CreatorLinkPreviewResponse` (exact/ambiguous/accent-folded creator lookup against read-only GCD dump)

## Rule Coach & Validation (`backend/validator`)
- `POST /api/validate` (body: `IssueDraft`) -> `ValidationReport`

## Pluggable OCR / Barcode / VLM Extraction (`backend/extractor`)
- `GET /api/extract/status` -> `ExtractorStatus`
- `POST /api/extract` *(rate-limited)* (multipart images + optional `gcd_issue_id` + `provider`; optional `X-Gemini-Api-Key` BYOK header) -> `ExtractionResult`

## TSV & Structured JSON/YAML Import / Export (`backend/exporter`)
- `POST /api/export/tsv` (body: `IssueDraft`) -> `TsvExportBundle`
- `POST /api/import/tsv` (multipart `issue.tsv` + optional `sequences.tsv`) -> `IssueDraft`
- `POST /api/export/structured?format=json|yaml` (body: `IssueDraft`) -> `StructuredExportBundle`
- `POST /api/import/structured` (multipart `.json`/`.yaml`/`.yml`) -> `IssueDraft`

## Saved Drafts Persistence (`backend/drafts`)
- `GET /api/drafts?limit=50&offset=0` -> `list[SavedDraftSummary]`
- `POST /api/drafts` (body: `IssueDraft`) -> `IssueDraft`
- `GET /api/drafts/{draft_id}` -> `IssueDraft`
- `PUT /api/drafts/{draft_id}` (body: `IssueDraft`) -> `IssueDraft`
- `DELETE /api/drafts/{draft_id}` *(admin)* -> `{"deleted": true, "draft_id": str}`

## My Collection Parity & Cross-Referencing (`backend/collection`)
- `POST /api/collections/import` (multipart `.csv`/`.tsv`/`.xml`/`.txt`, up to 50 MB) -> `CollectionSummary`
- `POST /api/collections/{collection_id}/sync` (multipart re-import preserving `MANUAL_OVERRIDE` matches) -> `CollectionSyncResult`
- `GET /api/collections` -> `list[CollectionSummary]`
- `GET /api/collections/{collection_id}` -> `CollectionSummary`
- `GET /api/collections/{collection_id}/items?status=&effort=&barcode_ready=&q=&limit=&offset=` -> `CollectionItemsPage`
- `POST /api/collections/{collection_id}/items/{item_id}/confirm` -> `CollectionItemRecord`
- `POST /api/collections/{collection_id}/series/confirm` -> `CollectionConfirmSeriesResponse`
- `GET /api/collections/{collection_id}/export` -> Downloadable CSV action plan
- `DELETE /api/collections/{collection_id}` *(admin)* -> `{"deleted": true, "collection_id": str}`

## Zero-Click Benchmarks & GCD Email Sync (`backend/benchmarks`)
- `GET /api/benchmarks` -> `BenchmarkSummary`
- `POST /api/benchmarks` (body: `BenchmarkCreateRequest`) -> `BenchmarkEntry`
- `PATCH /api/benchmarks/{benchmark_id}` -> `BenchmarkEntry`
- `DELETE /api/benchmarks/{benchmark_id}` *(admin)* -> `{"deleted": true, "benchmark_id": str}`
- `POST /api/benchmarks/reconcile-dump` *(admin)* -> `DumpReconcileResult`
- `POST /api/benchmarks/sync/email` *(admin)* -> `GcdEmailSyncResult`

## Global Legal-Deposit Harvesters & Gap Report (`backend/harvesters`)
- `POST /api/harvesters/run` *(rate-limited)* -> `HarvestRunResult`
- `POST /api/harvesters/to-draft` -> `IssueDraft` (preserves original printed language)
- `GET /api/harvesters/cache/summary` -> `HarvestCacheOverview`
- `GET /api/harvesters/cache/browse?source=&year=&query=&only_missing=&translate_titles=&page=&limit=` -> `HarvestRunResult`
- `POST /api/harvesters/jobs/start` *(admin, rate-limited)* -> `HarvestJobStatus`
- `GET /api/harvesters/jobs/{job_id}` -> `HarvestJobStatus`
- `POST /api/harvesters/jobs/{job_id}/cancel` *(admin)* -> `HarvestJobStatus`
- `GET /api/harvesters/gap-report?year=&collection_id=` -> `GlobalGapReport`
- `GET /api/harvesters/gap-report/export?format=csv|json|markdown&year=&collection_id=` -> Downloadable report attachment
