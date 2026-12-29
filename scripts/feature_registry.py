#!/usr/bin/env python3
"""Validate Aera's machine-readable feature registry (docs/feature-registry.json).

Schema (schema_version 1):
  top level: schema_version, app_version, android_version, updated (YYYY-MM-DD), status_legend, features
  feature:   id, name, summary, platforms, status, evidence, gaps (optional: notes)

Checks:
- app_version equals __version__ in src/aera/__init__.py;
- every status is in status_legend and every legend status is used at least once;
- platforms are known values; ids are unique lowercase slugs;
- every evidence path exists as a file inside the repository and no path escapes it;
- required keys are present and have the right types.

Usage:
    python scripts/feature_registry.py --check
    python scripts/feature_registry.py --list
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_REGISTRY = ROOT / "docs" / "feature-registry.json"
APP_INIT = ROOT / "src" / "aera" / "__init__.py"

STATUSES = ("implemented_tested", "partial", "not_verified", "blocked", "archived")
PLATFORMS = ("desktop", "web", "android", "browser", "server", "release", "ci")
SLUG = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
TOP_KEYS = {"schema_version", "app_version", "android_version", "updated", "status_legend", "features"}
FEATURE_KEYS = {"id", "name", "summary", "platforms", "status", "evidence", "gaps", "notes"}
REQUIRED_FEATURE_KEYS = ("id", "name", "summary", "platforms", "status", "evidence", "gaps")


def app_version(root: Path = ROOT) -> str:
    text = (root / "src" / "aera" / "__init__.py").read_text(encoding="utf-8")
    match = re.search(r'^__version__\s*=\s*"([^"]+)"', text, re.MULTILINE)
    if not match:
        raise ValueError("Could not read __version__ from src/aera/__init__.py")
    return match.group(1)


def load_registry(path: Path = DEFAULT_REGISTRY) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def validate_registry(registry: object, root: Path = ROOT) -> list[str]:
    errors: list[str] = []
    root = Path(root).resolve()
    if not isinstance(registry, dict):
        return ["registry must be a JSON object"]
    missing = TOP_KEYS - set(registry)
    if missing:
        errors.append(f"missing top-level keys: {sorted(missing)}")
    extra = set(registry) - TOP_KEYS
    if extra:
        errors.append(f"unknown top-level keys: {sorted(extra)}")
    if registry.get("schema_version") != 1:
        errors.append("schema_version must be 1")
    if registry.get("updated") and not DATE.fullmatch(str(registry.get("updated"))):
        errors.append("updated must be YYYY-MM-DD")
    try:
        expected_version = app_version(root)
        if registry.get("app_version") != expected_version:
            errors.append(f"app_version {registry.get('app_version')!r} does not match src/aera/__init__.py "
                          f"({expected_version!r})")
    except (OSError, ValueError) as error:
        errors.append(str(error))
    if not isinstance(registry.get("android_version"), str) or not registry.get("android_version", "").strip():
        errors.append("android_version must be a non-empty string")
    legend = registry.get("status_legend")
    if not isinstance(legend, dict) or set(legend) != set(STATUSES) or not all(
            isinstance(text, str) and text.strip() for text in legend.values()):
        errors.append(f"status_legend must define exactly: {', '.join(STATUSES)}")
    features = registry.get("features")
    if not isinstance(features, list) or not features:
        errors.append("features must be a non-empty list")
        return errors
    seen_ids: set[str] = set()
    used_statuses: set[str] = set()
    for index, feature in enumerate(features):
        where = f"features[{index}]"
        if not isinstance(feature, dict):
            errors.append(f"{where} must be an object")
            continue
        fid = feature.get("id")
        if isinstance(fid, str):
            where = f"feature {fid!r}"
        missing = set(REQUIRED_FEATURE_KEYS) - set(feature)
        if missing:
            errors.append(f"{where}: missing keys {sorted(missing)}")
        unknown = set(feature) - FEATURE_KEYS
        if unknown:
            errors.append(f"{where}: unknown keys {sorted(unknown)}")
        if not isinstance(fid, str) or not SLUG.fullmatch(fid):
            errors.append(f"{where}: id must be a lowercase slug")
        elif fid in seen_ids:
            errors.append(f"{where}: duplicate id")
        else:
            seen_ids.add(fid)
        for key in ("name", "summary"):
            if not isinstance(feature.get(key), str) or not feature.get(key, "").strip():
                errors.append(f"{where}: {key} must be a non-empty string")
        if "notes" in feature and not isinstance(feature["notes"], str):
            errors.append(f"{where}: notes must be a string")
        platforms = feature.get("platforms")
        if not isinstance(platforms, list) or not platforms or not all(p in PLATFORMS for p in platforms):
            errors.append(f"{where}: platforms must be a non-empty list from {list(PLATFORMS)}")
        status = feature.get("status")
        if status not in STATUSES:
            errors.append(f"{where}: status must be one of {list(STATUSES)}")
        else:
            used_statuses.add(status)
        evidence = feature.get("evidence")
        if not isinstance(evidence, list) or not evidence:
            errors.append(f"{where}: evidence must be a non-empty list of repository file paths")
        else:
            for rel in evidence:
                if not isinstance(rel, str) or not rel.strip():
                    errors.append(f"{where}: evidence paths must be non-empty strings")
                    continue
                candidate = (root / rel).resolve()
                if Path(rel).is_absolute() or not candidate.is_relative_to(root):
                    errors.append(f"{where}: evidence path {rel!r} must be relative to the repository")
                elif not candidate.is_file():
                    errors.append(f"{where}: evidence file {rel!r} does not exist")
        gaps = feature.get("gaps")
        if not isinstance(gaps, list) or not all(isinstance(gap, str) and gap.strip() for gap in gaps):
            errors.append(f"{where}: gaps must be a list of non-empty strings (use [] when none are known)")
    unused = set(STATUSES) - used_statuses
    if unused:
        errors.append(f"status_legend entries not used by any feature: {sorted(unused)}")
    return errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Validate or list the Aera feature registry.")
    parser.add_argument("--registry", type=Path, default=DEFAULT_REGISTRY)
    parser.add_argument("--check", action="store_true", help="validate and report errors (default action)")
    parser.add_argument("--list", action="store_true", help="print one line per feature after validation")
    args = parser.parse_args(argv)
    try:
        registry = load_registry(args.registry)
    except (OSError, json.JSONDecodeError) as error:
        print(f"feature registry check failed: {error}", file=sys.stderr)
        return 1
    errors = validate_registry(registry)
    if errors:
        print(f"feature registry check failed ({len(errors)} error(s)):", file=sys.stderr)
        for error in errors:
            print(f"  - {error}", file=sys.stderr)
        return 1
    features = registry["features"]
    if args.list:
        for feature in features:
            print(f"{feature['id']}\t{feature['status']}\t{','.join(feature['platforms'])}")
    print(f"feature registry OK: {len(features)} features, app {registry['app_version']}, "
          f"Android {registry['android_version']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
