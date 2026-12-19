"""Pluggable extraction providers: Local OCR, Ollama Vision, Gemini Vision, and NoOp."""

from __future__ import annotations

import base64
import importlib
import io
import json
import re
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Callable, Protocol, runtime_checkable

from backend.extractor.errors import (
    ExtractionParseError,
    ProviderAuthError,
    ProviderUnavailableError,
)
from backend.extractor.indicia_parser import REVIEW_THRESHOLD, parse_indicia_and_credits
from backend.extractor.security import (
    DEFAULT_GEMINI_MODEL,
    DEFAULT_OLLAMA_BASE_URL,
    DEFAULT_OLLAMA_VISION_MODEL,
    DEFAULT_REQUEST_TIMEOUT_SECONDS,
    ExtractorConfig,
    ValidatedImage,
    redact_secret,
    validate_ollama_base_url,
)
from shared.schemas.models import (
    ExtractorProvider,
    FieldConfidence,
    IssueDraft,
    SequenceDraft,
    StoryType,
)

_VLM_EXTRACTION_PROMPT = (
    "You are a Grand Comics Database (GCD) indexing assistant.\n"
    "STRICT NO-HALLUCINATION RULE (GCD Comic-in-Hand Policy): ONLY extract text, credits, dates, "
    "prices, barcodes, and sequence details physically visible in the uploaded photos. NEVER invent "
    "synopses or plot summaries from memory, NEVER guess unprinted creator credits (use \"\" or \"?\" "
    "only if a role is expected but unreadable/uncredited), and NEVER fabricate page counts unless "
    "explicitly printed or directly verifiable from the photographed pages.\n\n"
    "STRICT GCD INDEXING STANDARDS:\n"
    "- Multi-creator separation: use semicolon + space (\"; \") e.g. \"Stan Lee; Jack Kirby\".\n"
    "- Cover prices: ALWAYS check all four corners of the front cover and near the barcode for "
    "the printed cover price (e.g. \"$3.99 US\" -> \"3.99 USD\", \"$2.50 US / $3.50 CAN\" -> "
    "\"2.50 USD; 3.50 CAD\", or \"none\" if explicitly free/no price).\n"
    "- Genres: use official GCD English lowercase genre terms only where applicable: superhero, "
    "science fiction, fantasy, adventure, action, horror, crime, humor, mystery, drama, western, "
    "war, romance, martial arts, spy, historical, non-fiction.\n"
    "- Sequences: Cover is ALWAYS sequence_number 0 with story_type \"cover\" (typically page_count 1; "
    "set no_script=true and no_letters=true if no script/letters appear on the cover). Main comic "
    "story starts at sequence_number 1 with story_type \"comic story\". ALWAYS emit a \"comic story\" "
    "sequence (sequence_number 1) whenever story credits (script/pencils/inks/colors/letters) appear "
    "on the cover or credits page, EVEN IF no interior story artwork page was photographed (use "
    "page_count: null if interior story page count is not visible). Include \"letters page\", "
    "\"illustration\" (use \"illustration\" for pinups — NEVER \"pinup\"), \"credits, title page\", "
    "\"promo (ad from the publisher)\", \"advertisement\", or "
    "additional \"comic story\" sequences ONLY if photographed.\n"
    "- Letters pages & promos: On \"letters page\" sequences, set letters: \"typeset\" and NEVER "
    "misread editorial or printer instructions (e.g. \"MARK LETTERS OK TO PRINT\") as a letterer credit. "
    "On \"promo (ad from the publisher)\" sequences, assign each creator only to their actual role "
    "and never duplicate a colorist into pencils.\n"
    "- Issue flags & editing: Set no_volume=true if the indicia does NOT print a volume number; "
    "set no_isbn=true if the comic has a UPC barcode and NO printed ISBN; extract printed "
    "issue-level editor(s) into issue.editing (semicolon-separated) when visible on the credits page. "
    "ALSO include whole-issue creative/design roles (such as production design, book design, art "
    "direction, logo design, or graphic design) in issue.editing with a lowercase role qualifier in "
    "parentheses (e.g. \"Will Dennis; Tyler Jennes (assistant editor); Erika Schnatz (production design)\"), "
    "NEVER in issue.notes! "
    "Sequence editing: NEVER repeat issue-level editors (issue.editing) on individual sequences. "
    "Leave sequence editing blank (\"\") with no_editing=true unless a specific sequence explicitly "
    "names a DIFFERENT editor from the whole issue. "
    "Extract printed cover variant labels (e.g. \"Cover A\") into variant_name, printed publisher "
    "age ratings near the barcode/cover (e.g. \"RATED T / TEEN\") into rating (or set no_rating=true "
    "if explicitly unrated/none), and set indicia_printer_not_printed=true if the indicia does not "
    "name a printing company.\n"
    "- Credits/Title & Blank Pages: NEVER set feature on \"credits, title page\" or \"blank page(s)\" "
    "sequences (always leave feature: \"\" on those sequence types — comics.org rejects them otherwise!).\n\n"
    "Return ONLY a single valid JSON object with keys: "
    "series_name, publisher_name, number, volume, no_volume (bool), variant_name, "
    "indicia_publisher, brand, publication_date, key_date, indicia_frequency, price, "
    "page_count (number or null), editing, no_editing (bool), barcode, no_barcode (bool), "
    "isbn, no_isbn (bool), rating, no_rating (bool), indicia_printer_not_printed (bool), "
    "raw_indicia_text, "
    "sequences (array of {sequence_number, story_type, title, title_inferred, feature, page_count, "
    "script, pencils, inks, colors, letters, editing, no_script, no_pencils, no_inks, no_colors, "
    "no_letters, no_editing, characters, genre}), and confidences (object mapping field_path to "
    "float 0.0-1.0). Return ONLY valid JSON."
)

