"""Multi-format user collection ingestion, upfront normalization, and GCD parity matching."""

from backend.collection.exceptions import (
    CollectionError,
    CollectionNotFoundError,
    CollectionParseError,
    CollectionTooLargeError,
    UnsupportedFormatError,
)
from backend.collection.parsers import MAX_COLLECTION_BYTES, sanitize_csv_cell
from backend.collection.storage import (
    confirm_collection_item_match,
    confirm_series_matches,
    delete_collection,
    export_collection_action_plan,
    get_collection_summary,
    import_collection_bytes,
    list_collections,
    query_collection_items,
    sync_collection_bytes,
)

__all__ = [
    "CollectionError",
    "CollectionParseError",
    "CollectionNotFoundError",
    "UnsupportedFormatError",
    "CollectionTooLargeError",
    "MAX_COLLECTION_BYTES",
    "sanitize_csv_cell",
    "import_collection_bytes",
    "sync_collection_bytes",
    "list_collections",
    "get_collection_summary",
    "query_collection_items",
    "confirm_collection_item_match",
    "confirm_series_matches",
    "export_collection_action_plan",
    "delete_collection",
]
