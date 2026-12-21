"""Qt-free checks for the desktop theme built from design-system/aera/aera-tokens.json."""
import json
import struct
import unittest
from pathlib import Path

from aera.ui import theme

ROOT = Path(__file__).resolve().parent.parent
TOKEN_FILE = ROOT / "design-system" / "aera" / "aera-tokens.json"
PAIRS = [
    ("text", "background", 4.5), ("text", "surface", 4.5),
    ("text", "surface_alt", 4.5), ("muted_text", "surface", 4.5),
    ("muted_text", "surface_alt", 4.5), ("muted_text", "background", 4.5),
    ("on_primary", "primary", 4.5), ("on_accent", "accent", 4.5),
    ("selected_text", "selected_bg", 4.5), ("success_text", "success_bg", 4.5),
    ("warning_text", "warning_bg", 4.5), ("danger_text", "danger_bg", 4.5),
    ("control_border", "surface", 3.0), ("control_border", "surface_alt", 3.0),
    ("focus", "surface", 3.0), ("focus", "background", 3.0),
]
SAMPLE_ACCENTS = ("#2b6cb0", "#1D4ED8", "#8CB4FF", "#aa3300", "#0F766E", "#F2C94C")


class TokenTests(unittest.TestCase):
    def test_embedded_tokens_match_the_design_system_file(self):
        self.assertEqual(theme.TOKENS, json.loads(TOKEN_FILE.read_text(encoding="utf-8")))

    def test_token_palette_passes_contrast_checks(self):
        for mode, palette in theme.TOKENS["themes"].items():
            for foreground, background, required in PAIRS:
                with self.subTest(mode=mode, pair=f"{foreground}/{background}"):
                    self.assertGreaterEqual(theme.contrast(palette[foreground], palette[background]), required)

    def test_theme_images_are_sixteen_pixel_png_files(self):
        for name in ("tab-close.png", "tab-close-hover.png"):
            data = (theme.asset_dir() / name).read_bytes()
            self.assertEqual(data[:8], b"\x89PNG\r\n\x1a\n")
            self.assertEqual(struct.unpack(">II", data[16:24]), (16, 16))


class ResolveTests(unittest.TestCase):
    def test_explicit_themes_and_system_follow(self):
        self.assertEqual(theme.resolve_theme("light", "dark"), "light")
        self.assertEqual(theme.resolve_theme("dark", "light"), "dark")
        self.assertEqual(theme.resolve_theme("system", "dark"), "dark")
        self.assertEqual(theme.resolve_theme("system", "light"), "light")
        self.assertEqual(theme.resolve_theme("system", "unknown"), "light")
        self.assertEqual(theme.resolve_theme("system"), "light")

    def test_unknown_theme_is_rejected(self):
        with self.assertRaises(ValueError):
            theme.resolve_theme("neon", "light")

    def test_default_colours_are_the_tokens(self):
        for mode in ("light", "dark"):
            with self.subTest(mode=mode):
                colours = theme.resolved(mode)
                for key, value in theme.TOKENS["themes"][mode].items():
                    self.assertEqual(colours[key], value)


class AccentTests(unittest.TestCase):
    def test_accent_overrides_primary_and_keeps_text_readable(self):
        for mode in ("light", "dark"):
            for accent in SAMPLE_ACCENTS:
                with self.subTest(mode=mode, accent=accent):
                    colours = theme.resolved(mode, accent)
                    self.assertEqual(colours["primary"], accent.upper())
                    self.assertGreaterEqual(theme.contrast(colours["on_primary"], colours["primary"]), 4.5)
                    self.assertGreaterEqual(theme.contrast(colours["selected_text"], colours["selected_bg"]), 4.5)
                    self.assertGreaterEqual(theme.contrast(colours["focus"], colours["surface"]), 3.0)
                    self.assertGreaterEqual(theme.contrast(colours["text"], colours["background"]), 4.5)

    def test_invalid_accent_is_rejected(self):
        for bad in ("blue", "#12345", "#GGGGGG", None.__class__.__name__):
            with self.subTest(accent=bad):
                with self.assertRaises(ValueError):
                    theme.resolved("light", bad)


class StylesheetTests(unittest.TestCase):
    def test_stylesheet_carries_resolved_tokens(self):
        light = theme.stylesheet("light", "#2b6cb0")
        dark = theme.stylesheet("dark", "#2b6cb0")
        self.assertIn("QListWidget#navigation", light)
        self.assertIn("QTabBar::tab:selected", light)
        self.assertIn("QHeaderView::section", light)
        self.assertIn("#F5F7FB", light)
        self.assertIn("#2B6CB0", light)
        self.assertIn("#FFFFFF", light)
        self.assertNotIn("$", light)
        self.assertIn("#0B1220", dark)
        self.assertIn("#E8EEF7", dark)
        self.assertNotIn("$", dark)
        self.assertNotEqual(light, dark)

    def test_stylesheet_points_at_existing_close_icons(self):
        light = theme.stylesheet("light")
        for name in ("tab-close.png", "tab-close-hover.png"):
            path = theme.asset_dir() / name
            self.assertIn(path.as_posix(), light)
            self.assertTrue(path.is_file())

    def test_font_and_radii_come_from_tokens(self):
        light = theme.stylesheet("light")
        self.assertIn('font-family: "Segoe UI"', light)
        self.assertIn("font-size: 16px", light)
        self.assertIn("font-size: 14px", light)
        self.assertIn("border-radius: 4px", light)
        self.assertIn("border-radius: 6px", light)


if __name__ == "__main__":
    unittest.main()