_ISSUE_STRING_FIELDS = (
    "series_name",
    "publisher_name",
    "number",
    "volume",
    "variant_name",
    "indicia_publisher",
    "brand",
    "publication_date",
    "key_date",
    "indicia_frequency",
    "price",
    "rating",
    "editing",
    "barcode",
    "isbn",
    "on_sale_date",
    "notes",
)
_ISSUE_BOOL_FLAGS = (
    "no_volume",
    "no_editing",
    "no_barcode",
    "no_isbn",
    "no_rating",
    "indicia_printer_not_printed",
)
_SEQUENCE_BOOL_FLAGS = (
    "title_inferred",
    "no_script",
    "no_pencils",
    "no_inks",
    "no_colors",
    "no_letters",
    "no_editing",
)


_PAREN_QUALIFIER_RE = re.compile(r"\([^)]*\)")


def _extract_normalized_editor_names(raw: str) -> set[str]:
    names: set[str] = set()
    for part in raw.split(";"):
        cleaned = _PAREN_QUALIFIER_RE.sub("", part).strip().lower()
        if cleaned and cleaned not in {"?", "none"}:
            names.add(cleaned)
    return names


def _resolve_photo_label(idx: int, image: ValidatedImage, image_labels: list[str] | None) -> str:
    if image_labels and idx < len(image_labels):
        label = image_labels[idx].strip()
        if label:
            return label
    return image.filename


def _build_vlm_prompt(
    images: list[ValidatedImage],
    image_labels: list[str] | None = None,
    base_draft: IssueDraft | None = None,
) -> str:
    """Assemble the strict GCD extraction prompt with per-photo labels and base_draft context."""
    sections = [_VLM_EXTRACTION_PROMPT]

    if images:
        photo_lines = [
            f"- Photo {idx + 1}: {_resolve_photo_label(idx, img, image_labels)}"
            for idx, img in enumerate(images)
        ]
        sections.append("UPLOADED PHOTOS:\n" + "\n".join(photo_lines))

    if base_draft is not None:
        known_parts: list[str] = []
        if base_draft.series_name:
            known_parts.append(f"series={base_draft.series_name}")
        if base_draft.number:
            known_parts.append(f"#{base_draft.number}")
        if base_draft.publisher_name:
            known_parts.append(f"publisher={base_draft.publisher_name}")
        if base_draft.indicia_publisher:
            known_parts.append(f"indicia_publisher={base_draft.indicia_publisher}")
        if base_draft.brand:
            known_parts.append(f"brand={base_draft.brand}")
        if base_draft.publication_date:
            known_parts.append(f"publication_date={base_draft.publication_date}")
        if base_draft.sequences:
            seq_summary = ", ".join(
                f"{seq.sequence_number}: {seq.story_type.value}" for seq in base_draft.sequences
            )
            known_parts.append(f"existing sequences=[{seq_summary}]")
        if known_parts:
            sections.append(
                "EXISTING DRAFT CONTEXT:\n"
                f"Already known in GCD: {', '.join(known_parts)}. "
                "Focus on filling missing fields and adding missing sequences without overwriting "
                "existing Cover 0 or already-populated fields."
            )

    return "\n\n".join(sections)


