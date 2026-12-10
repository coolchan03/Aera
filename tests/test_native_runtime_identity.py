"""Runtime version and source identity checks for the native worker."""
from types import ModuleType, SimpleNamespace
import sys
from unittest.mock import patch

import pytest

from aera._gnucash_worker import RuntimeUnavailable, runtime


PINNED_REVISION = "0e302675fff4bf6dccf62ba876c7d306b7152d0e"


def _gnucash_module(version, revision, build_id):
    package = ModuleType("gnucash")
    package._sw_core_utils = SimpleNamespace(
        gnc_version=lambda: version,
        gnc_vcs_rev=lambda: revision,
        gnc_build_id=lambda: build_id,
    )
    return package


def _runtime(package):
    with patch.dict(sys.modules, {"gnucash": package}):
        return runtime({
            "expected_version": "5.17",
            "expected_revision": PINNED_REVISION,
            "dll_paths": [],
        })


def test_release_archive_uses_exact_build_id_when_vcs_revision_is_not_a_hash():
    package = _gnucash_module("5.17", "5.17+", PINNED_REVISION)

    _, identity, _ = _runtime(package)

    assert identity == {
        "name": "GnuCash",
        "version": "5.17",
        "revision": "5.17+",
        "build_id": PINNED_REVISION,
    }


def test_native_version_or_build_id_mismatch_fails_closed():
    for package in (
        _gnucash_module("5.18", "5.17+", PINNED_REVISION),
        _gnucash_module("5.17", "5.17+", "another-build"),
    ):
        with pytest.raises(RuntimeUnavailable):
            _runtime(package)


def test_source_revision_hash_remains_accepted_for_source_builds():
    package = _gnucash_module("5.17", PINNED_REVISION[:12], "local-build")

    _, identity, _ = _runtime(package)

    assert identity["revision"] == PINNED_REVISION[:12]
