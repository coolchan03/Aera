"""Annual reports restore saved UI choices and keep the existing export/drill flow."""

import json
from pathlib import Path
import shutil
import subprocess

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_year_view_restores_choice_and_labels_grid_exports_and_drills():
    result = subprocess.run(
        [
            "node",
            str(ROOT / "tests/js/pl_year_probe.js"),
            str(ROOT / "app/static/js/reports.js"),
        ],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, result.stderr
    view = json.loads(result.stdout)
    assert view["options"]["params"]["columns"] == "year"
    assert view["options"]["params"]["basis"] == "cash"
    assert '<option value="year" selected>Year</option>' in view["options"]["toolbar"]
    assert view["grid"]["title"] == "Profit & Loss by Year"
    assert view["grid"]["noun"] == "year"
    assert view["grid"]["columns"][0]["name"] == "2024"
    assert "a column per year" in view["html"]
    assert "&columns=year" in view["exportQuery"]
    assert "&basis=cash" in view["exportQuery"]
    assert view["requests"] == ["/reports/profit-loss?" + view["exportQuery"]]
    assert "2024-01-01" in view["grid"]["drill"]
    assert "2024-12-31" in view["grid"]["drill"]
