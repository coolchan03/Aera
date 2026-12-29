"""Aera-Taxora contract validation without an external JSON Schema package.

The repository ships JSON Schema files under ``schemas/``.  This module implements the small
subset of Draft 2020-12 used by those files (local ``$ref``, types, enums, consts, required,
properties, additionalProperties, patterns, lengths, numeric bounds, array bounds, items,
allOf/anyOf/oneOf, if/then/else and the uuid/date/date-time formats).  It is deliberately
fail-closed: an unsupported schema keyword is an error rather than silently skipped.

The validators in ``taxora_export`` and ``taxora_import`` also perform semantic checks that JSON
Schema cannot express (balanced journals, exact-decimal arithmetic, source hashes, stale-book
checks and idempotency).
"""
from __future__ import annotations

import json
import re
from datetime import date, datetime
from pathlib import Path
from typing import Any
from uuid import UUID


class TaxoraSchemaError(ValueError):
    """The payload does not match the Aera-Taxora contract."""


SCHEMA_DIR = Path(__file__).resolve().parents[2] / "schemas"
TRANSFER_SCHEMA = "taxora-transfer-v1.schema.json"
ADJUSTMENT_SCHEMA = "taxora-adjustment-v1.schema.json"
RETURN_SCHEMA = "taxora-return-v1.schema.json"

_DECIMAL = re.compile(r"^-?[0-9]+(?:\.[0-9]+)?$")
_UUID = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")
_SUPPORTED = {
    "$schema", "$id", "$defs", "$ref", "title", "description", "type", "const", "enum",
    "required", "properties", "additionalProperties", "pattern", "minLength", "maxLength",
    "minimum", "maximum", "minItems", "maxItems", "items", "allOf", "anyOf", "oneOf",
    "if", "then", "else", "format", "minProperties",
}


def load_schema(name: str) -> dict:
    path = SCHEMA_DIR / name
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise TaxoraSchemaError(f"Cannot read contract schema {name}: {error}") from None


def _is_type(value: Any, kind: str) -> bool:
    if kind == "object":
        return isinstance(value, dict)
    if kind == "array":
        return isinstance(value, list)
    if kind == "string":
        return isinstance(value, str)
    if kind == "boolean":
        return isinstance(value, bool)
    if kind == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if kind == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if kind == "null":
        return value is None
    return False


def _resolve(ref: str, root: dict) -> dict:
    if not isinstance(ref, str) or not ref.startswith("#/"):
        raise TaxoraSchemaError(f"unsupported $ref {ref!r}")
    node: Any = root
    for part in ref[2:].split("/"):
        part = part.replace("~1", "/").replace("~0", "~")
        if not isinstance(node, dict) or part not in node:
            raise TaxoraSchemaError(f"unresolved $ref {ref!r}")
        node = node[part]
    if not isinstance(node, dict):
        raise TaxoraSchemaError(f"$ref {ref!r} does not point to a schema object")
    return node


def _check_format(value: str, fmt: str) -> bool:
    if fmt == "uuid":
        return bool(_UUID.fullmatch(value))
    if fmt == "date":
        try:
            date.fromisoformat(value)
            return bool(re.fullmatch(r"\d{4}-\d{2}-\d{2}", value))
        except ValueError:
            return False
    if fmt == "date-time":
        try:
            datetime.fromisoformat(value.replace("Z", "+00:00"))
            return "T" in value
        except ValueError:
            return False
    raise TaxoraSchemaError(f"unsupported schema format {fmt!r}")


