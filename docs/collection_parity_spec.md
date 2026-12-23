# Collection Parity Checking & Cross-Referencing Specification

This document is the current design reference for the hardened ingestion, upfront normalization, multi-tier GCD parity matching, discrepancy diagnostics, and multi-user isolation implemented in `backend/collection/`.

## 1. Supported Formats & Security Guardrails

| Format | Examples | Security & Hygiene |
| :--- | :--- | :--- |
| `clz_csv` | CLZ Comic Collector CSV (`Series,Issue,"Variant Description",Publisher,"Release Date",Format,"Added Date"` + optional `Barcode`, `ISBN`, `Storage Box`, `Grade`) | UTF-8 BOM (`utf-8-sig`) + Latin-1 fallback; CSV formula-injection neutralization (`=`, `+`, `-`, `@` prefixed on export) |
| `locg_csv` | League of Comic Geeks CSV exports | Canonical header alias dictionary maps diverse header spellings automatically |
| `generic_csv` / `tsv` | ComicBase, Excel, Google Sheets exports | Auto-detects comma vs. tab delimiter via `csv.Sniffer` with fallback |
| `clz_xml` | CLZ Comic Collector XML export (`<comicinfo><comiclist><comic>...</comic>`) | Hardened XML parsing: rejects `<!DOCTYPE` / `<!ENTITY` / DTD declarations before parsing to prevent XXE & billion-laughs DoS |
| `txt` | Pipe/tab-delimited lists or human shelf lists (`Amazing Spider-Man #300`, `Fantastic Four Vol. 1 #380-385`) | Line-by-line regex parser with range expansion (capped safely per line) |

- **Upload limit:** 50 MB max file size (HTTP `413` / `400` above cap).
- **Session isolation:** Each import gets a random `UUID4` `collection_id`; optional `ephemeral=true` sets a 24-hour TTL (`expires_at`) with lazy cleanup on read/write.
- **Storage & privacy:** Imported collections and manual overrides are persisted in `data/workbench.db` (separate from the read-only GCD SQLite dump); local `data/` files and raw exports are strictly `.gitignore`d and never pushed to GitHub.

## 2. Upfront Normalization Pipeline (Hardened Against All 6 Real-World Nuances)

Before any SQL query hits the read-only GCD dump (`?mode=ro`, `PRAGMA query_only = ON`), every raw row runs through a deterministic, lossless normalizer (keeping raw strings untouched for auditability):

1. **Nuance #1 — Optional Barcode / ISBN First-Class Support:**
   - Strips spaces/hyphens from `Barcode` (UPC/EAN-13, including 5-digit add-on handling: both full 17-digit UPC and 12-digit base prefix are indexed) and `ISBN` (`valid_isbn` / `isbn` in `gcd_issue`).
   - When absent (as in the current 5,878-row CLZ export), seamlessly falls through to Metadata Tiers 2–3 without penalty and records an informational hint when the matched GCD issue is itself missing a barcode (`missing_barcode_or_isbn` quick win!).
2. **Nuance #2 — Publisher, Imprint & Co-Publisher Resolution:**
   - Strips corporate suffixes (`Comics`, `Publishing`, `Entertainment`, `Press`, `Inc.`, `Ltd.`) after checking exact aliases.
   - Maps known CLZ/LOCG publisher aliases & imprints to GCD canonical `gcd_publisher` names:
     - `"Marvel Comics"` → `"Marvel"`
     - `"Image Comics"` → `"Image"`
     - `"Dark Horse Comics"` → `"Dark Horse"`
     - `"DC Comics"` → `"DC"`
     - `"IDW Publishing"` → `"IDW"`
     - `"Eclipse Comics"` → `"Eclipse"`
     - `"Malibu Comics"` → `"Malibu"`
     - `"Shonen Jump"` → `"Viz"` (imprint-to-publisher mapping; logs `publisher` info discrepancy)
     - `"Jets Comics"` → `"Hakusensha"` / `"白泉社 [Hakusensha]"` (imprint-to-publisher mapping; logs `publisher` info discrepancy)
     - `"Atlas Comics (Marvel Comics)"` → primary `"Marvel"`, secondary `"Atlas"`
   - Splits co-publishers on `" and "`, `" / "`, `"; "`, `" & "` (`"Marvel Comics and Image Comics"` → candidates `["Marvel; Image", "Image; Marvel", "Marvel", "Image"]`).
