"""Unit tests for the OCR, barcode, indicia, and VLM extraction pipeline."""

from __future__ import annotations

import io
import json
import os
import sqlite3
import tempfile
import types
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

from backend.extractor import (
    ExtractionParseError,
    ExtractorConfig,
    GeminiVisionProvider,
    InvalidImageError,
    OllamaVisionProvider,
    ProviderAuthError,
    ProviderUnavailableError,
    decode_barcodes_from_images,
    extract_barcodes_from_text,
    extract_from_images,
    get_extractor_status,
    load_extractor_config,
    parse_indicia_and_credits,
    redact_secret,
    validate_image_upload,
    validate_ollama_base_url,
)
from backend.extractor.pipeline import _prepare_images_for_vlm, _snap_indicia_and_brand_to_gcd
from backend.extractor.providers import _parse_vlm_json_payload
from backend.tests.fixtures.sample_gcd import build_sample_gcd_sqlite
from shared.schemas.models import ExtractorProvider, IssueDraft, SequenceDraft, StoryType

VALID_JPEG = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00\xff\xd9"
VALID_PNG = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02\x00\x00\x00"
VALID_WEBP = b"RIFF\x18\x00\x00\x00WEBP" + b"\x00" * 16


class _FakeHttpResponse:
    def __init__(self, payload: dict[str, object] | str, status: int = 200) -> None:
        self._body = (
            payload.encode("utf-8")
            if isinstance(payload, str)
            else json.dumps(payload).encode("utf-8")
        )
        self.status = status

    def read(self) -> bytes:
        return self._body

    def __enter__(self) -> _FakeHttpResponse:
        return self

    def __exit__(self, *args: object) -> None:
        return None


class SecurityAndValidationTests(unittest.TestCase):
    def test_valid_image_magic_headers(self) -> None:
        jpg = validate_image_upload("cover.jpg", VALID_JPEG, declared_mime="image/jpeg")
        png = validate_image_upload("indicia.png", VALID_PNG, declared_mime="image/png")
        webp = validate_image_upload("credits.webp", VALID_WEBP, declared_mime="image/webp")
        self.assertEqual(jpg.image_format, "jpeg")
        self.assertEqual(png.image_format, "png")
        self.assertEqual(webp.image_format, "webp")

    def test_rejects_invalid_magic_bytes_and_empty_payload(self) -> None:
        with self.assertRaises(InvalidImageError):
            validate_image_upload("fake.jpg", b"not-a-real-jpeg-payload")
        with self.assertRaises(InvalidImageError):
            validate_image_upload("empty.png", b"")
        with self.assertRaises(InvalidImageError):
            extract_from_images([])

    def test_rejects_oversized_upload(self) -> None:
        oversized = VALID_JPEG + b"\x00" * 1024
        with self.assertRaises(InvalidImageError):
            validate_image_upload("big.jpg", oversized, max_bytes=512)

    def test_rejects_path_traversal_and_unsafe_filenames(self) -> None:
        unsafe_names = [
            "../secret.jpg",
            "subdir/../cover.png",
            "/etc/passwd.jpg",
            "\\Windows\\System32\\img.png",
            "C:\\Users\\cover.jpg",
            "folder/cover.jpg",
            "cover.jpg\x00.png",
            "payload.exe",
            "   ",
        ]
        for bad_name in unsafe_names:
            with self.subTest(bad_name=bad_name):
                with self.assertRaises(InvalidImageError):
                    validate_image_upload(bad_name, VALID_JPEG)

    def test_rejects_mismatched_declared_mime(self) -> None:
        with self.assertRaises(InvalidImageError):
            validate_image_upload("cover.jpg", VALID_JPEG, declared_mime="image/png")

    def test_ssrf_validation_for_ollama_base_url(self) -> None:
        self.assertEqual(
            validate_ollama_base_url("http://localhost:11434/"),
            "http://localhost:11434",
        )
        self.assertEqual(
            validate_ollama_base_url("https://ollama.internal.net:8443"),
            "https://ollama.internal.net:8443",
        )
        bad_urls = [
            "file:///etc/passwd",
            "ftp://localhost:21",
            "javascript:alert(1)",
            "http://169.254.169.254/latest/meta-data",
            "http://metadata.google.internal",
            "http://user:secret@localhost:11434",
            "http://localhost:11434?token=abc",
            "",
        ]
        for bad_url in bad_urls:
            with self.subTest(bad_url=bad_url):
                with self.assertRaises(ProviderUnavailableError):
                    validate_ollama_base_url(bad_url)

    def test_config_and_provider_redact_secrets(self) -> None:
        secret = "AIza" + "SySecretTestKey1234567890"
        with mock.patch.dict(
            os.environ,
            {
                "EXTRACTOR_PROVIDER": "gemini",
                "OLLAMA_BASE_URL": "http://localhost:11434",
                "OLLAMA_VISION_MODEL": "qwen2.5vl",
                "GEMINI_API_KEY": secret,
                "GEMINI_MODEL": "gemini-2.5-pro",
            },
            clear=False,
        ):
            cfg = load_extractor_config()
            self.assertEqual(cfg.provider, ExtractorProvider.GEMINI)
            self.assertEqual(cfg.gemini_model, "gemini-2.5-pro")
            self.assertNotIn(secret, repr(cfg))
            self.assertNotIn(secret, str(cfg))
            self.assertEqual(cfg.to_safe_dict()["gemini_api_key"], "[REDACTED]")

        provider = GeminiVisionProvider(api_key=secret)
        self.assertNotIn(secret, repr(provider))
        self.assertNotIn(secret, str(provider))
        self.assertNotIn(secret, redact_secret(f"error with {secret}", secret))


