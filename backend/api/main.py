"""FastAPI entry point and API route wiring for the GCD Contributor Workbench."""

from __future__ import annotations

import hmac
import importlib
import inspect
import os
import threading
import urllib.error
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path
from typing import Annotated, Any, Callable, Literal

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    FastAPI,
    File,
    Form,
    Header,
    Query,
    Request,
    Response,
    UploadFile,
)
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from backend.core.config import Settings, get_settings, resolve_safe_path
from backend.core.dump_watcher import (
    SQLITE_MAGIC_HEADER,
    compute_dump_freshness,
    scan_watch_dir_for_dumps,
)
from backend.core.errors import (
    BadRequestError,
    NotFoundError,
    ServiceUnavailableError,
    WorkbenchError,
    register_exception_handlers,
)
from backend.core.rate_limit import RateLimitMiddleware, SlidingWindowRateLimiter
from shared.schemas.models import (
    AuditSnapshotHistoryPoint,
    AuditSnapshotSummary,
    BenchmarkCreateRequest,
    BenchmarkEntry,
    BenchmarkSummary,
    BenchmarkUpdateRequest,
    CollectionConfirmMatchRequest,
    CollectionConfirmSeriesRequest,
    CollectionConfirmSeriesResponse,
    CollectionItemRecord,
    CollectionItemsPage,
    CollectionSummary,
    CollectionSyncResult,
    CreatorLinkPreviewResponse,
    DumpReconcileResult,
    ExtractionResult,
    ExtractorProvider,
    ExtractorStatus,
    ForumVerificationRequest,
    GcdEmailSyncRequest,
    GcdEmailSyncResult,
    GcdSearchResult,
    GlobalGapReport,
    HarvestCacheOverview,
    HarvestedComicRecord,
    HarvesterSource,
    HarvestJobRequest,
    HarvestJobStatus,
    HarvestRequest,
    HarvestRunResult,
    ImpactTarget,
    IssueDraft,
    SavedDraftSummary,
    SequenceDraft,
    StoryType,
    StructuredExportBundle,
    TsvExportBundle,
    ValidationReport,
)

# ---------------------------------------------------------------------------
# App & Middleware Setup
# ---------------------------------------------------------------------------


class SecurityHeadersMiddleware:
    """Pure ASGI middleware that attaches baseline security headers."""

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(
        self,
        scope: dict[str, Any],
        receive: Callable[[], Any],
        send: Callable[[dict[str, Any]], Any],
    ) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def send_with_headers(message: dict[str, Any]) -> None:
            if message["type"] == "http.response.start":
                raw_headers: list[tuple[bytes, bytes]] = list(
                    message.get("headers", [])
                )
                existing_keys = {k.lower() for k, _ in raw_headers}
                defaults = (
                    (b"x-content-type-options", b"nosniff"),
                    (b"x-frame-options", b"DENY"),
                    (b"referrer-policy", b"strict-origin-when-cross-origin"),
                    (b"permissions-policy", b"camera=(self)"),
                )
                for key, val in defaults:
                    if key not in existing_keys:
                        raw_headers.append((key, val))
                message = {**message, "headers": raw_headers}
            await send(message)

        await self.app(scope, receive, send_with_headers)


router = APIRouter()


def create_app(settings: Settings | None = None) -> FastAPI:
    """Create and configure the FastAPI application."""
    cfg = settings or get_settings()

    application = FastAPI(
        title="GCD Contributor Workbench API",
        version="0.1.0",
        description=(
            "Open-source contributor workbench and database completeness analytics "
            "for the Grand Comics Database."
        ),
    )

    register_exception_handlers(application)

    limiter = SlidingWindowRateLimiter()
    application.state.rate_limiter = limiter

    application.add_middleware(
        CORSMiddleware,
        allow_origins=list(cfg.allowed_origins),
        allow_credentials=("*" not in cfg.allowed_origins),
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=[
            "Content-Type",
            "Authorization",
            "Accept",
            "X-Gemini-Api-Key",
            "X-Admin-Token",
        ],
    )
    application.add_middleware(
        RateLimitMiddleware,
        enabled=cfg.rate_limit_enabled,
        extract_per_min=cfg.rate_limit_extract_per_min,
        harvester_per_min=cfg.rate_limit_harvester_per_min,
        upload_per_min=cfg.rate_limit_upload_per_min,
        trust_proxy_headers=cfg.trust_proxy_headers,
        limiter=limiter,
    )
    application.add_middleware(SecurityHeadersMiddleware)

    application.state.settings = cfg
    try:
        scan_watch_dir_for_dumps(cfg.gcd_dump_watch_dir)
    except Exception:
        pass
    initial_dump = cfg.resolve_effective_dump_path()
    dump_exists = initial_dump.is_file()
    application.state.dump_job_state = {
        "job_status": "idle",
        "progress_pct": 100 if dump_exists else 0,
        "fts_ready": False,
        "message": "GCD dump mounted." if dump_exists else "No GCD dump loaded yet.",
        "schema_warnings": [],
        "active_dump_path": str(initial_dump) if dump_exists else None,
        "last_updated": None,
        "last_error": None,
    }
    if dump_exists and cfg.workbench_db_path.is_file():
        try:
            from backend.benchmarks import reconcile_benchmarks_with_dump

            reconcile_benchmarks_with_dump(cfg.workbench_db_path, initial_dump)
        except Exception:
            pass
    application.include_router(router)
    return application


# ---------------------------------------------------------------------------
# Lazy Sibling Module Loader
# ---------------------------------------------------------------------------


def _load_symbol(module_path: str, symbol_name: str) -> Callable[..., Any]:
    """Lazily import a sibling package function, raising HTTP 503 if unavailable."""
    try:
        module = importlib.import_module(module_path)
    except ImportError as exc:
        raise ServiceUnavailableError(
            f"Module '{module_path}' is not available yet.",
            code="MODULE_UNAVAILABLE",
            details={"module": module_path, "symbol": symbol_name},
        ) from exc

    fn = getattr(module, symbol_name, None)
    if fn is None or not callable(fn):
        raise ServiceUnavailableError(
            f"Function '{symbol_name}' is not available in '{module_path}'.",
            code="SYMBOL_UNAVAILABLE",
            details={"module": module_path, "symbol": symbol_name},
        )
    return fn


def _active_settings() -> Settings:
    return getattr(app.state, "settings", None) or get_settings()


def _require_admin_if_configured(request: Request) -> None:
    """Enforce ADMIN_API_TOKEN when configured (empty = local dev mode)."""
    cfg = _active_settings()
    expected = cfg.admin_api_token
    if not expected:
        return

    provided = ""
    auth_header = request.headers.get("authorization", "")
    if auth_header.lower().startswith("bearer "):
        provided = auth_header[7:].strip()
    if not provided:
        provided = request.headers.get("x-admin-token", "").strip()

    if not provided or not hmac.compare_digest(provided, expected):
        raise WorkbenchError(
            status_code=401,
            code="ADMIN_AUTH_REQUIRED",
            message="Valid admin API token required.",
        )


