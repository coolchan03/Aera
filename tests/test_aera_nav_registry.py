"""The navigation registry (app/static/js/nav_registry.json) matches the sidebar in index.html.

Phase 3 step 1: the registry is generated from the current markup and must stay in
parity with it until the sidebar is switched over to read from the registry.
"""
import json
import pathlib
import re
import html

ROOT = pathlib.Path(__file__).resolve().parent.parent


def _parse_sidebar():
    s = (ROOT / "index.html").read_text(encoding="utf-8")
    nav = s[s.index('<ul class="nav-links">'):s.index("</nav>")]
    items, section = [], None
    pat = re.compile(
        r'<li class="nav-section">(?P<sec>[^<]+)</li>|<li(?P<attrs>[^>]*)>\s*<a href="(?P<href>[^"]+)" class="nav-link[^"]*" data-page="(?P<page>[^"]+)">(?P<body>.*?)</a>',
        re.S,
    )
    for m in pat.finditer(nav):
        if m.group("sec"):
            section = html.unescape(m.group("sec")).strip()
            continue
        label = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", "", m.group("body")))).strip()
        attrs = m.group("attrs")
        items.append({
            "section": section, "href": m.group("href"), "page": m.group("page"), "label": label,
            "write": "data-write" in attrs, "nonprofit": "data-nonprofit" in attrs,
            "hidden_kind": "data-hidden-kind" in attrs,
        })
    return items


def test_registry_matches_sidebar_markup():
    registry = json.loads((ROOT / "app" / "static" / "js" / "nav_registry.json").read_text(encoding="utf-8"))
    assert registry == _parse_sidebar()


def test_registry_pages_are_unique():
    registry = json.loads((ROOT / "app" / "static" / "js" / "nav_registry.json").read_text(encoding="utf-8"))
    pages = [i["page"] for i in registry]
    assert len(pages) == len(set(pages))


def test_index_nav_markup_is_generated_from_registry():
    """index.html's sidebar block is the generator's output for the registry (scripts/build_nav_markup.py)."""
    import importlib.util

    spec = importlib.util.spec_from_file_location("build_nav_markup", ROOT / "scripts" / "build_nav_markup.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    registry = json.loads((ROOT / "app" / "static" / "js" / "nav_registry.json").read_text(encoding="utf-8"))
    text = (ROOT / "index.html").read_text(encoding="utf-8")
    assert mod.rebuild(text, registry) == text


def test_hidden_kind_items_keep_hidden_attribute():
    s = (ROOT / "index.html").read_text(encoding="utf-8")
    registry = json.loads((ROOT / "app" / "static" / "js" / "nav_registry.json").read_text(encoding="utf-8"))
    hidden = [i for i in registry if i["hidden_kind"]]
    assert hidden, "registry should contain hidden-kind items"
    for item in hidden:
        assert f'data-page="{item["page"]}">' in s
        li = s[: s.index(f'data-page="{item["page"]}"')].rsplit("<li", 1)[1]
        assert 'data-hidden-kind="1" hidden' in li
