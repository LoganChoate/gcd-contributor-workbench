"""FastAPI entry point for the GCD Contributor Workbench."""

from __future__ import annotations

import os
from pathlib import Path

from fastapi import FastAPI

app = FastAPI(
    title="GCD Contributor Workbench API",
    version="0.1.0",
    description="Open-source contributor workbench and database completeness analytics for the Grand Comics Database.",
)


@app.get("/api/health")
def health() -> dict[str, object]:
    dump_path_raw = os.getenv("GCD_SQLITE_PATH", "./data/gcd.db")
    dump_path = Path(dump_path_raw)
    return {
        "status": "ok",
        "gcd_dump_loaded": dump_path.is_file(),
        "dump_filename": dump_path.name if dump_path.is_file() else None,
    }
