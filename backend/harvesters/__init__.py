"""National legal-deposit catalog harvesters (NDL Japan OpenSearch & BnF France SRU)."""

from backend.harvesters._common import HarvesterError, normalize_isbn_digits
from backend.harvesters.bnf_france import harvest_bnf_france, sanitize_cql_query
from backend.harvesters.cache_store import (
    browse_cached_harvest,
    cancel_harvest_job,
    get_cache_overview,
    get_harvest_job,
    has_cached_records,
    start_harvest_job,
    upsert_harvested_records,
)
from backend.harvesters.dnb_germany import harvest_dnb_germany
from backend.harvesters.gap_report import (
    export_global_gap_report,
    generate_global_gap_report,
)
from backend.harvesters.matcher import (
    cross_match_harvested_with_gcd,
    harvested_record_to_issue_draft,
    run_harvester,
)
from backend.harvesters.ndl_japan import harvest_ndl_japan

__all__ = [
    "HarvesterError",
    "normalize_isbn_digits",
    "sanitize_cql_query",
    "harvest_ndl_japan",
    "harvest_bnf_france",
    "harvest_dnb_germany",
    "cross_match_harvested_with_gcd",
    "harvested_record_to_issue_draft",
    "run_harvester",
    "get_cache_overview",
    "browse_cached_harvest",
    "has_cached_records",
    "upsert_harvested_records",
    "start_harvest_job",
    "get_harvest_job",
    "cancel_harvest_job",
    "generate_global_gap_report",
    "export_global_gap_report",
]
