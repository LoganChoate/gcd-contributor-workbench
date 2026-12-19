"""Deterministic $0 Japanese Romaji transliteration and optional batched Gemini title translation."""

from __future__ import annotations

import importlib
import json
import re
import sqlite3
import unicodedata
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from backend.extractor.security import redact_secret
from backend.gcd_db.connection import open_workbench_db
from shared.schemas.models import HarvestedComicRecord

_GEMINI_BATCH_SIZE = 50
_GEMINI_TIMEOUT_SECONDS = 30.0

_KATAKANA_DIGRAPHS: dict[str, str] = {
    "キャ": "kya",
    "キュ": "kyu",
    "キョ": "kyo",
    "ギャ": "gya",
    "ギュ": "gyu",
    "ギョ": "gyo",
    "シャ": "sha",
    "シュ": "shu",
    "ショ": "sho",
    "ジャ": "ja",
    "ジュ": "ju",
    "ジョ": "jo",
    "チャ": "cha",
    "チュ": "chu",
    "チョ": "cho",
    "ヂャ": "ja",
    "ヂュ": "ju",
    "ヂョ": "jo",
    "ニャ": "nya",
    "ニュ": "nyu",
    "ニョ": "nyo",
    "ヒャ": "hya",
    "ヒュ": "hyu",
    "ヒョ": "hyo",
    "ビャ": "bya",
    "ビュ": "byu",
    "ビョ": "byo",
    "ピャ": "pya",
    "ピュ": "pyu",
    "ピョ": "pyo",
    "ミャ": "mya",
    "ミュ": "myu",
    "ミョ": "myo",
    "リャ": "rya",
    "リュ": "ryu",
    "リョ": "ryo",
    # Extended katakana digraphs for modern titles/loanwords
    "ファ": "fa",
    "フィ": "fi",
    "フェ": "fe",
    "フォ": "fo",
    "フュ": "fyu",
    "ヴァ": "va",
    "ヴィ": "vi",
    "ヴェ": "ve",
    "ヴォ": "vo",
    "ヴュ": "vyu",
    "ティ": "ti",
    "ディ": "di",
    "トゥ": "tu",
    "ドゥ": "du",
    "テュ": "tyu",
    "デュ": "dyu",
    "ウィ": "wi",
    "ウェ": "we",
    "ウォ": "wo",
    "シェ": "she",
    "ジェ": "je",
    "チェ": "che",
    "ツァ": "tsa",
    "ツィ": "tsi",
    "ツェ": "tse",
    "ツォ": "tso",
    "イェ": "ye",
    "キェ": "kye",
    "スィ": "si",
    "ズィ": "zi",
    "クァ": "kwa",
    "クィ": "kwi",
    "クェ": "kwe",
    "クォ": "kwo",
    "グァ": "gwa",
}

_KATAKANA_SINGLE: dict[str, str] = {
    "ア": "a",
    "イ": "i",
    "ウ": "u",
    "エ": "e",
    "オ": "o",
    "カ": "ka",
    "キ": "ki",
    "ク": "ku",
    "ケ": "ke",
    "コ": "ko",
    "サ": "sa",
    "シ": "shi",
    "ス": "su",
    "セ": "se",
    "ソ": "so",
    "タ": "ta",
    "チ": "chi",
    "ツ": "tsu",
    "テ": "te",
    "ト": "to",
    "ナ": "na",
    "ニ": "ni",
    "ヌ": "nu",
    "ネ": "ne",
    "ノ": "no",
    "ハ": "ha",
    "ヒ": "hi",
    "フ": "fu",
    "ヘ": "he",
    "ホ": "ho",
    "マ": "ma",
    "ミ": "mi",
    "ム": "mu",
    "メ": "me",
    "モ": "mo",
    "ヤ": "ya",
    "ユ": "yu",
    "ヨ": "yo",
    "ラ": "ra",
    "リ": "ri",
    "ル": "ru",
    "レ": "re",
    "ロ": "ro",
    "ワ": "wa",
    "ヰ": "i",
    "ヱ": "e",
    "ヲ": "o",
    "ガ": "ga",
    "ギ": "gi",
    "グ": "gu",
    "ゲ": "ge",
    "ゴ": "go",
    "ザ": "za",
    "ジ": "ji",
    "ズ": "zu",
    "ゼ": "ze",
    "ゾ": "zo",
    "ダ": "da",
    "ヂ": "ji",
    "ヅ": "zu",
    "デ": "de",
    "ド": "do",
    "バ": "ba",
    "ビ": "bi",
    "ブ": "bu",
    "ベ": "be",
    "ボ": "bo",
    "パ": "pa",
    "ピ": "pi",
    "プ": "pu",
    "ペ": "pe",
    "ポ": "po",
    "ヴ": "vu",
    "ァ": "a",
    "ィ": "i",
    "ゥ": "u",
    "ェ": "e",
    "ォ": "o",
    "ャ": "ya",
    "ュ": "yu",
    "ョ": "yo",
    "ヮ": "wa",
    "ヵ": "ka",
    "ヶ": "ke",
}

