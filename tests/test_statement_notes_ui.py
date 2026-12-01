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
