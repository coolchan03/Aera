"""Execute real frontend view/template/export handlers at browser boundaries."""

from pathlib import Path
import shutil
import subprocess

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_statement_notes_editor_reopen_save_and_export():
    result = subprocess.run(
        [
            "node",
            str(ROOT / "tests/js/statement_notes_probe.js"),
            str(ROOT / "app/static/js/reports.js"),
        ],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, result.stderr
    assert '"assertions":"passed"' in result.stdout


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
@pytest.mark.parametrize(
    "scenario",
    [
        "basis-clear",
        "address-reopen",
        "input-allowlist",
        "save-blocks-export",
        "save-after-close",
        "save-after-navigation",
        "stale-get-success",
        "stale-get-error",
        "newer-template-wins",
        "unicode-boundary",
    ],
)
def test_statement_template_state_boundaries(scenario):
    result = subprocess.run(
        [
            "node",
            str(ROOT / "tests/js/statement_notes_safety_probe.js"),
            str(ROOT / "app/static/js/reports.js"),
            scenario,
        ],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, result.stderr


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_statement_editor_preserves_a_leading_newline():
    import json
    import tinyhtml5

    result = subprocess.run(
        [
            "node",
            str(ROOT / "tests/js/statement_notes_safety_probe.js"),
            str(ROOT / "app/static/js/reports.js"),
            "leading-newline",
        ],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, result.stderr
    data = json.loads(result.stdout)
    document = tinyhtml5.parse(data["html"])
    editor = next(el for el in document.iter() if el.get("id") == "statement-notes")
    assert editor.text == data["expected"]


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
@pytest.mark.parametrize(
    "scenario",
    [
        "close",
        "list-open",
        "late-date",
        "readonly",
        "list-newer",
        "pending-save-close",
        "late-date-navigation",
        "refresh-list-newer",
        "refresh-list-navigation",
        "updated-dates",
    ],
)
def test_statement_pack_in_the_real_report_framework(scenario):
    result = subprocess.run(
        ["node", str(ROOT / "tests/js/statement_notes_framework_probe.cjs"), scenario],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, result.stderr
