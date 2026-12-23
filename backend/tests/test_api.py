"""Unit & integration tests for core security, error handling, all 14 API endpoints, and backup scripts."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
import urllib.error
import zipfile
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any
from unittest.mock import patch

from fastapi import BackgroundTasks, Request

from backend.api import main as api_main
from backend.api.main import (
    SecurityHeadersMiddleware,
    app,
    audit_forum_request,
    audit_history,
    audit_latest,
    audit_targets,
    cancel_harvester_job_route,
    confirm_collection_item,
    confirm_collection_series,
    create_app,
    create_or_save_draft,
    delete_benchmark_route,
    delete_collection_route,
    delete_saved_draft,
    dump_status,
    export_collection,
    export_structured,
    export_tsv,
    extract_draft,
    extract_status,
    gcd_clone_previous,
    gcd_issue_draft,
    gcd_search,
    get_benchmarks,
    get_collection,
    get_collection_items,
    get_collections,
    get_drafts,
    get_harvester_job,
    get_saved_draft,
    harvester_cache_browse,
    harvester_cache_summary,
    harvester_gap_report,
    harvester_gap_report_export,
    harvested_to_draft,
    health,
    import_collection,
    import_structured,
    import_tsv,
    ingest_dump,
    patch_benchmark,
    post_benchmark,
    preview_creators,
    reconcile_benchmarks_dump,
    run_legal_deposit_harvester,
    scan_dumps,
    start_harvester_job,
    sync_benchmark_email,
    sync_collection,
    update_saved_draft,
    validate_draft,
)
from backend.auditor.engine import run_audit_snapshot
from backend.core.config import REDACTED_VALUE, Settings, resolve_safe_path
from backend.core.errors import (
    BadRequestError,
    NotFoundError,
    PathTraversalError,
    ServiceUnavailableError,
    WorkbenchError,
    map_domain_exception,
)
from backend.extractor.errors import ProviderAuthError, ProviderUnavailableError
from backend.gcd_db.exceptions import DumpNotFoundError
from backend.tests.fixtures.sample_gcd import build_sample_gcd_sqlite
from backend.validator.exceptions import ValidationEngineError
from shared.schemas.models import (
    BenchmarkCreateRequest,
    BenchmarkUpdateRequest,
    CollectionConfirmMatchRequest,
    CollectionConfirmSeriesRequest,
    CollectionConfirmSeriesResponse,
    CollectionItemRecord,
    CollectionItemsPage,
    CollectionSourceFormat,
    CollectionSummary,
    CollectionSyncResult,
    CreatorLinkCandidate,
    CreatorLinkPreviewResponse,
    CreatorLookupEntry,
    ExtractionResult,
    ExtractorProvider,
    ExtractorStatus,
    GcdEmailSyncRequest,
    GlobalGapReport,
    HarvestCacheEntrySummary,
    HarvestCacheOverview,
    HarvestedComicRecord,
    HarvestJobRequest,
    HarvestJobStatus,
    HarvestRequest,
    HarvestRunResult,
    IssueDraft,
    MatchStatus,
    MatchTier,
    SavedDraftSummary,
    SequenceDraft,
    StoryType,
    StructuredExportBundle,
    ValidationReport,
)


def _iter_all_routes(routes: Any, prefix: str = "") -> list[tuple[str, Any]]:
    """Recursively yield (full_path, route) across flat routes, Mounts, and _IncludedRouter wrappers."""
    collected: list[tuple[str, Any]] = []
    for route in routes:
        route_path = getattr(route, "path", "") or getattr(route, "prefix", "") or ""
        full_path = f"{prefix}{route_path}"
        nested = (
            getattr(route, "routes", None)
            or getattr(getattr(route, "router", None), "routes", None)
            or getattr(getattr(route, "app", None), "routes", None)
        )
        if nested:
            collected.extend(_iter_all_routes(nested, prefix=full_path))
        else:
            collected.append((full_path, route))
    return collected


def _run_coro(coro: Any) -> Any:
    """Drive a pure-Python coroutine without creating an asyncio event loop socketpair."""
    try:
        coro.send(None)
    except StopIteration as exc:
        return exc.value
    raise RuntimeError("Coroutine yielded unexpectedly")


class _FakeRequest:
    def __init__(self, headers: dict[str, str] | None = None, body: bytes = b"") -> None:
        self.headers = headers or {}
        self._body = body

    async def json(self) -> Any:
        return json.loads(self._body.decode("utf-8"))


class _FakeUploadFile:
    def __init__(self, filename: str, data: bytes) -> None:
        self.filename = filename
        self._data = data
        self._offset = 0

    async def read(self, size: int = -1) -> bytes:
        if size is None or size < 0:
            chunk = self._data[self._offset :]
            self._offset = len(self._data)
            return chunk
        chunk = self._data[self._offset : self._offset + size]
        self._offset += len(chunk)
        return chunk


class SettingsSecurityTests(unittest.TestCase):
    def test_secret_redaction_in_repr_str_and_safe_dict(self) -> None:
        secret = "AIza" + "SyDummySecretKeyValue1234567890"
        with tempfile.TemporaryDirectory() as tmpdir:
            env_file = Path(tmpdir) / ".env"
            env_file.write_text(
                f"GEMINI_API_KEY={secret}\nALLOWED_ORIGINS=https://gcd.example.com\n",
                encoding="utf-8",
            )
            with patch.dict(os.environ, {}, clear=False):
                os.environ.pop("GEMINI_API_KEY", None)
                settings = Settings.from_env(env_file=env_file)

        self.assertEqual(settings.gemini_api_key, secret)
        safe = settings.to_safe_dict()
        self.assertEqual(safe["gemini_api_key"], REDACTED_VALUE)
        self.assertNotIn(secret, repr(settings))
        self.assertNotIn(secret, str(settings))
        self.assertIn(REDACTED_VALUE, repr(settings))
        self.assertEqual(settings.allowed_origins, ("https://gcd.example.com",))

    def test_path_traversal_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            base = Path(tmpdir) / "data"
            dumps = base / "dumps"
            uploads = base / "uploads"
            dumps.mkdir(parents=True)
            uploads.mkdir(parents=True)

            settings = Settings(
                data_dir=base,
                gcd_sqlite_path=base / "gcd.db",
                workbench_db_path=base / "workbench.db",
                gcd_dump_watch_dir=dumps,
                user_uploads_dir=uploads,
            )

            valid = settings.validate_dump_path(str(dumps / "gcd_2026.db"))
            self.assertEqual(valid, (dumps / "gcd_2026.db").resolve())

            with self.assertRaises(PathTraversalError):
                settings.validate_dump_path(str(dumps / ".." / ".." / "etc" / "passwd"))

            with self.assertRaises(PathTraversalError):
                settings.validate_upload_path(str(dumps / "gcd_2026.db"))

            with self.assertRaises(PathTraversalError):
                resolve_safe_path("bad\x00path.db", [dumps])

    def test_dump_watch_dir_fallback_selects_newest_db(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            base = Path(tmpdir) / "data"
            dumps = base / "dumps"
            uploads = base / "uploads"
            dumps.mkdir(parents=True)
            uploads.mkdir(parents=True)

            older = dumps / "2026-11-01.db"
            newer = dumps / "2026-12-01.db"
            older.write_bytes(b"old")
            newer.write_bytes(b"new")
            os.utime(older, (1000, 1000))
            os.utime(newer, (2000, 2000))

            settings = Settings(
                data_dir=base,
                gcd_sqlite_path=base / "gcd.db",
                workbench_db_path=base / "workbench.db",
                gcd_dump_watch_dir=dumps,
                user_uploads_dir=uploads,
            )
            resolved = settings.resolve_effective_dump_path()
            self.assertEqual(resolved, newer.resolve())

            test_app = create_app(settings)
            with patch.object(api_main, "app", test_app), patch.dict(
                os.environ, {"GCD_SQLITE_PATH": str(base / "gcd.db")}, clear=False
            ):
                h = health()
                self.assertTrue(h["gcd_dump_loaded"])
                self.assertEqual(h["dump_filename"], "2026-12-01.db")


class ErrorHandlerAndMiddlewareTests(unittest.TestCase):
    def test_structured_error_handlers_and_domain_mapping(self) -> None:
        test_app = create_app()
        fake_req = Request({"type": "http", "headers": []})

        wb_handler = test_app.exception_handlers[WorkbenchError]
        resp = _run_coro(
            wb_handler(
                fake_req,
                WorkbenchError(
                    status_code=418,
                    code="TEAPOT",
                    message="Short and stout.",
                    details={"hint": "use coffee"},
                ),
            )
        )
        self.assertEqual(resp.status_code, 418)
        payload = json.loads(resp.body)
        self.assertEqual(payload["error"]["code"], "TEAPOT")

        exc_handler = test_app.exception_handlers[Exception]
        unhandled = _run_coro(
            exc_handler(fake_req, RuntimeError("SECRET_DB_PATH=/var/private/secret.db"))
        )
        self.assertEqual(unhandled.status_code, 500)
        unhandled_payload = json.loads(unhandled.body)
        self.assertEqual(unhandled_payload["error"]["code"], "INTERNAL_ERROR")
        self.assertNotIn("SECRET_DB_PATH", unhandled.body.decode("utf-8"))

        # Verify sibling domain exception mappings
        self.assertEqual(
            map_domain_exception(DumpNotFoundError("missing.db")).status_code,  # type: ignore[union-attr]
            404,
        )
        auth_mapped = map_domain_exception(ProviderAuthError("bad key AIza123"))
        self.assertIsNotNone(auth_mapped)
        self.assertEqual(auth_mapped.status_code, 401)  # type: ignore[union-attr]
        self.assertNotIn("AIza123", auth_mapped.message)  # type: ignore[union-attr]
        self.assertEqual(
            map_domain_exception(ProviderUnavailableError("offline")).status_code,  # type: ignore[union-attr]
            503,
        )
        self.assertEqual(
            map_domain_exception(ValidationEngineError("bad rule")).status_code,  # type: ignore[union-attr]
            400,
        )

    def test_security_headers_middleware(self) -> None:
        captured: list[dict[str, Any]] = []

        async def dummy_app(scope: dict[str, Any], receive: Any, send: Any) -> None:
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await send({"type": "http.response.body", "body": b"ok"})

        async def fake_send(msg: dict[str, Any]) -> None:
            captured.append(msg)

        mw = SecurityHeadersMiddleware(dummy_app)
        _run_coro(mw({"type": "http"}, None, fake_send))  # type: ignore[arg-type]
        headers = {k.decode(): v.decode() for k, v in captured[0]["headers"]}
        self.assertEqual(headers["x-content-type-options"], "nosniff")
        self.assertEqual(headers["x-frame-options"], "DENY")
        self.assertEqual(headers["permissions-policy"], "camera=(self)")

    def test_all_contract_routes_registered(self) -> None:
        paths = set(app.openapi().get("paths", {}).keys())
        expected = {
            "/api/health",
            "/api/dumps/ingest",
            "/api/dumps/status",
            "/api/dumps/scan",
            "/api/audit/latest",
            "/api/audit/history",
            "/api/audit/targets",
            "/api/audit/targets/{gcd_issue_id}/forum-request",
            "/api/gcd/search",
            "/api/gcd/issues/{gcd_issue_id}/draft",
            "/api/gcd/issues/{gcd_issue_id}/clone-previous",
            "/api/validate",
            "/api/extract",
            "/api/extract/status",
            "/api/export/tsv",
            "/api/import/tsv",
            "/api/export/structured",
            "/api/import/structured",
            "/api/drafts",
            "/api/drafts/{draft_id}",
            "/api/creators/preview",
            "/api/benchmarks",
            "/api/benchmarks/{benchmark_id}",
            "/api/benchmarks/sync/email",
            "/api/benchmarks/reconcile-dump",
            "/api/harvesters/run",
            "/api/harvesters/to-draft",
            "/api/harvesters/cache/summary",
            "/api/harvesters/cache/browse",
            "/api/harvesters/jobs/start",
            "/api/harvesters/jobs/{job_id}",
            "/api/harvesters/jobs/{job_id}/cancel",
            "/api/harvesters/gap-report",
            "/api/harvesters/gap-report/export",
            "/api/collections/import",
            "/api/collections",
            "/api/collections/{collection_id}",
            "/api/collections/{collection_id}/items",
            "/api/collections/{collection_id}/sync",
            "/api/collections/{collection_id}/items/{item_id}/confirm",
            "/api/collections/{collection_id}/series/confirm",
            "/api/collections/{collection_id}/export",
        }
        self.assertTrue(expected.issubset(paths), f"Missing routes: {expected - paths}")

    def test_missing_sibling_module_returns_503(self) -> None:
        with patch(
            "backend.api.main._load_symbol",
            side_effect=ServiceUnavailableError(
                "Module 'backend.validator' is not available yet.",
                code="MODULE_UNAVAILABLE",
            ),
        ):
            with self.assertRaises(ServiceUnavailableError) as ctx:
                validate_draft(IssueDraft())
        self.assertEqual(ctx.exception.status_code, 503)


class EndToEndApiWiringTests(unittest.TestCase):
    def test_all_14_endpoints_against_sample_gcd_sqlite(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            base = Path(tmpdir)
            dump_path = build_sample_gcd_sqlite(base / "gcd.db")
            workbench_db = base / "workbench.db"
            dumps_dir = base / "dumps"
            uploads_dir = base / "uploads"
            dumps_dir.mkdir()
            uploads_dir.mkdir()

            cfg = Settings(
                data_dir=base,
                gcd_sqlite_path=dump_path,
                workbench_db_path=workbench_db,
                gcd_dump_watch_dir=dumps_dir,
                user_uploads_dir=uploads_dir,
                extractor_provider="none",
            )
            test_app = create_app(cfg)

            with patch.object(api_main, "app", test_app), patch.dict(
                os.environ, {"GCD_SQLITE_PATH": str(dump_path)}, clear=False
            ):
                # 1. GET /api/health
                h = health()
                self.assertEqual(h["status"], "ok")
                self.assertTrue(h["gcd_dump_loaded"])

                # 2. POST /api/dumps/ingest
                bg = BackgroundTasks()
                ingest_resp = _run_coro(
                    ingest_dump(
                        background_tasks=bg,
                        request=_FakeRequest(
                            headers={"content-type": "application/json"},
                            body=json.dumps({"dump_path": str(dump_path)}).encode("utf-8"),
                        ),
                        file=None,
                        dump_path=None,
                    )
                )
                self.assertTrue(ingest_resp["dump_loaded"])
                self.assertTrue(ingest_resp["fts_ready"])

                # Execute background audit synchronously for deterministic testing
                run_audit_snapshot(dump_path, workbench_db)

                # 3. GET /api/dumps/status
                status_resp = dump_status()
                self.assertTrue(status_resp["dump_loaded"])
                self.assertEqual(status_resp["dump_filename"], "gcd.db")

                # 4. GET /api/audit/latest
                latest = audit_latest()
                self.assertGreater(latest.total_issues, 0)

                # 5. GET /api/audit/history
                history = audit_history()
                self.assertGreaterEqual(len(history), 1)

                # 6. GET /api/audit/targets (with string decade filter + mode filter!)
                targets = audit_targets(decade="1980s", limit=10, offset=0)
                self.assertIsInstance(targets, list)
                self.assertGreater(len(targets), 0)
                target_issue_id = targets[0].gcd_issue_id

                backlog_targets = audit_targets(mode="backlog", limit=10, offset=0)
                self.assertIsInstance(backlog_targets, list)

                precision_targets = audit_targets(mode="precision", limit=10, offset=0)
                self.assertIsInstance(precision_targets, list)

                country_code_targets = audit_targets(country="us", limit=10, offset=0)
                self.assertIsInstance(country_code_targets, list)

                country_name_targets = audit_targets(
                    country="United States", limit=10, offset=0
                )
                self.assertIsInstance(country_name_targets, list)

                with self.assertRaises(BadRequestError) as bad_mode_ctx:
                    audit_targets(mode="invalid_mode")
                self.assertEqual(bad_mode_ctx.exception.status_code, 400)
                self.assertEqual(bad_mode_ctx.exception.code, "INVALID_AUDIT_MODE")

                # 7. POST /api/audit/targets/{gcd_issue_id}/forum-request
                forum_req = audit_forum_request(target_issue_id)
                self.assertEqual(forum_req.gcd_issue_id, target_issue_id)
                self.assertTrue(forum_req.markdown_post)

                # 8. GET /api/gcd/search
                search_results = gcd_search(q="Cosmic", entity_type=None, limit=10)
                self.assertGreater(len(search_results), 0)

                # 9. GET /api/gcd/issues/{gcd_issue_id}/draft
                draft = gcd_issue_draft(10001)
                self.assertEqual(draft.gcd_issue_id, 10001)

                # 10. GET /api/gcd/issues/{gcd_issue_id}/clone-previous
                cloned = gcd_clone_previous(10002)
                self.assertEqual(cloned.gcd_issue_id, 10002)

                # 11. POST /api/validate
                report = validate_draft(draft)
                self.assertIsNotNone(report.is_valid)

                # 12. POST /api/extract
                fake_png = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
                upload_img = _FakeUploadFile("cover.png", fake_png)
                extracted = _run_coro(
                    extract_draft(
                        images=[upload_img],  # type: ignore[list-item]
                        gcd_issue_id=10001,
                        provider=ExtractorProvider.NONE,
                    )
                )
                self.assertEqual(extracted.provider, ExtractorProvider.NONE)
                self.assertEqual(extracted.draft.gcd_issue_id, 10001)

                # 13. POST /api/export/tsv
                bundle = export_tsv(draft)
                self.assertIn("\t", bundle.issue_tsv_content)

                # 14. POST /api/import/tsv
                issue_up = _FakeUploadFile(
                    "issue.tsv",
                    bundle.issue_tsv_content.encode("utf-8"),
                )
                seq_up = _FakeUploadFile(
                    "sequences.tsv",
                    bundle.sequences_tsv_content.encode("utf-8"),
                )
                imported = _run_coro(
                    import_tsv(
                        issue_tsv=issue_up,  # type: ignore[arg-type]
                        sequences_tsv=seq_up,  # type: ignore[arg-type]
                    )
                )
                self.assertEqual(imported.number, draft.number)


class CollectionApiTests(unittest.TestCase):
    def test_collection_upload_validation_and_domain_errors(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            base = Path(tmpdir)
            missing_dump = base / "missing.db"
            cfg_no_dump = Settings(
                data_dir=base,
                gcd_sqlite_path=missing_dump,
                workbench_db_path=base / "workbench.db",
                gcd_dump_watch_dir=base / "dumps",
                user_uploads_dir=base / "uploads",
            )
            test_app = create_app(cfg_no_dump)

            with patch.object(api_main, "app", test_app):
                # Invalid extension -> 400
                bad_ext = _FakeUploadFile("malware.exe", b"MZ")
                with self.assertRaises(BadRequestError) as ctx_ext:
                    _run_coro(import_collection(file=bad_ext))  # type: ignore[arg-type]
                self.assertEqual(ctx_ext.exception.status_code, 400)
                self.assertEqual(ctx_ext.exception.code, "UNSUPPORTED_FORMAT")

                # No GCD dump loaded -> 503
                valid_csv = _FakeUploadFile("col.csv", b"Series,Issue\nX-Men,1\n")
                with self.assertRaises(ServiceUnavailableError) as ctx_dump:
                    _run_coro(import_collection(file=valid_csv))  # type: ignore[arg-type]
                self.assertEqual(ctx_dump.exception.status_code, 503)

                # >15 MB upload -> 413
                dump_path = build_sample_gcd_sqlite(base / "gcd.db")
                cfg_with_dump = Settings(
                    data_dir=base,
                    gcd_sqlite_path=dump_path,
                    workbench_db_path=base / "workbench.db",
                    gcd_dump_watch_dir=base / "dumps",
                    user_uploads_dir=base / "uploads",
                )
                test_app_dump = create_app(cfg_with_dump)
                self.assertEqual(api_main._MAX_COLLECTION_BYTES, 50 * 1024 * 1024)
                with patch.object(api_main, "app", test_app_dump):
                    # Patch cap to 64 bytes to test bounded read -> 413 without allocating 50 MB
                    with patch.object(api_main, "_MAX_COLLECTION_BYTES", 64):
                        oversized = _FakeUploadFile("huge.csv", b"a" * 65)
                        with self.assertRaises(WorkbenchError) as ctx_size:
                            _run_coro(import_collection(file=oversized))  # type: ignore[arg-type]
                        self.assertEqual(ctx_size.exception.status_code, 413)
                        self.assertEqual(
                            ctx_size.exception.code, "COLLECTION_TOO_LARGE"
                        )

                    # XXE XML / CollectionParseError -> 400
                    class CollectionParseError(Exception):
                        pass

                    def raise_xxe(*_a: Any, **_kw: Any) -> Any:
                        raise CollectionParseError("<!DOCTYPE declarations are forbidden.")

                    xxe_xml = _FakeUploadFile(
                        "xxe.xml",
                        b'<?xml version="1.0"?><!DOCTYPE foo><comicinfo/>',
                    )
                    with patch("backend.api.main._load_symbol", return_value=raise_xxe):
                        with self.assertRaises(BadRequestError) as ctx_xxe:
                            _run_coro(import_collection(file=xxe_xml))  # type: ignore[arg-type]
                        self.assertEqual(ctx_xxe.exception.status_code, 400)
                        self.assertEqual(
                            ctx_xxe.exception.code, "COLLECTION_PARSE_ERROR"
                        )

    def test_collection_lifecycle_and_audit_targets_collection_id(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            base = Path(tmpdir)
            dump_path = build_sample_gcd_sqlite(base / "gcd.db")
            cfg = Settings(
                data_dir=base,
                gcd_sqlite_path=dump_path,
                workbench_db_path=base / "workbench.db",
                gcd_dump_watch_dir=base / "dumps",
                user_uploads_dir=base / "uploads",
            )
            test_app = create_app(cfg)

            sample_summary = CollectionSummary(
                collection_id="col-123",
                name="My CLZ",
                filename="clz.csv",
                source_format=CollectionSourceFormat.CLZ_CSV,
                created_at=datetime.now(timezone.utc),
                total_rows=1,
                unique_items=1,
                matched_items=1,
                match_rate_pct=100.0,
            )
            sample_item = CollectionItemRecord(
                item_id="item-1",
                collection_id="col-123",
                series_raw="Cosmic Rangers",
                issue_raw="1",
                match_status=MatchStatus.EXACT,
                match_tier=MatchTier.MANUAL_OVERRIDE,
                match_confidence=1.0,
                gcd_issue_id=10001,
            )
            sample_page = CollectionItemsPage(
                collection_id="col-123",
                total=1,
                limit=50,
                offset=0,
                items=[sample_item],
            )

            sample_series_resp = CollectionConfirmSeriesResponse(
                collection_id="col-123",
                series_raw="Cosmic Rangers",
                confirmed_count=3,
            )

            class CollectionNotFoundError(Exception):
                pass

            def fake_confirm_series(
                _wb: Path, collection_id: str, series_raw: str
            ) -> CollectionConfirmSeriesResponse:
                if collection_id == "missing-col":
                    raise CollectionNotFoundError("Collection not found")
                return CollectionConfirmSeriesResponse(
                    collection_id=collection_id,
                    series_raw=series_raw,
                    confirmed_count=sample_series_resp.confirmed_count,
                )

            def fake_loader(module_path: str, symbol_name: str) -> Any:
                if module_path == "backend.collection":
                    def fake_query_items(
                        _wb: Path, _cid: str, **kwargs: Any
                    ) -> CollectionItemsPage:
                        if kwargs.get("barcode_ready") is True:
                            self.assertTrue(kwargs["barcode_ready"])
                        return sample_page

                    def fake_sync(
                        _content: bytes,
                        _filename: str,
                        _dump_path: Path,
                        _wb: Path,
                        collection_id: str,
                    ) -> CollectionSyncResult:
                        if collection_id == "missing-col":
                            raise CollectionNotFoundError("Collection not found")
                        return CollectionSyncResult(
                            summary=sample_summary,
                            added_count=2,
                            removed_count=1,
                            unchanged_count=10,
                            preserved_overrides_count=3,
                        )

                    mapping = {
                        "import_collection_bytes": lambda *_a, **_kw: sample_summary,
                        "list_collections": lambda *_a, **_kw: [sample_summary],
                        "get_collection_summary": lambda *_a, **_kw: sample_summary,
                        "query_collection_items": fake_query_items,
                        "confirm_collection_item_match": lambda *_a, **_kw: sample_item,
                        "confirm_series_matches": fake_confirm_series,
                        "sync_collection_bytes": fake_sync,
                        "export_collection_action_plan": lambda *_a, **_kw: (
                            "action_plan.csv",
                            "text/csv; charset=utf-8",
                            "series,issue\nCosmic Rangers,1\n",
                        ),
                        "delete_collection": lambda *_a, **_kw: True,
                    }
                    return mapping[symbol_name]
                if module_path == "backend.auditor" and symbol_name == "query_impact_targets":
                    def fake_query(_wb: Path, **kwargs: Any) -> list[Any]:
                        self.assertEqual(kwargs.get("collection_id"), "col-123")
                        return []
                    return fake_query
                raise AssertionError(f"Unexpected symbol {module_path}.{symbol_name}")

            with patch.object(api_main, "app", test_app), patch(
                "backend.api.main._load_symbol", side_effect=fake_loader
            ):
                csv_up = _FakeUploadFile("clz.csv", b"Series,Issue\nCosmic Rangers,1\n")
                imported = _run_coro(
                    import_collection(file=csv_up, name="My CLZ", ephemeral=False)  # type: ignore[arg-type]
                )
                self.assertEqual(imported.collection_id, "col-123")

                listed = get_collections()
                self.assertEqual(len(listed), 1)

                fetched = get_collection("col-123")
                self.assertEqual(fetched.name, "My CLZ")

                page = get_collection_items(
                    "col-123", match_status="exact", barcode_ready=True, limit=50, offset=0
                )
                self.assertEqual(page.total, 1)

                sync_xml = _FakeUploadFile("clz.xml", b"<comicinfo/>")
                synced = _run_coro(
                    sync_collection("col-123", file=sync_xml)  # type: ignore[arg-type]
                )
                self.assertEqual(synced.added_count, 2)
                self.assertEqual(synced.removed_count, 1)
                self.assertEqual(synced.unchanged_count, 10)
                self.assertEqual(synced.preserved_overrides_count, 3)

                with self.assertRaises(NotFoundError) as sync_nf:
                    _run_coro(
                        sync_collection("missing-col", file=sync_xml)  # type: ignore[arg-type]
                    )
                self.assertEqual(sync_nf.exception.status_code, 404)

                bad_sync_ext = _FakeUploadFile("bad.exe", b"MZ")
                with self.assertRaises(BadRequestError) as sync_ext_err:
                    _run_coro(
                        sync_collection("col-123", file=bad_sync_ext)  # type: ignore[arg-type]
                    )
                self.assertEqual(sync_ext_err.exception.status_code, 400)

                with patch.object(api_main, "_MAX_COLLECTION_BYTES", 64):
                    big_sync = _FakeUploadFile("big.xml", b"x" * 65)
                    with self.assertRaises(WorkbenchError) as sync_big_err:
                        _run_coro(
                            sync_collection("col-123", file=big_sync)  # type: ignore[arg-type]
                        )
                    self.assertEqual(sync_big_err.exception.status_code, 413)

                confirmed = confirm_collection_item(
                    "col-123",
                    "item-1",
                    CollectionConfirmMatchRequest(gcd_issue_id=10001),
                )
                self.assertEqual(confirmed.gcd_issue_id, 10001)

                series_confirmed = confirm_collection_series(
                    "col-123",
                    CollectionConfirmSeriesRequest(series_raw="Cosmic Rangers"),
                )
                self.assertEqual(series_confirmed.confirmed_count, 3)
                self.assertEqual(series_confirmed.series_raw, "Cosmic Rangers")

                with self.assertRaises(NotFoundError) as ctx_nf:
                    confirm_collection_series(
                        "missing-col",
                        CollectionConfirmSeriesRequest(series_raw="Cosmic Rangers"),
                    )
                self.assertEqual(ctx_nf.exception.status_code, 404)
                self.assertEqual(ctx_nf.exception.code, "COLLECTION_NOT_FOUND")

                exported = export_collection("col-123", format="csv", only_actionable=True)
                self.assertEqual(exported.media_type, "text/csv; charset=utf-8")
                self.assertIn("action_plan.csv", exported.headers.get("content-disposition", ""))

                with self.assertRaises(BadRequestError):
                    export_collection("col-123", format="xlsx")

                # Verify collection_id forwarded to GET /api/audit/targets
                targets = audit_targets(collection_id="col-123")
                self.assertEqual(targets, [])

                deleted = delete_collection_route("col-123")
                self.assertEqual(deleted, {"deleted": True, "collection_id": "col-123"})


class DraftsAndStructuredApiTests(unittest.TestCase):
    def test_drafts_crud_lifecycle_and_domain_errors(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            base = Path(tmpdir)
            cfg = Settings(
                data_dir=base,
                gcd_sqlite_path=base / "gcd.db",
                workbench_db_path=base / "workbench.db",
                gcd_dump_watch_dir=base / "dumps",
                user_uploads_dir=base / "uploads",
            )
            test_app = create_app(cfg)
            now = datetime.now(timezone.utc)
            saved_draft = IssueDraft(
                draft_id="draft-1",
                series_name="Cosmic Rangers",
                number="1",
                updated_at=now,
            )
            summary = SavedDraftSummary(
                draft_id="draft-1",
                series_name="Cosmic Rangers",
                number="1",
                updated_at=now,
            )

            class DraftNotFoundError(Exception):
                pass

            class DraftError(Exception):
                pass

            def fake_loader(module_path: str, symbol_name: str) -> Any:
                self.assertEqual(module_path, "backend.drafts")
                if symbol_name == "list_drafts":
                    return lambda *_a, **_kw: [summary]
                if symbol_name == "save_draft":
                    def _save(_wb: Path, draft: IssueDraft, draft_id: str | None = None) -> IssueDraft:
                        if draft_id == "bad/id":
                            raise DraftError("Invalid draft_id")
                        return saved_draft
                    return _save
                if symbol_name == "get_draft":
                    def _get(_wb: Path, draft_id: str) -> IssueDraft:
                        if draft_id == "missing":
                            raise DraftNotFoundError("Not found")
                        return saved_draft
                    return _get
                if symbol_name == "delete_draft":
                    def _del(_wb: Path, draft_id: str) -> bool:
                        if draft_id == "missing":
                            raise DraftNotFoundError("Not found")
                        return True
                    return _del
                raise AssertionError(symbol_name)

            with patch.object(api_main, "app", test_app), patch(
                "backend.api.main._load_symbol", side_effect=fake_loader
            ):
                created = create_or_save_draft(IssueDraft(series_name="Cosmic Rangers", number="1"))
                self.assertEqual(created.draft_id, "draft-1")

                listed = get_drafts(limit=10, offset=0)
                self.assertEqual(len(listed), 1)
                self.assertEqual(listed[0].draft_id, "draft-1")

                fetched = get_saved_draft("draft-1")
                self.assertEqual(fetched.series_name, "Cosmic Rangers")

                updated = update_saved_draft("draft-1", IssueDraft(series_name="Cosmic Rangers", number="1"))
                self.assertEqual(updated.draft_id, "draft-1")

                with self.assertRaises(NotFoundError) as nf_ctx:
                    get_saved_draft("missing")
                self.assertEqual(nf_ctx.exception.status_code, 404)
                self.assertEqual(nf_ctx.exception.code, "DRAFT_NOT_FOUND")

                with self.assertRaises(BadRequestError) as bad_ctx:
                    update_saved_draft("bad/id", IssueDraft())
                self.assertEqual(bad_ctx.exception.status_code, 400)
                self.assertEqual(bad_ctx.exception.code, "DRAFT_ERROR")

                deleted = delete_saved_draft("draft-1")
                self.assertEqual(deleted, {"deleted": True, "draft_id": "draft-1"})

    def test_structured_export_and_import_endpoints(self) -> None:
        draft = IssueDraft(series_name="Cosmic Rangers", number="1")
        bundle = StructuredExportBundle(
            format="json",
            issue_filename="issue.json",
            sequences_filename="sequences.json",
            issue_content='{"number": "1", "story_set": []}',
            sequences_content='{"story_set": []}',
            validation_report=ValidationReport(is_valid=True),
        )

        def fake_loader(module_path: str, symbol_name: str) -> Any:
            self.assertEqual(module_path, "backend.exporter")
            if symbol_name == "export_issue_structured_bundle":
                return lambda _d, fmt="json": bundle.model_copy(update={"format": fmt})
            if symbol_name == "import_structured_to_draft":
                return lambda _raw, fmt="json": IssueDraft(
                    series_name="Cosmic Rangers",
                    number="1" if fmt == "json" else "2",
                )
            raise AssertionError(symbol_name)

        with patch("backend.api.main._load_symbol", side_effect=fake_loader):
            res_json = export_structured(draft, format="json")
            self.assertEqual(res_json.format, "json")

            res_yaml = export_structured(draft, format="yaml")
            self.assertEqual(res_yaml.format, "yaml")

            up_json = _FakeUploadFile("issue.json", b'{"number": "1"}')
            imp_json = _run_coro(import_structured(file=up_json))  # type: ignore[arg-type]
            self.assertEqual(imp_json.number, "1")

            up_yaml = _FakeUploadFile("issue.yml", b"number: '2'\n")
            imp_yaml = _run_coro(import_structured(file=up_yaml))  # type: ignore[arg-type]
            self.assertEqual(imp_yaml.number, "2")

        bad_ext = _FakeUploadFile("issue.txt", b"hello")
        with self.assertRaises(BadRequestError) as ext_ctx:
            _run_coro(import_structured(file=bad_ext))  # type: ignore[arg-type]
        self.assertEqual(ext_ctx.exception.status_code, 400)
        self.assertEqual(ext_ctx.exception.code, "UNSUPPORTED_FORMAT")

        with patch.object(api_main, "_MAX_STRUCTURED_BYTES", 32):
            big_json = _FakeUploadFile("big.json", b"{" + b" " * 40 + b"}")
            with self.assertRaises(WorkbenchError) as big_ctx:
                _run_coro(import_structured(file=big_json))  # type: ignore[arg-type]
            self.assertEqual(big_ctx.exception.status_code, 413)
            self.assertEqual(big_ctx.exception.code, "PAYLOAD_TOO_LARGE")


class ExtractStatusAndByokTests(unittest.TestCase):
    def test_extract_status_reports_capabilities_without_leaking_key(self) -> None:
        server_secret = "AIza" + "SyServerSecretKey1234567890"
        cfg = Settings(
            extractor_provider="gemini",
            gemini_api_key=server_secret,
            gemini_model="gemini-3.5-flash",
        )
        test_app = create_app(cfg)

        def fake_status(config: Any = None) -> ExtractorStatus:
            self.assertIsNotNone(config)
            self.assertEqual(config.gemini_api_key, server_secret)
            return ExtractorStatus(
                default_provider=ExtractorProvider.GEMINI,
                barcode_layer_ready=True,
                barcode_backend="zxing-cpp",
                local_ocr_ready=False,
                ollama_configured=True,
                ollama_model="qwen2.5vl",
                gemini_server_key_configured=bool(config.gemini_api_key),
                gemini_model=config.gemini_model,
                gemini_byok_supported=True,
            )

        with patch.object(api_main, "app", test_app), patch(
            "backend.api.main._load_symbol", return_value=fake_status
        ):
            status = extract_status()

        self.assertEqual(status.default_provider, ExtractorProvider.GEMINI)
        self.assertTrue(status.barcode_layer_ready)
        self.assertTrue(status.gemini_server_key_configured)
        self.assertEqual(status.gemini_model, "gemini-3.5-flash")
        self.assertNotIn(server_secret, status.model_dump_json())

    def test_extract_forwards_byok_header_without_leaking(self) -> None:
        byok_secret = "AIza" + "SyByokHeaderTest1234567890"
        cfg = Settings(extractor_provider="local_ocr", gemini_api_key="")
        test_app = create_app(cfg)
        captured: dict[str, Any] = {}

        def fake_extract(
            images: list[tuple[str, bytes]],
            provider: ExtractorProvider | None = None,
            base_draft: IssueDraft | None = None,
            config: Any = None,
            api_key_override: str | None = None,
        ) -> ExtractionResult:
            captured["images"] = images
            captured["provider"] = provider
            captured["config_key"] = getattr(config, "gemini_api_key", None)
            captured["api_key_override"] = api_key_override
            return ExtractionResult(
                provider=provider or ExtractorProvider.GEMINI,
                draft=base_draft or IssueDraft(),
            )

        fake_png = b"\x89PNG\r\n\x1a\n" + b"\x00" * 16
        up = _FakeUploadFile("cover.png", fake_png)

        with patch.object(api_main, "app", test_app), patch(
            "backend.api.main._load_symbol", return_value=fake_extract
        ):
            result = _run_coro(
                extract_draft(
                    images=[up],  # type: ignore[list-item]
                    gcd_issue_id=None,
                    provider=ExtractorProvider.GEMINI,
                    x_gemini_api_key=byok_secret,
                )
            )

        self.assertEqual(captured["provider"], ExtractorProvider.GEMINI)
        self.assertEqual(captured["config_key"], byok_secret)
        self.assertEqual(captured["api_key_override"], byok_secret)
        self.assertNotIn(byok_secret, result.model_dump_json())

    def test_extract_forwards_image_labels_dump_path_and_seeds_from_previous(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            base = Path(tmpdir)
            dump_path = build_sample_gcd_sqlite(base / "gcd.db")
            cfg = Settings(
                data_dir=base,
                gcd_sqlite_path=dump_path,
                workbench_db_path=base / "workbench.db",
                gcd_dump_watch_dir=base / "dumps",
                user_uploads_dir=base / "uploads",
                extractor_provider="none",
            )
            test_app = create_app(cfg)

            target_draft = IssueDraft(
                gcd_issue_id=10002,
                series_name="Cosmic Rangers",
                number="2",
                brand="Existing Brand",
                sequences=[
                    SequenceDraft(
                        sequence_number=0,
                        story_type=StoryType.COVER,
                        feature="Cosmic Rangers",
                        page_count=1.0,
                    )
                ],
            )
            prev_draft = IssueDraft(
                gcd_issue_id=10001,
                series_name="Cosmic Rangers",
                number="1",
                indicia_publisher="Starlight Publishing Co.",
                brand="Prev Brand Should Not Clobber",
                indicia_frequency="monthly",
                volume="1",
                editing="Pat Editor",
                sequences=[
                    SequenceDraft(
                        sequence_number=1,
                        story_type=StoryType.COMIC_STORY,
                        feature="Cosmic Rangers",
                        genre="science fiction; superhero",
                    )
                ],
            )

            captured: dict[str, Any] = {}

            def fake_extract(
                images: list[tuple[str, bytes]],
                provider: ExtractorProvider | None = None,
                base_draft: IssueDraft | None = None,
                config: Any = None,
                api_key_override: str | None = None,
                image_labels: list[str] | None = None,
                gcd_dump_path: Path | None = None,
            ) -> ExtractionResult:
                captured["image_labels"] = image_labels
                captured["gcd_dump_path"] = gcd_dump_path
                captured["base_draft"] = base_draft
                return ExtractionResult(
                    provider=provider or ExtractorProvider.NONE,
                    draft=base_draft or IssueDraft(),
                )

            def fake_loader(module_path: str, symbol_name: str) -> Any:
                if module_path == "backend.gcd_db" and symbol_name == "load_issue_draft":
                    return lambda _dp, _id: target_draft
                if (
                    module_path == "backend.gcd_db"
                    and symbol_name == "clone_previous_issue_draft"
                ):
                    return lambda _dp, _id: prev_draft
                if module_path == "backend.extractor" and symbol_name == "extract_from_images":
                    return fake_extract
                raise AssertionError(f"{module_path}.{symbol_name}")

            fake_png = b"\x89PNG\r\n\x1a\n" + b"\x00" * 16
            uploads = [
                _FakeUploadFile("cover.png", fake_png),
                _FakeUploadFile("indicia.png", fake_png),
            ]
            labels = ["Front Cover", "Indicia Box"]

            with patch.object(api_main, "app", test_app), patch(
                "backend.api.main._load_symbol", side_effect=fake_loader
            ):
                _run_coro(
                    extract_draft(
                        images=uploads,  # type: ignore[arg-type]
                        gcd_issue_id=10002,
                        provider=ExtractorProvider.NONE,
                        image_labels=labels,
                        seed_from_previous=True,
                    )
                )

            self.assertEqual(captured["image_labels"], labels)
            self.assertEqual(captured["gcd_dump_path"], dump_path)
            seeded: IssueDraft = captured["base_draft"]
            # Existing target fields must NOT be clobbered
            self.assertEqual(seeded.brand, "Existing Brand")
            # Blank recurring fields ARE seeded from previous issue
            self.assertEqual(seeded.indicia_publisher, "Starlight Publishing Co.")
            self.assertEqual(seeded.indicia_frequency, "monthly")
            self.assertEqual(seeded.volume, "1")
            self.assertEqual(seeded.editing, "Pat Editor")
            # Cover 0 preserved and template comic story 1 seeded with feature & genre
            self.assertEqual(len(seeded.sequences), 2)
            self.assertEqual(seeded.sequences[0].story_type, StoryType.COVER)
            self.assertEqual(seeded.sequences[1].story_type, StoryType.COMIC_STORY)
            self.assertEqual(seeded.sequences[1].sequence_number, 1)
            self.assertEqual(seeded.sequences[1].feature, "Cosmic Rangers")
            self.assertEqual(seeded.sequences[1].genre, "science fiction; superhero")


class BackupScriptSafetyTests(unittest.TestCase):
    def test_powershell_backup_script_rejects_forbidden_files_and_allows_safe_dry_run(
        self,
    ) -> None:
        script_path = (
            Path(__file__).resolve().parents[2] / "scripts" / "backup_to_github.ps1"
        )
        self.assertTrue(script_path.is_file())

        if sys.platform != "win32":
            self.skipTest("PowerShell script execution test runs on Windows.")

        with tempfile.TemporaryDirectory() as tmpdir:
            repo = Path(tmpdir)
            subprocess.run(["git", "init"], cwd=repo, check=True, capture_output=True)
            subprocess.run(
                ["git", "config", "user.email", "test@example.com"],
                cwd=repo,
                check=True,
                capture_output=True,
            )
            subprocess.run(
                ["git", "config", "user.name", "Test User"],
                cwd=repo,
                check=True,
                capture_output=True,
            )

            safe_file = repo / "README.md"
            safe_file.write_text("# Safe\n", encoding="utf-8")

            dry_run = subprocess.run(
                [
                    "powershell",
                    "-NoProfile",
                    "-ExecutionPolicy",
                    "Bypass",
                    "-File",
                    str(script_path),
                    "-DryRun",
                ],
                cwd=repo,
                capture_output=True,
                text=True,
            )
            self.assertEqual(dry_run.returncode, 0, dry_run.stderr)
            self.assertIn("[DRY RUN]", dry_run.stdout)

            (repo / ".env").write_text("GEMINI_API_KEY=dummy\n", encoding="utf-8")
            blocked_env = subprocess.run(
                [
                    "powershell",
                    "-NoProfile",
                    "-ExecutionPolicy",
                    "Bypass",
                    "-File",
                    str(script_path),
                    "-DryRun",
                ],
                cwd=repo,
                capture_output=True,
                text=True,
            )
            self.assertNotEqual(blocked_env.returncode, 0)

            (repo / ".env").unlink()
            (repo / "leak.db").write_bytes(b"sqlite")
            blocked_db = subprocess.run(
                [
                    "powershell",
                    "-NoProfile",
                    "-ExecutionPolicy",
                    "Bypass",
                    "-File",
                    str(script_path),
                    "-DryRun",
                ],
                cwd=repo,
                capture_output=True,
                text=True,
            )
            self.assertNotEqual(blocked_db.returncode, 0)


class CreatorsPreviewAndBenchmarksTests(unittest.TestCase):
    def test_creators_preview_without_and_with_dump(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            base = Path(tmpdir)
            cfg_no_dump = Settings(
                data_dir=base,
                gcd_sqlite_path=base / "missing.db",
                workbench_db_path=base / "workbench.db",
                gcd_dump_watch_dir=base / "dumps",
                user_uploads_dir=base / "uploads",
            )
            test_app_no_dump = create_app(cfg_no_dump)
            with patch.object(api_main, "app", test_app_no_dump):
                res = preview_creators(IssueDraft(series_name="Cosmic Rangers"))
                self.assertFalse(res.dump_loaded)
                self.assertEqual(res.total_credits, 0)

            dump_path = build_sample_gcd_sqlite(base / "gcd.db")
            cfg_with_dump = Settings(
                data_dir=base,
                gcd_sqlite_path=dump_path,
                workbench_db_path=base / "workbench.db",
                gcd_dump_watch_dir=base / "dumps",
                user_uploads_dir=base / "uploads",
            )
            test_app_dump = create_app(cfg_with_dump)
            expected = CreatorLinkPreviewResponse(
                dump_loaded=True,
                total_credits=1,
                exact_matches=1,
                entries=[
                    CreatorLookupEntry(
                        field_path="sequences[0].pencils",
                        raw_credit="Samira Chen",
                        parsed_name="Samira Chen",
                        status="exact",
                        candidates=[
                            CreatorLinkCandidate(
                                creator_name_detail_id=1,
                                creator_id=1,
                                name="Samira Chen",
                                exact=True,
                            )
                        ],
                    )
                ],
            )
            with patch.object(api_main, "app", test_app_dump), patch(
                "backend.api.main._load_symbol",
                return_value=lambda _dp, _draft: expected,
            ):
                res_ok = preview_creators(IssueDraft(series_name="Cosmic Rangers"))
                self.assertTrue(res_ok.dump_loaded)
                self.assertEqual(res_ok.exact_matches, 1)
                self.assertEqual(res_ok.entries[0].parsed_name, "Samira Chen")

    def test_benchmarks_crud_and_summary_math(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            base = Path(tmpdir)
            cfg = Settings(
                data_dir=base,
                gcd_sqlite_path=base / "gcd.db",
                workbench_db_path=base / "workbench.db",
                gcd_dump_watch_dir=base / "dumps",
                user_uploads_dir=base / "uploads",
            )
            test_app = create_app(cfg)

            with patch.object(api_main, "app", test_app):
                empty = get_benchmarks()
                self.assertEqual(empty.total_logged, 0)
                self.assertEqual(empty.first_pass_approval_rate_pct, 0.0)

                e1 = post_benchmark(
                    BenchmarkCreateRequest(
                        gcd_issue_id=10001,
                        series_name="Cosmic Rangers",
                        number="1",
                        publisher_name="Starlight Comics",
                        photo_count=3,
                        provider="gemini",
                        elapsed_seconds=100.0,
                        validation_errors=0,
                        validation_warnings=1,
                        approval_status="approved",
                    )
                )
                post_benchmark(
                    BenchmarkCreateRequest(
                        series_name="Cosmic Rangers",
                        number="2",
                        elapsed_seconds=200.0,
                        approval_status="revision_requested",
                    )
                )
                e3 = post_benchmark(
                    BenchmarkCreateRequest(
                        series_name="Cosmic Rangers",
                        number="3",
                        elapsed_seconds=300.0,
                        approval_status="submitted",
                    )
                )

                summary = get_benchmarks()
                self.assertEqual(summary.total_logged, 3)
                self.assertEqual(summary.approved_count, 1)
                self.assertEqual(summary.submitted_count, 1)
                self.assertEqual(summary.revision_requested_count, 1)
                self.assertEqual(summary.avg_seconds_per_issue, 200.0)
                self.assertEqual(summary.median_seconds_per_issue, 200.0)
                self.assertEqual(summary.first_pass_approval_rate_pct, 50.0)
                # Newest first
                self.assertEqual(summary.entries[0].benchmark_id, e3.benchmark_id)

                patched = patch_benchmark(
                    e3.benchmark_id,
                    BenchmarkUpdateRequest(
                        approval_status="approved",
                        changeset_url="https://www.comics.org/changeset/123/",
                        notes="Clean pass",
                    ),
                )
                self.assertEqual(patched.approval_status, "approved")
                self.assertEqual(
                    patched.changeset_url, "https://www.comics.org/changeset/123/"
                )

                updated_summary = get_benchmarks()
                self.assertEqual(updated_summary.approved_count, 2)
                self.assertEqual(updated_summary.first_pass_approval_rate_pct, 66.67)

                with self.assertRaises(NotFoundError):
                    patch_benchmark(
                        "missing-id",
                        BenchmarkUpdateRequest(approval_status="approved"),
                    )

                deleted = delete_benchmark_route(e1.benchmark_id)
                self.assertEqual(
                    deleted, {"deleted": True, "benchmark_id": e1.benchmark_id}
                )
                self.assertEqual(get_benchmarks().total_logged, 2)

                with self.assertRaises(NotFoundError):
                    delete_benchmark_route("missing-id")

    def test_benchmark_upsert_email_sync_and_dump_reconcile(self) -> None:
        from backend.benchmarks.sync import parse_gcd_notification_email

        hunter_subject = "GCD change approved with a comment"
        hunter_body = (
            'Your change for "Seven to Eternity (2016 series) #14 [Cover A]" '
            "was approved by GCD editor Hunter Johnson with the comment:\n"
            '"I only just noticed that the editorial credits are repeated on '
            'the sequences; they shouldn\'t be..."\n\n'
            "You can view the full change at "
            "https://www.comics.org/changeset/8647715/compare/."
        )
        parsed = parse_gcd_notification_email(hunter_subject, hunter_body)
        self.assertEqual(parsed.parsed_status, "approved")
        self.assertEqual(parsed.changeset_id, 8647715)
        self.assertEqual(parsed.approver_name, "Hunter Johnson")
        self.assertEqual(parsed.series_name, "Seven to Eternity")
        self.assertEqual(parsed.number, "14")
        self.assertEqual(parsed.variant_name, "Cover A")
        self.assertIn("editorial credits are repeated", parsed.editor_comment)

        with tempfile.TemporaryDirectory() as tmpdir:
            base = Path(tmpdir)
            dump_path = build_sample_gcd_sqlite(base / "gcd.db")
            wb_path = base / "workbench.db"
            cfg = Settings(
                data_dir=base,
                gcd_sqlite_path=dump_path,
                workbench_db_path=wb_path,
                gcd_dump_watch_dir=base / "dumps",
                user_uploads_dir=base / "uploads",
            )
            test_app = create_app(cfg)

            with patch.object(api_main, "app", test_app):
                # 1. Upsert by issue: draft -> exported, and NEVER downgrade approved -> draft
                b1 = post_benchmark(
                    BenchmarkCreateRequest(
                        gcd_issue_id=10001,
                        series_name="Seven to Eternity",
                        number="14",
                        elapsed_seconds=45.0,
                        approval_status="draft",
                        status_source="auto_timer",
                        upsert_by_issue=True,
                    )
                )
                b2 = post_benchmark(
                    BenchmarkCreateRequest(
                        gcd_issue_id=10001,
                        series_name="Seven to Eternity",
                        number="14",
                        elapsed_seconds=50.0,
                        approval_status="exported",
                        status_source="auto_export",
                        upsert_by_issue=True,
                    )
                )
                self.assertEqual(b1.benchmark_id, b2.benchmark_id)
                self.assertEqual(b2.approval_status, "exported")

                # 2. Email sync matches existing Seven to Eternity #14 and promotes to approved
                sync_res = sync_benchmark_email(
                    GcdEmailSyncRequest(subject=hunter_subject, body=hunter_body)
                )
                self.assertTrue(sync_res.matched)
                self.assertFalse(sync_res.created_new)
                self.assertIsNotNone(sync_res.entry)
                assert sync_res.entry is not None
                self.assertEqual(sync_res.entry.benchmark_id, b1.benchmark_id)
                self.assertEqual(sync_res.entry.approval_status, "approved")
                self.assertEqual(sync_res.entry.changeset_id, 8647715)
                self.assertEqual(sync_res.entry.approver_name, "Hunter Johnson")

                # 3. Upsert must NOT downgrade an already-approved row back to draft
                b3 = post_benchmark(
                    BenchmarkCreateRequest(
                        gcd_issue_id=10001,
                        series_name="Seven to Eternity",
                        number="14",
                        elapsed_seconds=55.0,
                        approval_status="draft",
                        status_source="auto_timer",
                        upsert_by_issue=True,
                    )
                )
                self.assertEqual(b3.approval_status, "approved")
                self.assertEqual(b3.changeset_id, 8647715)

                # 4. Sent-back email creates a new revision_requested entry when unmatched
                sb_res = sync_benchmark_email(
                    GcdEmailSyncRequest(
                        subject="GCD change sent back",
                        body=(
                            'Your change for "Cosmic Rangers (1985 series) #2" '
                            "was sent back to you by GCD editor Jane Doe with the comment:\n"
                            '"Please add page count."\n'
                            "https://www.comics.org/changeset/9001122/"
                        ),
                    )
                )
                self.assertFalse(sb_res.matched)
                self.assertTrue(sb_res.created_new)
                self.assertEqual(sb_res.parsed_status, "revision_requested")
                self.assertEqual(sb_res.approver_name, "Jane Doe")

                # 5. Reconcile dump promotes submitted issue 10001 (is_indexed=10 in sample_gcd)
                sub_entry = post_benchmark(
                    BenchmarkCreateRequest(
                        gcd_issue_id=10001,
                        series_name="Cosmic Rangers",
                        number="1",
                        elapsed_seconds=60.0,
                        approval_status="submitted",
                    )
                )
                rec = reconcile_benchmarks_dump()
                self.assertGreaterEqual(rec.reconciled_approved_count, 1)
                self.assertIn(sub_entry.benchmark_id, rec.updated_benchmark_ids)
                summary = get_benchmarks()
                reconciled_row = next(
                    e
                    for e in summary.entries
                    if e.benchmark_id == sub_entry.benchmark_id
                )
                self.assertEqual(reconciled_row.approval_status, "approved")
                self.assertEqual(reconciled_row.status_source, "dump_reconcile")

                # 6. Precision edit on an already-indexed issue with OLDER dump modified timestamp
                #    must NOT be falsely promoted to approved.
                import sqlite3 as _sqlite3

                old_dump = build_sample_gcd_sqlite(base / "old_gcd.db")
                conn_mod = _sqlite3.connect(old_dump)
                try:
                    cols_info = {
                        r[1]
                        for r in conn_mod.execute(
                            "PRAGMA table_info(gcd_issue)"
                        ).fetchall()
                    }
                    if "modified" not in cols_info:
                        conn_mod.execute(
                            "ALTER TABLE gcd_issue ADD COLUMN modified TEXT DEFAULT ''"
                        )
                    conn_mod.execute(
                        "UPDATE gcd_issue SET modified = '2020-01-01T00:00:00Z' WHERE id = 10001"
                    )
                    conn_mod.commit()
                finally:
                    conn_mod.close()

                prec_entry = post_benchmark(
                    BenchmarkCreateRequest(
                        gcd_issue_id=10001,
                        series_name="Cosmic Rangers",
                        number="1",
                        elapsed_seconds=40.0,
                        approval_status="exported",
                    )
                )
                from backend.benchmarks import reconcile_benchmarks_with_dump

                old_rec = reconcile_benchmarks_with_dump(
                    cfg.workbench_db_path, old_dump
                )
                self.assertNotIn(prec_entry.benchmark_id, old_rec.updated_benchmark_ids)

                # Once a newer dump arrives with modified >= created_at, it promotes cleanly
                conn_mod2 = _sqlite3.connect(old_dump)
                try:
                    conn_mod2.execute(
                        "UPDATE gcd_issue SET modified = '2099-01-01T00:00:00Z' WHERE id = 10001"
                    )
                    conn_mod2.commit()
                finally:
                    conn_mod2.close()

                new_rec = reconcile_benchmarks_with_dump(
                    cfg.workbench_db_path, old_dump
                )
                self.assertIn(prec_entry.benchmark_id, new_rec.updated_benchmark_ids)


class DumpWatcherAndFreshnessTests(unittest.TestCase):
    def test_compute_dump_freshness(self) -> None:
        from backend.core.dump_watcher import compute_dump_freshness

        with tempfile.TemporaryDirectory() as tmpdir:
            dump = Path(tmpdir) / "2026-12-01.db"
            dump.write_bytes(b"SQLite format 3\x00")

            # Same month -> fresh
            fresh = compute_dump_freshness(dump, today=date(2026, 12, 15))
            self.assertFalse(fresh["update_due"])
            self.assertEqual(fresh["dump_date"], "2026-12-01")
            self.assertEqual(fresh["age_days"], 14)

            # >= 30 days -> stale
            day1 = compute_dump_freshness(dump, today=date(2027, 1, 1))
            self.assertTrue(day1["update_due"])

            # < 30 days but new month >= 2nd day -> update due
            dump2 = Path(tmpdir) / "2026-12-20.db"
            dump2.write_bytes(b"SQLite format 3\x00")
            new_month_day2 = compute_dump_freshness(dump2, today=date(2027, 1, 2))
            self.assertTrue(new_month_day2["update_due"])
            self.assertEqual(
                new_month_day2["download_url"], "https://www.comics.org/download/"
            )

    def test_extract_sqlite_from_zip_safe_guards_and_extraction(self) -> None:
        from backend.core.dump_watcher import extract_sqlite_from_zip_safe

        with tempfile.TemporaryDirectory() as tmpdir:
            base = Path(tmpdir)
            target = base / "dumps"
            target.mkdir()

            # 1. Zip-slip traversal rejected
            evil_zip = base / "evil.zip"
            with zipfile.ZipFile(evil_zip, "w") as zf:
                zf.writestr("../evil.db", b"SQLite format 3\x00")
            with self.assertRaises(ValueError):
                extract_sqlite_from_zip_safe(evil_zip, target)

            # 2. Non-SQLite fake .db rejected
            fake_zip = base / "fake.zip"
            with zipfile.ZipFile(fake_zip, "w") as zf:
                zf.writestr("not_sqlite.db", b"NOT_A_SQLITE_FILE")
            with self.assertRaises(ValueError):
                extract_sqlite_from_zip_safe(fake_zip, target)

            # 3. Valid zipped SQLite extracts to YYYY-MM-DD.db
            sample_db = build_sample_gcd_sqlite(base / "source.db")
            valid_zip = base / "gcd-2026-12-01.zip"
            with zipfile.ZipFile(valid_zip, "w") as zf:
                zf.write(sample_db, arcname="2026-12-01.db")

            extracted = extract_sqlite_from_zip_safe(valid_zip, target)
            self.assertIsNotNone(extracted)
            assert extracted is not None
            self.assertEqual(extracted.name, "2026-12-01.db")
            self.assertTrue(extracted.is_file())

            # Second run skips already-extracted dump
            skipped = extract_sqlite_from_zip_safe(valid_zip, target)
            self.assertIsNone(skipped)

    def test_dumps_scan_and_status_auto_extract_and_reconcile(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            base = Path(tmpdir)
            dumps_dir = base / "dumps"
            uploads_dir = base / "uploads"
            dumps_dir.mkdir()
            uploads_dir.mkdir()

            sample_db = build_sample_gcd_sqlite(base / "source.db")
            zip_path = dumps_dir / "2026-12-01.zip"
            with zipfile.ZipFile(zip_path, "w") as zf:
                zf.write(sample_db, arcname="2026-12-01.db")

            cfg = Settings(
                data_dir=base,
                gcd_sqlite_path=base / "gcd.db",
                workbench_db_path=base / "workbench.db",
                gcd_dump_watch_dir=dumps_dir,
                user_uploads_dir=uploads_dir,
            )
            test_app = create_app(cfg)

            with patch.object(api_main, "app", test_app), patch(
                "backend.api.main._trigger_background_dump_pipeline"
            ):
                sub = post_benchmark(
                    BenchmarkCreateRequest(
                        gcd_issue_id=10001,
                        series_name="Cosmic Rangers",
                        number="1",
                        elapsed_seconds=30.0,
                        approval_status="submitted",
                    )
                )

                scan_res = scan_dumps()
                self.assertTrue(scan_res["dump_loaded"])
                self.assertEqual(scan_res["dump_filename"], "2026-12-01.db")
                self.assertEqual(scan_res["dump_date"], "2026-12-01")
                self.assertIn("update_due", scan_res)
                self.assertEqual(
                    scan_res["download_url"], "https://www.comics.org/download/"
                )

                status_res = dump_status()
                self.assertTrue(status_res["dump_loaded"])
                self.assertEqual(status_res["dump_date"], "2026-12-01")

                refreshed = get_benchmarks()
                row = next(
                    e for e in refreshed.entries if e.benchmark_id == sub.benchmark_id
                )
                self.assertEqual(row.approval_status, "approved")


class HarvestersApiTests(unittest.TestCase):
    def test_harvesters_run_and_to_draft_endpoints(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            base = Path(tmpdir)
            dump_path = build_sample_gcd_sqlite(base / "gcd.db")
            cfg = Settings(
                data_dir=base,
                gcd_sqlite_path=dump_path,
                workbench_db_path=base / "workbench.db",
                gcd_dump_watch_dir=base / "dumps",
                user_uploads_dir=base / "uploads",
            )
            test_app = create_app(cfg)

            sample_record = HarvestedComicRecord(
                source="ndl_japan",
                source_record_id="ndl-1",
                source_url="https://ndlsearch.ndl.go.jp/books/1",
                country_code="jp",
                language_code="ja",
                title="テスト漫画",
                series_title="テスト漫画",
                volume_or_number="1",
                publisher="集英社",
                publication_date="2025-11",
                isbn="9784088800001",
                in_gcd=False,
            )
            sample_result = HarvestRunResult(
                source="ndl_japan",
                source_label="NDL Japan (NDC 726.1)",
                query_description="2025-11",
                total_available_at_source=1288,
                fetched_count=1,
                already_in_gcd_count=0,
                missing_from_gcd_count=1,
                missing_pct=100.0,
                gcd_dump_loaded=True,
                harvested_at=datetime.now(timezone.utc),
                records=[sample_record],
            )
            captured: dict[str, Any] = {}

            def fake_run(
                req: HarvestRequest, *, dump_path: Path | None = None
            ) -> HarvestRunResult:
                captured["req"] = req
                captured["dump_path"] = dump_path
                return sample_result

            def fake_to_draft(rec: HarvestedComicRecord) -> IssueDraft:
                return IssueDraft(
                    series_name=rec.series_title,
                    number=rec.volume_or_number,
                    publisher_name=rec.publisher,
                    isbn=rec.isbn,
                )

            with patch.object(api_main, "app", test_app):
                with patch("backend.api.main._load_symbol", return_value=fake_run):
                    res = run_legal_deposit_harvester(
                        HarvestRequest(
                            source="ndl_japan",
                            year=2025,
                            month=11,
                            limit=25,
                        )
                    )
                    self.assertEqual(res.total_available_at_source, 1288)
                    self.assertEqual(res.missing_from_gcd_count, 1)
                    self.assertEqual(captured["dump_path"], dump_path)

                with patch("backend.api.main._load_symbol", return_value=fake_to_draft):
                    draft = harvested_to_draft(sample_record)
                    self.assertEqual(draft.series_name, "テスト漫画")
                    self.assertEqual(draft.isbn, "9784088800001")

                # Network failure -> 503 HARVESTER_UNAVAILABLE
                def raise_url_err(*_a: Any, **_kw: Any) -> Any:
                    raise urllib.error.URLError("timeout")

                with patch("backend.api.main._load_symbol", return_value=raise_url_err):
                    with self.assertRaises(ServiceUnavailableError) as net_ctx:
                        run_legal_deposit_harvester(
                            HarvestRequest(source="bnf_france")
                        )
                    self.assertEqual(net_ctx.exception.code, "HARVESTER_UNAVAILABLE")

                # Parse failure -> 400 HARVESTER_PARSE_ERROR
                def raise_parse_err(*_a: Any, **_kw: Any) -> Any:
                    raise ValueError("Bad XML")

                with patch("backend.api.main._load_symbol", return_value=raise_parse_err):
                    with self.assertRaises(BadRequestError) as parse_ctx:
                        run_legal_deposit_harvester(
                            HarvestRequest(source="bnf_france")
                        )
                    self.assertEqual(parse_ctx.exception.code, "HARVESTER_PARSE_ERROR")

                # Real HarvesterError domain exception mapping (503 network vs 400 parse)
                from backend.harvesters._common import HarvesterError

                def raise_harvester_net(*_a: Any, **_kw: Any) -> Any:
                    raise HarvesterError(
                        "Remote catalog unreachable",
                        code="HARVESTER_NETWORK_ERROR",
                    )

                def raise_harvester_parse(*_a: Any, **_kw: Any) -> Any:
                    raise HarvesterError(
                        "XXE rejected",
                        code="HARVESTER_PARSE_ERROR",
                    )

                with patch(
                    "backend.api.main._load_symbol", return_value=raise_harvester_net
                ):
                    with self.assertRaises(ServiceUnavailableError) as h_net_ctx:
                        run_legal_deposit_harvester(
                            HarvestRequest(source="ndl_japan")
                        )
                    self.assertEqual(h_net_ctx.exception.code, "HARVESTER_UNAVAILABLE")

                with patch(
                    "backend.api.main._load_symbol", return_value=raise_harvester_parse
                ):
                    with self.assertRaises(BadRequestError) as h_parse_ctx:
                        run_legal_deposit_harvester(
                            HarvestRequest(source="ndl_japan")
                        )
                    self.assertEqual(h_parse_ctx.exception.code, "HARVESTER_PARSE_ERROR")


    def test_harvesters_v2_cache_jobs_and_translation_params(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            base = Path(tmpdir)
            dump_path = build_sample_gcd_sqlite(base / "gcd.db")
            secret = "AIza" + "SyHarvesterV2Secret123456789"
            cfg = Settings(
                data_dir=base,
                gcd_sqlite_path=dump_path,
                workbench_db_path=base / "workbench.db",
                gcd_dump_watch_dir=base / "dumps",
                user_uploads_dir=base / "uploads",
                gemini_api_key=secret,
                gemini_model="gemini-3.5-flash",
            )
            test_app = create_app(cfg)
            now = datetime.now(timezone.utc)

            sample_result = HarvestRunResult(
                source="ndl_japan",
                source_label="NDL Japan",
                query_description="2025-11",
                total_available_at_source=50,
                fetched_count=1,
                missing_from_gcd_count=1,
                missing_pct=100.0,
                gcd_dump_loaded=True,
                harvested_at=now,
                page=2,
                page_size=25,
                total_pages=2,
                has_prev_page=True,
                query="One Piece",
                from_cache=True,
                translations_applied=1,
                translation_provider="gemini",
                records=[],
            )
            overview = HarvestCacheOverview(
                entries=[
                    HarvestCacheEntrySummary(
                        source="ndl_japan",
                        year=2025,
                        total_cached=120,
                        already_in_gcd_count=60,
                        missing_from_gcd_count=60,
                        missing_pct=50.0,
                        translated_count=40,
                        last_harvested_at=now,
                    )
                ],
                active_jobs=[],
            )
            job_status = HarvestJobStatus(
                job_id="job-1",
                source="ndl_japan",
                year=2025,
                status="running",
                current_month=3,
                total_estimated=1200,
                records_fetched=300,
                pages_fetched=3,
                progress_pct=25.0,
                started_at=now,
                updated_at=now,
            )

            captured: dict[str, Any] = {}

            def fake_loader(module_path: str, symbol_name: str) -> Any:
                self.assertEqual(module_path, "backend.harvesters")
                if symbol_name == "run_harvester":
                    def _run(
                        req: HarvestRequest,
                        *,
                        dump_path: Path | None = None,
                        workbench_db_path: Path | None = None,
                        api_key: str = "",
                        model_name: str = "",
                    ) -> HarvestRunResult:
                        captured["run"] = (req, dump_path, workbench_db_path, api_key, model_name)
                        return sample_result
                    return _run
                if symbol_name == "get_cache_overview":
                    return lambda _wb: overview
                if symbol_name == "browse_cached_harvest":
                    def _browse(
                        _wb: Path,
                        *,
                        source: str,
                        year: int,
                        page: int,
                        limit: int,
                        query: str,
                        only_missing: bool,
                        translate_titles: bool,
                        api_key: str = "",
                        model_name: str = "",
                    ) -> HarvestRunResult:
                        captured["browse"] = (
                            source, year, page, limit, query, only_missing, translate_titles, api_key, model_name
                        )
                        return sample_result
                    return _browse
                if symbol_name == "start_harvest_job":
                    return lambda _req, **_kw: job_status
                if symbol_name == "get_harvest_job":
                    return lambda _wb, jid: job_status if jid == "job-1" else None
                if symbol_name == "cancel_harvest_job":
                    return lambda _wb, jid: (
                        job_status.model_copy(update={"status": "cancelled"})
                        if jid == "job-1"
                        else None
                    )
                raise AssertionError(symbol_name)

            with patch.object(api_main, "app", test_app), patch(
                "backend.api.main._load_symbol", side_effect=fake_loader
            ):
                res = run_legal_deposit_harvester(
                    HarvestRequest(
                        source="ndl_japan",
                        year=2025,
                        month=None,
                        limit=25,
                        page=2,
                        query="One Piece",
                        translate_titles=True,
                        use_cache=True,
                        only_missing=True,
                    )
                )
                self.assertEqual(res.page, 2)
                self.assertNotIn(secret, res.model_dump_json())
                self.assertEqual(captured["run"][2], cfg.workbench_db_path)
                self.assertEqual(captured["run"][3], secret)
                self.assertEqual(captured["run"][4], "gemini-3.5-flash")

                ov = harvester_cache_summary()
                self.assertEqual(ov.entries[0].total_cached, 120)

                br = harvester_cache_browse(
                    source="ndl_japan",
                    year=2025,
                    page=2,
                    limit=25,
                    query="One Piece",
                    only_missing=True,
                    translate_titles=True,
                )
                self.assertTrue(br.from_cache)
                self.assertEqual(captured["browse"][0:7], ("ndl_japan", 2025, 2, 25, "One Piece", True, True))

                started = start_harvester_job(HarvestJobRequest(source="ndl_japan", year=2025))
                self.assertEqual(started.job_id, "job-1")

                got = get_harvester_job("job-1")
                self.assertEqual(got.progress_pct, 25.0)
                with self.assertRaises(NotFoundError) as nf_get:
                    get_harvester_job("missing-job")
                self.assertEqual(nf_get.exception.code, "HARVEST_JOB_NOT_FOUND")

                cancelled = cancel_harvester_job_route("job-1")
                self.assertEqual(cancelled.status, "cancelled")
                with self.assertRaises(NotFoundError) as nf_cancel:
                    cancel_harvester_job_route("missing-job")
                self.assertEqual(nf_cancel.exception.code, "HARVEST_JOB_NOT_FOUND")

    def test_create_app_router_isolation_and_gap_report_endpoints(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            base = Path(tmpdir)
            dump_path = build_sample_gcd_sqlite(base / "gcd.db")
            custom_cfg = Settings(
                data_dir=base,
                gcd_sqlite_path=dump_path,
                workbench_db_path=base / "workbench.db",
                gcd_dump_watch_dir=base / "dumps",
                user_uploads_dir=base / "uploads",
                allowed_origins=("https://custom.example.com",),
            )
            custom_app = create_app(custom_cfg)
            self.assertIs(custom_app.state.settings, custom_cfg)
            custom_paths = set(custom_app.openapi().get("paths", {}).keys())
            self.assertIn("/api/health", custom_paths)
            self.assertIn("/api/harvesters/gap-report", custom_paths)
            self.assertIn("/api/harvesters/gap-report/export", custom_paths)

            sample_report = GlobalGapReport(
                generated_at=datetime.now(timezone.utc),
                year=2025,
                gcd_dump_loaded=True,
                collection_id="col-1",
                total_cached_records=100,
                total_in_gcd=40,
                total_missing=60,
                overall_missing_pct=60.0,
                owned_missing_overlap_count=3,
                sources=[],
            )

            def fake_loader(module_path: str, symbol_name: str) -> Any:
                self.assertEqual(module_path, "backend.harvesters")
                if symbol_name == "generate_global_gap_report":
                    return lambda _wb, **_kw: sample_report
                if symbol_name == "export_global_gap_report":
                    def _exp(_wb: Path, *, fmt: str = "csv", **_kw: Any) -> tuple[str, str, str]:
                        if fmt == "json":
                            return ("gap.json", "application/json", '{"total_missing": 60}')
                        if fmt == "markdown":
                            return ("gap.md", "text/markdown; charset=utf-8", "# Gap Report\n")
                        return ("gap.csv", "text/csv; charset=utf-8", "source,missing\nndl_japan,60\n")
                    return _exp
                raise AssertionError(symbol_name)

            with patch.object(api_main, "app", custom_app), patch(
                "backend.api.main._load_symbol", side_effect=fake_loader
            ):
                rep = harvester_gap_report(year=2025, collection_id="col-1")
                self.assertEqual(rep.total_missing, 60)
                self.assertEqual(rep.owned_missing_overlap_count, 3)

                csv_resp = harvester_gap_report_export(format="csv", year=2025)
                self.assertEqual(csv_resp.media_type, "text/csv; charset=utf-8")
                self.assertIn("gap.csv", csv_resp.headers.get("content-disposition", ""))

                json_resp = harvester_gap_report_export(format="json", year=2025)
                self.assertEqual(json_resp.media_type, "application/json")

                md_resp = harvester_gap_report_export(format="markdown", year=2025)
                self.assertEqual(md_resp.media_type, "text/markdown; charset=utf-8")

                with self.assertRaises(BadRequestError) as bad_fmt:
                    harvester_gap_report_export(format="xlsx")
                self.assertEqual(bad_fmt.exception.status_code, 400)
                self.assertEqual(bad_fmt.exception.code, "INVALID_EXPORT_FORMAT")


class RateLimitTests(unittest.TestCase):
    @staticmethod
    def _invoke_middleware(
        mw: Any,
        method: str,
        path: str,
        *,
        query_string: bytes = b"",
        client_ip: str = "198.51.100.10",
        headers: list[tuple[bytes, bytes]] | None = None,
    ) -> tuple[int, dict[str, str], bytes]:
        captured: list[dict[str, Any]] = []

        async def dummy_app(scope: dict[str, Any], receive: Any, send: Any) -> None:
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await send({"type": "http.response.body", "body": b'{"ok":true}'})

        async def fake_send(msg: dict[str, Any]) -> None:
            captured.append(msg)

        mw.app = dummy_app
        scope = {
            "type": "http",
            "method": method,
            "path": path,
            "query_string": query_string,
            "headers": headers or [],
            "client": (client_ip, 50000),
        }
        _run_coro(mw(scope, None, fake_send))
        status = int(captured[0]["status"])
        resp_headers = {
            k.decode("latin-1").lower(): v.decode("latin-1")
            for k, v in captured[0].get("headers", [])
        }
        body = b"".join(m.get("body", b"") for m in captured[1:])
        return status, resp_headers, body

    def test_guarded_routes_headers_and_429_retry_after(self) -> None:
        from backend.core.rate_limit import (
            RateLimitMiddleware,
            SlidingWindowRateLimiter,
        )

        now = [100.0]
        limiter = SlidingWindowRateLimiter(clock=lambda: now[0])
        mw = RateLimitMiddleware(
            None,
            enabled=True,
            extract_per_min=2,
            harvester_per_min=1,
            trust_proxy_headers=False,
            limiter=limiter,
        )

        # /api/extract allows 2 requests then returns 429
        s1, h1, _ = self._invoke_middleware(mw, "POST", "/api/extract")
        self.assertEqual(s1, 200)
        self.assertEqual(h1["x-ratelimit-limit"], "2")
        self.assertEqual(h1["x-ratelimit-remaining"], "1")

        s2, h2, _ = self._invoke_middleware(mw, "POST", "/api/extract")
        self.assertEqual(s2, 200)
        self.assertEqual(h2["x-ratelimit-limit"], "2")
        self.assertEqual(h2["x-ratelimit-remaining"], "0")

        s3, h3, b3 = self._invoke_middleware(mw, "POST", "/api/extract")
        self.assertEqual(s3, 429)
        self.assertEqual(h3["x-ratelimit-limit"], "2")
        self.assertEqual(h3["x-ratelimit-remaining"], "0")
        self.assertTrue(int(h3["retry-after"]) >= 1)
        payload = json.loads(b3.decode("utf-8"))
        self.assertEqual(payload["error"]["code"], "RATE_LIMITED")

        # Window advances -> allowed again
        now[0] += 61.0
        s4, h4, _ = self._invoke_middleware(mw, "POST", "/api/extract")
        self.assertEqual(s4, 200)
        self.assertEqual(h4["x-ratelimit-remaining"], "1")

        # /api/harvesters/run & /jobs/start share harvester bucket (limit 1)
        hs1, hh1, _ = self._invoke_middleware(mw, "POST", "/api/harvesters/run")
        self.assertEqual(hs1, 200)
        self.assertEqual(hh1["x-ratelimit-limit"], "1")
        hs2, _, _ = self._invoke_middleware(mw, "POST", "/api/harvesters/jobs/start")
        self.assertEqual(hs2, 429)

    def test_health_never_limited_and_disabled_bypass(self) -> None:
        from backend.core.rate_limit import (
            RateLimitMiddleware,
            SlidingWindowRateLimiter,
        )

        mw = RateLimitMiddleware(
            None,
            enabled=True,
            extract_per_min=1,
            harvester_per_min=1,
            limiter=SlidingWindowRateLimiter(),
        )
        for _ in range(5):
            st, hdrs, _ = self._invoke_middleware(mw, "GET", "/api/health")
            self.assertEqual(st, 200)
            self.assertNotIn("x-ratelimit-limit", hdrs)

        disabled_mw = RateLimitMiddleware(
            None,
            enabled=False,
            extract_per_min=1,
            limiter=SlidingWindowRateLimiter(),
        )
        for _ in range(5):
            st, hdrs, _ = self._invoke_middleware(disabled_mw, "POST", "/api/extract")
            self.assertEqual(st, 200)
            self.assertNotIn("x-ratelimit-limit", hdrs)

    def test_x_forwarded_for_ignored_unless_trusted(self) -> None:
        from backend.core.rate_limit import (
            RateLimitMiddleware,
            SlidingWindowRateLimiter,
        )

        untrusted = RateLimitMiddleware(
            None,
            enabled=True,
            extract_per_min=1,
            trust_proxy_headers=False,
            limiter=SlidingWindowRateLimiter(),
        )
        s1, _, _ = self._invoke_middleware(
            untrusted,
            "POST",
            "/api/extract",
            client_ip="10.0.0.1",
            headers=[(b"x-forwarded-for", b"203.0.113.1")],
        )
        s2, _, _ = self._invoke_middleware(
            untrusted,
            "POST",
            "/api/extract",
            client_ip="10.0.0.1",
            headers=[(b"x-forwarded-for", b"203.0.113.2")],
        )
        self.assertEqual(s1, 200)
        self.assertEqual(s2, 429)  # spoofed XFF ignored -> same client_ip bucket

        trusted = RateLimitMiddleware(
            None,
            enabled=True,
            extract_per_min=1,
            trust_proxy_headers=True,
            limiter=SlidingWindowRateLimiter(),
        )
        t1, _, _ = self._invoke_middleware(
            trusted,
            "POST",
            "/api/extract",
            client_ip="10.0.0.1",
            headers=[(b"x-forwarded-for", b"203.0.113.1, 198.51.100.7")],
        )
        t2, _, _ = self._invoke_middleware(
            trusted,
            "POST",
            "/api/extract",
            client_ip="10.0.0.1",
            headers=[(b"x-forwarded-for", b"203.0.113.2, 198.51.100.7")],
        )
        t3, _, _ = self._invoke_middleware(
            trusted,
            "POST",
            "/api/extract",
            client_ip="10.0.0.1",
            headers=[(b"x-forwarded-for", b"203.0.113.2, 198.51.100.8")],
        )
        self.assertEqual(t1, 200)
        self.assertEqual(t2, 429)  # trusted proxy uses rightmost hop (same client)
        self.assertEqual(t3, 200)  # different rightmost hop -> separate bucket

    def test_settings_rate_limit_env_parsing_and_app_isolation(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            env_file = Path(tmpdir) / ".env"
            env_file.write_text(
                "\n".join(
                    [
                        "RATE_LIMIT_ENABLED=false",
                        "RATE_LIMIT_EXTRACT_PER_MIN=7",
                        "RATE_LIMIT_HARVESTER_PER_MIN=12",
                        "TRUST_PROXY_HEADERS=true",
                    ]
                ),
                encoding="utf-8",
            )
            with patch.dict(os.environ, {}, clear=False):
                for k in (
                    "RATE_LIMIT_ENABLED",
                    "RATE_LIMIT_EXTRACT_PER_MIN",
                    "RATE_LIMIT_HARVESTER_PER_MIN",
                    "TRUST_PROXY_HEADERS",
                ):
                    os.environ.pop(k, None)
                cfg = Settings.from_env(env_file=env_file)

        self.assertFalse(cfg.rate_limit_enabled)
        self.assertEqual(cfg.rate_limit_extract_per_min, 7)
        self.assertEqual(cfg.rate_limit_harvester_per_min, 12)
        self.assertTrue(cfg.trust_proxy_headers)

        app1 = create_app(cfg)
        app2 = create_app(cfg)
        self.assertIsNot(app1.state.rate_limiter, app2.state.rate_limiter)


class Wave1SecurityHardeningTests(unittest.TestCase):
    def test_c1_streaming_ingest_valid_invalid_magic_and_oversized(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            base = Path(tmpdir)
            dumps = base / "dumps"
            uploads = base / "uploads"
            dumps.mkdir(parents=True)
            uploads.mkdir(parents=True)
            source_db = build_sample_gcd_sqlite(base / "source.db")
            valid_bytes = source_db.read_bytes()

            cfg = Settings(
                data_dir=base,
                gcd_sqlite_path=dumps / "gcd.db",
                workbench_db_path=base / "workbench.db",
                gcd_dump_watch_dir=dumps,
                user_uploads_dir=uploads,
                max_dump_upload_mb=1,
            )
            fake_req = _FakeRequest(headers={"content-type": "multipart/form-data"})

            with (
                patch.object(api_main, "_active_settings", return_value=cfg),
                patch.dict(os.environ, {"GCD_SQLITE_PATH": str(dumps / "gcd.db")}, clear=False),
            ):
                # Invalid SQLite magic -> 400 INVALID_DUMP_FILE and no .part leftover
                with self.assertRaises(BadRequestError) as ctx_bad:
                    _run_coro(
                        ingest_dump(
                            request=fake_req,  # type: ignore[arg-type]
                            background_tasks=BackgroundTasks(),
                            file=_FakeUploadFile("bad.db", b"NOT_SQLITE_HEADER_BYTES"),  # type: ignore[arg-type]
                            dump_path=None,
                        )
                    )
                self.assertEqual(ctx_bad.exception.code, "INVALID_DUMP_FILE")
                self.assertEqual(list(dumps.glob("*.part")), [])

                # Oversized (> 1 MiB) -> 413 PAYLOAD_TOO_LARGE and no .part leftover
                oversized = b"SQLite format 3\x00" + (b"x" * (1024 * 1024))
                with self.assertRaises(WorkbenchError) as ctx_big:
                    _run_coro(
                        ingest_dump(
                            request=fake_req,  # type: ignore[arg-type]
                            background_tasks=BackgroundTasks(),
                            file=_FakeUploadFile("huge.db", oversized),  # type: ignore[arg-type]
                            dump_path=None,
                        )
                    )
                self.assertEqual(ctx_big.exception.status_code, 413)
                self.assertEqual(ctx_big.exception.code, "PAYLOAD_TOO_LARGE")
                self.assertEqual(list(dumps.glob("*.part")), [])

                # Valid SQLite upload -> succeeds, no .part leftover, no dump_path leaked
                resp = _run_coro(
                    ingest_dump(
                        request=fake_req,  # type: ignore[arg-type]
                        background_tasks=BackgroundTasks(),
                        file=_FakeUploadFile("uploaded.db", valid_bytes),  # type: ignore[arg-type]
                        dump_path=None,
                    )
                )
                self.assertNotIn("dump_path", resp)
                self.assertEqual(list(dumps.glob("*.part")), [])
                self.assertTrue((dumps / "uploaded.db").exists())

                status_resp = dump_status()
                self.assertNotIn("dump_path", status_resp)

    def test_c2_admin_token_guard_and_route_coverage(self) -> None:
        from backend.api.main import _require_admin_if_configured

        # Empty token -> local dev allowed
        cfg_open = Settings(admin_api_token="")
        with patch.object(api_main, "_active_settings", return_value=cfg_open):
            _require_admin_if_configured(_FakeRequest())  # type: ignore[arg-type]

        # Configured token -> reject missing/wrong, accept Bearer and X-Admin-Token
        cfg_locked = Settings(admin_api_token="top-secret-admin-token")
        with patch.object(api_main, "_active_settings", return_value=cfg_locked):
            for bad_headers in ({}, {"authorization": "Bearer wrong"}, {"x-admin-token": "wrong"}):
                with self.assertRaises(WorkbenchError) as ctx:
                    _require_admin_if_configured(_FakeRequest(headers=bad_headers))  # type: ignore[arg-type]
                self.assertEqual(ctx.exception.status_code, 401)
                self.assertEqual(ctx.exception.code, "ADMIN_AUTH_REQUIRED")

            _require_admin_if_configured(
                _FakeRequest(headers={"authorization": "Bearer top-secret-admin-token"})  # type: ignore[arg-type]
            )
            _require_admin_if_configured(
                _FakeRequest(headers={"x-admin-token": "top-secret-admin-token"})  # type: ignore[arg-type]
            )

        # Verify all 9 admin/destructive routes carry _require_admin_if_configured
        expected = {
            ("POST", "/api/dumps/ingest"),
            ("POST", "/api/dumps/scan"),
            ("DELETE", "/api/drafts/{draft_id}"),
            ("DELETE", "/api/collections/{collection_id}"),
            ("DELETE", "/api/benchmarks/{benchmark_id}"),
            ("POST", "/api/benchmarks/sync/email"),
            ("POST", "/api/benchmarks/reconcile-dump"),
            ("POST", "/api/harvesters/jobs/start"),
            ("POST", "/api/harvesters/jobs/{job_id}/cancel"),
        }
        from backend.api.main import router as api_router

        found: set[tuple[str, str]] = set()
        for full_path, route in _iter_all_routes(api_router.routes):
            dependant = getattr(route, "dependant", None)
            if dependant is None:
                continue
            deps = {d.call for d in dependant.dependencies}
            if _require_admin_if_configured in deps:
                for method in getattr(route, "methods", set()):
                    found.add((method, full_path))
        self.assertTrue(expected.issubset(found), f"Missing admin guard on: {expected - found}")
        openapi_paths = set(app.openapi().get("paths", {}).keys())
        self.assertTrue({p for _, p in expected}.issubset(openapi_paths))

    def test_h3_rate_limiter_cache_translate_and_upload_buckets(self) -> None:
        from backend.core.rate_limit import RateLimitMiddleware, SlidingWindowRateLimiter

        mw = RateLimitMiddleware(
            None,
            enabled=True,
            extract_per_min=5,
            harvester_per_min=1,
            upload_per_min=1,
            limiter=SlidingWindowRateLimiter(),
        )
        # translate_titles=false is NOT rate-limited
        for _ in range(3):
            s, hdrs, _ = RateLimitTests._invoke_middleware(
                mw, "GET", "/api/harvesters/cache/browse", query_string=b"translate_titles=false"
            )
            self.assertEqual(s, 200)
            self.assertNotIn("x-ratelimit-limit", hdrs)

        # translate_titles=true IS guarded under harvester bucket
        s1, h1, _ = RateLimitTests._invoke_middleware(
            mw, "GET", "/api/harvesters/cache/browse", query_string=b"translate_titles=TRUE"
        )
        s2, _, _ = RateLimitTests._invoke_middleware(
            mw, "GET", "/api/harvesters/cache/browse", query_string=b"foo=1&translate_titles=true"
        )
        self.assertEqual(s1, 200)
        self.assertEqual(h1["x-ratelimit-limit"], "1")
        self.assertEqual(s2, 429)

        # All 6 upload/sync/ingest/scan routes share upload bucket
        upload_paths = [
            "/api/collections/import",
            "/api/collections/col-1/sync",
            "/api/import/tsv",
            "/api/import/structured",
            "/api/dumps/ingest",
            "/api/dumps/scan",
        ]
        for idx, path in enumerate(upload_paths):
            fresh_mw = RateLimitMiddleware(
                None,
                enabled=True,
                upload_per_min=1,
                limiter=SlidingWindowRateLimiter(),
            )
            ip = f"198.51.100.{idx + 1}"
            r1, rh1, _ = RateLimitTests._invoke_middleware(
                fresh_mw, "POST", path, client_ip=ip
            )
            r2, _, _ = RateLimitTests._invoke_middleware(
                fresh_mw, "POST", path, client_ip=ip
            )
            self.assertEqual(r1, 200, f"{path} first request failed")
            self.assertEqual(rh1["x-ratelimit-limit"], "1")
            self.assertEqual(r2, 429, f"{path} second request was not rate-limited")

    def test_h4_extract_and_import_tsv_size_bounds(self) -> None:
        # /api/extract rejects > 10 images
        too_many = [_FakeUploadFile(f"p{i}.png", b"\x89PNG\r\n\x1a\n") for i in range(11)]
        with self.assertRaises(BadRequestError) as ctx_count:
            _run_coro(extract_draft(images=too_many))  # type: ignore[arg-type]
        self.assertEqual(ctx_count.exception.status_code, 400)
        self.assertEqual(ctx_count.exception.code, "TOO_MANY_IMAGES")

        # /api/extract rejects image > 15 MiB
        big_img = _FakeUploadFile("huge.png", b"\x89PNG" + (b"0" * (15 * 1024 * 1024)))
        with self.assertRaises(WorkbenchError) as ctx_img:
            _run_coro(extract_draft(images=[big_img]))  # type: ignore[arg-type]
        self.assertEqual(ctx_img.exception.status_code, 413)
        self.assertEqual(ctx_img.exception.code, "PAYLOAD_TOO_LARGE")

        # /api/import/tsv rejects issue_tsv > 5 MiB and sequences_tsv > 5 MiB
        big_tsv = b"a" * (5 * 1024 * 1024 + 1)
        with self.assertRaises(WorkbenchError) as ctx_issue:
            _run_coro(
                import_tsv(
                    issue_tsv=_FakeUploadFile("issue.tsv", big_tsv),  # type: ignore[arg-type]
                    sequences_tsv=_FakeUploadFile("seq.tsv", b"ok\n"),  # type: ignore[arg-type]
                )
            )
        self.assertEqual(ctx_issue.exception.status_code, 413)

        with self.assertRaises(WorkbenchError) as ctx_seq:
            _run_coro(
                import_tsv(
                    issue_tsv=_FakeUploadFile("issue.tsv", b"ok\n"),  # type: ignore[arg-type]
                    sequences_tsv=_FakeUploadFile("seq.tsv", big_tsv),  # type: ignore[arg-type]
                )
            )
        self.assertEqual(ctx_seq.exception.status_code, 413)

    def test_m6_limiter_eviction_and_cors_wildcard_credentials(self) -> None:
        from fastapi.middleware.cors import CORSMiddleware

        from backend.core.rate_limit import SlidingWindowRateLimiter

        now = [100.0]
        limiter = SlidingWindowRateLimiter(clock=lambda: now[0], max_tracked_keys=2)
        limiter.check("upload", "k1", limit=5)
        now[0] += 1.0
        limiter.check("upload", "k2", limit=5)
        now[0] += 1.0
        limiter.check("upload", "k3", limit=5)
        self.assertLessEqual(len(limiter._buckets), 2)
        self.assertNotIn(("upload", "k1"), limiter._buckets)
        self.assertIn(("upload", "k2"), limiter._buckets)
        self.assertIn(("upload", "k3"), limiter._buckets)

        wildcard_app = create_app(Settings(allowed_origins=("*",)))
        cors_mw = next(m for m in wildcard_app.user_middleware if m.cls is CORSMiddleware)
        self.assertFalse(cors_mw.kwargs.get("allow_credentials", True))

        strict_app = create_app(Settings(allowed_origins=("https://gcd.example.com",)))
        strict_cors = next(m for m in strict_app.user_middleware if m.cls is CORSMiddleware)
        self.assertTrue(strict_cors.kwargs.get("allow_credentials", False))


class Wave3InfraAndPermissionTests(unittest.TestCase):
    def test_h6_dump_watcher_permission_error_actionable_message(self) -> None:
        from backend.core.dump_watcher import (
            extract_sqlite_from_zip_safe,
            scan_watch_dir_for_dumps,
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            watch_dir = Path(tmpdir) / "dumps"
            watch_dir.mkdir(parents=True)
            source_db = build_sample_gcd_sqlite(Path(tmpdir) / "src.db")
            zip_path = watch_dir / "2026-12-01.zip"
            with zipfile.ZipFile(zip_path, "w") as zf:
                zf.write(source_db, arcname="2026-12-01.db")

            with patch.object(Path, "open", side_effect=PermissionError("denied")):
                with self.assertRaises(PermissionError) as ctx:
                    extract_sqlite_from_zip_safe(zip_path, watch_dir)
                self.assertIn("chown -R 10001:10001 data/dumps", str(ctx.exception))

                scan_res = scan_watch_dir_for_dumps(watch_dir)
                self.assertIsNone(scan_res["extracted_db"])
                self.assertTrue(
                    any("chown -R 10001:10001 data/dumps" in w for w in scan_res["warnings"])
                )

            with patch.object(Path, "glob", side_effect=PermissionError("dir denied")):
                scan_dir_err = scan_watch_dir_for_dumps(watch_dir)
                self.assertIsNone(scan_dir_err["newest_db"])
                self.assertTrue(
                    any("chown -R 10001:10001 data/dumps" in w for w in scan_dir_err["warnings"])
                )


if __name__ == "__main__":
    unittest.main()
