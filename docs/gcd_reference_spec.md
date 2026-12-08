# GCD Schema & TSV Reference Specification

This document records the core Grand Comics Database (GCD) relational tables and offline TSV indexing conventions used by the workbench, plus the Phase 0 verification checklist to confirm exact column parity against a live SQLite dump from `comics.org/download/` and `GrandComicsDatabase/gcd-django` (`beta` branch).

## 1. Core SQLite Tables (Read-Only Dump)

| Table | Role | Key Columns Used by Workbench & Auditor |
| :--- | :--- | :--- |
| `gcd_publisher` | Top-level publishers | `id`, `name`, `country_id`, `year_began`, `year_ended`, `deleted` |
| `gcd_indicia_publisher` | Legal indicia publishers | `id`, `name`, `parent_id`, `country_id`, `deleted` |
| `gcd_brand` | Cover brand emblems | `id`, `name`, `group_id`, `deleted` |
| `gcd_series` | Comic series / titles | `id`, `name`, `sort_name`, `year_began`, `year_ended`, `publisher_id`, `country_id`, `language_id`, `is_current`, `issue_count`, `deleted` |
| `gcd_issue` | Individual issues | `id`, `series_id`, `number`, `volume`, `no_volume`, `publication_date`, `key_date`, `price`, `page_count`, `page_count_uncertain`, `indicia_publisher_id`, `brand_id`, `indicia_frequency`, `editing`, `no_editing`, `barcode`, `no_barcode`, `isbn`, `no_isbn`, `notes`, `is_indexed`, `deleted` |
| `gcd_story` | Sequences within an issue | `id`, `issue_id`, `sequence_number`, `type_id`, `title`, `title_inferred`, `feature`, `page_count`, `page_count_uncertain`, `script`, `pencils`, `inks`, `colors`, `letters`, `editing`, `no_script`, `no_pencils`, `no_inks`, `no_colors`, `no_letters`, `no_editing`, `genre`, `characters`, `synopsis`, `reprint_notes`, `notes`, `deleted` |
| `gcd_story_type` | Sequence type enum | `id`, `name` (e.g., `comic story`, `cover`, `text article`, `letters page`, `advertisement`, `pinup`, `cover reprint`, `cartoon`, `credits, title page`, `blank page(s)`) |
| `gcd_story_credit` | Relational creator credits | `id`, `story_id`, `creator_id`, `credit_type_id`, `is_credited`, `uncertain`, `deleted` |
| `gcd_credit_type` | Credit role enum | `id`, `name` (`script`, `pencils`, `inks`, `colors`, `letters`, `editing`) |
| `gcd_creator` | Canonical creators | `id`, `gcd_official_name`, `sort_name`, `deleted` |
| `gcd_creator_name_detail` | Creator names & aliases | `id`, `creator_id`, `name`, `sort_name`, `is_official_name`, `deleted` |
| `stddata_country` | ISO country table | `id`, `code`, `name` |
| `stddata_language` | ISO language table | `id`, `code`, `name` |

> **Schema Tolerance Rule:** All SQL queries in `backend/gcd_db` and `backend/auditor` MUST inspect `PRAGMA table_info(<table>)` at dump ingestion time so minor column differences across GCD dump versions degrade gracefully instead of crashing.

## 2. Completeness Classification Definitions (Auditor)

For every non-deleted issue in `gcd_issue`:
- **Complete:** Issue has at least one `comic story` or `cover` sequence, `page_count` present (or explicitly uncertain), `publication_date` present, `price` present, and no missing required credit flags across its comic story sequences (all credit fields either populated, linked via `gcd_story_credit`, or explicitly marked `no_<role>`).
- **Partially Indexed:** Has sequences or partial issue metadata, but is missing one or more high-precision fields (e.g., `page_count`, `barcode`/`isbn` for post-1976 issues, `publication_date`, `indicia_publisher_id`, unlinked plain-text credits, empty `synopsis`/`characters`/`genre`, or sequence page sum mismatch).
- **Skeleton / Unindexed:** Has `is_indexed = 0` or zero rows in `gcd_story`.

## 3. Offline Indexing TSV Conventions (`apps/oi/`)

GCD Offline Indexing separates uploads into two **UTF-8 (no BOM)** tab-separated files:
1. **`issue.tsv`:** Single issue row (number, volume, indicia publisher, brand, publication date, key date, indicia frequency, price, page count, editing, barcode, isbn, on-sale date, notes).
2. **`sequences.tsv`:** Ordered sequence rows (`sequence_number`, `type`, `title`, `feature`, `page_count`, `script`, `pencils`, `inks`, `colors`, `letters`, `editing`, `genre`, `characters`, `job_number`, `synopsis`, `reprint_notes`, `notes`).

Formatting invariants enforced by `backend/validator`:
- UTF-8 encoding with Unix (`\n`) line endings and no raw embedded tabs or unescaped newlines inside field values.
- Explicit `?` marker for unknown credits (never left ambiguous when a credit is expected); `none` / explicit `no_<role>` flag when a role does not apply (e.g., no script on a silent cover).
- Sum of sequence `page_count` values should reconcile with issue `page_count` (warning if mismatch or uncertain).
- Price must include standard currency formatting (e.g., `1.50 USD`, `0.12 USD`, `none`).

## 4. Phase 0 Live Verification Checklist

Before submitting real edits to `comics.org` or opening Phase 2 PRs:
- [ ] Download an official SQLite dump from `https://www.comics.org/download/` and run `backend/gcd_db` schema introspection against it.
- [ ] Verify exact `ISSUE_FIELDS` and `SEQUENCE_FIELDS` column order against `GrandComicsDatabase/gcd-django` `apps/oi/import_export.py` (`beta` branch).
- [ ] Complete 1–2 real comic indexes on `beta.comics.org` or `comics.org` to validate TSV upload behavior and editor feedback firsthand.
