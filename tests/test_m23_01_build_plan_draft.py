"""DRAFT M23.01 (plan and manifest only; the build is not run here).
Expected: the plan orders build before signing and install-verify before manifest; the
manifest for two known files is the sha256 of each file's bytes, sorted by name."""

import hashlib
import importlib.util
from pathlib import Path

SPEC = importlib.util.spec_from_file_location(
    "build_plan_draft", Path(__file__).resolve().parents[1] / "packaging" / "build_plan_draft.py")
mod = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(mod)


def test_plan_order_is_build_sign_install_verify_then_manifest():
    steps = mod.plan()
    assert steps.index("build-app-bundle") < steps.index("build-installer")
    assert steps.index("build-installer") < steps.index("verify-installer-install-and-uninstall")
    assert steps[-1] == "write-sha256-manifest"


def test_manifest_matches_independent_sha256(tmp_path):
    a = tmp_path / "b.bin"; a.write_bytes(b"beta")
    b = tmp_path / "a.bin"; b.write_bytes(b"alpha")
    out = mod.sha256_manifest([a, b]).splitlines()
    assert out[0] == f"{hashlib.sha256(b'alpha').hexdigest()}  a.bin"
    assert out[1] == f"{hashlib.sha256(b'beta').hexdigest()}  b.bin"
