"""Verify Aera's explicit light/dark palette; this is not a rendered UI audit."""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re

ROOT = Path(__file__).absolute().parent.parent
PAIRS = [
    ("text", "background", 4.5), ("text", "surface", 4.5),
    ("text", "surface_alt", 4.5), ("muted_text", "surface", 4.5),
    ("muted_text", "surface_alt", 4.5), ("on_primary", "primary", 4.5),
    ("on_accent", "accent", 4.5), ("selected_text", "selected_bg", 4.5),
    ("success_text", "success_bg", 4.5), ("warning_text", "warning_bg", 4.5),
    ("danger_text", "danger_bg", 4.5), ("control_border", "surface", 3.0),
    ("control_border", "surface_alt", 3.0), ("focus", "surface", 3.0),
    ("focus", "background", 3.0),
]

def luminance(color):
    if not re.fullmatch(r"#[0-9A-Fa-f]{6}", color):
        raise ValueError("Expected an opaque six-digit sRGB color")
    channels = [int(color[index:index + 2], 16) / 255 for index in (1, 3, 5)]
    linear = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
    return sum(value * weight for value, weight in zip(linear, (0.2126, 0.7152, 0.0722)))

def main():
    if ROOT.drive.upper() != "P:":
        raise ValueError("Project evidence must remain on P:")
    source = ROOT / "design-system/aera/aera-tokens.json"
    raw = source.read_bytes()
    tokens = json.loads(raw)
    results = []
    for mode, palette in tokens["themes"].items():
        for foreground, background, required in PAIRS:
            first, second = luminance(palette[foreground]), luminance(palette[background])
            ratio = (max(first, second) + 0.05) / (min(first, second) + 0.05)
            results.append({"mode": mode, "foreground": foreground, "background": background,
                "ratio": round(ratio, 4), "required": required, "passed": ratio >= required})
    result = {"checked_at_utc": datetime.now(timezone.utc).isoformat(),
        "source_sha256": hashlib.sha256(raw).hexdigest(), "checks": len(results),
        "passed": sum(item["passed"] for item in results), "results": results,
        "scope": "Opaque palette pairs only; keyboard, layout, zoom, and rendered UI remain to be checked.",
        "method": "WCAG sRGB relative luminance and contrast ratio",
        "references": ["https://www.w3.org/WAI/WCAG22/Understanding/contrast-minimum.html",
            "https://www.w3.org/WAI/WCAG22/Understanding/non-text-contrast.html"]}
    (ROOT / "evidence/upstream/design-token-contrast.json").write_text(
        json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"checks": result["checks"], "passed": result["passed"]}))
    return 0 if result["checks"] == result["passed"] else 1

if __name__ == "__main__":
    raise SystemExit(main())
