# GCD Contributor Workbench

An open-source, self-hosted, human-in-the-loop contributor workbench, database completeness analytics platform, and global legal-deposit gap hunter for the [Grand Comics Database (GCD)](https://www.comics.org/).

## Four Core Views

1. **Analytics & Queue (`/`):**
   - Overall completeness KPIs, Donut/Gauge breakdown (*Complete* / *Partial* / *Skeleton*), snapshot trend line, missing-field bars, and Publisher / Decade / Country drilldown filters.
   - Dual-mode **Contribution Impact Queue** (*GCD Official Backlog* vs. *Gold-Standard Precision*), direct `comics.org` links, one-click **Index Now**, and a **Forum Verification Request** modal (copyable Markdown & plain text).
   - Built-in **Global Legal-Deposit Harvesters** panel (**NDL Japan CC0**, **BnF France SRU**, **DNB Germany DDC 741.5 CC0**):
     - Double-decker **English / Romaji** title browsing powered by `$0` deterministic Hepburn Romaji and optional BYOK Gemini translation (while strictly preserving the **original printed language** in exported `IssueDraft`s and TSVs).
     - Polite, resumable full-year SQLite cache sync jobs (`429`/`503` exponential backoff + `certifi` TLS verification).
     - **Global Coverage Gap Report** comparing cached national catalogs against GCD (plus optional personal collection overlap) with **CSV**, **JSON**, and **`gcd-tech` Markdown** exports.
2. **My Collection (`/collection`):**
   - Streaming import for **CLZ Comics XML v14 / CSV**, **LOCG CSV**, generic CSV/TSV/TXT (up to 50 MB, XXE-hardened `iterparse`).
   - Multi-tier GCD matching (exact barcode/ISBN, structured exact, `<bpseriesid>` series-cohesion consensus voting, cover-price & batched `gcd_story.title` tie-breakers, and FTS5 fuzzy fallback).
   - **Barcode-Ready (Comic-in-Hand) Quick Wins** filter, parity discrepancy inspection, bulk series confirmation, and override-preserving **Sync / Update File** re-imports.
3. **Indexing Studio (`/workbench`):**
   - 3-pane guided studio: **Photo/Scan Viewer** (zoom, confidence bounding-box overlays, decoded barcode readout, auto-inferred `GCD #<id>` pill) | **Keyboard-First Issue & Sequences Editor** (accessible `htmlFor`/`id` controls, FTS5 autocomplete, Clone Previous, Variant Name / Age Guidelines / Indicia Printer Not Printed) | **Live Rule Coach & Export** (`TSV` | `JSON` | `YAML`).
   - **Creator Auto-Linking Preview** against the local GCD dump with diacritic/accent suggestions (e.g., `Jerome Opena` → `Jerome Opeña` 1-click fix).
   - **Saved Drafts** persistence in `workbench.db`, **Session Timer**, and **Zero-Click Benchmarks** 6-state lifecycle drawer with **`comics.org` Email Notification Sync**.
   - Upstream-aligned `issue.tsv` (14-col default / 17-col with `rating` & `indicia_printer`) and `sequences.tsv` (16-col), plus upstream JSON/YAML structured exports preserving native multi-line `notes`/`synopsis`.
4. **Mobile Capture (`/capture`):**
   - Touch-friendly camera capture cards (`capture="environment"`) for Cover, Barcode, Indicia, and Credits pages, with optional auto-detected `gcd_issue_id` from barcode/cover signals.

## Compliance & Editorial Integrity

- **Code License:** GNU General Public License v3.0 or later (`GPL-3.0-or-later`), aligning with `GrandComicsDatabase/gcd-django`.
- **GCD Data Attribution:** Database dumps from `comics.org/download/` are licensed by the Grand Comics Database under **CC BY-SA 4.0**. Cover images remain the property of their respective copyright holders and are never scraped or redistributed.
- **Comic-in-Hand Policy:** Every extracted or harvested field is a draft requiring human verification against the physical comic before submission to `comics.org`. Third-party CLZ metadata (such as `barcode_raw` or `story_title_raw`) is never auto-copied into GCD TSV exports.
- **Zero GCD Credentials Stored:** Your `comics.org` account username and password are **never** stored in `.env`, the database, or browser storage. All uploads are performed manually by you on `comics.org`.

## Security & Rate Limiting

- **Strictly Read-Only GCD Dumps:** Mounted via SQLite URI `?mode=ro` + `PRAGMA query_only = ON`. Application state (audits, saved drafts, collections, harvester cache, benchmarks) lives in a separate `workbench.db` configured with WAL mode and `PRAGMA busy_timeout = 5000`.
- **Credential Isolation & BYOK:** Optional `GEMINI_API_KEY` is loaded from environment (or passed per-request via `X-Gemini-Api-Key`), sent to Google only in the `x-goog-api-key` header, and redacted in logs, errors, and `Settings.to_safe_dict()`.
- **Per-IP Rate Limiting (`backend/core/rate_limit.py`):** Thread-safe sliding-window ASGI middleware protecting expensive endpoints:
  - `RATE_LIMIT_ENABLED` (default `true`)
  - `RATE_LIMIT_EXTRACT_PER_MIN` (default `20`) — guards `POST /api/extract`
  - `RATE_LIMIT_HARVESTER_PER_MIN` (default `30`) — guards `POST /api/harvesters/run` and `POST /api/harvesters/jobs/start`
  - `TRUST_PROXY_HEADERS` (default `false`; set `true` only behind a trusted reverse proxy such as Caddy)
  - Returns structured JSON `HTTP 429` (`RATE_LIMITED`) with `Retry-After` and `X-RateLimit-*` headers.
- **Upload & Parser Hardening:** Magic-byte JPEG/PNG/WEBP verification (15 MB limit), strict UTF-8 no-BOM & control-character guards on TSV/JSON/YAML imports, XML `<!DOCTYPE`/`<!ENTITY` XXE pre-scan rejection, `yaml.safe_load` only, and path-traversal validation on all user-supplied paths and IDs.

## Repository Layout

| Path | Purpose |
| :--- | :--- |
| `shared/schemas/` | Locked Pydantic v2 models (`models.py`), REST contract (`api_contract.md`), and mirrored TypeScript types (`types.ts`). |
| `backend/core/` | Redacted `Settings`, structured `WorkbenchError` hierarchy, and `RateLimitMiddleware`. |
| `backend/gcd_db/` | Read-only GCD SQLite mount, startup `.zip`/`.db` auto-ingest, FTS5 sidecar, 3-tier barcode/cover issue resolver, and Creator Auto-Linking Preview. |
| `backend/auditor/` | Completeness metrics, impact scoring, snapshot history, and forum verification request generator. |
| `backend/harvesters/` | NDL Japan (CC0), BnF France (SRU), and DNB Germany (DDC 741.5, CC0) harvesters, `$0` Romaji/Gemini translator, SQLite cache + jobs, and Global Gap Report. |
| `backend/collection/` | Streaming CLZ XML/CSV & LOCG parser, normalizer, multi-tier matcher, and override-preserving sync. |
| `backend/validator/` | GCD style-guide rule engine & Rule Coach (`GCD-ISSUE-*`, `GCD-SEQ-*`, `GCD-CREDIT-*`, `GCD-EDIT-*`, `GCD-PAGE-*`, `GCD-TSV-*`). |
| `backend/exporter/` | Upstream-aligned UTF-8 TSV (14/17-col issue, 16-col sequences) and structured JSON/YAML codec. |
| `backend/extractor/` | Local barcode (`zxing-cpp`/`pyzbar`), Tesseract OCR, Ollama Vision, and optional Gemini Vision with `503`/`429` Flash-Lite fallback. |
| `backend/drafts/` | Persistent work-in-progress `IssueDraft` storage in `workbench.db`. |
| `backend/benchmarks/` | 6-state submission lifecycle tracker, `comics.org` email parser, and dump reconciliation. |
| `backend/api/` | Modular FastAPI routers and `create_app()` factory. |
| `frontend/` | React 19 + TypeScript + Vite + Tailwind CSS v4 PWA with Vitest and Playwright E2E suites. |
| `infra/` | Hardened Dockerfiles, `compose.yaml`, and Caddy automatic-HTTPS reverse proxy. |
| `scripts/` | Safe automated GitHub backup scripts (`backup_to_github.ps1`, `backup_to_github.sh`). |

## Quick Start

### 1. Native Local Dev

```powershell
# Install Python backend + optional local OCR extras
pip install -e ".[ocr,dev]"

# Drop an official GCD SQLite dump (.zip or .db) into data\dumps\ (auto-ingested on startup!)
# Optionally copy .env.example to .env and configure GEMINI_API_KEY / ALLOWED_ORIGINS

# Start FastAPI backend
uvicorn backend.api.main:app --reload --port 8000

# In a second terminal, install and start the Vite frontend
npm --prefix frontend install
npm --prefix frontend run dev
```

Open `http://localhost:5173`.

### 2. Self-Hosted Docker Compose

```bash
# Optional: create .env from .env.example (Compose works with defaults even without .env)
cp .env.example .env

# Drop a GCD SQLite dump (.zip or .db) into ./data/dumps/ (auto-ingested on startup)
mkdir -p data/dumps

# Build and launch backend (with built-in zxing-cpp + Tesseract OCR), frontend, and Caddy
docker compose -f infra/compose.yaml up --build
```

See [infra/README.md](infra/README.md) for volume layout, Caddy HTTPS configuration, and production hardening details.

## Automated Verification Commands

```powershell
# Backend unit, contract, golden, concurrency & schema-drift tests (offline)
python -m unittest discover -s backend/tests -p "test_*.py" -v

# Individual key suites
python -m unittest backend/tests/test_schema_drift.py -v    # Pydantic/OpenAPI <-> TypeScript drift guard
python -m unittest backend/tests/test_gcd_golden.py -v      # Byte-exact comics.org golden regression suite
python -m unittest backend/tests/test_concurrency.py -v     # Multi-writer SQLite WAL + busy_timeout test

# Backend lint
python -m ruff check backend shared

# Frontend typecheck, Vitest unit tests & production build
npm --prefix frontend run typecheck
npm --prefix frontend test
npm --prefix frontend run build

# Full-stack Playwright Chromium E2E against real FastAPI + Vite + synthetic SQLite dump
npm --prefix frontend run test:e2e

# Opt-in live external feed canaries (excluded from PR CI)
$env:RUN_LIVE_CANARIES = "1"
python -m unittest backend/tests/live_canaries.py -v
```
