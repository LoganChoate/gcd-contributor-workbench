# Infrastructure & Self-Hosting

Cloud-native, 100% open-source self-hosting assets for the **GCD Contributor Workbench**:

- **`Dockerfile.backend`:** Slim Python 3.12 FastAPI container with `tesseract-ocr` + `tesseract-ocr-eng` and `.[ocr]` (`zxing-cpp` barcode decoding + `certifi` TLS bundle) pre-installed, running as the non-root `workbench` user with a `/api/health` healthcheck.
- **`Dockerfile.frontend`:** Multi-stage Node Vite build producing a static production bundle.
- **`Caddyfile`:** Automatic HTTPS reverse proxy (required by mobile browser `capture="environment"` camera APIs) routing `/api/*` → backend and `/*` → frontend with security headers.
- **`compose.yaml`:** Complete self-hosted stack:
  - Bind-mounts `../data/dumps:/app/data/dumps` so you can drop an official GCD SQLite `.zip` or `.db` dump into `data/dumps/` for automatic read-only startup ingestion (no pre-existing `data/gcd.db` required before first boot).
  - Isolates persistent app state and uploads in dedicated Docker volumes (`workbench_data`, `workbench_uploads`).
  - Sets `TRUST_PROXY_HEADERS: "true"` on the backend behind Caddy so per-IP rate limiting resolves the real client IP while preventing spoofing in direct deployments.
  - Marks `env_file: ../.env` as `required: false` so Compose boots cleanly with safe defaults even without a local `.env` file.
- **`.dockerignore`:** Excludes `.git`, `.env*` (except `.env.example`), `data/`, `uploads/`, `node_modules/`, build artifacts, and test outputs from container build contexts.
- **GitHub Actions CI (`.github/workflows/ci.yml`):** Runs Python unit tests with coverage gate (`--fail-under=70`), `ruff`, schema-drift checks, secret/dump leak guard, frontend `typecheck` / `vitest` / `vite build`, and full-stack Playwright Chromium E2E tests.

## Quick Launch

```bash
# Optional: configure GEMINI_API_KEY, ALLOWED_ORIGINS, or RATE_LIMIT_* values
cp .env.example .env

# Drop an official GCD SQLite dump (.zip or .db) into ./data/dumps/
mkdir -p data/dumps

# Build and start all services
docker compose -f infra/compose.yaml up --build
```

## Key Environment Variables

| Variable | Default | Notes |
| :--- | :--- | :--- |
| `ALLOWED_ORIGINS` | `http://localhost:5173` | Comma-separated CORS allowlist. |
| `GEMINI_API_KEY` | *(unset)* | Optional BYOK key for Gemini Vision / title translation; never required for `$0` local OCR or Romaji. |
| `RATE_LIMIT_ENABLED` | `true` | Enables sliding-window per-IP rate limiting on `/api/extract` and `/api/harvesters/*`. |
| `RATE_LIMIT_EXTRACT_PER_MIN` | `20` | Max `POST /api/extract` requests per IP per minute. |
| `RATE_LIMIT_HARVESTER_PER_MIN` | `30` | Max `POST /api/harvesters/run` & `/jobs/start` requests per IP per minute. |
| `TRUST_PROXY_HEADERS` | `false` (`true` in Compose) | Trust first `X-Forwarded-For` hop only when behind a trusted reverse proxy such as Caddy. |

> Never store `comics.org` account credentials in `.env` or container environment variables. All submissions to `comics.org` are uploaded manually by the contributor.
