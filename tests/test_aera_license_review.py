"""The upstream acknowledgment and copyright line the license requires (Section 4(c)) stay in the repo."""
import pathlib

ROOT = pathlib.Path(__file__).resolve().parent.parent
ACK = "SlowBooks Pro 2026 — originally created by Trent Von Holten"


def test_license_keeps_copyright_line():
    text = (ROOT / "LICENSE").read_text(encoding="utf-8")
    assert "Copyright (c) 2026 Trent Von Holten" in text


def test_license_review_records_acknowledgment():
    text = (ROOT / "docs" / "aera" / "license-review.md").read_text(encoding="utf-8")
    assert ACK in text


def test_startup_notice_carries_acknowledgment():
    """Section 4(c): the acknowledgment appears in the startup notice (index.html #splash)."""
    html = (ROOT / "index.html").read_text(encoding="utf-8")
    splash = html[html.index('id="splash"'):html.index('id="app"')]
    assert "originally created by Trent Von Holten" in splash
    assert "Copyright (c) 2026 Trent Von Holten" in splash