def _active_dump_path(cfg: Settings) -> Path:
    job_state = getattr(app.state, "dump_job_state", {})
    active = job_state.get("active_dump_path")
    if active and Path(active).is_file():
        return Path(active)
    return cfg.resolve_effective_dump_path()


def _extract_schema_warnings(schema_report: Any) -> list[str]:
    if not isinstance(schema_report, dict):
        return []
    warnings = schema_report.get("warnings")
    if isinstance(warnings, list):
        return [str(w) for w in warnings]
    return []


# ---------------------------------------------------------------------------
# Request Payloads
# ---------------------------------------------------------------------------


class DumpIngestRequest(BaseModel):
    dump_path: str | None = None


# ---------------------------------------------------------------------------
# Health & Dump Management
# ---------------------------------------------------------------------------


@router.get("/api/health")
def health() -> dict[str, object]:
    """Return service health and whether a GCD SQLite dump is loaded."""
    dump_path_raw = os.getenv("GCD_SQLITE_PATH")
    if dump_path_raw and Path(dump_path_raw).is_file():
        dump_path = Path(dump_path_raw)
    else:
        dump_path = _active_dump_path(_active_settings())
    return {
        "status": "ok",
        "gcd_dump_loaded": dump_path.is_file(),
        "dump_filename": dump_path.name if dump_path.is_file() else None,
    }


def _run_background_audit(dump_path: Path, workbench_db_path: Path) -> None:
    job_state = app.state.dump_job_state
    job_state["job_status"] = "auditing"
    job_state["progress_pct"] = 60
    job_state["message"] = "Running completeness & gap audit..."
    job_state["last_error"] = None
    job_state["last_updated"] = datetime.now(timezone.utc).isoformat()
    try:
        run_audit = _load_symbol("backend.auditor", "run_audit_snapshot")
        run_audit(dump_path, workbench_db_path)
        job_state["job_status"] = "completed"
        job_state["progress_pct"] = 100
        job_state["message"] = "Dump ingested and audit snapshot completed."
    except ServiceUnavailableError:
        job_state["job_status"] = "completed"
        job_state["progress_pct"] = 100
        job_state["message"] = "Dump ingested (auditor module unavailable)."
    except Exception as exc:  # pragma: no cover - defensive background guard
        job_state["job_status"] = "failed"
        job_state["progress_pct"] = 0
        job_state["last_error"] = type(exc).__name__
        job_state["message"] = f"Audit failed ({type(exc).__name__})."
    finally:
        job_state["last_updated"] = datetime.now(timezone.utc).isoformat()


_DUMP_UPLOAD_CHUNK_BYTES = 1024 * 1024
_MAX_EXTRACT_IMAGES = 10
_MAX_EXTRACT_IMAGE_BYTES = 15 * 1024 * 1024
_MAX_TSV_BYTES = 5 * 1024 * 1024


@router.post(
    "/api/dumps/ingest",
    dependencies=[Depends(_require_admin_if_configured)],
)
async def ingest_dump(
    background_tasks: BackgroundTasks,
    request: Request,
    file: UploadFile | None = File(default=None),
    dump_path: str | None = Form(default=None),
) -> dict[str, Any]:
    """Validate/mount a local GCD SQLite dump or uploaded .db, build FTS5, and start audit."""
    cfg = _active_settings()
    resolved_path: Path | None = None

    if file is not None and file.filename:
        safe_name = Path(file.filename).name
        if not safe_name.endswith((".db", ".sqlite", ".sqlite3")):
            raise BadRequestError(
                "Uploaded dump must be a .db, .sqlite, or .sqlite3 file.",
                code="INVALID_DUMP_EXTENSION",
            )
        cfg.gcd_dump_watch_dir.mkdir(parents=True, exist_ok=True)
        resolved_path = resolve_safe_path(
            cfg.gcd_dump_watch_dir / safe_name, [cfg.gcd_dump_watch_dir]
        )
        part_path = resolve_safe_path(
            cfg.gcd_dump_watch_dir / f"{safe_name}.part", [cfg.gcd_dump_watch_dir]
        )
        max_bytes = cfg.max_dump_upload_mb * 1024 * 1024
        total_written = 0
        header_buf = bytearray()
        try:
            with part_path.open("wb") as dst:
                while True:
                    chunk = await file.read(_DUMP_UPLOAD_CHUNK_BYTES)
                    if not chunk:
                        break
                    total_written += len(chunk)
                    if total_written > max_bytes:
                        raise WorkbenchError(
                            status_code=413,
                            code="PAYLOAD_TOO_LARGE",
                            message=(
                                f"Uploaded dump exceeds {cfg.max_dump_upload_mb} MiB limit."
                            ),
                        )
                    if len(header_buf) < 16:
                        need = 16 - len(header_buf)
                        header_buf.extend(chunk[:need])
                    dst.write(chunk)
            if bytes(header_buf[:16]) != SQLITE_MAGIC_HEADER:
                raise BadRequestError(
                    "Uploaded file is not a valid SQLite 3 database.",
                    code="INVALID_DUMP_FILE",
                )
            os.replace(part_path, resolved_path)
        except Exception:
            if part_path.exists():
                part_path.unlink(missing_ok=True)
            raise
    else:
        raw_path = dump_path
        if raw_path is None:
            content_type = request.headers.get("content-type", "")
            if "application/json" in content_type:
                body = await request.json()
                parsed = DumpIngestRequest.model_validate(body)
                raw_path = parsed.dump_path

        if not raw_path:
            resolved_path = cfg.resolve_effective_dump_path()
        else:
            resolved_path = cfg.validate_dump_path(raw_path)

    if not resolved_path.is_file():
        raise NotFoundError(
            "GCD SQLite dump file does not exist.",
            code="DUMP_NOT_FOUND",
        )

    app.state.dump_job_state["job_status"] = "ingesting"
    app.state.dump_job_state["progress_pct"] = 20
    app.state.dump_job_state["message"] = "Inspecting schema and building FTS5 index..."

    inspect_dump = _load_symbol("backend.gcd_db", "inspect_dump_schema")
    build_fts = _load_symbol("backend.gcd_db", "build_fts_sidecar")

    schema_report = inspect_dump(resolved_path)
    fts_result = build_fts(resolved_path, cfg.workbench_db_path)

    now_iso = datetime.now(timezone.utc).isoformat()
    warnings = _extract_schema_warnings(schema_report)
    app.state.dump_job_state.update(
        {
            "active_dump_path": str(resolved_path),
            "fts_ready": True,
            "job_status": "auditing",
            "progress_pct": 50,
            "message": "FTS5 sidecar built; background audit queued.",
            "schema_warnings": warnings,
            "last_updated": now_iso,
            "last_error": None,
        }
    )
    background_tasks.add_task(
        _run_background_audit, resolved_path, cfg.workbench_db_path
    )
    try:
        reconcile_fn = _load_symbol(
            "backend.benchmarks", "reconcile_benchmarks_with_dump"
        )
        reconcile_fn(cfg.workbench_db_path, resolved_path)
    except Exception:
        pass

    return {
        "dump_loaded": True,
        "dump_filename": resolved_path.name,
        "fts_ready": True,
        "job_status": app.state.dump_job_state["job_status"],
        "progress_pct": app.state.dump_job_state["progress_pct"],
        "message": app.state.dump_job_state["message"],
        "schema_warnings": warnings,
        "last_updated": now_iso,
        "schema_report": schema_report,
        "fts_sidecar": fts_result,
    }


