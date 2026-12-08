# REST API Contract (Locked v1)

All endpoints live under `/api` on the FastAPI backend (`backend/api/`) and use the canonical models in `shared/schemas/models.py` (mirrored in `shared/schemas/types.ts`).

## Health & Dump Management (`backend/gcd_db`)
- `GET /api/health` -> `{"status": "ok", "gcd_dump_loaded": bool, "dump_filename": str | null}`
- `POST /api/dumps/ingest` -> Mounts/validates a local GCD SQLite dump path (or uploaded `.db`), builds FTS5 sidecar, and kicks off a background audit snapshot.
- `GET /api/dumps/status` -> Current dump metadata, schema compatibility report, and background job progress.

## Completeness & High-Value Gap Analytics (`backend/auditor`)
- `GET /api/audit/latest` -> `AuditSnapshotSummary`
- `GET /api/audit/history` -> `list[AuditSnapshotHistoryPoint]`
- `GET /api/audit/targets?publisher=&decade=&country=&category=&effort=&mode=&limit=50&offset=0` -> `list[ImpactTarget]` (`mode` in `all | backlog | precision`)
- `POST /api/audit/targets/{gcd_issue_id}/forum-request` -> `ForumVerificationRequest`

## GCD Offline Search & Prefill (`backend/gcd_db`)
- `GET /api/gcd/search?q=&entity_type=&limit=20` -> `list[GcdSearchResult]`
- `GET /api/gcd/issues/{gcd_issue_id}/draft` -> `IssueDraft` (pre-populated from local SQLite dump)
- `GET /api/gcd/issues/{gcd_issue_id}/clone-previous` -> `IssueDraft` (clones recurring credits/features from prior issue in series)

## Rule Coach & Validation (`backend/validator`)
- `POST /api/validate` (body: `IssueDraft`) -> `ValidationReport`

## Pluggable OCR / Barcode / VLM Extraction (`backend/extractor`)
- `POST /api/extract` (multipart images + optional `gcd_issue_id` + `provider`) -> `ExtractionResult`

## TSV Import / Export (`backend/exporter`)
- `POST /api/export/tsv` (body: `IssueDraft`) -> `TsvExportBundle`
- `POST /api/import/tsv` (multipart `issue.tsv` + optional `sequences.tsv`) -> `IssueDraft`