@dataclass
class ProviderExtractionOutput:
    """Intermediate normalized output returned by an extractor provider."""

    provider: ExtractorProvider
    draft: IssueDraft
    confidences: list[FieldConfidence] = field(default_factory=list)
    raw_texts: list[str] = field(default_factory=list)
    detected_barcodes: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


@runtime_checkable
class BaseExtractorProvider(Protocol):
    """Protocol implemented by all OCR/VLM/NoOp extractor providers."""

    provider_type: ExtractorProvider

    def extract(
        self,
        images: list[ValidatedImage],
        base_draft: IssueDraft | None = None,
        image_labels: list[str] | None = None,
    ) -> ProviderExtractionOutput:
        """Extract GCD metadata and confidence scores from validated images."""


def _optional_import(module_name: str):
    try:
        return importlib.import_module(module_name)
    except ImportError:
        return None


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


def _coerce_float(val: Any) -> float | None:
    if val is None or isinstance(val, bool):
        return None
    try:
        num = float(val)
    except (TypeError, ValueError):
        return None
    if num < 0:
        return None
    return num


def _coerce_confidence(raw_map: Any, field_path: str, default: float = 0.82) -> float:
    if isinstance(raw_map, dict) and field_path in raw_map:
        val = _coerce_float(raw_map[field_path])
        if val is not None:
            return max(0.0, min(1.0, round(val, 3)))
    return default


def _merge_sequence_fields(target: SequenceDraft, payload: dict[str, Any]) -> None:
    for role in ("title", "feature", "script", "pencils", "inks", "colors", "letters", "editing", "genre", "characters"):
        val = payload.get(role)
        if isinstance(val, str) and val.strip() and not getattr(target, role):
            setattr(target, role, val.strip())
    if target.page_count is None:
        pg = _coerce_float(payload.get("page_count"))
        if pg is not None:
            target.page_count = pg
    for flag in _SEQUENCE_BOOL_FLAGS:
        if payload.get(flag) is True:
            setattr(target, flag, True)


def _find_or_create_target_sequence(
    draft: IssueDraft,
    story_type: StoryType,
    requested_num: int | None,
) -> tuple[SequenceDraft, int]:
    """Match an existing sequence safely without overwriting Cover 0 with a non-cover story."""
    if story_type == StoryType.COVER:
        existing_cover = next(
            (
                s
                for s in draft.sequences
                if s.story_type == StoryType.COVER
                and (requested_num is None or s.sequence_number == requested_num or s.sequence_number == 0)
            ),
            None,
        )
        if existing_cover is not None:
            return existing_cover, draft.sequences.index(existing_cover)

        used_nums = {s.sequence_number for s in draft.sequences}
        if requested_num is not None and requested_num not in used_nums:
            new_num = requested_num
        elif 0 not in used_nums:
            new_num = 0
        else:
            new_num = max(used_nums, default=0) + 1
        new_seq = SequenceDraft(sequence_number=new_num, story_type=StoryType.COVER)
        draft.sequences.append(new_seq)
        return new_seq, len(draft.sequences) - 1

    # Non-cover sequence: never overwrite a cover or sequence_number == 0 slot.
    if requested_num is not None and requested_num > 0:
        existing_same = next(
            (
                s
                for s in draft.sequences
                if s.story_type == story_type and s.sequence_number == requested_num
            ),
            None,
        )
        if existing_same is not None:
            return existing_same, draft.sequences.index(existing_same)

    used_nums = {s.sequence_number for s in draft.sequences}
    if requested_num is not None and requested_num > 0 and requested_num not in used_nums:
        assigned_num = requested_num
    else:
        assigned_num = max(used_nums, default=0) + 1
    new_seq = SequenceDraft(sequence_number=assigned_num, story_type=story_type)
    draft.sequences.append(new_seq)
    return new_seq, len(draft.sequences) - 1


