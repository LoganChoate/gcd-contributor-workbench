"""Safe path validation, read-only GCD SQLite mounting, and schema-tolerant helpers."""

from __future__ import annotations

import os
import re
import sqlite3
from pathlib import Path

from backend.gcd_db.exceptions import DumpNotFoundError, GcdDbError
from shared.schemas.models import CreditRole

_SAFE_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")

CREDIT_ROLE_BITS: dict[str, int] = {
    "script": 1,
    "pencils": 2,
    "inks": 4,
    "colors": 8,
    "letters": 16,
    "editing": 32,
}


def expand_credit_type_roles(role_name: str | None) -> tuple[CreditRole, ...]:
    """Expand atomic or compound GCD credit type names (e.g. 'pencils and inks', 'painting')."""
    if not role_name:
        return ()
    lowered = role_name.strip().lower()
    if not lowered:
        return ()
    if lowered == "painting":
        return (CreditRole.PENCILS, CreditRole.INKS, CreditRole.COLORS)

    roles: list[CreditRole] = []
    for role in (
        CreditRole.SCRIPT,
        CreditRole.PENCILS,
        CreditRole.INKS,
        CreditRole.COLORS,
        CreditRole.LETTERS,
        CreditRole.EDITING,
    ):
        if role.value in lowered:
            roles.append(role)
    return tuple(roles)


def expand_credit_type_mask(role_name: str | None) -> int:
    """Return a 6-bit mask of CreditRole flags covered by a GCD credit type name."""
    mask = 0
    for role in expand_credit_type_roles(role_name):
        mask |= CREDIT_ROLE_BITS[role.value]
    return mask


def get_default_gcd_path() -> Path:
    """Return configured GCD SQLite dump path from GCD_SQLITE_PATH."""
    return Path(os.getenv("GCD_SQLITE_PATH", "./data/gcd.db"))


def get_default_workbench_path() -> Path:
    """Return configured workbench SQLite path from WORKBENCH_DB_PATH."""
    return Path(os.getenv("WORKBENCH_DB_PATH", "./data/workbench.db"))


def validate_safe_path(
    path: Path | str,
    base_dir: Path | str | None = None,
    *,
    must_exist: bool = False,
) -> Path:
    """Validate a filesystem path against null-byte injection and path traversal."""
    if path is None:
        raise GcdDbError("Path must not be None.")

    raw = str(path)
    if not raw.strip():
        raise GcdDbError("Path must not be empty.")
    if "\x00" in raw:
        raise GcdDbError("Invalid null byte in path.")

    candidate = Path(raw)
    if ".." in candidate.parts:
        raise GcdDbError(f"Path traversal segment '..' is not allowed: {candidate.name}")

    resolved = candidate.resolve(strict=False)

    if base_dir is not None:
        base_raw = str(base_dir)
        if "\x00" in base_raw or ".." in Path(base_raw).parts:
            raise GcdDbError("Invalid base directory.")
        base_resolved = Path(base_raw).resolve(strict=False)
        if not resolved.is_relative_to(base_resolved):
            raise GcdDbError(f"Resolved path escapes allowed directory: {candidate.name}")

    if must_exist and not resolved.is_file():
        raise DumpNotFoundError(f"SQLite file not found: {candidate.name}")

    return resolved


def open_gcd_readonly(
    dump_path: Path | str,
    base_dir: Path | str | None = None,
) -> sqlite3.Connection:
    """Open the official GCD SQLite dump strictly read-only via SQLite URI mode=ro."""
    resolved = validate_safe_path(dump_path, base_dir=base_dir, must_exist=True)
    uri = f"{resolved.as_uri()}?mode=ro"
    try:
        conn = sqlite3.connect(uri, uri=True)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA query_only = ON;")
        conn.execute("PRAGMA cache_size = -65536;")
        conn.execute("PRAGMA temp_store = MEMORY;")
        return conn
    except sqlite3.Error as exc:
        raise GcdDbError(f"Unable to open GCD SQLite dump read-only: {exc}") from exc


def open_workbench_db(
    workbench_db_path: Path | str,
    base_dir: Path | str | None = None,
    *,
    create_parents: bool = True,
) -> sqlite3.Connection:
    """Open the mutable workbench SQLite database (FTS5 sidecar + audit snapshots)."""
    resolved = validate_safe_path(workbench_db_path, base_dir=base_dir, must_exist=False)
    if create_parents:
        resolved.parent.mkdir(parents=True, exist_ok=True)
    try:
        conn = sqlite3.connect(resolved)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode = WAL;")
        conn.execute("PRAGMA busy_timeout = 5000;")
        conn.execute("PRAGMA synchronous = NORMAL;")
        conn.execute("PRAGMA cache_size = -65536;")
        conn.execute("PRAGMA temp_store = MEMORY;")
        conn.execute("PRAGMA foreign_keys = ON;")
        return conn
    except sqlite3.Error as exc:
        raise GcdDbError(f"Unable to open workbench SQLite database: {exc}") from exc


def list_tables(conn: sqlite3.Connection) -> set[str]:
    """Return all user table/view names present in an open SQLite connection."""
    try:
        rows = conn.execute(
            "SELECT name FROM sqlite_master WHERE type IN ('table', 'view')"
        ).fetchall()
        return {str(row[0]) for row in rows}
    except sqlite3.Error as exc:
        raise GcdDbError(f"Failed to inspect sqlite_master: {exc}") from exc


def get_table_columns(conn: sqlite3.Connection, table_name: str) -> list[str]:
    """Return ordered column names for a validated table identifier via PRAGMA table_info."""
    if not _SAFE_IDENT_RE.fullmatch(table_name):
        raise GcdDbError(f"Invalid SQLite identifier: {table_name}")
    try:
        rows = conn.execute(f'PRAGMA table_info("{table_name}")').fetchall()
    except sqlite3.Error as exc:
        raise GcdDbError(f"Failed PRAGMA table_info for {table_name}: {exc}") from exc
    return [str(row["name"] if isinstance(row, sqlite3.Row) else row[1]) for row in rows]


def story_credit_uses_name_detail(conn: sqlite3.Connection) -> bool:
    """Detect whether gcd_story_credit.creator_id references gcd_creator_name_detail.id."""
    try:
        rows = conn.execute('PRAGMA foreign_key_list("gcd_story_credit")').fetchall()
    except sqlite3.Error:
        return False
    for row in rows:
        from_col = str(row["from"] if isinstance(row, sqlite3.Row) else row[3])
        ref_table = str(row["table"] if isinstance(row, sqlite3.Row) else row[2])
        if from_col == "creator_id" and ref_table == "gcd_creator_name_detail":
            return True
    return False
