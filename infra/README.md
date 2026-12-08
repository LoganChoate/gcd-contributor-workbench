# Infrastructure & Deployment (Worker 7)

Cloud-native, 100% open-source self-hosting assets:
- `Dockerfile.backend` (Python 3.12+ FastAPI + optional local OCR extras)
- `Dockerfile.frontend` (Multi-stage Node Vite build -> static bundle)
- `compose.yaml` (Backend + Frontend behind **Caddy** for automatic HTTPS required by mobile browser camera APIs)
- GitHub Actions CI (`.github/workflows/ci.yml`) running unit tests, `ruff`, TypeScript check, and frontend build.
