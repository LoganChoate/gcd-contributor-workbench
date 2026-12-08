# GCD Contributor Workbench

An open-source, self-hosted, human-in-the-loop contributor workbench and database completeness analytics dashboard for the [Grand Comics Database (GCD)](https://www.comics.org/).

## Key Capabilities

- **Database Completeness & High-Value Gap Analytics:** Ingests official GCD SQLite dumps (`comics.org/download/`), computes snapshot completion percentages, visualizes missing fields by publisher/decade/series, and ranks highest-value contribution targets.
- **Guided New-Indexer Studio:** Responsive desktop & mobile web workbench with live GCD style-guide coaching, creator/series autocomplete backed by local FTS5 search, and a real-time rule linter.
- **Physical Collection & Forum Sourcing:** Mobile camera capture for covers, barcodes, indicia, and credits pages via pluggable free/open-source OCR & VLM adapters, plus a one-click generator for community/forum verification requests.
- **Spec-Compliant TSV Export:** Produces UTF-8 `issue.tsv` and `sequences.tsv` files ready for human review and upload through GCD's Online Indexing (`apps/oi/`) workflow.

## Compliance & Licensing

- **Code License:** GNU General Public License v3.0 or later (`GPL-3.0-or-later`), aligning with `GrandComicsDatabase/gcd-django`.
- **GCD Data Attribution:** Database dumps are licensed by the Grand Comics Database under **CC BY-SA 4.0**. Cover images remain the property of their respective copyright holders and are never scraped or redistributed by this tool.
- **Editorial Integrity:** Every extracted field is treated as a draft requiring human verification against the comic in hand before submission through `comics.org`.

## Repository Layout (Swarm Module Ownership)

| Path | Module | Purpose |
| :--- | :--- | :--- |
| `shared/schemas/` | Canonical Contracts | Locked Pydantic v2 models, JSON Schemas, and TypeScript types shared by backend and frontend. |
| `backend/gcd_db/` | SQLite Sync & FTS5 | Mounts read-only GCD SQLite dumps, builds FTS5 search sidecars, and triggers snapshot audits. |
| `backend/auditor/` | Gap & Impact Engine | Precomputes completeness %, missing-field breakdowns, snapshot diffs, and impact-ranked target queues. |
| `backend/validator/` | GCD Rule Coach | Enforces GCD syntax/formatting rules and returns actionable onboarding guidance per field. |
| `backend/exporter/` | TSV / JSON Codec | Imports and exports UTF-8 `issue.tsv` and `sequences.tsv` verified against `gcd-django` OI specs. |
| `backend/extractor/` | Pluggable OCR / VLM | Deterministic barcode decoding (`zxing-cpp`/`pyzbar`) + local OCR/Ollama VLM + optional Gemini Vision. |
| `backend/api/` | FastAPI Router | REST API wiring all backend modules + OpenAPI schema. |
| `frontend/` | Responsive PWA | React + TypeScript + Vite + Tailwind CSS v4 + Apache ECharts/Recharts dashboard & 3-pane workbench. |
| `infra/` | Deployment & CI | Dockerfiles, `compose.yaml`, Caddy HTTPS config, and CI checks. |

## Quick Start (Native Local Dev)

```powershell
# Run backend unit tests
python -m unittest discover -s backend/tests -v

# Start FastAPI dev server (once backend/api routes are wired)
uvicorn backend.api.main:app --reload
```