class BarcodeTests(unittest.TestCase):
    def test_extracts_valid_upc_addon_ean_and_isbns(self) -> None:
        sample = (
            "UPC 7 59606 08999 4 00111\n"
            "ISBN-13: 978-1-302-94567-1\n"
            "Older ISBN 0-7851-0738-X\n"
            "Invalid noise 123456789019\n"
        )
        res = extract_barcodes_from_text(sample)
        self.assertEqual(res.primary_barcode, "75960608999400111")
        self.assertEqual(res.primary_isbn, "9781302945671")
        self.assertIn("078510738X", res.detected_barcodes)
        self.assertNotIn("123456789019", res.detected_barcodes)

    def test_graceful_warning_when_native_barcode_libs_absent(self) -> None:
        img = validate_image_upload("barcode.jpg", VALID_JPEG)
        with mock.patch("backend.extractor.barcode._optional_import", return_value=None):
            res = decode_barcodes_from_images([img])
        self.assertEqual(res.detected_barcodes, [])
        self.assertTrue(any("zxingcpp/pyzbar" in w for w in res.warnings))

    def test_native_zxingcpp_decode_when_present(self) -> None:
        img = validate_image_upload("barcode.png", VALID_PNG)
        fake_pil_image = types.SimpleNamespace(open=lambda buf: object())
        fake_hit = types.SimpleNamespace(text="75960608999400111")
        fake_zxing = types.SimpleNamespace(read_barcodes=lambda pil_img: [fake_hit])

        def fake_import(name: str):
            if name == "PIL.Image":
                return fake_pil_image
            if name == "zxingcpp":
                return fake_zxing
            return None

        with mock.patch("backend.extractor.barcode._optional_import", side_effect=fake_import):
            res = decode_barcodes_from_images([img])
        self.assertEqual(res.primary_barcode, "75960608999400111")
        self.assertEqual(res.confidences[0].source, "barcode")
        self.assertFalse(res.confidences[0].needs_review)

    def test_real_zxingcpp_end_to_end_upca_decode(self) -> None:
        import PIL.Image
        import zxingcpp

        barcode_obj = zxingcpp.create_barcode("709853078012", zxingcpp.BarcodeFormat.UPCA)
        barcode_img = zxingcpp.write_barcode_to_image(barcode_obj, scale=3)
        buf = io.BytesIO()
        PIL.Image.fromarray(barcode_img).save(buf, format="PNG")
        png_bytes = buf.getvalue()

        validated = validate_image_upload("real_barcode.png", png_bytes)
        decoded = decode_barcodes_from_images([validated])
        self.assertEqual(decoded.primary_barcode, "709853078012")
        self.assertEqual(decoded.detected_barcodes, ["709853078012"])
        self.assertEqual(decoded.confidences[0].confidence, 0.98)
        self.assertEqual(decoded.confidences[0].source, "barcode")
        self.assertFalse(decoded.confidences[0].needs_review)

        extracted = extract_from_images(
            [("real_barcode.png", png_bytes)],
            provider=ExtractorProvider.NONE,
        )
        self.assertEqual(extracted.draft.barcode, "709853078012")
        self.assertEqual(extracted.detected_barcodes, ["709853078012"])
        barcode_confs = [c for c in extracted.confidences if c.field_path == "issue.barcode"]
        self.assertEqual(len(barcode_confs), 1)
        self.assertEqual(barcode_confs[0].confidence, 0.98)
        self.assertEqual(barcode_confs[0].source, "barcode")


class IndiciaParserTests(unittest.TestCase):
    def test_parses_bronze_age_marvel_indicia(self) -> None:
        indicia = (
            "THE AMAZING SPIDER-MAN Vol. 1, No. 252, May, 1984. "
            "Published monthly by MARVEL COMICS GROUP, 387 Park Avenue South, New York, N.Y. 10016. "
            "Price 60¢ per copy in the U.S. and 75¢ in Canada."
        )
        res = parse_indicia_and_credits(indicia)
        self.assertEqual(res.draft.volume, "1")
        self.assertEqual(res.draft.number, "252")
        self.assertEqual(res.draft.publication_date, "May 1984")
        self.assertEqual(res.draft.key_date, "1984-05-00")
        self.assertEqual(res.draft.indicia_frequency, "monthly")
        self.assertEqual(res.draft.indicia_publisher, "Marvel Comics Group")
        self.assertEqual(res.draft.price, "0.60 USD")

        for conf in res.confidences:
            self.assertEqual(conf.needs_review, conf.confidence < 0.85)

    def test_parses_modern_indicia_credits_and_barcodes(self) -> None:
        text = (
            "DAREDEVIL Vol. 8, No. 1, February 2023. "
            "Published Monthly by MARVEL WORLDWIDE, INC., a subsidiary of MARVEL ENTERTAINMENT, LLC. "
            "Price $4.99 US / $6.25 CAN. ISBN 978-1-302-94567-1. UPC 759606089994 00111.\n"
            "Script: Saladin Ahmed\n"
            "Pencils: Aaron Kuder\n"
            "Inks: Aaron Kuder\n"
            "Colors: Jesus Aburtov\n"
            "Letters: Clayton Cowles\n"
            "Editor: Devin Lewis\n"
        )
        res = parse_indicia_and_credits(text)
        self.assertEqual(res.draft.volume, "8")
        self.assertEqual(res.draft.number, "1")
        self.assertEqual(res.draft.publication_date, "February 2023")
        self.assertEqual(res.draft.indicia_publisher, "Marvel Worldwide, Inc.")
        self.assertEqual(res.draft.indicia_frequency, "monthly")
        self.assertEqual(res.draft.price, "4.99 USD")
        self.assertEqual(res.draft.isbn, "9781302945671")
        self.assertEqual(res.draft.barcode, "75960608999400111")
        self.assertEqual(res.draft.editing, "Devin Lewis")
        self.assertEqual(len(res.draft.sequences), 1)
        seq = res.draft.sequences[0]
        self.assertEqual(seq.story_type, StoryType.COMIC_STORY)
        self.assertEqual(seq.script, "Saladin Ahmed")
        self.assertEqual(seq.pencils, "Aaron Kuder")
        self.assertEqual(seq.inks, "Aaron Kuder")
        self.assertEqual(seq.colors, "Jesus Aburtov")
        self.assertEqual(seq.letters, "Clayton Cowles")
        self.assertEqual(seq.editing, "Devin Lewis")

    def test_ambiguous_artist_credit_flags_needs_review(self) -> None:
        text = (
            "BATMAN #404, February 1987. Published monthly by DC Comics, Inc., 666 Fifth Ave.\n"
            "Writer: Frank Miller\n"
            "Artist: David Mazzucchelli\n"
        )
        res = parse_indicia_and_credits(text)
        seq = res.draft.sequences[0]
        self.assertEqual(seq.script, "Frank Miller")
        self.assertEqual(seq.pencils, "David Mazzucchelli")
        self.assertEqual(seq.inks, "David Mazzucchelli")
        by_path = {c.field_path: c for c in res.confidences}
        self.assertFalse(by_path["sequences[0].script"].needs_review)
        self.assertTrue(by_path["sequences[0].pencils"].needs_review)
        self.assertTrue(by_path["sequences[0].inks"].needs_review)

    def test_preserves_existing_base_draft_fields(self) -> None:
        base = IssueDraft(gcd_issue_id=10002, series_name="Cosmic Rangers", number="2")
        res = parse_indicia_and_credits(
            "COSMIC RANGERS #99, June 1985. Price $0.75 US.",
            base_draft=base,
        )
        self.assertEqual(res.draft.gcd_issue_id, 10002)
        self.assertEqual(res.draft.series_name, "Cosmic Rangers")
        self.assertEqual(res.draft.number, "2")
        self.assertEqual(res.draft.publication_date, "June 1985")
        self.assertEqual(res.draft.price, "0.75 USD")


