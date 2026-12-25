#!/usr/bin/env python3
"""Create a release manifest (file name, size, SHA-256) for release artifacts.

The manifest is not a code signature. It proves only that the listed bytes are the bytes described.
Signature checks stay with the platform tools (signtool verify on Windows, apksigner verify on
Android). See docs/release/SIGNING.md and docs/release/RELEASE_CHECKLIST.md.

Usage:
    python scripts/release_manifest.py --output release-manifest.json \\
        --sbom sbom.cdx.json --commit "$GITHUB_SHA" aera.apk Aera-setup.exe
    python scripts/verify_release.py --manifest release-manifest.json --directory .
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MANIFEST_VERSION = 1
_SHA256 = re.compile(r"^[0-9a-f]{64}$")


def app_version(root: Path = ROOT) -> str:
    text = (root / "src" / "aera" / "__init__.py").read_text(encoding="utf-8")
    match = re.search(r'^__version__\s*=\s*"([^"]+)"', text, re.MULTILINE)
    if not match:
        raise ValueError("Could not read __version__ from src/aera/__init__.py")
    return match.group(1)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def file_record(path: Path) -> dict:
    path = Path(path)
    if not path.is_file():
        raise ValueError(f"Artifact is not a file: {path}")
    return {"filename": path.name, "size": path.stat().st_size, "sha256": sha256_file(path)}


def _check_name(name: object, what: str) -> None:
    if not isinstance(name, str) or not name or name in (".", "..") or Path(name).name != name or "/" in name or "\\" in name:
        raise ValueError(f"{what} must be a plain file name without folders: {name!r}")


def build_manifest(artifacts, *, root: Path = ROOT, version: str | None = None, commit: str = "",
                   sbom: Path | None = None, created: str | None = None) -> dict:
    """Return a manifest dict for artifact paths. Artifact names must be unique plain file names."""
    version = version or app_version(root)
    records = []
    seen = set()
    for path in artifacts:
        record = file_record(Path(path))
        if record["filename"] in seen:
            raise ValueError(f"Duplicate artifact file name: {record['filename']}")
        seen.add(record["filename"])
        records.append(record)
    if not records:
        raise ValueError("At least one artifact is required.")
    records.sort(key=lambda item: item["filename"])
    sbom_record = None
    if sbom is not None:
        sbom_record = file_record(Path(sbom))
        if sbom_record["filename"] in seen:
            raise ValueError("The SBOM file name must not also appear in the artifact list.")
    if created is None:
        created = datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    return {
        "manifest_version": MANIFEST_VERSION,
        "application": "Aera",
        "version": version,
        "created_utc": created,
        "commit": str(commit or ""),
        "sbom": sbom_record,
        "artifacts": records,
    }


def render_manifest(manifest: dict) -> str:
    return json.dumps(manifest, indent=2, ensure_ascii=False) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Write a SHA-256 manifest for Aera release artifacts.")
    parser.add_argument("--output", type=Path, required=True, help="manifest JSON file to write")
    parser.add_argument("--sbom", type=Path, help="SBOM file to include (must be beside the manifest at verification)")
    parser.add_argument("--commit", default="", help="git commit SHA for the release (optional)")
    parser.add_argument("--version", default=None, help="application version (default: src/aera/__init__.py)")
    parser.add_argument("--created", default=None, help="fixed created_utc value, for reproducible tests")
    parser.add_argument("--root", type=Path, default=ROOT, help="repository root for the default version")
    parser.add_argument("artifacts", nargs="+", type=Path)
    args = parser.parse_args(argv)
    try:
        manifest = build_manifest(args.artifacts, root=args.root, version=args.version, commit=args.commit,
                                  sbom=args.sbom, created=args.created)
    except (OSError, ValueError) as error:
        print(f"release manifest failed: {error}", file=sys.stderr)
        return 1
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(render_manifest(manifest), encoding="utf-8")
    print(f"Wrote {args.output} with {len(manifest['artifacts'])} artifact(s), version {manifest['version']}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