def _parse_vlm_json_payload(
    raw_content: str,
    *,
    provider_type: ExtractorProvider,
    base_draft: IssueDraft | None = None,
) -> ProviderExtractionOutput:
    cleaned = _strip_json_fences(raw_content)
    try:
        payload = json.loads(cleaned)
    except json.JSONDecodeError as exc:
        raise ExtractionParseError(
            f"{provider_type.value} returned invalid JSON output: {exc.msg}"
        ) from exc

    if not isinstance(payload, dict):
        raise ExtractionParseError(
            f"{provider_type.value} output must be a JSON object."
        )

    draft = base_draft.model_copy(deep=True) if base_draft is not None else IssueDraft()
    confidences: list[FieldConfidence] = []
    warnings: list[str] = []
    raw_texts: list[str] = []

    raw_conf_map = payload.get("confidences")

    for field_name in _ISSUE_STRING_FIELDS:
        raw_val = payload.get(field_name)
        if isinstance(raw_val, str) and raw_val.strip():
            cleaned_val = raw_val.strip()
            existing_val = getattr(draft, field_name)
            should_upgrade_barcode = (
                field_name == "barcode"
                and bool(existing_val)
                and len(cleaned_val) > len(existing_val)
                and cleaned_val.startswith(existing_val)
            )
            if not existing_val or should_upgrade_barcode:
                setattr(draft, field_name, cleaned_val)
                conf = _coerce_confidence(raw_conf_map, f"issue.{field_name}")
                confidences.append(
                    FieldConfidence(
                        field_path=f"issue.{field_name}",
                        value=cleaned_val,
                        confidence=conf,
                        source="vlm",
                        needs_review=conf < REVIEW_THRESHOLD,
                    )
                )

    if draft.page_count is None:
        page_count_val = _coerce_float(payload.get("page_count"))
        if page_count_val is not None:
            draft.page_count = page_count_val
            conf = _coerce_confidence(raw_conf_map, "issue.page_count")
            confidences.append(
                FieldConfidence(
                    field_path="issue.page_count",
                    value=str(page_count_val),
                    confidence=conf,
                    source="vlm",
                    needs_review=conf < REVIEW_THRESHOLD,
                )
            )

    for bool_flag in _ISSUE_BOOL_FLAGS:
        if payload.get(bool_flag) is True:
            setattr(draft, bool_flag, True)

    seq_conf_entries: list[tuple[SequenceDraft, str, float]] = []

    raw_sequences = payload.get("sequences")
    if isinstance(raw_sequences, list) and raw_sequences:
        for seq_item in raw_sequences:
            if not isinstance(seq_item, dict):
                continue
            raw_seq_num = seq_item.get("sequence_number")
            requested_num = (
                raw_seq_num
                if isinstance(raw_seq_num, int) and not isinstance(raw_seq_num, bool) and raw_seq_num >= 0
                else None
            )
            raw_type = str(seq_item.get("story_type") or StoryType.COMIC_STORY.value).strip().lower()
            if raw_type == "pinup":
                raw_type = StoryType.ILLUSTRATION.value
            try:
                story_type = StoryType(raw_type)
            except ValueError:
                story_type = StoryType.COMIC_STORY

            existing_seq, seq_idx = _find_or_create_target_sequence(
                draft, story_type, requested_num
            )

            _merge_sequence_fields(existing_seq, seq_item)
            if existing_seq.story_type in (
                StoryType.CREDITS_TITLE_PAGE,
                StoryType.BLANK_PAGES,
            ):
                existing_seq.feature = ""
            for role in ("title", "feature", "script", "pencils", "inks", "colors", "letters", "editing", "genre", "characters"):
                val = getattr(existing_seq, role)
                if val:
                    path = f"sequences[{seq_idx}].{role}"
                    conf = _coerce_confidence(raw_conf_map, path)
                    seq_conf_entries.append((existing_seq, role, conf))

    # Extract flat top-level story credits regardless of whether sequences list was present.
    flat_credits: dict[str, tuple[str, float]] = {}
    for role in ("script", "pencils", "inks", "colors", "letters"):
        raw_role = payload.get(role)
        if isinstance(raw_role, str) and raw_role.strip():
            flat_credits[role] = (raw_role.strip(), 0.82)

    raw_indicia = payload.get("raw_indicia_text")
    detected_barcodes: list[str] = []
    indicia_story_credits: dict[str, tuple[str, float]] = {}
    if isinstance(raw_indicia, str) and raw_indicia.strip():
        raw_texts.append(raw_indicia.strip())
        parsed_indicia = parse_indicia_and_credits(
            raw_indicia,
            base_draft=None,
            source="vlm",
        )
        # Merge issue-level fields parsed from raw_indicia_text without touching sequences yet.
        indicia_issue_confs = {
            c.field_path: c
            for c in parsed_indicia.confidences
            if c.field_path.startswith("issue.")
        }
        for field_name in _ISSUE_STRING_FIELDS:
            ind_val = getattr(parsed_indicia.draft, field_name)
            if ind_val and not getattr(draft, field_name):
                setattr(draft, field_name, ind_val)
                fpath = f"issue.{field_name}"
                if fpath in indicia_issue_confs and all(c.field_path != fpath for c in confidences):
                    confidences.append(indicia_issue_confs[fpath])

        indicia_seq_confs = {
            c.field_path: c.confidence
            for c in parsed_indicia.confidences
            if c.field_path.startswith("sequences[")
        }
        for idx, seq_item in enumerate(parsed_indicia.draft.sequences):
            if seq_item.story_type == StoryType.COMIC_STORY:
                for role in ("script", "pencils", "inks", "colors", "letters", "editing"):
                    val = getattr(seq_item, role)
                    if val and role not in indicia_story_credits:
                        indicia_story_credits[role] = (
                            val,
                            indicia_seq_confs.get(f"sequences[{idx}].{role}", 0.85),
                        )
        detected_barcodes.extend(parsed_indicia.detected_barcodes)

    combined_story_credits: dict[str, tuple[str, float]] = {**indicia_story_credits, **flat_credits}
    existing_story = next(
        (s for s in draft.sequences if s.story_type == StoryType.COMIC_STORY),
        None,
    )
    has_cover_credits = any(
        s.story_type == StoryType.COVER
        and any(getattr(s, r) for r in ("script", "pencils", "inks", "colors", "letters"))
        for s in draft.sequences
    )
    should_ensure_story = bool(combined_story_credits) or (
        bool(draft.editing) and has_cover_credits and bool(indicia_story_credits)
    )

    if existing_story is None and should_ensure_story:
        for seq_obj in draft.sequences:
            if seq_obj.story_type != StoryType.COVER and seq_obj.sequence_number >= 1:
                seq_obj.sequence_number += 1
        existing_story = SequenceDraft(sequence_number=1, story_type=StoryType.COMIC_STORY)
        draft.sequences.append(existing_story)
        draft.sequences.sort(key=lambda s: s.sequence_number)

    if existing_story is not None and combined_story_credits:
        for role, (val, default_conf) in combined_story_credits.items():
            if not getattr(existing_story, role):
                setattr(existing_story, role, val)
                seq_conf_entries.append((existing_story, role, default_conf))

    # Deduplicate sequence-level editing credits that only repeat issue-level editors.
    cleared_editing_paths: set[str] = set()
    if draft.editing.strip():
        issue_editors = _extract_normalized_editor_names(draft.editing)
        if issue_editors:
            for idx, seq_obj in enumerate(draft.sequences):
                if seq_obj.editing.strip():
                    seq_editors = _extract_normalized_editor_names(seq_obj.editing)
                    if seq_editors and seq_editors.issubset(issue_editors):
                        seq_obj.editing = ""
                        seq_obj.no_editing = True
                        cleared_editing_paths.add(f"sequences[{idx}].editing")

    if cleared_editing_paths:
        confidences = [c for c in confidences if c.field_path not in cleared_editing_paths]

    # Materialize sequence FieldConfidences using final sequence indices after any shift/sort.
    seen_seq_paths: set[str] = set()
    for seq_obj, role, fallback_conf in seq_conf_entries:
        final_idx = draft.sequences.index(seq_obj)
        path = f"sequences[{final_idx}].{role}"
        if path in seen_seq_paths:
            continue
        seen_seq_paths.add(path)
        val = getattr(seq_obj, role)
        if not val:
            continue
        conf = _coerce_confidence(raw_conf_map, path, default=fallback_conf)
        confidences.append(
            FieldConfidence(
                field_path=path,
                value=val,
                confidence=conf,
                source="vlm",
                needs_review=conf < REVIEW_THRESHOLD,
            )
        )

    for code in (draft.barcode, draft.isbn):
        if code and code not in detected_barcodes:
            detected_barcodes.append(code)

    return ProviderExtractionOutput(
        provider=provider_type,
        draft=draft,
        confidences=confidences,
        raw_texts=raw_texts,
        detected_barcodes=detected_barcodes,
        warnings=warnings,
    )