_LOWERCASE_PARTICLES: frozenset[str] = frozenset(
    {"no", "o", "wa", "ga", "to", "ni", "de", "e", "ya", "mo", "kara", "made", "of", "the", "a", "an", "in", "on", "and"}
)
_VOWELS_OR_Y = frozenset({"a", "i", "u", "e", "o", "y"})
_CONSONANTS = frozenset("bcdfghjkmnprstvwyz")


def _to_katakana(text: str) -> str:
    """Normalize text via NFKC and shift Hiragana codepoints into Katakana."""
    normalized = unicodedata.normalize("NFKC", text or "")
    out: list[str] = []
    for ch in normalized:
        cp = ord(ch)
        if 0x3041 <= cp <= 0x3096:
            out.append(chr(cp + 0x60))
        elif ch == "ゝ":
            out.append("ヽ")
        elif ch == "ゞ":
            out.append("ヾ")
        else:
            out.append(ch)
    return "".join(out)


def _lookup_kana_token(katakana: str, idx: int) -> tuple[str, int]:
    if idx + 1 < len(katakana):
        pair = katakana[idx : idx + 2]
        if pair in _KATAKANA_DIGRAPHS:
            return _KATAKANA_DIGRAPHS[pair], 2
    ch = katakana[idx]
    if ch in _KATAKANA_SINGLE:
        return _KATAKANA_SINGLE[ch], 1
    return "", 0


def _has_kana(text: str) -> bool:
    normalized = unicodedata.normalize("NFKC", text or "")
    return any(0x3041 <= ord(ch) <= 0x30FF for ch in normalized)


def _title_case_romaji(raw: str) -> str:
    collapsed = re.sub(r"\s+", " ", raw).strip()
    if not collapsed:
        return ""
    words = collapsed.split(" ")
    formatted: list[str] = []
    for i, word in enumerate(words):
        if not word:
            continue
        # Preserve all-caps short tokens or alphanumeric codes (e.g. "II", "SPY×FAMILY", "V2")
        if word.isupper() and len(word) <= 6 and any(c.isalpha() for c in word):
            formatted.append(word)
            continue
        lower = word.lower()
        if 0 < i < len(words) - 1 and lower in _LOWERCASE_PARTICLES:
            formatted.append(lower)
        else:
            # Capitalize first alphabetic character cleanly (supports leading quotes/parens)
            chars = list(lower)
            for j, ch in enumerate(chars):
                if ch.isalpha():
                    chars[j] = ch.upper()
                    break
            formatted.append("".join(chars))
    return " ".join(formatted)


