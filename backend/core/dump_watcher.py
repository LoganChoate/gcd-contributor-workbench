"""Startup dump freshness check and safe zip auto-extraction watcher."""

from __future__ import annotations

import os
import re
import zipfile
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

from backend.core.config import resolve_safe_path

GCD_DOWNLOAD_URL = "https://www.comics.org/download/"
SQLITE_MAGIC_HEADER = b"SQLite format 3\x00"
_DATE_RE = re.compile(r"(\d{4}-\d{2}-\d{2})")
_DRIVE_PREFIX_RE = re.compile(r"^[A-Za-z]:")
_CHUNK_SIZE = 1024 * 1024  # 1 MiB


def compute_dump_freshness(
    dump_path: Path | None,
    *,
    today: date | None = None,
    stale_days: int = 30,
) -> dict[str, Any]:
    """Compute dump date, age in days, and whether a monthly GCD update is due."""
    ref_today = today or datetime.now(timezone.utc).date()

    if dump_path is None or not dump_path.is_file():
        return {
            "dump_date": None,
            "age_days": None,
            "update_due": True,
            "download_url": GCD_DOWNLOAD_URL,
            "freshness_message": (
                "No GCD SQLite dump loaded. Download the latest dump from comics.org."
            ),
        }

    parsed_date: date | None = None
    match = _DATE_RE.search(dump_path.name)
    if match:
        try:
            parsed_date = date.fromisoformat(match.group(1))
        except ValueError:
            parsed_date = None

    if parsed_date is None:
        mtime = dump_path.stat().st_mtime
        parsed_date = datetime.fromtimestamp(mtime, tz=timezone.utc).date()

    age_days = max(0, (ref_today - parsed_date).days)
    newer_month_released = (
        (ref_today.year, ref_today.month) > (parsed_date.year, parsed_date.month)
        and ref_today.day >= 2
    )
    update_due = age_days >= stale_days or newer_month_released

    if update_due:
        freshness_message = (
            f"Dump {parsed_date.isoformat()} is {age_days} days old; "
            "a newer monthly GCD dump may be available."
        )
    else:
        freshness_message = (
            f"Dump {parsed_date.isoformat()} is up to date ({age_days} days old)."
        )

    return {
        "dump_date": parsed_date.isoformat(),
        "age_days": age_days,
        "update_due": update_due,
        "download_url": GCD_DOWNLOAD_URL,
        "freshness_message": freshness_message,
    }


def _validate_zip_member_name(member_name: str) -> None:
    """Reject zip-slip traversal, absolute paths, and Windows drive prefixes."""
    if not member_name or "\x00" in member_name:
        raise ValueError("Zip member has empty or invalid filename.")
    if member_name.startswith(("/", "\\")) or _DRIVE_PREFIX_RE.match(member_name):
        raise ValueError(f"Zip member uses forbidden absolute path: {member_name}")
    parts = re.split(r"[/\\]+", member_name)
    if ".." in parts:
        raise ValueError(f"Zip member contains path traversal '..': {member_name}")