class NoOpProvider:
    """No-op provider used when EXTRACTOR_PROVIDER=none."""

    provider_type = ExtractorProvider.NONE

    def extract(
        self,
        images: list[ValidatedImage],
        base_draft: IssueDraft | None = None,
        image_labels: list[str] | None = None,
    ) -> ProviderExtractionOutput:
        draft = base_draft.model_copy(deep=True) if base_draft is not None else IssueDraft()
        return ProviderExtractionOutput(
            provider=self.provider_type,
            draft=draft,
            warnings=[
                "Extraction provider is set to 'none'; remote VLM and local OCR were skipped."
            ],
        )


class LocalOcrProvider:
    """Local OCR provider using optional pytesseract or paddleocr + deterministic indicia parser."""

    provider_type = ExtractorProvider.LOCAL_OCR

    def extract(
        self,
        images: list[ValidatedImage],
        base_draft: IssueDraft | None = None,
        image_labels: list[str] | None = None,
    ) -> ProviderExtractionOutput:
        draft = base_draft.model_copy(deep=True) if base_draft is not None else IssueDraft()
        pil_image_mod = _optional_import("PIL.Image")
        pytesseract_mod = _optional_import("pytesseract")
        paddleocr_mod = _optional_import("paddleocr")

        warnings: list[str] = []
        raw_texts: list[str] = []

        if pil_image_mod is None or (pytesseract_mod is None and paddleocr_mod is None):
            missing: list[str] = []
            if pytesseract_mod is None and paddleocr_mod is None:
                missing.append("pytesseract/paddleocr")
            if pil_image_mod is None:
                missing.append("pillow")
            warnings.append(
                f"Optional local OCR libraries ({', '.join(missing)}) are not installed; "
                "OCR text extraction was skipped."
            )
            return ProviderExtractionOutput(
                provider=self.provider_type,
                draft=draft,
                warnings=warnings,
            )

        paddle_engine = None
        if pytesseract_mod is None and paddleocr_mod is not None:
            try:
                paddle_engine = paddleocr_mod.PaddleOCR(use_angle_cls=True, lang="en", show_log=False)
            except Exception as exc:
                warnings.append(f"Failed to initialize paddleocr: {exc}")

        for image in images:
            try:
                pil_img = pil_image_mod.open(io.BytesIO(image.data))
            except Exception as exc:
                warnings.append(f"Could not decode image '{image.filename}' for OCR: {exc}")
                continue

            extracted_text = ""
            if pytesseract_mod is not None:
                try:
                    extracted_text = str(pytesseract_mod.image_to_string(pil_img) or "").strip()
                except Exception as exc:
                    warnings.append(f"pytesseract failed on '{image.filename}': {exc}")

            if not extracted_text and paddle_engine is not None:
                try:
                    np_mod = _optional_import("numpy")
                    ocr_input = np_mod.array(pil_img) if np_mod is not None else image.data
                    raw_res = paddle_engine.ocr(ocr_input, cls=True)
                    lines: list[str] = []
                    for block in raw_res or []:
                        for entry in block or []:
                            if isinstance(entry, (list, tuple)) and len(entry) >= 2:
                                text_part = entry[1][0] if isinstance(entry[1], (list, tuple)) else entry[1]
                                if text_part:
                                    lines.append(str(text_part))
                    extracted_text = "\n".join(lines).strip()
                except Exception as exc:
                    warnings.append(f"paddleocr failed on '{image.filename}': {exc}")

            if extracted_text:
                raw_texts.append(extracted_text)

        if not raw_texts:
            warnings.append("Local OCR ran but did not detect readable text in the uploaded images.")
            return ProviderExtractionOutput(
                provider=self.provider_type,
                draft=draft,
                warnings=warnings,
            )

        parsed = parse_indicia_and_credits(
            "\n\n".join(raw_texts),
            base_draft=draft,
            source="ocr",
        )
        warnings.extend(parsed.warnings)
        return ProviderExtractionOutput(
            provider=self.provider_type,
            draft=parsed.draft,
            confidences=parsed.confidences,
            raw_texts=raw_texts,
            detected_barcodes=parsed.detected_barcodes,
            warnings=warnings,
        )