def kana_to_romaji(text: str) -> str:
    """Convert Japanese Hiragana/Katakana strings into clean ASCII Hepburn Romaji ($0)."""
    if not text or not text.strip():
        return ""

    katakana = _to_katakana(text)
    out: list[str] = []
    idx = 0
    length = len(katakana)

    while idx < length:
        ch = katakana[idx]

        # Word / phrase separators
        if ch in ("・", "　", "、", "。", "/", "／"):
            if out and out[-1] != " ":
                out.append(" ")
            idx += 1
            continue

        if ch in ("「", "」", "『", "』"):
            idx += 1
            continue

        # Long vowel mark: plain ASCII Hepburn omits macron/mark cleanly.
        if ch == "ー":
            idx += 1
            continue

        # Small tsu (sokuon): geminate next consonant ("t" before "ch").
        if ch == "ッ":
            if idx + 1 < length:
                next_syl, _ = _lookup_kana_token(katakana, idx + 1)
                if next_syl.startswith("ch"):
                    out.append("t")
                elif next_syl and next_syl[0] in _CONSONANTS:
                    out.append(next_syl[0])
            idx += 1
            continue

        # Moraic N: add apostrophe before vowel or 'y' to avoid ambiguity (e.g. shin'ichi).
        if ch == "ン":
            next_syl = ""
            if idx + 1 < length:
                next_syl, _ = _lookup_kana_token(katakana, idx + 1)
            if next_syl and next_syl[0] in _VOWELS_OR_Y:
                out.append("n'")
            else:
                out.append("n")
            idx += 1
            continue

        syl, consumed = _lookup_kana_token(katakana, idx)
        if consumed:
            out.append(syl)
            idx += consumed
            continue

        # Non-kana characters (ASCII, digits, punctuation, spaces) pass through.
        out.append(ch)
        idx += 1

    return _title_case_romaji("".join(out))


