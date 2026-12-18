"""GCD SQLite dump loader, schema inspector, and FTS5 sidecar search module."""

from backend.gcd_db.connection import (
    get_default_gcd_path,
    get_default_workbench_path,
    open_gcd_readonly,
    open_workbench_db,
    validate_safe_path,
)
from backend.gcd_db.creators import preview_creator_links
from backend.gcd_db.drafts import (
    clone_previous_issue_draft,
    load_issue_draft,
    resolve_gcd_issue_from_signals,
)
from backend.gcd_db.exceptions import (
    DumpNotFoundError,
    GcdDbError,
    SchemaCompatibilityError,
)
from backend.gcd_db.fts import build_fts_sidecar, search_gcd
from backend.gcd_db.publisher_names import format_publisher_display_name
from backend.gcd_db.schema import inspect_dump_schema

__all__ = [
    "GcdDbError",
    "DumpNotFoundError",
    "SchemaCompatibilityError",
    "inspect_dump_schema",
    "build_fts_sidecar",
    "search_gcd",
    "load_issue_draft",
    "clone_previous_issue_draft",
    "resolve_gcd_issue_from_signals",
    "preview_creator_links",
    "format_publisher_display_name",
    "validate_safe_path",
    "open_gcd_readonly",
    "open_workbench_db",
    "get_default_gcd_path",
    "get_default_workbench_path",
]
