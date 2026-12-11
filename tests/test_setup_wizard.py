"""The company setup wizard (redesign spec 22, Phase 4).

The steps' checks run under node (tests/js/setup_wizard.test.cjs). Here: the
wizard is what auth.js draws for a company nobody has set up, it posts to the
same /api/auth/setup as before, and the old single-page form is gone.
"""

import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
JS = ROOT / "app" / "static" / "js"

needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="needs node")


@needs_node
def test_the_wizard_step_checks_pass_under_node():
    out = subprocess.run(
        ["node", "--test", str(ROOT / "tests" / "js" / "setup_wizard.test.cjs")],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=120,
    )
    assert out.returncode == 0, out.stdout + out.stderr


def test_auth_js_draws_four_wizard_steps_and_posts_to_the_same_setup_endpoint():
    src = (JS / "auth.js").read_text(encoding="utf-8")
    for step in ("company", "accounting", "security", "review"):
        assert step in (JS / "setup_wizard.js").read_text(encoding="utf-8")
    assert 'id="setup-next"' in src and 'id="setup-back"' in src
    assert 'id="auth-submit"' in src
    assert 'AUTH_SETUP_URL = "/api/auth/setup"' in src
    assert "window.SetupWizard.validateStep" in src


def test_the_legacy_single_page_setup_button_is_gone():
    src = (JS / "auth.js").read_text(encoding="utf-8")
    assert "Set up & continue" not in src
    index = (ROOT / "index.html").read_text(encoding="utf-8")
    assert index.index("setup_wizard.js") < index.index("auth.js")
