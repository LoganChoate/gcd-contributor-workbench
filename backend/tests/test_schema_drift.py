"""Schema & OpenAPI drift guard between Pydantic models and TypeScript types."""

from __future__ import annotations

import inspect
import re
import unittest
from pathlib import Path

from pydantic import BaseModel

from backend.api.main import app
from shared.schemas import models as py_models

_ROOT = Path(__file__).resolve().parents[2]
_TYPES_TS = _ROOT / "shared" / "schemas" / "types.ts"
_GCD_TS = _ROOT / "frontend" / "src" / "types" / "gcd.ts"

_TS_INTERFACE_RE = re.compile(
    r"export\s+interface\s+([A-Za-z0-9_]+)\s*\{([^}]*)\}",
    re.DOTALL,
)
_TS_TYPE_RE = re.compile(r"export\s+type\s+([A-Za-z0-9_]+)\s*=")
_TS_FIELD_RE = re.compile(r"^\s*([A-Za-z0-9_]+)\??\s*:", re.MULTILINE)
_TS_REEXPORT_BLOCK_RE = re.compile(
    r"export\s+type\s*\{([^}]+)\}\s*from\s*[\"']@shared/schemas/types[\"']",
    re.DOTALL,
)


def _parse_ts_interfaces(ts_text: str) -> dict[str, set[str]]:
    interfaces: dict[str, set[str]] = {}
    for match in _TS_INTERFACE_RE.finditer(ts_text):
        name = match.group(1)
        body = match.group(2)
        fields = {f.group(1) for f in _TS_FIELD_RE.finditer(body)}
        interfaces[name] = fields
    return interfaces


def _parse_ts_exported_symbols(ts_text: str) -> set[str]:
    symbols = {m.group(1) for m in _TS_INTERFACE_RE.finditer(ts_text)}
    symbols.update(m.group(1) for m in _TS_TYPE_RE.finditer(ts_text))
    return symbols


def _parse_gcd_ts_exports(gcd_text: str) -> set[str]:
    exported = _parse_ts_exported_symbols(gcd_text)
    for block in _TS_REEXPORT_BLOCK_RE.finditer(gcd_text):
        for token in block.group(1).split(","):
            cleaned = token.strip()
            if not cleaned:
                continue
            if " as " in cleaned:
                cleaned = cleaned.split(" as ")[-1].strip()
            exported.add(cleaned)
    return exported


class SchemaDriftTests(unittest.TestCase):
    def test_all_pydantic_models_and_fields_exist_in_typescript(self) -> None:
        types_text = _TYPES_TS.read_text(encoding="utf-8")
        gcd_text = _GCD_TS.read_text(encoding="utf-8")

        ts_interfaces = _parse_ts_interfaces(types_text)
        ts_symbols = _parse_ts_exported_symbols(types_text)
        gcd_exports = _parse_gcd_ts_exports(gcd_text)

        pydantic_models: list[type[BaseModel]] = [
            obj
            for _name, obj in inspect.getmembers(py_models, inspect.isclass)
            if issubclass(obj, BaseModel)
            and obj is not BaseModel
            and obj.__module__ == py_models.__name__
        ]
        self.assertGreater(len(pydantic_models), 20)

        missing_in_types_ts: list[str] = []
        missing_in_gcd_ts: list[str] = []
        missing_fields: list[str] = []

        for model_cls in pydantic_models:
            name = model_cls.__name__
            if name not in ts_symbols:
                missing_in_types_ts.append(name)
                continue
            if name not in gcd_exports:
                missing_in_gcd_ts.append(name)
            ts_fields = ts_interfaces.get(name, set())
            for field_name in model_cls.model_fields:
                if field_name not in ts_fields:
                    missing_fields.append(f"{name}.{field_name}")

        self.assertEqual(
            missing_in_types_ts,
            [],
            f"Models missing in shared/schemas/types.ts: {missing_in_types_ts}",
        )
        self.assertEqual(
            missing_in_gcd_ts,
            [],
            f"Models missing in frontend/src/types/gcd.ts: {missing_in_gcd_ts}",
        )
        self.assertEqual(
            missing_fields,
            [],
            f"Model fields missing in shared/schemas/types.ts: {missing_fields}",
        )

    def test_openapi_schemas_match_typescript_types(self) -> None:
        types_text = _TYPES_TS.read_text(encoding="utf-8")
        ts_symbols = _parse_ts_exported_symbols(types_text)
        openapi = app.openapi()
        schemas = openapi.get("components", {}).get("schemas", {})
        self.assertGreater(len(schemas), 15)

        py_model_names = {
            name
            for name, obj in inspect.getmembers(py_models, inspect.isclass)
            if issubclass(obj, BaseModel)
            and obj is not BaseModel
            and obj.__module__ == py_models.__name__
        }
        missing = sorted(
            name
            for name in schemas
            if name in py_model_names and name not in ts_symbols
        )
        self.assertEqual(
            missing,
            [],
            f"OpenAPI component schemas missing from types.ts: {missing}",
        )


if __name__ == "__main__":
    unittest.main()
