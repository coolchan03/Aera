"""DRAFT (M23.01): ordered build, sign and installer plan with a sha256 manifest.
Not executed in this worktree. The plan lists steps; a real run would execute them.
Signing needs a certificate that is not in this repo, so the sign step is a placeholder."""

from __future__ import annotations

import hashlib
from pathlib import Path

STEPS = [
    "build-app-bundle",
    "sign-binaries (placeholder: certificate not in repo)",
    "build-installer",
    "sign-installer (placeholder)",
    "verify-installer-install-and-uninstall",
    "write-sha256-manifest",
]


def plan() -> list[str]:
    return list(STEPS)


def sha256_manifest(files: list[Path]) -> str:
    lines = []
    for f in sorted(files, key=lambda p: p.name):
        lines.append(f"{hashlib.sha256(f.read_bytes()).hexdigest()}  {f.name}")
    return "\n".join(lines) + "\n"