def init_translation_cache(db_path: Path | str) -> None:
    """Create the harvested_title_translations SQLite cache table if absent."""
    conn = open_workbench_db(db_path)
    try:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS harvested_title_translations (
                source TEXT NOT NULL,
                source_record_id TEXT NOT NULL,
                title_original TEXT NOT NULL DEFAULT '',
                title_romaji TEXT NOT NULL DEFAULT '',
                title_english TEXT NOT NULL DEFAULT '',
                provider TEXT NOT NULL DEFAULT '',
                updated_at TEXT NOT NULL,
                PRIMARY KEY (source, source_record_id)
            )
            """
        )
        conn.commit()
    finally:
        conn.close()


def _strip_json_fences(raw: str) -> str:
    stripped = raw.strip()
    if stripped.startswith("```"):
        lines = stripped.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        stripped = "\n".join(lines).strip()
    return stripped


_GEMINI_FALLBACK_MODELS: tuple[str, ...] = (
    "gemini-3.5-flash-lite",
    "gemini-flash-latest",
    "gemini-2.5-flash-lite",
)


def _call_gemini_single_model(prompt: str, *, api_key: str, model_name: str) -> str:
    """Call a single Gemini model via google.genai or HTTPS REST with x-goog-api-key."""
    cleaned_key = api_key.strip()
    if not cleaned_key:
        raise RuntimeError("Missing Gemini API key.")

    try:
        genai_mod = importlib.import_module("google.genai")
        client = genai_mod.Client(api_key=cleaned_key)
        response = client.models.generate_content(
            model=model_name,
            contents=prompt,
        )
        text = getattr(response, "text", None)
        if isinstance(text, str) and text.strip():
            return text
    except ImportError:
        pass
    except Exception:
        # Fall through to direct HTTPS REST (which enforces responseMimeType=application/json)
        pass

    endpoint = (
        f"https://generativelanguage.googleapis.com/v1beta/models/{model_name}:generateContent"
    )
    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"responseMimeType": "application/json"},
    }
    req = urllib.request.Request(
        endpoint,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Accept": "application/json",
            "x-goog-api-key": cleaned_key,
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=_GEMINI_TIMEOUT_SECONDS) as resp:
            body = json.loads(resp.read().decode("utf-8"))
    except (urllib.error.URLError, urllib.error.HTTPError, OSError, TimeoutError, json.JSONDecodeError) as exc:
        raise RuntimeError(redact_secret(str(exc), cleaned_key)) from exc

    candidates = body.get("candidates")
    if not isinstance(candidates, list) or not candidates:
        raise RuntimeError("Gemini translation response contained no candidates.")
    parts = candidates[0].get("content", {}).get("parts", [])
    chunks = [p.get("text", "") for p in parts if isinstance(p, dict) and isinstance(p.get("text"), str)]
    combined = "\n".join(c for c in chunks if c).strip()
    if not combined:
        raise RuntimeError("Gemini translation response text was empty.")
    return combined


def _call_gemini_text(prompt: str, *, api_key: str, model_name: str) -> str:
    """Call Gemini text generation with resilient model fallback on transient 503/429/404."""
    text, _ = _call_gemini_text_with_fallback(
        prompt, api_key=api_key, model_name=model_name
    )
    return text


def _call_gemini_text_with_fallback(
    prompt: str,
    *,
    api_key: str,
    model_name: str,
) -> tuple[str, str]:
    """Try primary Gemini model, falling back to lightweight Flash tiers on transient errors."""
    candidates: list[str] = []
    for candidate in (model_name.strip(), *_GEMINI_FALLBACK_MODELS):
        if candidate and candidate not in candidates:
            candidates.append(candidate)

    last_exc: Exception | None = None
    for candidate in candidates:
        try:
            text = _call_gemini_single_model(
                prompt, api_key=api_key, model_name=candidate
            )
            return text, candidate
        except Exception as exc:
            last_exc = exc
            continue

    if last_exc is not None:
        raise last_exc
    raise RuntimeError("No Gemini model candidates configured.")


def _build_translation_batch_prompt(batch: list[HarvestedComicRecord]) -> str:
    items = [
        {
            "id": rec.source_record_id,
            "language": rec.language_code or ("jpn" if rec.source == "ndl_japan" else "fre"),
            "title": rec.title,
            "title_transcription": rec.title_transcription,
            "series_title": rec.series_title,
        }
        for rec in batch
    ]
    return (
        "Translate these comic/manga catalog titles into natural English for browsing only. "
        "For Japanese titles, also provide clean Hepburn Romaji if missing or refine it.\n"
        "Return ONLY valid JSON of the form: "
        '{"translations": [{"id": "<id>", "english": "<English title>", "romaji": "<Romaji or empty>"}]}.\n'
        f"INPUT:\n{json.dumps(items, ensure_ascii=False)}"
    )


def translate_harvested_records(
    records: list[HarvestedComicRecord],
    *,
    workbench_db_path: Path | str | None = None,
    api_key: str = "",
    model_name: str = "gemini-3.5-flash",
    enable_ai: bool = False,
    generate_fn: Callable[[str], str] | None = None,
) -> tuple[list[HarvestedComicRecord], int, str]:
    """Apply $0 deterministic Japanese Romaji, SQLite cache lookup, and optional batched Gemini translation."""
    if not records:
        return [], 0, "none"

    updated = [rec.model_copy(deep=True) for rec in records]

    # 1. Deterministic $0 Japanese Romaji from title_transcription (or title when kana is present).
    used_romaji = False
    for rec in updated:
        is_japanese = rec.language_code.lower() == "jpn" or rec.source == "ndl_japan"
        if is_japanese and not rec.title_romaji.strip():
            raw_source = rec.title_transcription.strip() or rec.title.strip()
            if raw_source and _has_kana(raw_source):
                romaji = kana_to_romaji(raw_source)
                if romaji and any(ch.isascii() and ch.isalpha() for ch in romaji):
                    rec.title_romaji = romaji
                    used_romaji = True
                    if not rec.title_english.strip() and rec.translation_source == "none":
                        rec.translation_source = "romaji_only"

    # 2. Read cached translations from workbench.db when available.
    used_cache = False
    if workbench_db_path is not None:
        init_translation_cache(workbench_db_path)
        conn = open_workbench_db(workbench_db_path)
        try:
            for rec in updated:
                row = conn.execute(
                    """
                    SELECT title_romaji, title_english
                    FROM harvested_title_translations
                    WHERE source = ? AND source_record_id = ?
                    """,
                    (rec.source, rec.source_record_id),
                ).fetchone()
                if row is None:
                    continue
                cached_romaji = str(row["title_romaji"] or "").strip()
                cached_english = str(row["title_english"] or "").strip()
                if cached_romaji and not rec.title_romaji.strip():
                    rec.title_romaji = cached_romaji
                    used_romaji = True
                if cached_english:
                    rec.title_english = cached_english
                    rec.translation_source = "cache"
                    used_cache = True
        except sqlite3.Error:
            pass
        finally:
            conn.close()

    # 3. Optional batched AI translation for uncached records.
    used_gemini = False
    resolved_gemini_model = model_name
    uncached = [rec for rec in updated if not rec.title_english.strip()]
    if enable_ai and uncached and (api_key.strip() or generate_fn is not None):
        by_id = {rec.source_record_id: rec for rec in uncached}
        upserts: list[tuple[str, str, str, str, str, str, str]] = []
        now_iso = datetime.now(timezone.utc).isoformat()

        for start in range(0, len(uncached), _GEMINI_BATCH_SIZE):
            batch = uncached[start : start + _GEMINI_BATCH_SIZE]
            prompt = _build_translation_batch_prompt(batch)
            try:
                if generate_fn is not None:
                    raw_resp = generate_fn(prompt)
                    batch_model = model_name
                else:
                    raw_resp, batch_model = _call_gemini_text_with_fallback(
                        prompt, api_key=api_key, model_name=model_name
                    )
                parsed = json.loads(_strip_json_fences(raw_resp))
                entries = parsed.get("translations") if isinstance(parsed, dict) else None
                if not isinstance(entries, list):
                    continue
            except Exception:
                # Never raise or leak API keys — gracefully degrade to $0 Romaji/cached values.
                continue

            for item in entries:
                if not isinstance(item, dict):
                    continue
                rec_id = str(item.get("id") or "").strip()
                rec = by_id.get(rec_id)
                if rec is None:
                    continue
                english = str(item.get("english") or "").strip()
                romaji = str(item.get("romaji") or "").strip()
                if romaji and not rec.title_romaji.strip():
                    rec.title_romaji = romaji
                    used_romaji = True
                if english:
                    rec.title_english = english
                    rec.translation_source = "gemini"
                    used_gemini = True
                    resolved_gemini_model = batch_model
                    upserts.append(
                        (
                            rec.source,
                            rec.source_record_id,
                            rec.title,
                            rec.title_romaji,
                            rec.title_english,
                            f"gemini:{batch_model}",
                            now_iso,
                        )
                    )

        if upserts and workbench_db_path is not None:
            try:
                conn = open_workbench_db(workbench_db_path)
                try:
                    conn.executemany(
                        """
                        INSERT INTO harvested_title_translations
                            (source, source_record_id, title_original, title_romaji, title_english, provider, updated_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(source, source_record_id) DO UPDATE SET
                            title_original = excluded.title_original,
                            title_romaji = COALESCE(NULLIF(excluded.title_romaji, ''), harvested_title_translations.title_romaji),
                            title_english = excluded.title_english,
                            provider = excluded.provider,
                            updated_at = excluded.updated_at
                        """,
                        upserts,
                    )
                    conn.commit()
                finally:
                    conn.close()
            except sqlite3.Error:
                pass

    translations_applied = sum(
        1
        for rec in updated
        if rec.translation_source in ("cache", "gemini") or bool(rec.title_romaji.strip())
    )
    if used_gemini:
        provider_used = f"gemini:{resolved_gemini_model}"
    elif used_cache:
        provider_used = "cache"
    elif used_romaji:
        provider_used = "romaji_only"
    else:
        provider_used = "none"

    return updated, translations_applied, provider_used