3. **Nuance #3 — Embedded Volume, Year Range, Publisher & Annual Hints in `Series`:**
   - Parses and extracts structured signals from `Series`:
     - Volume markers: `, Vol. 1`, `Vol 2`, `v.3` → `volume_hint = N`.
     - Parenthetical year ranges: `(1990-1998)`, `(2000)`, `(1996)` → `year_range_hint` + `(hint_start_year, hint_end_year)`.
     - Parenthetical publisher hints: `(Marvel)`, `(Image Comics)`, `(Marvel Tech)` → corroborates publisher & strips from `base_series`.
     - Trailing format tokens: `TP`, `TPB`, `GN`, `HC` (e.g., `Berserk Official Guidebook TP`) → reinforces format affinity and cleans `base_series`.
     - Annual pluralization: `"X-Force Annuals"` → normalized candidate `"X-Force Annual"` + `"X-Force"` (`is_annual = True`).
   - **Leading-article & punctuation folding:** Computes a canonical lookup key ignoring leading `The `/`A `/`An `, apostrophes/punctuation (`"Deaths Head 2"` ↔ `"Death's Head II"`), and Roman numerals (`II` ↔ `2`, `III` ↔ `3`, `IV` ↔ `4`).
4. **Nuance #4 — Complex Issue Numbers, Variants, Dual/Legacy Numbering & Blank Issues:**
   - Dual/legacy numbers (`41/456`, `51/466 B`, `500A/85`): extracts `base_issue_number = "41"`, `legacy_number = "456"`, `variant_code = "B"`. Matches GCD against `base_issue_number` first, then `legacy_number`, then exact raw string (so even a CLZ typo in the legacy half like `46/463` still matches GCD `#46` cleanly and surfaces an `issue_number` discrepancy!).
   - Variant letter suffixes (`1A`, `1N`, `63B`, `-1A`, `½-B`, `TP-A`): separates numeric/special base (`"1"`, `"-1"`, `"1/2"`, `"TP"`) from `variant_code` (`"A"`, `"N"`, `"B"`).
   - Special tokens: `½` ↔ `1/2`, `NN` / `1995NN` ↔ `[nn]` / `1995`, `(30)` ↔ `30` (plus checking `Variant Description` like `"2000 Annual"` → `"2000"`).
   - Decimal issues (`1.1`, `1.2`, `2.3`, `2.4`): preserved verbatim as `base_issue_number`.
   - Blank `Issue` rows: inspects `Variant Description` (e.g., `"1997"`, `"1999"`) or falls back to `Release Date` year for Annuals, or `[nn]` / `1` for Trade Paperbacks/One-Shots.