def _run_full_dump_pipeline(dump_path: Path, workbench_db_path: Path) -> None:
    job_state = app.state.dump_job_state
    job_state["job_status"] = "ingesting"
    job_state["progress_pct"] = 20
    job_state["message"] = f"Building FTS5 sidecar for {dump_path.name}..."
    job_state["last_error"] = None
    job_state["last_updated"] = datetime.now(timezone.utc).isoformat()
    try:
        build_fts = _load_symbol("backend.gcd_db", "build_fts_sidecar")
        build_fts(dump_path, workbench_db_path)
        job_state["fts_ready"] = True
        job_state["job_status"] = "auditing"
        job_state["progress_pct"] = 60
        job_state["message"] = "Running completeness & gap audit..."
        run_audit = _load_symbol("backend.auditor", "run_audit_snapshot")
        run_audit(dump_path, workbench_db_path)
        try:
            reconcile_fn = _load_symbol(
                "backend.benchmarks", "reconcile_benchmarks_with_dump"
            )
            reconcile_fn(workbench_db_path, dump_path)
        except Exception:
            pass
        job_state["job_status"] = "completed"
        job_state["progress_pct"] = 100
        job_state["message"] = f"Auto-ingested {dump_path.name} and updated analytics."
    except Exception as exc:  # pragma: no cover - defensive background guard
        job_state["job_status"] = "failed"
        job_state["progress_pct"] = 0
        job_state["last_error"] = type(exc).__name__
        job_state["message"] = f"Auto-ingest failed ({type(exc).__name__})."
    finally:
        job_state["last_updated"] = datetime.now(timezone.utc).isoformat()


def _trigger_background_dump_pipeline(
    dump_path: Path, workbench_db_path: Path
) -> None:
    job_state = app.state.dump_job_state
    if job_state.get("job_status") in {"ingesting", "auditing", "running"}:
        return
    job_state["job_status"] = "running"
    worker = threading.Thread(
        target=_run_full_dump_pipeline,
        args=(dump_path, workbench_db_path),
        daemon=True,
    )
    worker.start()


def _build_dump_status_payload(
    cfg: Settings, *, force_reconcile: bool = False
) -> dict[str, Any]:
    dump_path = _active_dump_path(cfg)
    job_state = app.state.dump_job_state

    scan_warnings: list[str] = []
    try:
        scan_res = scan_watch_dir_for_dumps(
            cfg.gcd_dump_watch_dir,
            current_dump_path=dump_path if dump_path.is_file() else None,
        )
        scan_warnings = list(scan_res.get("warnings", []))
        newest_db = scan_res.get("newest_db")
        if scan_res.get("changed") and isinstance(newest_db, Path) and newest_db.is_file():
            dump_path = newest_db
            job_state["active_dump_path"] = str(dump_path)
            job_state["last_updated"] = datetime.now(timezone.utc).isoformat()
            try:
                reconcile_fn = _load_symbol(
                    "backend.benchmarks", "reconcile_benchmarks_with_dump"
                )
                reconcile_fn(cfg.workbench_db_path, dump_path)
            except Exception:
                pass
            _trigger_background_dump_pipeline(dump_path, cfg.workbench_db_path)
        elif force_reconcile and dump_path.is_file():
            try:
                reconcile_fn = _load_symbol(
                    "backend.benchmarks", "reconcile_benchmarks_with_dump"
                )
                reconcile_fn(cfg.workbench_db_path, dump_path)
            except Exception:
                pass
    except Exception:
        pass

    dump_loaded = dump_path.is_file()
    freshness = compute_dump_freshness(dump_path if dump_loaded else None)

    schema_report: Any = None
    warnings: list[str] = list(job_state.get("schema_warnings", []))
    if dump_loaded:
        try:
            inspect_dump = _load_symbol("backend.gcd_db", "inspect_dump_schema")
            schema_report = inspect_dump(dump_path)
            warnings = _extract_schema_warnings(schema_report)
        except ServiceUnavailableError:
            schema_report = {"available": False}
    warnings = [*warnings, *scan_warnings]

    return {
        "dump_loaded": dump_loaded,
        "dump_filename": dump_path.name if dump_loaded else None,
        "fts_ready": bool(job_state.get("fts_ready", False)),
        "job_status": job_state.get("job_status", "idle"),
        "progress_pct": int(job_state.get("progress_pct", 100 if dump_loaded else 0)),
        "message": str(
            job_state.get(
                "message",
                "GCD dump mounted." if dump_loaded else "No GCD dump loaded yet.",
            )
        ),
        "schema_warnings": warnings,
        "last_updated": job_state.get("last_updated"),
        "last_error": job_state.get("last_error"),
        "schema_report": schema_report,
        **freshness,
    }


@router.get("/api/dumps/status")
def dump_status() -> dict[str, Any]:
    """Return current dump metadata, schema compatibility report, and background job progress."""
    return _build_dump_status_payload(_active_settings(), force_reconcile=False)


@router.post(
    "/api/dumps/scan",
    dependencies=[Depends(_require_admin_if_configured)],
)
def scan_dumps() -> dict[str, Any]:
    """Scan watch directory for new .zip/.db dumps, auto-extract, and reconcile."""
    return _build_dump_status_payload(_active_settings(), force_reconcile=True)


# ---------------------------------------------------------------------------
# Completeness & High-Value Gap Analytics
# ---------------------------------------------------------------------------


@router.get("/api/audit/latest", response_model=AuditSnapshotSummary)
def audit_latest() -> AuditSnapshotSummary:
    cfg = _active_settings()
    get_latest = _load_symbol("backend.auditor", "get_latest_snapshot")
    snapshot = get_latest(cfg.workbench_db_path)
    if snapshot is None:
        raise NotFoundError(
            "No audit snapshot has been generated yet.",
            code="AUDIT_NOT_FOUND",
        )
    return snapshot


@router.get("/api/audit/history", response_model=list[AuditSnapshotHistoryPoint])
def audit_history() -> list[AuditSnapshotHistoryPoint]:
    cfg = _active_settings()
    get_history = _load_symbol("backend.auditor", "get_snapshot_history")
    return get_history(cfg.workbench_db_path)


_ALLOWED_AUDIT_MODES = frozenset({"all", "backlog", "precision"})


