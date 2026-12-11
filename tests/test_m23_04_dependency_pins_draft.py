"""DRAFT M23.04: every runtime requirement line has an upper bound ('<' or '==').
Reads requirements.txt only; does not change any pin."""

import re
from pathlib import Path

REQ = Path(__file__).resolve().parents[1] / "requirements.txt"


def _requirement_lines():
    for raw in REQ.read_text(encoding="utf-8").splitlines():
        line = raw.split("#", 1)[0].strip()
        if line and not line.startswith("-"):
            yield line


def test_every_runtime_requirement_has_an_upper_bound():
    unbounded = [line for line in _requirement_lines()
                 if not re.search(r"(<|==)", line)]
    assert unbounded == [], f"unbounded pins: {unbounded}"