def _perform_json_post(
    url: str,
    payload: dict[str, Any],
    *,
    headers: dict[str, str] | None = None,
    timeout_seconds: float = DEFAULT_REQUEST_TIMEOUT_SECONDS,
    urlopen_fn: Callable[..., Any] | None = None,
    secrets: tuple[str, ...] = (),
) -> dict[str, Any]:
    encoded_body = json.dumps(payload).encode("utf-8")
    req_headers = {"Content-Type": "application/json", "Accept": "application/json"}
    if headers:
        req_headers.update(headers)
    request = urllib.request.Request(url, data=encoded_body, headers=req_headers, method="POST")
    opener = urlopen_fn or urllib.request.urlopen

    try:
        with opener(request, timeout=timeout_seconds) as resp:
            status = getattr(resp, "status", 200)
            body_bytes = resp.read()
    except urllib.error.HTTPError as exc:
        err_body = ""
        try:
            err_body = exc.read().decode("utf-8", errors="ignore")[:300]
        except Exception:
            err_body = ""
        detail = redact_secret(f"HTTP {exc.code}: {exc.reason} {err_body}".strip(), *secrets)
        if exc.code in (401, 403):
            raise ProviderAuthError(f"Provider authentication failed ({detail}).") from exc
        raise ProviderUnavailableError(f"Provider HTTP request failed ({detail}).") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        reason = redact_secret(str(exc), *secrets)
        raise ProviderUnavailableError(f"Provider connection failed: {reason}") from exc

    if status >= 400:
        if status in (401, 403):
            raise ProviderAuthError(f"Provider authentication failed with HTTP {status}.")
        raise ProviderUnavailableError(f"Provider returned HTTP {status}.")

    try:
        parsed = json.loads(body_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ExtractionParseError("Provider returned non-JSON HTTP response body.") from exc

    if not isinstance(parsed, dict):
        raise ExtractionParseError("Provider HTTP JSON response must be an object.")
    return parsed


class OllamaVisionProvider:
    """Self-hosted Ollama vision extraction provider."""

    provider_type = ExtractorProvider.OLLAMA

    def __init__(
        self,
        base_url: str = DEFAULT_OLLAMA_BASE_URL,
        model: str = DEFAULT_OLLAMA_VISION_MODEL,
        *,
        timeout_seconds: float = DEFAULT_REQUEST_TIMEOUT_SECONDS,
        urlopen_fn: Callable[..., Any] | None = None,
    ) -> None:
        self.base_url = validate_ollama_base_url(base_url)
        self.model = model.strip() or DEFAULT_OLLAMA_VISION_MODEL
        self.timeout_seconds = timeout_seconds
        self._urlopen_fn = urlopen_fn

    def extract(
        self,
        images: list[ValidatedImage],
        base_draft: IssueDraft | None = None,
        image_labels: list[str] | None = None,
    ) -> ProviderExtractionOutput:
        endpoint = f"{self.base_url}/api/chat"
        encoded_images = [base64.b64encode(img.data).decode("ascii") for img in images]
        prompt = _build_vlm_prompt(images, image_labels=image_labels, base_draft=base_draft)
        payload = {
            "model": self.model,
            "stream": False,
            "format": "json",
            "messages": [
                {
                    "role": "user",
                    "content": prompt,
                    "images": encoded_images,
                }
            ],
        }
        response_json = _perform_json_post(
            endpoint,
            payload,
            timeout_seconds=self.timeout_seconds,
            urlopen_fn=self._urlopen_fn,
        )
        message = response_json.get("message")
        content = message.get("content") if isinstance(message, dict) else response_json.get("response")
        if not isinstance(content, str) or not content.strip():
            raise ExtractionParseError("Ollama response did not include message content.")

        return _parse_vlm_json_payload(
            content,
            provider_type=self.provider_type,
            base_draft=base_draft,
        )


class GeminiVisionProvider:
    """Google Gemini multimodal extraction provider using x-goog-api-key header only."""

    provider_type = ExtractorProvider.GEMINI
    _FALLBACK_MODELS: tuple[str, ...] = (
        "gemini-3.5-flash-lite",
        "gemini-flash-latest",
        "gemini-2.5-flash-lite",
    )

    def __init__(
        self,
        api_key: str,
        model: str = DEFAULT_GEMINI_MODEL,
        *,
        timeout_seconds: float = DEFAULT_REQUEST_TIMEOUT_SECONDS,
        urlopen_fn: Callable[..., Any] | None = None,
    ) -> None:
        self._api_key = (api_key or "").strip()
        self.model = model.strip() or DEFAULT_GEMINI_MODEL
        self.timeout_seconds = timeout_seconds
        self._urlopen_fn = urlopen_fn

    def __repr__(self) -> str:
        masked = "[REDACTED]" if self._api_key else ""
        return (
            f"GeminiVisionProvider(api_key={masked!r}, model={self.model!r}, "
            f"timeout_seconds={self.timeout_seconds!r})"
        )

    def __str__(self) -> str:
        return self.__repr__()

    def extract(
        self,
        images: list[ValidatedImage],
        base_draft: IssueDraft | None = None,
        image_labels: list[str] | None = None,
    ) -> ProviderExtractionOutput:
        if not self._api_key:
            raise ProviderAuthError(
                "GEMINI_API_KEY is not configured; set it in the environment to use Gemini extraction."
            )

        prompt = _build_vlm_prompt(images, image_labels=image_labels, base_draft=base_draft)
        parts: list[dict[str, Any]] = [{"text": prompt}]
        for idx, img in enumerate(images):
            label = _resolve_photo_label(idx, img, image_labels)
            parts.append({"text": f"Image {idx + 1} ({label}):"})
            parts.append(
                {
                    "inline_data": {
                        "mime_type": img.mime_type,
                        "data": base64.b64encode(img.data).decode("ascii"),
                    }
                }
            )

        payload = {
            "contents": [{"parts": parts}],
            "generationConfig": {"responseMimeType": "application/json"},
        }

        candidate_models: list[str] = []
        for candidate in (self.model.strip(), *self._FALLBACK_MODELS):
            if candidate and candidate not in candidate_models:
                candidate_models.append(candidate)

        response_json: dict[str, Any] | None = None
        used_model = self.model
        last_unavailable: ProviderUnavailableError | None = None

        for candidate_model in candidate_models:
            endpoint = (
                f"https://generativelanguage.googleapis.com/v1beta/models/"
                f"{candidate_model}:generateContent"
            )
            try:
                response_json = _perform_json_post(
                    endpoint,
                    payload,
                    headers={"x-goog-api-key": self._api_key},
                    timeout_seconds=self.timeout_seconds,
                    urlopen_fn=self._urlopen_fn,
                    secrets=(self._api_key,),
                )
                used_model = candidate_model
                break
            except ProviderAuthError:
                raise
            except ProviderUnavailableError as exc:
                last_unavailable = exc
                continue

        if response_json is None:
            if last_unavailable is not None:
                raise last_unavailable
            raise ProviderUnavailableError("No Gemini model candidates succeeded.")

        candidates = response_json.get("candidates")
        if not isinstance(candidates, list) or not candidates:
            raise ExtractionParseError("Gemini response contained no candidates.")
        content_obj = candidates[0].get("content") if isinstance(candidates[0], dict) else None
        resp_parts = content_obj.get("parts") if isinstance(content_obj, dict) else None
        if not isinstance(resp_parts, list) or not resp_parts:
            raise ExtractionParseError("Gemini candidate contained no content parts.")
        text_chunks = [
            part.get("text", "")
            for part in resp_parts
            if isinstance(part, dict) and isinstance(part.get("text"), str)
        ]
        combined = "\n".join(chunk for chunk in text_chunks if chunk).strip()
        if not combined:
            raise ExtractionParseError("Gemini candidate text part was empty.")

        try:
            output = _parse_vlm_json_payload(
                combined,
                provider_type=self.provider_type,
                base_draft=base_draft,
            )
        except ExtractionParseError as exc:
            raise ExtractionParseError(redact_secret(str(exc), self._api_key)) from exc

        if used_model != self.model:
            output.warnings.append(
                f"Primary Gemini model '{self.model}' was temporarily unavailable; "
                f"used fallback model '{used_model}'."
            )
        return output


def build_provider(
    provider: ExtractorProvider | None = None,
    config: ExtractorConfig | None = None,
) -> BaseExtractorProvider:
    """Instantiate the requested extraction provider from config."""
    cfg = config or ExtractorConfig()
    effective = provider if provider is not None else cfg.provider
    if effective == ExtractorProvider.NONE:
        return NoOpProvider()
    if effective == ExtractorProvider.LOCAL_OCR:
        return LocalOcrProvider()
    if effective == ExtractorProvider.OLLAMA:
        return OllamaVisionProvider(
            base_url=cfg.ollama_base_url,
            model=cfg.ollama_vision_model,
            timeout_seconds=cfg.request_timeout_seconds,
        )
    if effective == ExtractorProvider.GEMINI:
        return GeminiVisionProvider(
            api_key=cfg.gemini_api_key,
            model=cfg.gemini_model,
            timeout_seconds=cfg.request_timeout_seconds,
        )
    raise ProviderUnavailableError(f"Unsupported extractor provider '{effective}'.")