@router.get("/api/audit/targets", response_model=list[ImpactTarget])
def audit_targets(
    publisher: Annotated[str | None, Query()] = None,
    decade: Annotated[str | None, Query()] = None,
    country: Annotated[str | None, Query()] = None,
    category: Annotated[str | None, Query()] = None,
    effort: Annotated[str | None, Query()] = None,
    mode: Annotated[str | None, Query()] = None,
    collection_id: Annotated[str | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[ImpactTarget]:
    cfg = _active_settings()
    normalized_mode: str | None = None
    if mode is not None and mode.strip():
        normalized_mode = mode.strip().lower()
        if normalized_mode not in _ALLOWED_AUDIT_MODES:
            raise BadRequestError(
                f"Invalid mode '{mode}'. Allowed values: all, backlog, precision.",
                code="INVALID_AUDIT_MODE",
            )

    query_targets = _load_symbol("backend.auditor", "query_impact_targets")
    kwargs: dict[str, Any] = {
        "publisher": publisher or None,
        "decade": decade or None,
        "category": category or None,
        "effort": effort or None,
        "limit": limit,
        "offset": offset,
    }
    sig = inspect.signature(query_targets)
    accepts_var_kw = any(
        p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
    )
    if "mode" in sig.parameters or accepts_var_kw:
        kwargs["mode"] = normalized_mode
    if "country" in sig.parameters or accepts_var_kw:
        kwargs["country"] = country or None
    if "collection_id" in sig.parameters or accepts_var_kw:
        kwargs["collection_id"] = collection_id or None

    return query_targets(cfg.workbench_db_path, **kwargs)


@router.post(
    "/api/audit/targets/{gcd_issue_id}/forum-request",
    response_model=ForumVerificationRequest,
)
def audit_forum_request(gcd_issue_id: int) -> ForumVerificationRequest:
    cfg = _active_settings()
    dump_path = _active_dump_path(cfg)
    generate_request = _load_symbol(
        "backend.auditor", "generate_forum_verification_request"
    )
    return generate_request(dump_path, gcd_issue_id, cfg.workbench_db_path)


# ---------------------------------------------------------------------------
# GCD Offline Search & Prefill
# ---------------------------------------------------------------------------


@router.get("/api/gcd/search", response_model=list[GcdSearchResult])
def gcd_search(
    q: Annotated[str, Query()] = "",
    entity_type: Annotated[str | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> list[GcdSearchResult]:
    cfg = _active_settings()
    search_fn = _load_symbol("backend.gcd_db", "search_gcd")
    return search_fn(
        query=q,
        workbench_db_path=cfg.workbench_db_path,
        entity_type=entity_type or None,
        limit=limit,
    )


@router.get("/api/gcd/issues/{gcd_issue_id}/draft", response_model=IssueDraft)
def gcd_issue_draft(gcd_issue_id: int) -> IssueDraft:
    cfg = _active_settings()
    dump_path = _active_dump_path(cfg)
    load_draft = _load_symbol("backend.gcd_db", "load_issue_draft")
    draft = load_draft(dump_path, gcd_issue_id)
    if draft is None:
        raise NotFoundError(
            f"GCD issue {gcd_issue_id} was not found.",
            code="ISSUE_NOT_FOUND",
        )
    return draft


@router.get(
    "/api/gcd/issues/{gcd_issue_id}/clone-previous",
    response_model=IssueDraft,
)
def gcd_clone_previous(gcd_issue_id: int) -> IssueDraft:
    cfg = _active_settings()
    dump_path = _active_dump_path(cfg)
    clone_fn = _load_symbol("backend.gcd_db", "clone_previous_issue_draft")
    draft = clone_fn(dump_path, gcd_issue_id)
    if draft is None:
        raise NotFoundError(
            f"No previous issue found to clone for GCD issue {gcd_issue_id}.",
            code="PREVIOUS_ISSUE_NOT_FOUND",
        )
    return draft


# ---------------------------------------------------------------------------
# Rule Coach & Validation
# ---------------------------------------------------------------------------


@router.post("/api/validate", response_model=ValidationReport)
def validate_draft(draft: IssueDraft) -> ValidationReport:
    validate_fn = _load_symbol("backend.validator", "validate_issue_draft")
    return validate_fn(draft)


# ---------------------------------------------------------------------------
# Pluggable OCR / Barcode / VLM Extraction
# ---------------------------------------------------------------------------


def _build_extractor_config(
    cfg: Settings,
    *,
    provider_override: ExtractorProvider | None = None,
    gemini_api_key_override: str | None = None,
) -> Any:
    """Build ExtractorConfig directly from Settings (and optional per-request BYOK key)."""
    try:
        security_mod = importlib.import_module("backend.extractor.security")
    except ImportError:
        return None
    extractor_cfg_cls = getattr(security_mod, "ExtractorConfig", None)
    if extractor_cfg_cls is None:
        return None

    selected_provider = provider_override or ExtractorProvider(cfg.extractor_provider)
    byok_key = (gemini_api_key_override or "").strip()
    return extractor_cfg_cls(
        provider=selected_provider,
        ollama_base_url=cfg.ollama_base_url,
        ollama_vision_model=cfg.ollama_vision_model,
        gemini_api_key=byok_key or cfg.gemini_api_key,
        gemini_model=cfg.gemini_model,
    )


@router.get("/api/extract/status", response_model=ExtractorStatus)
def extract_status() -> ExtractorStatus:
    cfg = _active_settings()
    status_fn = _load_symbol("backend.extractor", "get_extractor_status")
    extractor_cfg = _build_extractor_config(cfg)
    return status_fn(config=extractor_cfg)


def _seed_base_draft_from_previous(
    base_draft: IssueDraft, prev_draft: IssueDraft
) -> IssueDraft:
    """Seed only blank recurring fields from prev_draft onto base_draft."""
    updates: dict[str, Any] = {}
    for field_name in ("indicia_publisher", "brand", "indicia_frequency"):
        if not getattr(base_draft, field_name) and getattr(prev_draft, field_name):
            updates[field_name] = getattr(prev_draft, field_name)
    if not base_draft.no_volume and not base_draft.volume and prev_draft.volume:
        updates["volume"] = prev_draft.volume
    if not base_draft.no_editing and not base_draft.editing and prev_draft.editing:
        updates["editing"] = prev_draft.editing

    has_comic_story = any(
        seq.story_type == StoryType.COMIC_STORY for seq in base_draft.sequences
    )
    if not has_comic_story:
        prev_story = next(
            (
                seq
                for seq in prev_draft.sequences
                if seq.story_type == StoryType.COMIC_STORY
                and (seq.feature or seq.genre)
            ),
            None,
        )
        if prev_story is not None:
            next_seq = (
                max((s.sequence_number for s in base_draft.sequences), default=0) + 1
            )
            updates["sequences"] = [
                *base_draft.sequences,
                SequenceDraft(
                    sequence_number=next_seq,
                    story_type=StoryType.COMIC_STORY,
                    feature=prev_story.feature,
                    genre=prev_story.genre,
                ),
            ]

    return base_draft.model_copy(update=updates) if updates else base_draft


@router.post("/api/extract", response_model=ExtractionResult)
async def extract_draft(
    images: list[UploadFile] = File(...),
    gcd_issue_id: int | None = Form(default=None),
    provider: ExtractorProvider | None = Form(default=None),
    image_labels: list[str] | None = Form(default=None),
    seed_from_previous: bool = Form(default=False),
    x_gemini_api_key: Annotated[str | None, Header(alias="X-Gemini-Api-Key")] = None,
) -> ExtractionResult:
    cfg = _active_settings()
    extract_fn = _load_symbol("backend.extractor", "extract_from_images")

    if not images:
        raise BadRequestError("At least one image file is required.", code="NO_IMAGES")
    if len(images) > _MAX_EXTRACT_IMAGES:
        raise BadRequestError(
            f"Too many images uploaded (maximum {_MAX_EXTRACT_IMAGES}).",
            code="TOO_MANY_IMAGES",
        )

    selected_provider = provider or ExtractorProvider(cfg.extractor_provider)
    image_tuples: list[tuple[str, bytes]] = []
    for idx, upload in enumerate(images):
        filename = upload.filename or f"image_{idx}.jpg"
        data = await upload.read(_MAX_EXTRACT_IMAGE_BYTES + 1)
        if len(data) > _MAX_EXTRACT_IMAGE_BYTES:
            raise WorkbenchError(
                status_code=413,
                code="PAYLOAD_TOO_LARGE",
                message="Uploaded image exceeds the 15 MiB limit.",
            )
        image_tuples.append((filename, data))

    dump_path = _active_dump_path(cfg)
    has_dump = dump_path.is_file()
    base_draft: IssueDraft | None = None
    if gcd_issue_id is not None:
        if has_dump:
            try:
                load_draft = _load_symbol("backend.gcd_db", "load_issue_draft")
                base_draft = load_draft(dump_path, gcd_issue_id)
            except ServiceUnavailableError:
                base_draft = IssueDraft(gcd_issue_id=gcd_issue_id)
        if base_draft is None:
            base_draft = IssueDraft(gcd_issue_id=gcd_issue_id)

        if seed_from_previous and has_dump:
            try:
                clone_fn = _load_symbol("backend.gcd_db", "clone_previous_issue_draft")
                prev_draft = clone_fn(dump_path, gcd_issue_id)
                if prev_draft is not None:
                    base_draft = _seed_base_draft_from_previous(base_draft, prev_draft)
            except Exception:
                pass

    byok_key = (
        x_gemini_api_key.strip()
        if x_gemini_api_key and x_gemini_api_key.strip()
        else None
    )
    extractor_cfg = _build_extractor_config(
        cfg,
        provider_override=selected_provider,
        gemini_api_key_override=byok_key,
    )

    kwargs: dict[str, Any] = {
        "provider": selected_provider,
        "base_draft": base_draft,
        "config": extractor_cfg,
    }
    sig = inspect.signature(extract_fn)
    accepts_var_kw = any(
        p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
    )
    if "api_key_override" in sig.parameters or accepts_var_kw:
        kwargs["api_key_override"] = byok_key
    if "image_labels" in sig.parameters or accepts_var_kw:
        kwargs["image_labels"] = image_labels
    if "gcd_dump_path" in sig.parameters or accepts_var_kw:
        kwargs["gcd_dump_path"] = dump_path if has_dump else None

    return extract_fn(image_tuples, **kwargs)


# ---------------------------------------------------------------------------
# TSV Import / Export
# ---------------------------------------------------------------------------


@router.post("/api/export/tsv", response_model=TsvExportBundle)
def export_tsv(draft: IssueDraft) -> TsvExportBundle:
    export_fn = _load_symbol("backend.exporter", "export_issue_tsv_bundle")
    return export_fn(draft)


@router.post("/api/import/tsv", response_model=IssueDraft)
async def import_tsv(
    issue_tsv: UploadFile = File(...),
    sequences_tsv: UploadFile | None = File(default=None),
) -> IssueDraft:
    import_fn = _load_symbol("backend.exporter", "import_tsv_to_draft")
    issue_raw = await issue_tsv.read(_MAX_TSV_BYTES + 1)
    if len(issue_raw) > _MAX_TSV_BYTES:
        raise WorkbenchError(
            status_code=413,
            code="PAYLOAD_TOO_LARGE",
            message="Uploaded issue TSV exceeds the 5 MiB limit.",
        )
    issue_text = issue_raw.decode("utf-8")
    sequences_text: str | None = None
    if sequences_tsv is not None:
        seq_raw = await sequences_tsv.read(_MAX_TSV_BYTES + 1)
        if len(seq_raw) > _MAX_TSV_BYTES:
            raise WorkbenchError(
                status_code=413,
                code="PAYLOAD_TOO_LARGE",
                message="Uploaded sequences TSV exceeds the 5 MiB limit.",
            )
        sequences_text = seq_raw.decode("utf-8")
    return import_fn(issue_text, sequences_text)


_MAX_STRUCTURED_BYTES = 5 * 1024 * 1024
_ALLOWED_STRUCTURED_EXTENSIONS = frozenset({".json", ".yaml", ".yml"})


@router.post("/api/export/structured", response_model=StructuredExportBundle)
def export_structured(
    draft: IssueDraft,
    format: Annotated[Literal["json", "yaml"], Query()] = "json",
) -> StructuredExportBundle:
    export_fn = _load_symbol("backend.exporter", "export_issue_structured_bundle")
    return export_fn(draft, fmt=format)


@router.post("/api/import/structured", response_model=IssueDraft)
async def import_structured(
    file: UploadFile = File(...),
) -> IssueDraft:
    safe_name = Path(file.filename or "").name
    ext = Path(safe_name).suffix.lower()
    if not safe_name or ext not in _ALLOWED_STRUCTURED_EXTENSIONS:
        raise BadRequestError(
            "Unsupported structured file format. Allowed extensions: .json, .yaml, .yml.",
            code="UNSUPPORTED_FORMAT",
        )
    raw = await file.read(_MAX_STRUCTURED_BYTES + 1)
    if len(raw) > _MAX_STRUCTURED_BYTES:
        raise WorkbenchError(
            status_code=413,
            code="PAYLOAD_TOO_LARGE",
            message="Structured import file exceeds the 5 MiB upload limit.",
        )
    fmt: Literal["json", "yaml"] = "json" if ext == ".json" else "yaml"
    import_fn = _load_symbol("backend.exporter", "import_structured_to_draft")
    return import_fn(raw, fmt=fmt)


# ---------------------------------------------------------------------------
# Saved Drafts Persistence
# ---------------------------------------------------------------------------


def _call_drafts(fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
    """Invoke a backend.drafts function, mapping domain exceptions to HTTP errors."""
    try:
        return fn(*args, **kwargs)
    except WorkbenchError:
        raise
    except Exception as exc:
        name = type(exc).__name__
        if name == "DraftNotFoundError":
            raise NotFoundError(
                str(exc) or "Saved draft was not found.",
                code="DRAFT_NOT_FOUND",
            ) from exc
        if name == "DraftError":
            raise BadRequestError(
                str(exc) or "Draft operation failed.",
                code="DRAFT_ERROR",
            ) from exc
        raise


@router.get("/api/drafts", response_model=list[SavedDraftSummary])
def get_drafts(
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[SavedDraftSummary]:
    cfg = _active_settings()
    list_fn = _load_symbol("backend.drafts", "list_drafts")
    return _call_drafts(list_fn, cfg.workbench_db_path, limit=limit, offset=offset)


@router.post("/api/drafts", response_model=IssueDraft)
def create_or_save_draft(draft: IssueDraft) -> IssueDraft:
    cfg = _active_settings()
    save_fn = _load_symbol("backend.drafts", "save_draft")
    return _call_drafts(save_fn, cfg.workbench_db_path, draft)


@router.get("/api/drafts/{draft_id}", response_model=IssueDraft)
def get_saved_draft(draft_id: str) -> IssueDraft:
    cfg = _active_settings()
    get_fn = _load_symbol("backend.drafts", "get_draft")
    return _call_drafts(get_fn, cfg.workbench_db_path, draft_id)


@router.put("/api/drafts/{draft_id}", response_model=IssueDraft)
def update_saved_draft(draft_id: str, draft: IssueDraft) -> IssueDraft:
    cfg = _active_settings()
    save_fn = _load_symbol("backend.drafts", "save_draft")
    return _call_drafts(save_fn, cfg.workbench_db_path, draft, draft_id=draft_id)


@router.delete(
    "/api/drafts/{draft_id}",
    dependencies=[Depends(_require_admin_if_configured)],
)
def delete_saved_draft(draft_id: str) -> dict[str, object]:
    cfg = _active_settings()
    delete_fn = _load_symbol("backend.drafts", "delete_draft")
    _call_drafts(delete_fn, cfg.workbench_db_path, draft_id)
    return {"deleted": True, "draft_id": draft_id}


# ---------------------------------------------------------------------------
# User Collection Ingestion & Parity Cross-Referencing
# ---------------------------------------------------------------------------

_MAX_COLLECTION_BYTES = 50 * 1024 * 1024
_ALLOWED_COLLECTION_EXTENSIONS = frozenset({".csv", ".tsv", ".xml", ".txt"})


def _call_collection(fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
    """Invoke a backend.collection function, mapping domain exceptions to HTTP errors."""
    try:
        return fn(*args, **kwargs)
    except WorkbenchError:
        raise
    except Exception as exc:
        name = type(exc).__name__
        if name == "CollectionTooLargeError":
            raise WorkbenchError(
                status_code=413,
                code="COLLECTION_TOO_LARGE",
                message=str(exc) or "Collection file exceeds maximum size.",
            ) from exc
        if name == "CollectionNotFoundError":
            raise NotFoundError(
                str(exc) or "Collection was not found.",
                code="COLLECTION_NOT_FOUND",
            ) from exc
        if name == "UnsupportedFormatError":
            raise BadRequestError(
                str(exc) or "Unsupported collection format.",
                code="UNSUPPORTED_FORMAT",
            ) from exc
        if name == "CollectionParseError":
            raise BadRequestError(
                str(exc) or "Collection file could not be parsed.",
                code="COLLECTION_PARSE_ERROR",
            ) from exc
        if name == "CollectionError":
            raise BadRequestError(
                str(exc) or "Collection processing failed.",
                code="COLLECTION_ERROR",
            ) from exc
        raise


async def _validate_and_read_collection_upload(
    file: UploadFile,
    cfg: Settings,
) -> tuple[str, bytes, Path]:
    """Validate extension, loaded GCD dump, and 50 MB bounded payload for collection uploads."""
    safe_name = Path(file.filename or "").name
    ext = Path(safe_name).suffix.lower()
    if not safe_name or ext not in _ALLOWED_COLLECTION_EXTENSIONS:
        raise BadRequestError(
            "Unsupported collection format. Allowed extensions: .csv, .tsv, .xml, .txt.",
            code="UNSUPPORTED_FORMAT",
        )

    dump_path = _active_dump_path(cfg)
    if not dump_path.is_file():
        raise ServiceUnavailableError(
            "No GCD SQLite dump is loaded.",
            code="DUMP_NOT_LOADED",
        )

    # Read bounded payload to avoid buffering oversized files in memory
    content = await file.read(_MAX_COLLECTION_BYTES + 1)
    if len(content) > _MAX_COLLECTION_BYTES:
        raise WorkbenchError(
            status_code=413,
            code="COLLECTION_TOO_LARGE",
            message="Collection file exceeds the 50 MB upload limit.",
        )
    return safe_name, content, dump_path


@router.post("/api/collections/import", response_model=CollectionSummary)
async def import_collection(
    file: UploadFile = File(...),
    name: Annotated[str | None, Form()] = None,
    ephemeral: Annotated[bool, Form()] = False,
) -> CollectionSummary:
    cfg = _active_settings()
    safe_name, content, dump_path = await _validate_and_read_collection_upload(
        file, cfg
    )
    import_fn = _load_symbol("backend.collection", "import_collection_bytes")
    return _call_collection(
        import_fn,
        content,
        safe_name,
        dump_path,
        cfg.workbench_db_path,
        name=name or None,
        ephemeral=ephemeral,
    )


@router.post("/api/collections/{collection_id}/sync", response_model=CollectionSyncResult)
async def sync_collection(
    collection_id: str,
    file: UploadFile = File(...),
) -> CollectionSyncResult:
    cfg = _active_settings()
    safe_name, content, dump_path = await _validate_and_read_collection_upload(
        file, cfg
    )
    sync_fn = _load_symbol("backend.collection", "sync_collection_bytes")
    return _call_collection(
        sync_fn,
        content,
        safe_name,
        dump_path,
        cfg.workbench_db_path,
        collection_id,
    )


@router.get("/api/collections", response_model=list[CollectionSummary])
def get_collections() -> list[CollectionSummary]:
    cfg = _active_settings()
    list_fn = _load_symbol("backend.collection", "list_collections")
    return _call_collection(list_fn, cfg.workbench_db_path)


@router.get("/api/collections/{collection_id}", response_model=CollectionSummary)
def get_collection(collection_id: str) -> CollectionSummary:
    cfg = _active_settings()
    get_fn = _load_symbol("backend.collection", "get_collection_summary")
    return _call_collection(get_fn, cfg.workbench_db_path, collection_id)


@router.get("/api/collections/{collection_id}/items", response_model=CollectionItemsPage)
def get_collection_items(
    collection_id: str,
    match_status: Annotated[str | None, Query()] = None,
    priority_mode: Annotated[str | None, Query()] = None,
    effort: Annotated[str | None, Query()] = None,
    discrepancy_field: Annotated[str | None, Query()] = None,
    publisher: Annotated[str | None, Query()] = None,
    barcode_ready: Annotated[bool | None, Query()] = None,
    q: Annotated[str | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> CollectionItemsPage:
    cfg = _active_settings()
    query_fn = _load_symbol("backend.collection", "query_collection_items")
    kwargs: dict[str, Any] = {
        "match_status": match_status or None,
        "priority_mode": priority_mode or None,
        "effort": effort or None,
        "discrepancy_field": discrepancy_field or None,
        "publisher": publisher or None,
        "q": q or None,
        "limit": limit,
        "offset": offset,
    }
    sig = inspect.signature(query_fn)
    if "barcode_ready" in sig.parameters or any(
        p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
    ):
        kwargs["barcode_ready"] = barcode_ready

    return _call_collection(
        query_fn,
        cfg.workbench_db_path,
        collection_id,
        **kwargs,
    )


@router.post(
    "/api/collections/{collection_id}/items/{item_id}/confirm",
    response_model=CollectionItemRecord,
)
def confirm_collection_item(
    collection_id: str,
    item_id: str,
    payload: CollectionConfirmMatchRequest,
) -> CollectionItemRecord:
    cfg = _active_settings()
    dump_path = _active_dump_path(cfg)
    if not dump_path.is_file():
        raise ServiceUnavailableError(
            "No GCD SQLite dump is loaded.",
            code="DUMP_NOT_LOADED",
        )
    confirm_fn = _load_symbol("backend.collection", "confirm_collection_item_match")
    return _call_collection(
        confirm_fn,
        cfg.workbench_db_path,
        dump_path,
        collection_id,
        item_id,
        payload.gcd_issue_id,
    )


@router.post(
    "/api/collections/{collection_id}/series/confirm",
    response_model=CollectionConfirmSeriesResponse,
)
def confirm_collection_series(
    collection_id: str,
    payload: CollectionConfirmSeriesRequest,
) -> CollectionConfirmSeriesResponse:
    cfg = _active_settings()
    confirm_series_fn = _load_symbol("backend.collection", "confirm_series_matches")
    return _call_collection(
        confirm_series_fn,
        cfg.workbench_db_path,
        collection_id,
        payload.series_raw,
    )


@router.get("/api/collections/{collection_id}/export")
def export_collection(
    collection_id: str,
    format: Annotated[str, Query()] = "csv",
    only_actionable: Annotated[bool, Query()] = True,
) -> Response:
    cfg = _active_settings()
    fmt = format.strip().lower()
    if fmt not in {"csv", "json"}:
        raise BadRequestError(
            "Invalid export format. Allowed values: csv, json.",
            code="INVALID_EXPORT_FORMAT",
        )
    export_fn = _load_symbol("backend.collection", "export_collection_action_plan")
    filename, media_type, content = _call_collection(
        export_fn,
        cfg.workbench_db_path,
        collection_id,
        fmt=fmt,
        only_actionable=only_actionable,
    )
    safe_filename = Path(filename).name.replace('"', "")
    return Response(
        content=content,
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="{safe_filename}"'},
    )


@router.delete(
    "/api/collections/{collection_id}",
    dependencies=[Depends(_require_admin_if_configured)],
)
def delete_collection_route(collection_id: str) -> dict[str, object]:
    cfg = _active_settings()
    delete_fn = _load_symbol("backend.collection", "delete_collection")
    deleted = _call_collection(delete_fn, cfg.workbench_db_path, collection_id)
    if not deleted:
        raise NotFoundError(
            f"Collection '{collection_id}' was not found.",
            code="COLLECTION_NOT_FOUND",
        )
    return {"deleted": True, "collection_id": collection_id}


# ---------------------------------------------------------------------------
# Creator Auto-Linking Preview
# ---------------------------------------------------------------------------


@router.post("/api/creators/preview", response_model=CreatorLinkPreviewResponse)
def preview_creators(draft: IssueDraft) -> CreatorLinkPreviewResponse:
    cfg = _active_settings()
    dump_path = _active_dump_path(cfg)
    if not dump_path.is_file():
        return CreatorLinkPreviewResponse(dump_loaded=False)
    preview_fn = _load_symbol("backend.gcd_db", "preview_creator_links")
    return preview_fn(dump_path, draft)


# ---------------------------------------------------------------------------
# Session Benchmark Logger
# ---------------------------------------------------------------------------


@router.get("/api/benchmarks", response_model=BenchmarkSummary)
def get_benchmarks(
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> BenchmarkSummary:
    cfg = _active_settings()
    list_fn = _load_symbol("backend.benchmarks", "list_benchmarks")
    return list_fn(cfg.workbench_db_path, limit=limit)


@router.post("/api/benchmarks", response_model=BenchmarkEntry)
def post_benchmark(payload: BenchmarkCreateRequest) -> BenchmarkEntry:
    cfg = _active_settings()
    create_fn = _load_symbol("backend.benchmarks", "create_benchmark")
    return create_fn(cfg.workbench_db_path, payload)


@router.patch("/api/benchmarks/{benchmark_id}", response_model=BenchmarkEntry)
def patch_benchmark(
    benchmark_id: str,
    payload: BenchmarkUpdateRequest,
) -> BenchmarkEntry:
    cfg = _active_settings()
    update_fn = _load_symbol("backend.benchmarks", "update_benchmark")
    updated = update_fn(cfg.workbench_db_path, benchmark_id, payload)
    if updated is None:
        raise NotFoundError(
            f"Benchmark '{benchmark_id}' was not found.",
            code="BENCHMARK_NOT_FOUND",
        )
    return updated


@router.delete(
    "/api/benchmarks/{benchmark_id}",
    dependencies=[Depends(_require_admin_if_configured)],
)
def delete_benchmark_route(benchmark_id: str) -> dict[str, object]:
    cfg = _active_settings()
    delete_fn = _load_symbol("backend.benchmarks", "delete_benchmark")
    deleted = delete_fn(cfg.workbench_db_path, benchmark_id)
    if not deleted:
        raise NotFoundError(
            f"Benchmark '{benchmark_id}' was not found.",
            code="BENCHMARK_NOT_FOUND",
        )
    return {"deleted": True, "benchmark_id": benchmark_id}


@router.post(
    "/api/benchmarks/sync/email",
    response_model=GcdEmailSyncResult,
    dependencies=[Depends(_require_admin_if_configured)],
)
def sync_benchmark_email(payload: GcdEmailSyncRequest) -> GcdEmailSyncResult:
    cfg = _active_settings()
    dump_path = _active_dump_path(cfg)
    sync_fn = _load_symbol("backend.benchmarks", "sync_gcd_email_notification")
    return sync_fn(
        cfg.workbench_db_path,
        payload,
        gcd_dump_path=dump_path if dump_path.is_file() else None,
    )


@router.post(
    "/api/benchmarks/reconcile-dump",
    response_model=DumpReconcileResult,
    dependencies=[Depends(_require_admin_if_configured)],
)
def reconcile_benchmarks_dump() -> DumpReconcileResult:
    cfg = _active_settings()
    dump_path = _active_dump_path(cfg)
    if not dump_path.is_file():
        return DumpReconcileResult(message="No GCD SQLite dump is loaded.")
    reconcile_fn = _load_symbol(
        "backend.benchmarks", "reconcile_benchmarks_with_dump"
    )
    return reconcile_fn(cfg.workbench_db_path, dump_path)


# ---------------------------------------------------------------------------
# Phase 2: National Legal-Deposit Harvesters
# ---------------------------------------------------------------------------


def _filter_kwargs_for_callable(
    fn: Callable[..., Any], candidate_kwargs: dict[str, Any]
) -> dict[str, Any]:
    sig = inspect.signature(fn)
    accepts_var_kw = any(
        p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
    )
    if accepts_var_kw:
        return candidate_kwargs
    return {k: v for k, v in candidate_kwargs.items() if k in sig.parameters}


@router.post("/api/harvesters/run", response_model=HarvestRunResult)
def run_legal_deposit_harvester(payload: HarvestRequest) -> HarvestRunResult:
    cfg = _active_settings()
    dump_path = _active_dump_path(cfg)
    run_fn = _load_symbol("backend.harvesters", "run_harvester")
    kwargs = _filter_kwargs_for_callable(
        run_fn,
        {
            "dump_path": dump_path if dump_path.is_file() else None,
            "workbench_db_path": cfg.workbench_db_path,
            "api_key": cfg.gemini_api_key,
            "model_name": cfg.gemini_model,
        },
    )
    try:
        return run_fn(payload, **kwargs)
    except WorkbenchError:
        raise
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise ServiceUnavailableError(
            "External legal-deposit catalog is temporarily unreachable.",
            code="HARVESTER_UNAVAILABLE",
        ) from exc
    except (ET.ParseError, ValueError) as exc:
        raise BadRequestError(
            "Invalid response received from legal-deposit catalog.",
            code="HARVESTER_PARSE_ERROR",
        ) from exc
    except Exception as exc:
        if type(exc).__name__ == "HarvesterError":
            if getattr(exc, "code", "") == "HARVESTER_NETWORK_ERROR":
                raise ServiceUnavailableError(
                    "External legal-deposit catalog is temporarily unreachable.",
                    code="HARVESTER_UNAVAILABLE",
                ) from exc
            raise BadRequestError(
                "Invalid response received from legal-deposit catalog.",
                code="HARVESTER_PARSE_ERROR",
            ) from exc
        raise


@router.post("/api/harvesters/to-draft", response_model=IssueDraft)
def harvested_to_draft(record: HarvestedComicRecord) -> IssueDraft:
    to_draft_fn = _load_symbol("backend.harvesters", "harvested_record_to_issue_draft")
    return to_draft_fn(record)


@router.get("/api/harvesters/cache/summary", response_model=HarvestCacheOverview)
def harvester_cache_summary() -> HarvestCacheOverview:
    cfg = _active_settings()
    overview_fn = _load_symbol("backend.harvesters", "get_cache_overview")
    return overview_fn(cfg.workbench_db_path)


@router.get("/api/harvesters/cache/browse", response_model=HarvestRunResult)
def harvester_cache_browse(
    source: Annotated[HarvesterSource, Query()],
    year: Annotated[int, Query(ge=1950, le=2030)] = 2025,
    page: Annotated[int, Query(ge=1, le=1000)] = 1,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
    query: Annotated[str, Query()] = "",
    only_missing: Annotated[bool, Query()] = False,
    translate_titles: Annotated[bool, Query()] = False,
) -> HarvestRunResult:
    cfg = _active_settings()
    browse_fn = _load_symbol("backend.harvesters", "browse_cached_harvest")
    kwargs = _filter_kwargs_for_callable(
        browse_fn,
        {
            "source": source,
            "year": year,
            "page": page,
            "limit": limit,
            "query": query,
            "only_missing": only_missing,
            "translate_titles": translate_titles,
            "api_key": cfg.gemini_api_key,
            "model_name": cfg.gemini_model,
        },
    )
    return browse_fn(cfg.workbench_db_path, **kwargs)


@router.post(
    "/api/harvesters/jobs/start",
    response_model=HarvestJobStatus,
    dependencies=[Depends(_require_admin_if_configured)],
)
def start_harvester_job(payload: HarvestJobRequest) -> HarvestJobStatus:
    cfg = _active_settings()
    dump_path = _active_dump_path(cfg)
    start_fn = _load_symbol("backend.harvesters", "start_harvest_job")
    kwargs = _filter_kwargs_for_callable(
        start_fn,
        {
            "workbench_db_path": cfg.workbench_db_path,
            "dump_path": dump_path if dump_path.is_file() else None,
        },
    )
    return start_fn(payload, **kwargs)


@router.get("/api/harvesters/jobs/{job_id}", response_model=HarvestJobStatus)
def get_harvester_job(job_id: str) -> HarvestJobStatus:
    cfg = _active_settings()
    status_fn = _load_symbol("backend.harvesters", "get_harvest_job")
    status = status_fn(cfg.workbench_db_path, job_id)
    if status is None:
        raise NotFoundError(
            f"Harvest job '{job_id}' was not found.",
            code="HARVEST_JOB_NOT_FOUND",
        )
    return status


@router.post(
    "/api/harvesters/jobs/{job_id}/cancel",
    response_model=HarvestJobStatus,
    dependencies=[Depends(_require_admin_if_configured)],
)
def cancel_harvester_job_route(job_id: str) -> HarvestJobStatus:
    cfg = _active_settings()
    cancel_fn = _load_symbol("backend.harvesters", "cancel_harvest_job")
    status = cancel_fn(cfg.workbench_db_path, job_id)
    if status is None:
        raise NotFoundError(
            f"Harvest job '{job_id}' was not found.",
            code="HARVEST_JOB_NOT_FOUND",
        )
    return status


@router.get("/api/harvesters/gap-report", response_model=GlobalGapReport)
def harvester_gap_report(
    year: Annotated[int | None, Query(ge=1950, le=2030)] = None,
    collection_id: Annotated[str | None, Query()] = None,
) -> GlobalGapReport:
    cfg = _active_settings()
    dump_path = _active_dump_path(cfg)
    report_fn = _load_symbol("backend.harvesters", "generate_global_gap_report")
    return report_fn(
        cfg.workbench_db_path,
        year=year,
        collection_id=collection_id or None,
        dump_path=dump_path if dump_path.is_file() else None,
    )


@router.get("/api/harvesters/gap-report/export")
def harvester_gap_report_export(
    format: Annotated[str, Query()] = "csv",
    year: Annotated[int | None, Query(ge=1950, le=2030)] = None,
    collection_id: Annotated[str | None, Query()] = None,
) -> Response:
    fmt = format.strip().lower()
    if fmt not in {"csv", "json", "markdown"}:
        raise BadRequestError(
            "Invalid export format. Allowed values: csv, json, markdown.",
            code="INVALID_EXPORT_FORMAT",
        )
    cfg = _active_settings()
    dump_path = _active_dump_path(cfg)
    export_fn = _load_symbol("backend.harvesters", "export_global_gap_report")
    filename, media_type, content = export_fn(
        cfg.workbench_db_path,
        fmt=fmt,
        year=year,
        collection_id=collection_id or None,
        dump_path=dump_path if dump_path.is_file() else None,
    )
    safe_filename = Path(filename).name.replace('"', "")
    return Response(
        content=content,
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="{safe_filename}"'},
    )


app = create_app()