class ProviderAndPipelineTests(unittest.TestCase):
    def test_local_ocr_degrades_gracefully_without_native_libs(self) -> None:
        with mock.patch("backend.extractor.barcode._optional_import", return_value=None), mock.patch(
            "backend.extractor.providers._optional_import", return_value=None
        ):
            res = extract_from_images(
                [("cover.jpg", VALID_JPEG)],
                provider=ExtractorProvider.LOCAL_OCR,
            )
        self.assertEqual(res.provider, ExtractorProvider.LOCAL_OCR)
        self.assertTrue(any("zxingcpp/pyzbar" in w for w in res.warnings))
        self.assertTrue(any("pytesseract/paddleocr" in w for w in res.warnings))

    def test_noop_provider_returns_base_draft_with_warning(self) -> None:
        base = IssueDraft(gcd_issue_id=42, series_name="Test Series")
        res = extract_from_images(
            [("cover.png", VALID_PNG)],
            provider=ExtractorProvider.NONE,
            base_draft=base,
        )
        self.assertEqual(res.provider, ExtractorProvider.NONE)
        self.assertEqual(res.draft.gcd_issue_id, 42)
        self.assertTrue(any("none" in w.lower() for w in res.warnings))

    def test_local_ocr_with_mocked_pytesseract(self) -> None:
        fake_pil_image = types.SimpleNamespace(open=lambda buf: object())
        fake_tess = types.SimpleNamespace(
            image_to_string=lambda img: (
                "SAGA #1, March 2012. Published monthly by Image Comics, Inc. Price $2.99 US.\n"
                "Writer: Brian K. Vaughan\n"
                "Artist: Fiona Staples\n"
            )
        )

        def fake_import(name: str):
            if name == "PIL.Image":
                return fake_pil_image
            if name == "pytesseract":
                return fake_tess
            return None

        with mock.patch("backend.extractor.providers._optional_import", side_effect=fake_import), mock.patch(
            "backend.extractor.barcode._optional_import", return_value=None
        ):
            res = extract_from_images(
                [("indicia.jpg", VALID_JPEG)],
                provider=ExtractorProvider.LOCAL_OCR,
            )
        self.assertEqual(res.draft.number, "1")
        self.assertEqual(res.draft.publication_date, "March 2012")
        self.assertEqual(res.draft.indicia_publisher, "Image Comics, Inc")
        self.assertEqual(res.draft.price, "2.99 USD")
        self.assertEqual(res.draft.sequences[0].script, "Brian K. Vaughan")

    def test_mocked_ollama_http_call_and_parse(self) -> None:
        captured_requests: list[tuple[str, dict[str, object]]] = []

        def fake_urlopen(req, timeout=30.0):
            captured_requests.append((req.full_url, json.loads(req.data.decode("utf-8"))))
            vlm_json = {
                "series_name": "Cosmic Rangers",
                "number": "2",
                "publication_date": "June 1985",
                "price": "0.75 USD",
                "page_count": 36,
                "barcode": "75960608999400111",
                "sequences": [
                    {
                        "sequence_number": 1,
                        "story_type": "comic story",
                        "title": "Orbit Trap",
                        "script": "Alex Rivera",
                        "pencils": "Samira Chen",
                    }
                ],
                "confidences": {
                    "issue.series_name": 0.94,
                    "issue.price": 0.91,
                    "sequences[0].title": 0.78,
                },
            }
            return _FakeHttpResponse({"message": {"content": json.dumps(vlm_json)}})

        ollama = OllamaVisionProvider(
            base_url="http://localhost:11434",
            model="qwen2.5vl",
            urlopen_fn=fake_urlopen,
        )
        res = extract_from_images(
            [("cover.webp", VALID_WEBP)],
            provider=ExtractorProvider.OLLAMA,
            provider_instance=ollama,
        )
        self.assertEqual(captured_requests[0][0], "http://localhost:11434/api/chat")
        self.assertEqual(captured_requests[0][1]["model"], "qwen2.5vl")
        self.assertEqual(res.provider, ExtractorProvider.OLLAMA)
        self.assertEqual(res.draft.series_name, "Cosmic Rangers")
        self.assertEqual(res.draft.page_count, 36.0)
        self.assertIn("75960608999400111", res.detected_barcodes)
        conf_map = {c.field_path: c for c in res.confidences}
        self.assertFalse(conf_map["issue.series_name"].needs_review)
        self.assertTrue(conf_map["sequences[0].title"].needs_review)

    def test_ollama_malformed_json_raises_parse_error(self) -> None:
        def fake_urlopen(req, timeout=30.0):
            return _FakeHttpResponse({"message": {"content": "not valid json"}})

        ollama = OllamaVisionProvider(urlopen_fn=fake_urlopen)
        with self.assertRaises(ExtractionParseError):
            ollama.extract([validate_image_upload("cover.jpg", VALID_JPEG)])

    def test_ollama_unavailable_falls_back_gracefully_in_pipeline(self) -> None:
        def failing_urlopen(req, timeout=30.0):
            raise urllib.error.URLError("Connection refused")

        ollama = OllamaVisionProvider(urlopen_fn=failing_urlopen)
        with mock.patch("backend.extractor.barcode._optional_import", return_value=None), mock.patch(
            "backend.extractor.providers._optional_import", return_value=None
        ):
            res = extract_from_images(
                [("cover.jpg", VALID_JPEG)],
                provider=ExtractorProvider.OLLAMA,
                provider_instance=ollama,
            )
        self.assertEqual(res.provider, ExtractorProvider.LOCAL_OCR)
        self.assertTrue(any("fell back to local_ocr" in w for w in res.warnings))

    def test_mocked_gemini_uses_header_only_and_redacts_errors(self) -> None:
        secret = "AIza" + "SyFakeSecretValue987654321"
        captured: list[tuple[str, dict[str, str]]] = []

        def fake_urlopen(req, timeout=30.0):
            headers = {k.lower(): v for k, v in req.header_items()}
            captured.append((req.full_url, headers))
            payload = {
                "candidates": [
                    {
                        "content": {
                            "parts": [
                                {
                                    "text": json.dumps(
                                        {
                                            "series_name": "Starlight",
                                            "number": "5",
                                            "price": "3.99 USD",
                                            "raw_indicia_text": "Published monthly by Starlight Press.\nScript: Lee Park",
                                        }
                                    )
                                }
                            ]
                        }
                    }
                ]
            }
            return _FakeHttpResponse(payload)

        gemini = GeminiVisionProvider(api_key=secret, urlopen_fn=fake_urlopen)
        res = extract_from_images(
            [("indicia.png", VALID_PNG)],
            provider=ExtractorProvider.GEMINI,
            provider_instance=gemini,
        )
        url, headers = captured[0]
        self.assertNotIn("key=", url)
        self.assertNotIn(secret, url)
        self.assertEqual(headers.get("x-goog-api-key"), secret)
        self.assertEqual(res.provider, ExtractorProvider.GEMINI)
        self.assertEqual(res.draft.indicia_publisher, "Starlight Press")
        self.assertEqual(res.draft.sequences[0].script, "Lee Park")

        # Verify 401 HTTP error redacts secret from ProviderAuthError.
        def auth_error_urlopen(req, timeout=30.0):
            raise urllib.error.HTTPError(
                req.full_url,
                401,
                "Unauthorized",
                hdrs=None,
                fp=io.BytesIO(f"Invalid key {secret}".encode("utf-8")),
            )

        bad_gemini = GeminiVisionProvider(api_key=secret, urlopen_fn=auth_error_urlopen)
        with self.assertRaises(ProviderAuthError) as ctx:
            bad_gemini.extract([validate_image_upload("cover.jpg", VALID_JPEG)])
        self.assertNotIn(secret, str(ctx.exception))
        self.assertIn("[REDACTED]", str(ctx.exception))

        # Verify 503 error falls back in pipeline without leaking secret.
        def unavailable_urlopen(req, timeout=30.0):
            raise urllib.error.URLError(f"Service unreachable for key={secret}")

        down_gemini = GeminiVisionProvider(api_key=secret, urlopen_fn=unavailable_urlopen)
        cfg = ExtractorConfig(provider=ExtractorProvider.GEMINI, gemini_api_key=secret)
        with mock.patch("backend.extractor.barcode._optional_import", return_value=None), mock.patch(
            "backend.extractor.providers._optional_import", return_value=None
        ):
            fallback_res = extract_from_images(
                [("cover.jpg", VALID_JPEG)],
                provider=ExtractorProvider.GEMINI,
                provider_instance=down_gemini,
                config=cfg,
            )
        self.assertEqual(fallback_res.provider, ExtractorProvider.LOCAL_OCR)
        joined_warnings = "\n".join(fallback_res.warnings)
        self.assertNotIn(secret, joined_warnings)
        self.assertIn("[REDACTED]", joined_warnings)

    def test_gemini_missing_key_raises_provider_auth_error(self) -> None:
        gemini = GeminiVisionProvider(api_key="")
        with self.assertRaises(ProviderAuthError):
            gemini.extract([validate_image_upload("cover.jpg", VALID_JPEG)])

    def test_get_extractor_status_reports_capabilities_without_secret_leak(self) -> None:
        secret = "AIza" + "SyStatusSecretTestKey12345"
        cfg = ExtractorConfig(
            provider=ExtractorProvider.GEMINI,
            ollama_base_url="http://localhost:11434",
            ollama_vision_model="qwen2.5vl",
            gemini_api_key=secret,
            gemini_model="gemini-3.5-flash",
        )
        status = get_extractor_status(config=cfg)
        self.assertEqual(status.default_provider, ExtractorProvider.GEMINI)
        self.assertTrue(status.barcode_layer_ready)
        self.assertEqual(status.barcode_backend, "zxing-cpp")
        self.assertTrue(status.ollama_configured)
        self.assertEqual(status.ollama_model, "qwen2.5vl")
        self.assertTrue(status.gemini_server_key_configured)
        self.assertEqual(status.gemini_model, "gemini-3.5-flash")
        self.assertTrue(status.gemini_byok_supported)
        serialized = status.model_dump_json()
        self.assertNotIn(secret, serialized)
        self.assertNotIn("AIza", serialized)

    def test_per_request_byok_api_key_override_and_redaction(self) -> None:
        byok_key = "AIza" + "SyByokOverrideTestKey98765"
        server_cfg = ExtractorConfig(
            provider=ExtractorProvider.LOCAL_OCR,
            gemini_api_key="",
            gemini_model="gemini-3.5-flash",
        )
        captured: list[tuple[str, dict[str, str]]] = []

        def fake_urlopen(req, timeout=30.0):
            headers = {k.lower(): v for k, v in req.header_items()}
            captured.append((req.full_url, headers))
            return _FakeHttpResponse(
                {
                    "candidates": [
                        {
                            "content": {
                                "parts": [
                                    {
                                        "text": json.dumps(
                                            {
                                                "series_name": "BYOK Comics",
                                                "number": "1",
                                                "price": "4.99 USD",
                                            }
                                        )
                                    }
                                ]
                            }
                        }
                    ]
                }
            )

        with mock.patch.dict(os.environ, {"GEMINI_API_KEY": ""}, clear=False), mock.patch(
            "urllib.request.urlopen", side_effect=fake_urlopen
        ):
            res = extract_from_images(
                [("cover.png", VALID_PNG)],
                provider=ExtractorProvider.GEMINI,
                config=server_cfg,
                api_key_override=byok_key,
            )
            self.assertEqual(os.environ.get("GEMINI_API_KEY", ""), "")

        self.assertEqual(server_cfg.gemini_api_key, "")
        self.assertEqual(res.provider, ExtractorProvider.GEMINI)
        self.assertEqual(res.draft.series_name, "BYOK Comics")
        self.assertEqual(captured[0][1].get("x-goog-api-key"), byok_key)
        self.assertNotIn("key=", captured[0][0])

        # Verify BYOK key is redacted on simulated auth error.
        def auth_fail_urlopen(req, timeout=30.0):
            raise urllib.error.HTTPError(
                req.full_url,
                403,
                "Forbidden",
                hdrs=None,
                fp=io.BytesIO(f"Rejected key {byok_key}".encode("utf-8")),
            )

        with mock.patch("urllib.request.urlopen", side_effect=auth_fail_urlopen):
            with self.assertRaises(ProviderAuthError) as ctx:
                extract_from_images(
                    [("cover.png", VALID_PNG)],
                    provider=ExtractorProvider.GEMINI,
                    config=server_cfg,
                    api_key_override=byok_key,
                )
        self.assertNotIn(byok_key, str(ctx.exception))
        self.assertIn("[REDACTED]", str(ctx.exception))

        # Verify BYOK key is redacted in fallback warnings when Gemini is unavailable.
        def net_fail_urlopen(req, timeout=30.0):
            raise urllib.error.URLError(f"Downstream timeout with {byok_key}")

        with mock.patch("urllib.request.urlopen", side_effect=net_fail_urlopen):
            fallback_res = extract_from_images(
                [("cover.png", VALID_PNG)],
                provider=ExtractorProvider.GEMINI,
                config=server_cfg,
                api_key_override=byok_key,
            )
        self.assertEqual(fallback_res.provider, ExtractorProvider.LOCAL_OCR)
        joined_warnings = "\n".join(fallback_res.warnings)
        self.assertNotIn(byok_key, joined_warnings)
        self.assertIn("[REDACTED]", joined_warnings)

    def test_default_timeout_is_60_seconds(self) -> None:
        self.assertEqual(ExtractorConfig().request_timeout_seconds, 60.0)
        self.assertEqual(load_extractor_config().request_timeout_seconds, 60.0)
        self.assertEqual(OllamaVisionProvider().timeout_seconds, 60.0)
        self.assertEqual(GeminiVisionProvider(api_key="test-key").timeout_seconds, 60.0)

    def test_cover_zero_protection_when_vlm_returns_story_at_seq_zero(self) -> None:
        base_draft = IssueDraft(
            series_name="Ascension",
            number="4",
            sequences=[
                SequenceDraft(
                    sequence_number=0,
                    story_type=StoryType.COVER,
                    pencils="Samira Chen",
                    no_script=True,
                    no_letters=True,
                )
            ],
        )
        vlm_payload = json.dumps(
            {
                "no_barcode": True,
                "sequences": [
                    {
                        "sequence_number": 0,
                        "story_type": "comic story",
                        "title": "Arrival at Sector 9",
                        "title_inferred": True,
                        "script": "Alex Rivera",
                        "pencils": "Samira Chen",
                    }
                ],
            }
        )
        parsed = _parse_vlm_json_payload(
            vlm_payload,
            provider_type=ExtractorProvider.GEMINI,
            base_draft=base_draft,
        )
        self.assertTrue(parsed.draft.no_barcode)
        self.assertEqual(len(parsed.draft.sequences), 2)
        cover_seq = parsed.draft.sequences[0]
        story_seq = parsed.draft.sequences[1]
        self.assertEqual(cover_seq.sequence_number, 0)
        self.assertEqual(cover_seq.story_type, StoryType.COVER)
        self.assertEqual(cover_seq.title, "")
        self.assertTrue(cover_seq.no_script)
        self.assertEqual(story_seq.sequence_number, 1)
        self.assertEqual(story_seq.story_type, StoryType.COMIC_STORY)
        self.assertEqual(story_seq.title, "Arrival at Sector 9")
        self.assertTrue(story_seq.title_inferred)
        self.assertEqual(story_seq.script, "Alex Rivera")

    def test_gemini_includes_per_image_labels_and_base_draft_context(self) -> None:
        secret = "AIza" + "SyLabelContextTestKey12345"
        captured_bodies: list[dict[str, object]] = []

        def fake_urlopen(req, timeout=60.0):
            captured_bodies.append(json.loads(req.data.decode("utf-8")))
            return _FakeHttpResponse(
                {
                    "candidates": [
                        {
                            "content": {
                                "parts": [
                                    {
                                        "text": json.dumps(
                                            {
                                                "price": "2.99 USD",
                                                "sequences": [
                                                    {
                                                        "sequence_number": 1,
                                                        "story_type": "comic story",
                                                        "script": "Alex Rivera",
                                                    }
                                                ],
                                            }
                                        )
                                    }
                                ]
                            }
                        }
                    ]
                }
            )

        base_draft = IssueDraft(
            series_name="Ascension",
            number="4",
            sequences=[SequenceDraft(sequence_number=0, story_type=StoryType.COVER)],
        )
        gemini = GeminiVisionProvider(api_key=secret, urlopen_fn=fake_urlopen)
        extract_from_images(
            [("cover.png", VALID_PNG), ("indicia.png", VALID_PNG)],
            provider=ExtractorProvider.GEMINI,
            base_draft=base_draft,
            provider_instance=gemini,
            image_labels=["Front Cover", "Indicia Box"],
        )
        parts = captured_bodies[0]["contents"][0]["parts"]  # type: ignore[index]
        prompt_text = parts[0]["text"]  # type: ignore[index]
        self.assertIn("STRICT NO-HALLUCINATION", prompt_text)
        self.assertIn("Photo 1: Front Cover", prompt_text)
        self.assertIn("Photo 2: Indicia Box", prompt_text)
        self.assertIn("Already known in GCD: series=Ascension, #4", prompt_text)
        self.assertEqual(parts[1], {"text": "Image 1 (Front Cover):"})
        self.assertIn("inline_data", parts[2])
        self.assertEqual(parts[3], {"text": "Image 2 (Indicia Box):"})
        self.assertIn("inline_data", parts[4])

    def test_exif_transpose_and_resize_preserve_full_res_barcode(self) -> None:
        import PIL.Image
        import zxingcpp

        # Build a 2600x1300 image with EXIF Orientation=6 (90° CW -> becomes 1300x2600 -> resized to 1024x2048)
        # while embedding a crisp UPC-A barcode on the full-resolution image.
        bc_obj = zxingcpp.create_barcode("709853078012", zxingcpp.BarcodeFormat.UPCA)
        bc_img = PIL.Image.fromarray(zxingcpp.write_barcode_to_image(bc_obj, scale=4)).convert("RGB")
        canvas = PIL.Image.new("RGB", (2600, 1300), "white")
        canvas.paste(bc_img, (100, 100))
        exif = PIL.Image.Exif()
        exif[0x0112] = 6
        buf = io.BytesIO()
        canvas.save(buf, format="JPEG", exif=exif, quality=95)
        raw_jpeg = buf.getvalue()

        seen_vlm_dims: list[tuple[int, int]] = []

        class _InspectingGeminiProvider:
            provider_type = ExtractorProvider.GEMINI

            def extract(self, images, base_draft=None, image_labels=None):
                for img in images:
                    with PIL.Image.open(io.BytesIO(img.data)) as im:
                        seen_vlm_dims.append(im.size)
                return GeminiVisionProvider(
                    api_key="AIza" + "SyDummyKeyForInspect12345",
                    urlopen_fn=lambda req, timeout=60.0: _FakeHttpResponse(
                        {
                            "candidates": [
                                {"content": {"parts": [{"text": json.dumps({"number": "4"})}]}}
                            ]
                        }
                    ),
                ).extract(images, base_draft=base_draft, image_labels=image_labels)

        res = extract_from_images(
            [("rotated_highres.jpg", raw_jpeg)],
            provider=ExtractorProvider.GEMINI,
            provider_instance=_InspectingGeminiProvider(),
        )
        # Original full-res decode still found the UPC-A barcode cleanly.
        self.assertEqual(res.draft.barcode, "709853078012")
        self.assertIn("709853078012", res.detected_barcodes)
        # VLM received EXIF-transposed (portrait) and downscaled (max_edge=2048) image.
        self.assertEqual(seen_vlm_dims, [(1024, 2048)])

    def test_gcd_sqlite_snapping_indicia_publisher_and_brand(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = build_sample_gcd_sqlite(Path(tmpdir) / "sample_gcd.db")
            vlm_json = {
                "indicia_publisher": "Starlight Publishing Group Inc",
                "brand": "Starlight Delux",
                "price": "0.75 USD",
            }
            ollama = OllamaVisionProvider(
                urlopen_fn=lambda req, timeout=60.0: _FakeHttpResponse(
                    {"message": {"content": json.dumps(vlm_json)}}
                )
            )
            res = extract_from_images(
                [("indicia.png", VALID_PNG)],
                provider=ExtractorProvider.OLLAMA,
                base_draft=IssueDraft(gcd_series_id=1000),
                provider_instance=ollama,
                gcd_dump_path=db_path,
            )

        self.assertEqual(res.draft.indicia_publisher, "Starlight Publishing Group, Inc.")
        self.assertEqual(res.draft.brand, "Starlight Deluxe")
        self.assertTrue(any("Normalized indicia_publisher" in w for w in res.warnings))
        self.assertTrue(any("Normalized brand" in w for w in res.warnings))

    def test_barcode_addon_read_and_upgrades_12_digit_to_17_digit(self) -> None:
        class _FakeAddOnEnum:
            Read = "READ_ADD_ON"

        class _FakeHit:
            def __init__(self, text: str) -> None:
                self.text = text

        seen_kwargs: list[dict[str, object]] = []
        call_count = 0

        class _FakeZxing:
            EanAddOnSymbol = _FakeAddOnEnum

            @staticmethod
            def read_barcodes(pil_img, **kwargs):
                nonlocal call_count
                call_count += 1
                seen_kwargs.append(kwargs)
                if call_count == 1:
                    return [_FakeHit("0709853022251")]
                return [_FakeHit("070985302225101411")]

        class _FakePilImage:
            @staticmethod
            def open(buf):
                return object()

        def _fake_optional_import(name: str):
            if name == "PIL.Image":
                return _FakePilImage
            if name == "zxingcpp":
                return _FakeZxing
            return None

        with unittest.mock.patch(
            "backend.extractor.barcode._optional_import",
            side_effect=_fake_optional_import,
        ):
            images = [
                validate_image_upload("cover.png", VALID_PNG),
                validate_image_upload("barcode.png", VALID_PNG),
            ]
            res = decode_barcodes_from_images(images)

        self.assertEqual(res.primary_barcode, "70985302225101411")
        self.assertIn("70985302225101411", res.detected_barcodes)
        self.assertTrue(
            all(kw.get("ean_add_on_symbol") == "READ_ADD_ON" for kw in seen_kwargs)
        )
        bc_confs = [c for c in res.confidences if c.field_path == "issue.barcode"]
        self.assertEqual(len(bc_confs), 1)
        self.assertEqual(bc_confs[0].value, "70985302225101411")

    def test_multi_brand_snapping_uses_emblem_group_and_avoids_cross_publisher_fuzzy_leak(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "real_brand_schema.db"
            conn = sqlite3.connect(db_path)
            try:
                conn.executescript(
                    """
                    CREATE TABLE gcd_publisher (id INTEGER PRIMARY KEY, name TEXT, deleted INTEGER DEFAULT 0);
                    CREATE TABLE gcd_series (id INTEGER PRIMARY KEY, name TEXT, publisher_id INTEGER, deleted INTEGER DEFAULT 0);
                    CREATE TABLE gcd_brand_group (id INTEGER PRIMARY KEY, name TEXT, parent_id INTEGER, deleted INTEGER DEFAULT 0);
                    CREATE TABLE gcd_brand (id INTEGER PRIMARY KEY, name TEXT, deleted INTEGER DEFAULT 0);
                    CREATE TABLE gcd_brand_emblem_group (id INTEGER PRIMARY KEY, brand_id INTEGER, brandgroup_id INTEGER);
                    """
                )
                conn.executemany(
                    "INSERT INTO gcd_publisher (id, name) VALUES (?, ?)",
                    [(14, "Image"), (99, "Other Publisher")],
                )
                conn.execute(
                    "INSERT INTO gcd_series (id, name, publisher_id) VALUES (?, ?, ?)",
                    (106740, "Test Image Series", 14),
                )
                conn.executemany(
                    "INSERT INTO gcd_brand_group (id, name, parent_id) VALUES (?, ?, ?)",
                    [(50, "Image Group", 14), (90, "Other Group", 99)],
                )
                conn.executemany(
                    "INSERT INTO gcd_brand (id, name) VALUES (?, ?)",
                    [(1, "Image"), (2, "Image Deluxe"), (3, "Generation Comics")],
                )
                conn.executemany(
                    "INSERT INTO gcd_brand_emblem_group (id, brand_id, brandgroup_id) VALUES (?, ?, ?)",
                    [(1, 1, 50), (2, 2, 50), (3, 3, 90)],
                )
                conn.commit()
            finally:
                conn.close()

            # Unmatched token "Giant Generator" must NEVER fuzzy-snap across unrelated publishers to "Generation Comics".
            draft_unmatched = IssueDraft(
                gcd_series_id=106740,
                publisher_name="Image",
                brand="Giant Generator; image",
            )
            notes = _snap_indicia_and_brand_to_gcd(draft_unmatched, db_path, [])
            self.assertEqual(draft_unmatched.brand, "Giant Generator; Image")
            self.assertTrue(any("Normalized brand" in n for n in notes))

            # Publisher-scoped strict fuzzy match (>=90) still works cleanly.
            draft_typo = IssueDraft(
                gcd_series_id=106740,
                publisher_name="Image",
                brand="Image Delux; Image",
            )
            _snap_indicia_and_brand_to_gcd(draft_typo, db_path, [])
            self.assertEqual(draft_typo.brand, "Image Deluxe; Image")

    def test_guarantees_comic_story_at_seq_1_alongside_cover_and_backmatter(self) -> None:
        vlm_payload = json.dumps(
            {
                "sequences": [
                    {
                        "sequence_number": 0,
                        "story_type": "cover",
                        "pencils": "Matteo Scalera",
                        "no_script": True,
                        "no_letters": True,
                    },
                    {
                        "sequence_number": 1,
                        "story_type": "letters page",
                        "letters": "typeset",
                    },
                ],
                "script": "Rick Remender",
                "pencils": "Matteo Scalera",
            }
        )
        parsed = _parse_vlm_json_payload(
            vlm_payload,
            provider_type=ExtractorProvider.GEMINI,
        )
        self.assertEqual(
            [(s.sequence_number, s.story_type) for s in parsed.draft.sequences],
            [
                (0, StoryType.COVER),
                (1, StoryType.COMIC_STORY),
                (2, StoryType.LETTERS_PAGE),
            ],
        )
        self.assertEqual(parsed.draft.sequences[1].script, "Rick Remender")
        self.assertEqual(parsed.draft.sequences[1].pencils, "Matteo Scalera")
        self.assertEqual(parsed.draft.sequences[2].letters, "typeset")
        conf_by_path = {c.field_path: c.value for c in parsed.confidences}
        self.assertEqual(conf_by_path["sequences[1].script"], "Rick Remender")
        self.assertEqual(conf_by_path["sequences[2].letters"], "typeset")

    def test_auto_infer_gcd_issue_id_pre_vlm_from_barcode(self) -> None:
        import PIL.Image
        import zxingcpp

        bc_obj = zxingcpp.create_barcode("709853078012", zxingcpp.BarcodeFormat.UPCA)
        bc_img = zxingcpp.write_barcode_to_image(bc_obj, scale=3)
        buf = io.BytesIO()
        PIL.Image.fromarray(bc_img).save(buf, format="PNG")
        png_bytes = buf.getvalue()

        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "dummy_gcd.db"
            sqlite3.connect(db_path).close()

            seen_base_issue_ids: list[int | None] = []

            class _InspectingProvider:
                provider_type = ExtractorProvider.OLLAMA

                def extract(self, images, base_draft=None, image_labels=None):
                    seen_base_issue_ids.append(base_draft.gcd_issue_id if base_draft else None)
                    return OllamaVisionProvider(
                        urlopen_fn=lambda req, timeout=60.0: _FakeHttpResponse(
                            {"message": {"content": json.dumps({"price": "3.99 USD"})}}
                        )
                    ).extract(images, base_draft=base_draft, image_labels=image_labels)

            def fake_resolve(dump_path, **kwargs):
                if kwargs.get("barcode") == "709853078012":
                    return (2170806, "Auto-matched GCD Issue #2170806 by exact barcode.")
                return (None, None)

            def fake_load(dump_path, issue_id):
                return IssueDraft(
                    gcd_issue_id=issue_id,
                    gcd_series_id=106740,
                    series_name="Ascension",
                    publisher_name="Image",
                    number="4",
                    barcode="709853078012",
                )

            with mock.patch(
                "backend.extractor.pipeline._load_gcd_draft_helpers",
                return_value=(fake_resolve, fake_load),
            ):
                res = extract_from_images(
                    [("barcode.png", png_bytes)],
                    provider=ExtractorProvider.OLLAMA,
                    provider_instance=_InspectingProvider(),
                    gcd_dump_path=db_path,
                )

        self.assertEqual(seen_base_issue_ids, [2170806])
        self.assertEqual(res.draft.gcd_issue_id, 2170806)
        self.assertEqual(res.draft.gcd_series_id, 106740)
        self.assertEqual(res.draft.series_name, "Ascension")
        self.assertEqual(res.draft.price, "3.99 USD")
        self.assertTrue(any("2170806" in w for w in res.warnings))

    def test_auto_infer_gcd_issue_id_post_vlm_from_series_and_number(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "dummy_gcd.db"
            sqlite3.connect(db_path).close()

            vlm_json = {
                "series_name": "Cosmic Rangers",
                "number": "2",
                "publisher_name": "Starlight Comics",
                "publication_date": "June 1985",
                "price": "0.75 USD",
            }
            ollama = OllamaVisionProvider(
                urlopen_fn=lambda req, timeout=60.0: _FakeHttpResponse(
                    {"message": {"content": json.dumps(vlm_json)}}
                )
            )
            captured_queries: list[dict[str, object]] = []

            def fake_resolve(dump_path, **kwargs):
                captured_queries.append(kwargs)
                if (
                    kwargs.get("series_name") == "Cosmic Rangers"
                    and kwargs.get("number") == "2"
                    and kwargs.get("publication_year") == 1985
                ):
                    return (10002, "Auto-matched GCD Issue #10002 from series+number.")
                return (None, None)

            def fake_load(dump_path, issue_id):
                return IssueDraft(
                    gcd_issue_id=10002,
                    gcd_series_id=1000,
                    series_name="Cosmic Rangers",
                    publisher_name="Starlight Comics",
                    number="2",
                    publication_date="September 1985",
                    page_count=36.0,
                    indicia_publisher="Starlight Publishing Group, Inc.",
                )

            with mock.patch(
                "backend.extractor.pipeline._load_gcd_draft_helpers",
                return_value=(fake_resolve, fake_load),
            ):
                res = extract_from_images(
                    [("cover.png", VALID_PNG)],
                    provider=ExtractorProvider.OLLAMA,
                    provider_instance=ollama,
                    gcd_dump_path=db_path,
                )

        self.assertEqual(captured_queries[-1]["publication_year"], 1985)
        self.assertEqual(res.draft.gcd_issue_id, 10002)
        self.assertEqual(res.draft.gcd_series_id, 1000)
        # VLM-extracted publication_date was NOT clobbered; blank page_count/indicia_publisher WERE filled.
        self.assertEqual(res.draft.publication_date, "June 1985")
        self.assertEqual(res.draft.page_count, 36.0)
        self.assertEqual(res.draft.indicia_publisher, "Starlight Publishing Group, Inc.")
        self.assertTrue(any("10002" in w for w in res.warnings))

    def test_extracts_variant_rating_printer_flag_and_clears_credits_blank_feature(self) -> None:
        vlm_payload = json.dumps(
            {
                "series_name": "Seven To Eternity",
                "number": "14",
                "variant_name": "Cover A",
                "rating": "RATED T / TEEN",
                "no_rating": False,
                "indicia_printer_not_printed": True,
                "sequences": [
                    {
                        "sequence_number": 0,
                        "story_type": "cover",
                        "feature": "Seven To Eternity",
                        "pencils": "Jerome Opeña",
                        "no_script": True,
                        "no_letters": True,
                    },
                    {
                        "sequence_number": 1,
                        "story_type": "credits, title page",
                        "feature": "Seven To Eternity",
                        "title": "Credits",
                    },
                    {
                        "sequence_number": 2,
                        "story_type": "comic story",
                        "feature": "Seven To Eternity",
                        "script": "Rick Remender",
                    },
                    {
                        "sequence_number": 3,
                        "story_type": "blank page(s)",
                        "feature": "Seven To Eternity",
                    },
                ],
            }
        )
        parsed = _parse_vlm_json_payload(
            vlm_payload,
            provider_type=ExtractorProvider.GEMINI,
        )
        self.assertEqual(parsed.draft.variant_name, "Cover A")
        self.assertEqual(parsed.draft.rating, "RATED T / TEEN")
        self.assertFalse(parsed.draft.no_rating)
        self.assertTrue(parsed.draft.indicia_printer_not_printed)
        self.assertEqual(parsed.draft.sequences[0].feature, "Seven To Eternity")
        self.assertEqual(parsed.draft.sequences[1].story_type, StoryType.CREDITS_TITLE_PAGE)
        self.assertEqual(parsed.draft.sequences[1].feature, "")
        self.assertEqual(parsed.draft.sequences[2].feature, "Seven To Eternity")
        self.assertEqual(parsed.draft.sequences[3].story_type, StoryType.BLANK_PAGES)
        self.assertEqual(parsed.draft.sequences[3].feature, "")
        conf_paths = {c.field_path for c in parsed.confidences}
        self.assertIn("issue.variant_name", conf_paths)
        self.assertIn("issue.rating", conf_paths)
        self.assertNotIn("sequences[1].feature", conf_paths)
        self.assertNotIn("sequences[3].feature", conf_paths)

    def test_deduplicates_duplicate_sequence_editing_and_preserves_distinct_editor(self) -> None:
        vlm_payload = json.dumps(
            {
                "series_name": "Anthology Tales",
                "number": "1",
                "editing": "Will Dennis; Tyler Jennes (assistant editor); Erika Schnatz (production design)",
                "sequences": [
                    {
                        "sequence_number": 0,
                        "story_type": "cover",
                        "pencils": "Jerome Opeña",
                        "editing": "Will Dennis",
                    },
                    {
                        "sequence_number": 1,
                        "story_type": "comic story",
                        "script": "Rick Remender",
                        "editing": "Will Dennis; Tyler Jennes (assistant editor)",
                    },
                    {
                        "sequence_number": 2,
                        "story_type": "comic story",
                        "title": "Backup Story",
                        "script": "Guest Writer",
                        "editing": "Jamie S. Rich",
                    },
                ],
            }
        )
        parsed = _parse_vlm_json_payload(
            vlm_payload,
            provider_type=ExtractorProvider.GEMINI,
        )
        self.assertEqual(parsed.draft.sequences[0].editing, "")
        self.assertTrue(parsed.draft.sequences[0].no_editing)
        self.assertEqual(parsed.draft.sequences[1].editing, "")
        self.assertTrue(parsed.draft.sequences[1].no_editing)
        self.assertEqual(parsed.draft.sequences[2].editing, "Jamie S. Rich")
        self.assertFalse(parsed.draft.sequences[2].no_editing)
        conf_paths = {c.field_path for c in parsed.confidences}
        self.assertNotIn("sequences[0].editing", conf_paths)
        self.assertNotIn("sequences[1].editing", conf_paths)
        self.assertIn("sequences[2].editing", conf_paths)

    def test_gemini_503_and_429_fallback_succeeds_on_flash_lite(self) -> None:
        secret = "AIza" + "SyFallbackTestKey1234567890"
        attempt_urls: list[str] = []

        def fake_urlopen(req, timeout=60.0):
            attempt_urls.append(req.full_url)
            if len(attempt_urls) == 1:
                raise urllib.error.HTTPError(
                    req.full_url,
                    503,
                    "Service Unavailable",
                    hdrs=None,
                    fp=io.BytesIO(f"Overloaded for {secret}".encode("utf-8")),
                )
            return _FakeHttpResponse(
                {
                    "candidates": [
                        {
                            "content": {
                                "parts": [
                                    {
                                        "text": json.dumps(
                                            {
                                                "series_name": "Resilient Comics",
                                                "number": "7",
                                                "price": "3.99 USD",
                                            }
                                        )
                                    }
                                ]
                            }
                        }
                    ]
                }
            )

        gemini = GeminiVisionProvider(
            api_key=secret,
            model="gemini-3.5-flash",
            urlopen_fn=fake_urlopen,
        )
        out = gemini.extract([validate_image_upload("cover.png", VALID_PNG)])
        self.assertEqual(len(attempt_urls), 2)
        self.assertIn("/gemini-3.5-flash:generateContent", attempt_urls[0])
        self.assertIn("/gemini-3.5-flash-lite:generateContent", attempt_urls[1])
        self.assertEqual(out.draft.series_name, "Resilient Comics")
        self.assertTrue(any("gemini-3.5-flash-lite" in w for w in out.warnings))

        # Verify all fallback models failing raises ProviderUnavailableError with redacted secret.
        def always_429(req, timeout=60.0):
            raise urllib.error.HTTPError(
                req.full_url,
                429,
                "Too Many Requests",
                hdrs=None,
                fp=io.BytesIO(f"Quota hit for {secret}".encode("utf-8")),
            )

        exhausted = GeminiVisionProvider(
            api_key=secret,
            model="gemini-3.5-flash",
            urlopen_fn=always_429,
        )
        with self.assertRaises(ProviderUnavailableError) as ctx:
            exhausted.extract([validate_image_upload("cover.png", VALID_PNG)])
        self.assertNotIn(secret, str(ctx.exception))

    def test_gemini_401_403_raises_immediately_without_fallback(self) -> None:
        secret = "AIza" + "SyAuthImmediateFail1234567"
        for status_code in (401, 403):
            attempt_urls: list[str] = []

            def auth_fail(req, timeout=60.0, code=status_code):
                attempt_urls.append(req.full_url)
                raise urllib.error.HTTPError(
                    req.full_url,
                    code,
                    "Forbidden",
                    hdrs=None,
                    fp=io.BytesIO(f"Invalid key {secret}".encode("utf-8")),
                )

            gemini = GeminiVisionProvider(
                api_key=secret,
                model="gemini-3.5-flash",
                urlopen_fn=auth_fail,
            )
            with self.subTest(status_code=status_code):
                with self.assertRaises(ProviderAuthError) as ctx:
                    gemini.extract([validate_image_upload("cover.png", VALID_PNG)])
                self.assertEqual(len(attempt_urls), 1)
                self.assertNotIn(secret, str(ctx.exception))
                self.assertIn("[REDACTED]", str(ctx.exception))

    def test_security_ssrf_and_corrupted_or_exif_oriented_image_safety(self) -> None:
        for bad_url in (
            "http://0.0.0.0:11434",
            "http://[::]:11434",
            "http://[fe80::1]:11434",
            "gopher://127.0.0.1:11434",
            "http://localhost:11434\nX-Inject: 1",
        ):
            with self.subTest(bad_url=bad_url):
                with self.assertRaises(ProviderUnavailableError):
                    validate_ollama_base_url(bad_url)

        # Corrupted payload with valid JPEG magic header should not crash _prepare_images_for_vlm.
        corrupt_jpg = validate_image_upload("corrupt.jpg", b"\xff\xd8\xff" + b"\x00" * 64)
        prepared_corrupt = _prepare_images_for_vlm([corrupt_jpg])
        self.assertEqual(prepared_corrupt[0].data, corrupt_jpg.data)

        # EXIF Orientation=8 (270° CW -> swaps 1200x800 to 800x1200) is safely transposed.
        import PIL.Image

        canvas = PIL.Image.new("RGB", (1200, 800), "white")
        exif = PIL.Image.Exif()
        exif[0x0112] = 8
        buf = io.BytesIO()
        canvas.save(buf, format="JPEG", exif=exif, quality=90)
        oriented = validate_image_upload("oriented.jpg", buf.getvalue())
        prepared_oriented = _prepare_images_for_vlm([oriented])
        with PIL.Image.open(io.BytesIO(prepared_oriented[0].data)) as out_img:
            self.assertEqual(out_img.size, (800, 1200))

    def test_barcode_2digit_vs_5digit_addon_and_isbn13_normalization(self) -> None:
        # 2-digit UPC add-on (14 digits) vs 5-digit UPC add-on (17 digits) + ISBN-13 / ISBN-10 lowercase x.
        res_2digit = extract_barcodes_from_text("UPC: 7 59606 08999 4 01\nISBN: 0-7851-0738-x\n")
        self.assertEqual(res_2digit.primary_barcode, "75960608999401")
        self.assertEqual(res_2digit.primary_isbn, "078510738X")

        res_isbn13 = extract_barcodes_from_text(
            "ISBN-13: 978-1-302-94567-1\nBad ISBN-13: 978-1-302-94567-9\nUPC 759606089994 00111\n"
        )
        self.assertEqual(res_isbn13.primary_isbn, "9781302945671")
        self.assertNotIn("9781302945679", res_isbn13.detected_barcodes)
        self.assertEqual(res_isbn13.primary_barcode, "75960608999400111")

        # Native zxing-cpp 15-digit leading-zero UPC-A + 2-digit add-on normalizes to 14 digits.
        fake_pil = types.SimpleNamespace(open=lambda buf: object())
        fake_zxing = types.SimpleNamespace(
            read_barcodes=lambda img: [types.SimpleNamespace(text="075960608999401")]
        )
        with mock.patch(
            "backend.extractor.barcode._optional_import",
            side_effect=lambda name: fake_pil if name == "PIL.Image" else (fake_zxing if name == "zxingcpp" else None),
        ):
            native_res = decode_barcodes_from_images(
                [validate_image_upload("addon2.png", VALID_PNG)]
            )
        self.assertEqual(native_res.primary_barcode, "75960608999401")


if __name__ == "__main__":
    unittest.main()
