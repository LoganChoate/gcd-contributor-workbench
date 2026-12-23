# Infrastructure & Self-Hosting

Cloud-native, 100% open-source self-hosting assets for the **GCD Contributor Workbench**:

- **`Dockerfile.backend`:** Slim Python 3.12 FastAPI container with multilingual `tesseract-ocr` (`eng`, `jpn`, `fra`, `deu`) and `.[ocr]` (`zxing-cpp` barcode decoding + `certifi` TLS bundle) installed in a cached dependency layer, running as non-root `workbench` (`UID/GID 10001`) with a `/api/health` healthcheck.
- **`Dockerfile.frontend`:** Multi-stage Node Vite build served by Caddy (`infra/Caddyfile.frontend`) with SPA fallback (`try_files {path} /index.html`) so deep links never return 404 on reload.
- **`Caddyfile`:** Automatic HTTPS reverse proxy (required by mobile browser `capture="environment"` camera APIs) routing `/api/*` → backend (preserving `X-Forwarded-For`) and `/*` → frontend with security headers. HSTS is controlled by `CADDY_HSTS_HEADER` (empty by default for localhost/HTTP LAN).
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
# On Linux hosts, grant the non-root container user (UID/GID 10001) write access for zip auto-extraction:
# sudo chown -R 10001:10001 data/dumps

# Build and start all services
docker compose -f infra/compose.yaml up --build
```

## Key Environment Variables

| Variable | Default | Notes |
| :--- | :--- | :--- |
| `ALLOWED_ORIGINS` | `http://localhost:5173` | Comma-separated CORS allowlist. |
| `CADDY_HSTS_HEADER` | *(empty)* | Set to `max-age=31536000; includeSubDomains` for public HTTPS deployments; leave empty for localhost/HTTP LAN testing. |
| `GEMINI_API_KEY` | *(unset)* | Optional BYOK key for Gemini Vision / title translation; never required for `$0` local OCR or Romaji. |
| `RATE_LIMIT_ENABLED` | `true` | Enables sliding-window per-IP rate limiting on `/api/extract`, `/api/harvesters/*`, and upload/sync endpoints. |
| `RATE_LIMIT_EXTRACT_PER_MIN` | `20` | Max `POST /api/extract` requests per IP per minute. |
| `RATE_LIMIT_HARVESTER_PER_MIN` | `30` | Max `POST /api/harvesters/run` & `/jobs/start` (and translated cache browse) requests per IP per minute. |
| `TRUST_PROXY_HEADERS` | `false` (`true` in Compose) | Trust rightmost `X-Forwarded-For` hop only when behind a trusted reverse proxy such as Caddy. |

> Never store `comics.org` account credentials in `.env` or container environment variables. All submissions to `comics.org` are uploaded manually by the contributor.