def validate_instance(instance: Any, schema: dict, *, root: dict | None = None, path: str = "$") -> list[str]:
    """Return a list of contract errors for ``instance`` against ``schema``."""
    root = schema if root is None else root
    if "$ref" in schema:
        return validate_instance(instance, _resolve(schema["$ref"], root), root=root, path=path)
    unknown = set(schema) - _SUPPORTED
    if unknown:
        return [f"{path}: schema uses unsupported keyword(s) {sorted(unknown)}"]
    errors: list[str] = []
    if "type" in schema:
        kinds = schema["type"] if isinstance(schema["type"], list) else [schema["type"]]
        if not any(_is_type(instance, kind) for kind in kinds):
            return [f"{path}: expected {' or '.join(kinds)}"]
    if "const" in schema and instance != schema["const"]:
        errors.append(f"{path}: must be {schema['const']!r}")
    if "enum" in schema and instance not in schema["enum"]:
        errors.append(f"{path}: must be one of {schema['enum']!r}")
    if isinstance(instance, str):
        if "minLength" in schema and len(instance) < schema["minLength"]:
            errors.append(f"{path}: shorter than {schema['minLength']}")
        if "maxLength" in schema and len(instance) > schema["maxLength"]:
            errors.append(f"{path}: longer than {schema['maxLength']}")
        if "pattern" in schema and not re.fullmatch(schema["pattern"], instance):
            errors.append(f"{path}: does not match {schema['pattern']}")
        if "format" in schema and not _check_format(instance, schema["format"]):
            errors.append(f"{path}: invalid {schema['format']}")
    if isinstance(instance, (int, float)) and not isinstance(instance, bool):
        if "minimum" in schema and instance < schema["minimum"]:
            errors.append(f"{path}: below {schema['minimum']}")
        if "maximum" in schema and instance > schema["maximum"]:
            errors.append(f"{path}: above {schema['maximum']}")
    if isinstance(instance, list):
        if "minItems" in schema and len(instance) < schema["minItems"]:
            errors.append(f"{path}: fewer than {schema['minItems']} items")
        if "maxItems" in schema and len(instance) > schema["maxItems"]:
            errors.append(f"{path}: more than {schema['maxItems']} items")
        if "items" in schema:
            for index, item in enumerate(instance):
                errors.extend(validate_instance(item, schema["items"], root=root, path=f"{path}[{index}]"))
    if isinstance(instance, dict):
        if "minProperties" in schema and len(instance) < schema["minProperties"]:
            errors.append(f"{path}: fewer than {schema['minProperties']} properties")
        for key in schema.get("required", []):
            if key not in instance:
                errors.append(f"{path}: missing required property {key!r}")
        properties = schema.get("properties", {})
        extra = schema.get("additionalProperties", True)
        for key, value in instance.items():
            if key in properties:
                errors.extend(validate_instance(value, properties[key], root=root, path=f"{path}.{key}"))
            elif extra is False:
                errors.append(f"{path}: unknown property {key!r}")
            elif isinstance(extra, dict):
                errors.extend(validate_instance(value, extra, root=root, path=f"{path}.{key}"))
    for sub in schema.get("allOf", []):
        errors.extend(validate_instance(instance, sub, root=root, path=path))
    if "anyOf" in schema:
        if not any(not validate_instance(instance, sub, root=root, path=path) for sub in schema["anyOf"]):
            errors.append(f"{path}: must match at least one allowed shape")
    if "oneOf" in schema:
        matches = sum(not validate_instance(instance, sub, root=root, path=path) for sub in schema["oneOf"])
        if matches != 1:
            errors.append(f"{path}: must match exactly one allowed shape")
    if "if" in schema:
        branch = "then" if not validate_instance(instance, schema["if"], root=root, path=path) else "else"
        if branch in schema:
            errors.extend(validate_instance(instance, schema[branch], root=root, path=path))
    return errors


def check(instance: Any, schema_name: str, label: str = "payload") -> None:
    """Raise TaxoraSchemaError when ``instance`` fails the named schema."""
    schema = load_schema(schema_name)
    errors = validate_instance(instance, schema)
    if errors:
        shown = "; ".join(errors[:6])
        more = f" (+{len(errors) - 6} more)" if len(errors) > 6 else ""
        raise TaxoraSchemaError(f"{label} does not match {schema_name}: {shown}{more}")


def is_decimal_string(value: Any) -> bool:
    return isinstance(value, str) and bool(_DECIMAL.fullmatch(value))