def extract_sqlite_from_zip_safe(
    zip_path: Path,
    target_dir: Path,
    *,
    max_uncompressed_bytes: int = 20 * 1024 * 1024 * 1024,
) -> Path | None:
    """Safely stream-extract a GCD SQLite dump from zip_path into target_dir."""
    try:
        target_dir.mkdir(parents=True, exist_ok=True)
    except PermissionError as exc:
        raise PermissionError(
            "Permission denied writing to dump directory; on Linux Docker run "
            "'chown -R 10001:10001 data/dumps'."
        ) from exc
    resolved_target_dir = target_dir.resolve()

    with zipfile.ZipFile(zip_path, "r") as zf:
        selected: zipfile.ZipInfo | None = None
        for info in zf.infolist():
            if info.is_dir():
                continue
            normalized = info.filename.replace("\\", "/")
            if normalized.startswith("__MACOSX/") or "/__MACOSX/" in normalized:
                continue
            _validate_zip_member_name(info.filename)
            lower_name = normalized.lower()
            if lower_name.endswith((".db", ".sqlite", ".sqlite3")):
                selected = info
                break

        if selected is None:
            return None

        if selected.file_size > max_uncompressed_bytes:
            raise ValueError(
                f"Zip member '{selected.filename}' exceeds max uncompressed size."
            )

        date_match = _DATE_RE.search(zip_path.name)
        if date_match:
            out_name = f"{date_match.group(1)}.db"
        else:
            out_name = Path(selected.filename.replace("\\", "/")).name

        output_db = resolve_safe_path(
            resolved_target_dir / out_name, [resolved_target_dir]
        )

        if (
            output_db.is_file()
            and output_db.stat().st_mtime >= zip_path.stat().st_mtime
        ):
            return None

        part_path = resolve_safe_path(
            resolved_target_dir / f"{out_name}.part", [resolved_target_dir]
        )
        total_written = 0
        header_buf = bytearray()

        try:
            with zf.open(selected, "r") as src, part_path.open("wb") as dst:
                while True:
                    chunk = src.read(_CHUNK_SIZE)
                    if not chunk:
                        break
                    total_written += len(chunk)
                    if total_written > max_uncompressed_bytes:
                        raise ValueError(
                            "Zip stream exceeded maximum allowed uncompressed size."
                        )
                    if len(header_buf) < 16:
                        need = 16 - len(header_buf)
                        header_buf.extend(chunk[:need])
                    dst.write(chunk)

            if bytes(header_buf[:16]) != SQLITE_MAGIC_HEADER:
                raise ValueError(
                    f"Extracted file '{out_name}' is not a valid SQLite 3 database."
                )

            os.replace(part_path, output_db)
        except PermissionError as exc:
            if part_path.exists():
                part_path.unlink(missing_ok=True)
            raise PermissionError(
                "Permission denied writing to dump directory; on Linux Docker run "
                "'chown -R 10001:10001 data/dumps'."
            ) from exc
        except Exception:
            if part_path.exists():
                part_path.unlink(missing_ok=True)
            raise

        return output_db


def scan_watch_dir_for_dumps(
    watch_dir: Path,
    *,
    current_dump_path: Path | None = None,
) -> dict[str, Any]:
    """Scan watch_dir for new .zip or .db GCD dumps and safely auto-extract."""
    warnings: list[str] = []
    extracted_db: Path | None = None

    if watch_dir.is_dir():
        try:
            zip_files = sorted(
                (p for p in watch_dir.glob("*.zip") if p.is_file()),
                key=lambda p: (p.stat().st_mtime, p.name),
                reverse=True,
            )
            for zp in zip_files:
                try:
                    out = extract_sqlite_from_zip_safe(zp, watch_dir)
                    if out is not None and extracted_db is None:
                        extracted_db = out
                except Exception as exc:
                    warnings.append(f"Skipped zip '{zp.name}': {exc}")

            db_files = sorted(
                (p for p in watch_dir.glob("*.db") if p.is_file()),
                key=lambda p: (p.stat().st_mtime, p.name),
                reverse=True,
            )
            newest_db: Path | None = db_files[0] if db_files else None
        except PermissionError:
            warnings.append(
                "Permission denied accessing dump directory; on Linux Docker run "
                "'chown -R 10001:10001 data/dumps'."
            )
            newest_db = None
    else:
        newest_db = None

    changed = bool(
        extracted_db is not None
        or (
            newest_db is not None
            and current_dump_path is not None
            and newest_db.resolve() != current_dump_path.resolve()
        )
        or (newest_db is not None and current_dump_path is None)
    )

    return {
        "extracted_db": extracted_db,
        "newest_db": newest_db,
        "changed": changed,
        "warnings": warnings,
    }
