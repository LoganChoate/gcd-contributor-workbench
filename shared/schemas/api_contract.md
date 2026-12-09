# REST API Contract (Locked v1)

All endpoints live under `/api` on the FastAPI backend (`backend/api/`) and use the canonical models in `shared/schemas/models.py` (mirrored in `shared/schemas/types.ts`).

## Health & Dump Management (`backend/gcd_db`)
- `GET /api/health` -> `{"status": "ok", "gcd_dump_loaded": bool, "dump_filename": str | null}`
- `POST /api/dumps/ingest` -> Mounts/validates a local GCD SQLite dump path (or uploaded `.db`), builds FTS5 sidecar, and kicks off a background audit snapshot.
- `GET /api/dumps/status` -> Current dump metadata, schema compatibility report, and background job progress.

## Completeness & High-Value Gap Analytics (`backend/auditor`)
- `GET /api/audit/latest` -> `AuditSnapshotSummary`
- `GET /api/audit/history` -> `list[AuditSnapshotHistoryPoint]`
- `GET /api/audit/targets?publisher=&decade=&country=&category=&effort=&mode=&collection_id=&limit=50&offset=0` -> `list[ImpactTarget]` (`mode` in `all | backlog | precision`; optional `collection_id` restricts targets to matched issues owned in that collection)
- `POST /api/audit/targets/{gcd_issue_id}/forum-request` -> `ForumVerificationRequest`

## User Collection Ingestion & Parity Cross-Referencing (`backend/collection`)
- `POST /api/collections/import` (multipart `file` `.csv`/`.tsv`/`.xml`/`.txt`, optional form `name`, `ephemeral=false`) -> `CollectionSummary` (50 MB max upload, XXE-safe CLZ v14 XML parsing, formula-injection sanitization, 4-tier GCD parity matching, isolated UUID session)
- `GET /api/collections` -> `list[CollectionSummary]` (excludes expired ephemeral collections; triggers lazy expiry cleanup)
- `GET /api/collections/{collection_id}` -> `CollectionSummary`
- `GET /api/collections/{collection_id}/items?match_status=&priority_mode=&effort=&discrepancy_field=&publisher=&barcode_ready=&q=&limit=50&offset=0` -> `CollectionItemsPage` (`barcode_ready=true` restricts to owned comics where GCD is missing a barcode/ISBN and the user's collection indicates a barcode exists — for comic-in-hand verification)
- `POST /api/collections/{collection_id}/sync` (multipart `file` `.xml`/`.csv`/`.tsv`/`.txt`) -> `CollectionSyncResult` (re-imports an updated collection export into the existing `collection_id`, preserving all `manual_override` confirmations via `source_item_key` / `<hash>` / `<bpcomicid>` and reporting added/removed/unchanged/preserved counts)
- `POST /api/collections/{collection_id}/items/{item_id}/confirm` (body: `CollectionConfirmMatchRequest`) -> `CollectionItemRecord` (human-in-the-loop override/confirmation of a matched `gcd_issue_id`, immediately re-joining live GCD gap analytics and recalculating summary metrics)
- `POST /api/collections/{collection_id}/series/confirm` (body: `CollectionConfirmSeriesRequest`) -> `CollectionConfirmSeriesResponse` (bulk-confirms all `likely_verify` items in the given `series_raw` that already have a matched `gcd_issue_id` and recalculates collection summary metrics)
- `GET /api/collections/{collection_id}/export?format=csv|json&only_actionable=true` -> Downloadable CSV (formula-safe) or JSON action plan
- `DELETE /api/collections/{collection_id}` -> `{"deleted": true, "collection_id": str}`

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
