"""Aera's own line icons, drawn on a 24-unit grid. Used by the desktop and the web page; no Qt here."""

PATHS = {
    "home": "M4 11l8-7 8 7M6 10v10h12V10M10 20v-6h4v6",
    "order": "M6 4h12v16H6zM9 9h6M9 13h6M9 17h3",
    "bill": "M6 3h12v18l-3-2-3 2-3-2-3 2zM9 8h6M9 12h6",
    "pay": "M3 7h18v10H3zM12 9.5a2.5 2.5 0 100 5 2.5 2.5 0 000-5zM6 10v4M18 10v4",
    "invoice": "M6 3h9l3 3v15H6zM15 3v3h3M9 11h6M9 15h6",
    "receive": "M4 14v6h16v-6M12 3v11M8 10l4 4 4-4",
    "person": "M12 4a4 4 0 100 8 4 4 0 000-8zM5 20c1-4 4-5 7-5s6 1 7 5",
    "form": "M6 3h12v18H6zM9 7h6v4H9zM9 15h2M13 15h2",
    "bank": "M3 9l9-5 9 5M5 10v7M10 10v7M14 10v7M19 10v7M3 20h18",
    "register": "M4 5h16v14H4zM4 10h16M4 15h16M10 5v14",
    "check": "M3 7h18v10H3zM6 14h6M15 11l2 2 3-4",
    "accounts": "M5 6h2M10 6h9M5 12h2M10 12h9M5 18h2M10 18h9",
    "report": "M4 20h16M7 20v-7M12 20V6M17 20v-10",
    "close": "M4 6h16v14H4zM4 10h16M8 4v4M16 4v4M9 15l2 2 4-4",
}
# (label, desktop screen key) for the toolbar along the top.
TOOLBAR = (("Home", "home", "home"), ("Invoice", "documents", "invoice"), ("Receive payment", "documents", "receive"),
           ("Enter bill", "documents", "bill"), ("Write check", "checks", "check"), ("Register", "transactions", "register"),
           ("Bank review", "banking", "bank"), ("Accounts", "accounts", "accounts"), ("Reports", "reports", "report"))


def svg(name, color="currentColor", size=24):
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{size}" height="{size}" viewBox="0 0 24 24" fill="none" '
            f'stroke="{color}" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'
            f'<path d="{PATHS[name]}"/></svg>')