5. **Nuance #5 — On-Sale Date vs. Cover Date Tolerance:**
   - Parses `Mon DD, YYYY` (`May 04, 2016`), `Mon YYYY` (`May 1994`), `YYYY` (`1991`), `YYYY-MM-DD`, and blank dates into `parsed_year` (and optional month).
   - Because CLZ often exports **on-sale dates** (typically 1–3 months before GCD's **cover date** / `key_date`, e.g., Nov 1993 on-sale for a Jan 1994 cover), date scoring grants full credit for `|item_year - gcd_year| == 0`, slight tolerance for `±1 year` (especially Nov/Dec → Jan/Feb boundary), and flags a `publication_date` discrepancy when `|delta| >= 1`.
6. **Nuance #6 — Duplicate Copy Consolidation & Typo Resilience:**
   - Consolidates identical `(normalized_series, raw_issue, variant_description, normalized_publisher, release_date_raw)` rows into one `CollectionItemRecord` with `copy_count > 1` and `source_rows = [row_a, row_b, ...]`, surfacing an informational `duplicate` discrepancy so the user knows they own multiple copies without skewing Shelf-vs-GCD statistics.
   - Handles minor typos (`"deaths head 2"`, `"46/463"`) via Roman-numeral/apostrophe folding and RapidFuzz token-sort fallback in Tier 3.

## 3. Four-Tier Cross-Referencing & Scoring Engine

Every unique normalized item is matched against the read-only GCD SQLite dump in strict precision order:

- **Tier 1 — `barcode_isbn` (Confidence `0.98–1.00`):** Exact `gcd_issue.barcode` (or 12-digit UPC base prefix) or `gcd_issue.valid_isbn` match.
- **Tier 2 — `structured_exact` / `variant_matched` (Confidence `0.85–0.98`):**
  1. Resolve candidate `gcd_series` rows matching `normalized_series` (exact or article/punctuation-folded) filtered by resolved publisher IDs (and brand/imprint fallback when needed).
  2. Disambiguate multiple volumes of the same series using a composite score:
     - Explicit `year_range_hint` match on `gcd_series.year_began` (`+40`)
     - Item `parsed_year` falls inside `[series.year_began - 1, series.year_ended + 1]` (`+35`)
     - `volume_hint` aligns with chronological rank of US/primary publisher runs (`+20`)
     - Country/language affinity (US/English `country_id = 225` / `language_id = 25` preferred for English-publisher exports unless Japanese/foreign imprint like `Jets Comics` → JP) (`+15`) — prevents matching foreign reprint editions with identical titles!
     - Format affinity (`Comic` vs. `Trade Paperback` / `Graphic Novel` against `gcd_series.publication_type_id` / `binding`) (`+10`).
  3. Within top candidate series, match `gcd_issue.number` against `(base_issue_number, legacy_number, raw_issue, annual_year, [nn])`.
  4. **Variant resolution (`variant_matched`):** When multiple `gcd_issue` rows share the same `(series_id, number)` (base issue + Direct/Newsstand/Cover B/2nd Printing variants):
     - `"Direct Edition"`, `"First Printing"`, `"Regular Edition"`, `"Regular Cover"`, `variant_code == "A"`, or blank → prefers `variant_of_id IS NULL` or `variant_name` containing `"Direct"` / `"Regular"`.
     - `"Newsstand Edition"` → prefers `variant_name` containing `"Newsstand"`.
     - Named artist / foil / reprint / `variant_code >= "B"` → RapidFuzz match against `gcd_issue.variant_name`; if only base issue exists in GCD, matches base issue and emits a `variant` discrepancy (`warning` — potential missing GCD variant!).
- **Tier 3 — `fuzzy_fts` (Confidence `0.55–0.84`):** Queries `workbench.db` FTS5 (`gcd_fts_series`) + `rapidfuzz.fuzz.token_sort_ratio` across publisher-constrained (then global) series, returning the top match plus up to **3 `MatchCandidate`** alternatives with `match_status = "likely_verify"` or `"ambiguous"`.
- **Tier 4 — `unmatched` (Confidence `0.0`):** Preserves up to 3 closest series/issue candidates (if any) so the user can either link manually via `POST /api/collections/{id}/items/{item_id}/confirm` or recognize a genuinely missing GCD issue/variant!

## 4. Discrepancy Diagnostics ("How Is It Listed Differently in GCD?")

Every matched item computes an explicit `discrepancies: list[ParityDiscrepancy]` array comparing the user's file against GCD:
- `publisher`: e.g., `"Marvel Comics"` vs `"Marvel"`, or `"Shonen Jump"` vs `"Viz"`.
- `series`: e.g., `"The Avengers, Vol. 3"` vs `"Avengers (1998)"`, or `"deaths head 2"` vs `"Death's Head II"`.
- `issue_number`: e.g., `"41/456"` vs `"41"`, `"46/463"` vs `"46"`, or `"(30)"` vs `"2000"`.
- `variant`: e.g., `"51/466 B (Marvel Legends Reprint)"` vs base issue `""` (flagged `warning` if GCD may be missing that variant!).
- `publication_date`: e.g., `"Jan 31, 1994"` (on-sale) vs `"March 1994"` (cover date).
- `format`: e.g., `"Trade Paperback"` vs single-issue series.
- `duplicate`: e.g., `"2 copies in source CSV (rows 112, 113)"`.

## 5. Future-Proofing Roadmap
- **Human-in-the-loop override table (`collection_item_overrides`):** Confirming a candidate match via `/confirm` promotes the item to `MatchTier.MANUAL_OVERRIDE` (`confidence = 1.0`), immediately re-joins live `audit_impact_targets`, and updates collection KPIs.
- **Pluggable parser registry:** Adding future exports (Comic Geeks XML, Collectorz JSON, ComicRack `.cbl`, Key Collector CSV) requires only registering a new parser function returning canonical `RawCollectionRow` objects.
- **Persistent alias rules:** Publisher & series alias tables live in a clean data module (`backend/collection/aliases.py`) so community contributors can extend mappings without touching matching logic.
- **Snapshot Pruning:** `backend/auditor/storage.py` automatically prunes superseded `audit_impact_targets` rows when saving new audit snapshots (`keep_latest=1`) while retaining 100% of `audit_snapshots` historical trend points, keeping `data/workbench.db` compact (~2.5 GB instead of growing unboundedly to 8+ GB).
