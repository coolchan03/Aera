#!/usr/bin/env python3
"""Verify a release manifest against artifact files (size and SHA-256), including its SBOM.

Usage:
    python scripts/verify_release.py --manifest release-manifest.json --directory release-artifacts

Exit status is 0 only when every listed file exists in the directory, its size and SHA-256 match,
and the optional SBOM entry matches too. This does not verify code signatures; use signtool or
apksigner for that.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import sys

MANIFEST_VERSION = 1
_SHA256 = re.compile(r"^[0-9a-f]{64}$")


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _plain_name(name: object) -> bool:
    return (isinstance(name, str) and bool(name) and name not in (".", "..")
            and Path(name).name == name and "/" not in name and "\\" not in name)


def _check_record(record: object, directory: Path, what: str) -> list[str]:
    errors: list[str] = []
    if not isinstance(record, dict):
        return [f"{what} must be an object"]
    name = record.get("filename")
    if not _plain_name(name):
        return [f"{what} has an invalid filename: {name!r}"]
    size = record.get("size")
    if type(size) is not int or size < 0:
        errors.append(f"{what} ({name}) has an invalid size: {size!r}")
    digest = record.get("sha256")
    if not isinstance(digest, str) or not _SHA256.fullmatch(digest):
        errors.append(f"{what} ({name}) has an invalid sha256: {digest!r}")
    if errors:
        return errors
    path = directory / name
    if not path.is_file():
        return [f"{what} ({name}) is missing from {directory}"]
    actual_size = path.stat().st_size
    if actual_size != size:
        errors.append(f"{what} ({name}) size mismatch: manifest {size}, file {actual_size}")
    actual_digest = _sha256_file(path)
    if actual_digest != digest:
        errors.append(f"{what} ({name}) SHA-256 mismatch: manifest {digest}, file {actual_digest}")
    return errors


def verify_manifest(manifest_path: Path, directory: Path | None = None) -> list[str]:
    """Return a list of errors (empty when the manifest and all files verify)."""
    manifest_path = Path(manifest_path)
    directory = Path(directory) if directory is not None else manifest_path.parent
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        return [f"cannot read manifest: {error}"]
    if not isinstance(manifest, dict):
        return ["manifest must be a JSON object"]
    errors: list[str] = []
    if manifest.get("manifest_version") != MANIFEST_VERSION:
        errors.append(f"manifest_version must be {MANIFEST_VERSION}")
    if manifest.get("application") != "Aera":
        errors.append("application must be 'Aera'")
    if not isinstance(manifest.get("version"), str) or not manifest.get("version", "").strip():
        errors.append("version must be a non-empty string")
    if not isinstance(manifest.get("commit", ""), str):
        errors.append("commit must be a string")
    artifacts = manifest.get("artifacts")
    if not isinstance(artifacts, list) or not artifacts:
        errors.append("artifacts must be a non-empty list")
        artifacts = []
    seen = set()
    for index, record in enumerate(artifacts):
        name = record.get("filename") if isinstance(record, dict) else None
        if isinstance(name, str) and name in seen:
            errors.append(f"duplicate artifact filename: {name}")
        if isinstance(name, str):
            seen.add(name)
        errors.extend(_check_record(record, directory, f"artifacts[{index}]"))
    sbom = manifest.get("sbom")
    if sbom is not None:
        if isinstance(sbom, dict) and sbom.get("filename") in seen:
            errors.append("sbom filename must not duplicate an artifact filename")
        errors.extend(_check_record(sbom, directory, "sbom"))
    return errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Verify Aera release manifest hashes.")
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--directory", type=Path, default=None,
                        help="folder holding the artifacts (default: the manifest's folder)")
    args = parser.parse_args(argv)
    errors = verify_manifest(args.manifest, args.directory)
    if errors:
        print(f"release verification failed ({len(errors)} error(s)):", file=sys.stderr)
        for error in errors:
            print(f"  - {error}", file=sys.stderr)
        return 1
    manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
    extra = 1 if manifest.get("sbom") is not None else 0
    print(f"OK: {len(manifest['artifacts'])} artifact(s) and {extra} SBOM file verified for Aera "
          f"{manifest['version']}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
