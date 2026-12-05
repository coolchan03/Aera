"""Generate the sidebar <ul class="nav-links"> block in index.html from app/static/js/nav_registry.json.

The registry is the source of truth for navigation (items, sections, routes, role and
visibility flags). Run this script after editing the registry; the test
tests/test_aera_nav_registry.py fails if index.html and the registry disagree.

    python scripts/build_nav_markup.py          # rewrite index.html
    python scripts/build_nav_markup.py --check  # exit 1 if index.html is stale
"""
import html
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
REGISTRY = ROOT / "app" / "static" / "js" / "nav_registry.json"
INDEX = ROOT / "index.html"
START = '<ul class="nav-links">'
END = "</ul>"


def _flags(item):
    out = ""
    if item["write"]:
        out += " data-write"
    if item["nonprofit"]:
        out += " data-nonprofit"
    if item["hidden_kind"]:
        out += ' data-hidden-kind="1" hidden'
    return out


def build_block(registry):
    out = []
    current = object()
    for item in registry:
        if item["section"] is not None and item["section"] != current:
            out.append(f'                    <li class="nav-section">{html.escape(item["section"], quote=False)}</li>')
            current = item["section"]
        label = item["label"]
        icon, _, text = label.partition(" ")
        icon_ent = "&#%d;" % ord(icon)
        active = " active" if item["page"] == "dashboard" else ""
        out.append(
            f'                    <li{_flags(item)}><a href="{item["href"]}" class="nav-link{active}" data-page="{item["page"]}">\n'
            f'                        <span class="nav-icon" aria-hidden="true">{icon_ent}</span> {html.escape(text, quote=False)}</a></li>'
        )
    return START + "\n" + "\n".join(out) + "\n                " + END


def rebuild(index_text, registry):
    a = index_text.index(START)
    b = index_text.index(END, a) + len(END)
    return index_text[:a] + build_block(registry) + index_text[b:]


def main(argv):
    registry = json.loads(REGISTRY.read_text(encoding="utf-8"))
    text = INDEX.read_text(encoding="utf-8")
    new = rebuild(text, registry)
    if "--check" in argv:
        return 0 if new == text else 1
    INDEX.write_text(new, encoding="utf-8", newline="\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
