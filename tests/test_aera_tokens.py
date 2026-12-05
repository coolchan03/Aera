"""Aera design tokens: the generated CSS matches its source and clears contrast gates."""
import importlib.util
import pathlib

ROOT = pathlib.Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("build_aera_tokens", ROOT / "scripts" / "build_aera_tokens.py")
builder = importlib.util.module_from_spec(spec)
spec.loader.exec_module(builder)


def _tokens():
    import json
    return json.loads((ROOT / "design" / "aera" / "aera-tokens.json").read_text(encoding="utf-8"))


def test_contrast_gates_pass_for_both_themes_and_accents():
    assert builder.check(_tokens()) == []


def test_generated_css_is_current():
    expected = builder.build_css(_tokens())
    actual = (ROOT / "app" / "static" / "css" / "aera-tokens.css").read_text(encoding="utf-8")
    assert actual == expected, "run: python scripts/build_aera_tokens.py"


def test_index_loads_tokens_after_dark_theme():
    html = (ROOT / "index.html").read_text(encoding="utf-8")
    dark = html.index("/static/css/dark.css")
    tokens = html.index("/static/css/aera-tokens.css")
    assert dark < tokens


def test_green_accent_is_opt_in_not_default():
    css = (ROOT / "app" / "static" / "css" / "aera-tokens.css").read_text(encoding="utf-8")
    assert '[data-accent="green"]' in css
    assert "--aera-primary: #1D4ED8;" in css
