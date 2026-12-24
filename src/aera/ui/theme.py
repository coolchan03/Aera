"""Theme for the Aera desktop UI, built from the reviewed design tokens.

Source of truth: design-system/aera/aera-tokens.json and the reviewed overrides in
design-system/aera/pages/desktop-workspace.md. The token copy below keeps the packaged exe
free of design-system files; tests/test_ui_theme.py checks that the copy still equals the
JSON file. This module holds no Qt imports, so palette checks run without a display.
"""
from pathlib import Path
from string import Template
import sys

THEMES = ("system", "light", "dark")
RESOLVED = ("light", "dark")
WHITE = "#FFFFFF"
INK = "#101828"

# Copy of design-system/aera/aera-tokens.json (schema_version 1).
TOKENS = {
    "schema_version": 1,
    "source": "Reviewed Aera overrides to the pinned UI UX Pro Max generated design seed",
    "font": {"body": ["Segoe UI", "Arial", "sans-serif"], "body_px": 16, "data_px": 14,
             "numeric_variant": "tabular-nums"},
    "spacing_px": [2, 4, 8, 12, 16, 24, 32],
    "density": {"compact_row_px": 32, "comfortable_row_px": 40, "touch_row_px": 48,
                "minimum_touch_target_px": 44},
    "radii_px": {"control": 4, "panel": 6},
    "theme_default": "system",
    "themes": {
        "light": {
            "background": "#F5F7FB", "surface": "#FFFFFF", "surface_alt": "#EDF2F8",
            "text": "#182235", "muted_text": "#526075", "border": "#D7DEEA",
            "control_border": "#7A879B", "primary": "#1D4ED8", "on_primary": "#FFFFFF",
            "accent": "#0F766E", "on_accent": "#FFFFFF", "focus": "#1D4ED8",
            "selected_bg": "#E8F0FF", "selected_text": "#123EAA",
            "success_bg": "#ECFDF3", "success_text": "#146C43",
            "warning_bg": "#FFF6E8", "warning_text": "#8A4B00",
            "danger_bg": "#FFF0EE", "danger_text": "#B42318",
        },
        "dark": {
            "background": "#0B1220", "surface": "#121C2E", "surface_alt": "#18263D",
            "text": "#E8EEF7", "muted_text": "#AAB8CC", "border": "#34445E",
            "control_border": "#607595", "primary": "#8CB4FF", "on_primary": "#101828",
            "accent": "#5DD6C0", "on_accent": "#062721", "focus": "#8CB4FF",
            "selected_bg": "#213D66", "selected_text": "#EDF4FF",
            "success_bg": "#102F23", "success_text": "#77D6A3",
            "warning_bg": "#33260E", "warning_text": "#F0C070",
            "danger_bg": "#391B1B", "danger_text": "#FFAAA0",
        },
    },
}


def asset_dir():
    """Folder with the small theme images; a frozen build keeps them in _MEIPASS/aera-ui-assets."""
    base = getattr(sys, "_MEIPASS", None)
    if base:
        bundled = Path(base) / "aera-ui-assets"
        if bundled.is_dir():
            return bundled
    return Path(__file__).resolve().parent / "assets"


def _channels(colour):
    if not isinstance(colour, str) or len(colour) != 7 or not colour.startswith("#"):
        raise ValueError("accent must be a #RRGGBB colour")
    try:
        return tuple(int(colour[index:index + 2], 16) for index in (1, 3, 5))
    except ValueError:
        raise ValueError("accent must be a #RRGGBB colour") from None


def luminance(colour):
    """WCAG sRGB relative luminance of an opaque #RRGGBB colour."""
    linear = []
    for value in _channels(colour):
        channel = value / 255
        linear.append(channel / 12.92 if channel <= 0.04045 else ((channel + 0.055) / 1.055) ** 2.4)
    return sum(value * weight for value, weight in zip(linear, (0.2126, 0.7152, 0.0722)))


def contrast(first, second):
    """WCAG contrast ratio of two opaque colours."""
    high, low = sorted((luminance(first), luminance(second)), reverse=True)
    return (high + 0.05) / (low + 0.05)


def mix(first, second, weight):
    """Mix two colours; weight 0 returns first, weight 1 returns second."""
    a, b = _channels(first), _channels(second)
    return "#" + "".join(f"{round(x + (y - x) * weight):02X}" for x, y in zip(a, b))


def best_text(colour):
    """Black-ink or white text, whichever contrasts more with colour."""
    return INK if contrast(INK, colour) >= contrast(WHITE, colour) else WHITE


def _toward_contrast(colour, background, target, fallback):
    """Nudge colour toward black or white until it reaches the contrast target on background."""
    if contrast(colour, background) >= target:
        return colour
    ink = best_text(background)
    for step in range(1, 21):
        candidate = mix(colour, ink, step / 20)
        if contrast(candidate, background) >= target:
            return candidate
    return fallback


def _readable(colour, background, fallback):
    """Return colour if it reaches 4.5:1 on background, else nudge it toward the best ink."""
    return _toward_contrast(colour, background, 4.5, fallback)


def resolve_theme(theme, system_scheme="light"):
    """Return 'light' or 'dark'. 'system' follows the operating-system colour scheme."""
    if theme not in THEMES:
        raise ValueError("theme must be system, light or dark")
    if theme in RESOLVED:
        return theme
    return "dark" if str(system_scheme).lower() == "dark" else "light"


def resolved(theme, accent=None):
    """Colour roles for the resolved theme, with the optional accent replacing primary/focus."""
    if theme not in RESOLVED:
        raise ValueError("theme must be light or dark")
    colours = dict(TOKENS["themes"][theme])
    if accent is not None:
        primary = accent.upper()
        _channels(primary)
        if theme == "light":
            selected_bg = mix(colours["background"], primary, 0.14)
            selected_text = _readable(primary, selected_bg, colours["selected_text"])
        else:
            selected_bg = mix(colours["background"], primary, 0.30)
            selected_text = _readable(mix(primary, WHITE, 0.55), selected_bg, colours["selected_text"])
        focus = _toward_contrast(primary, colours["surface"], 3.0, colours["focus"])
        colours.update({"primary": primary, "on_primary": best_text(primary), "focus": focus,
                        "selected_bg": selected_bg, "selected_text": selected_text})
    towards = WHITE if theme == "dark" else "#000000"
    colours["primary_hover"] = mix(colours["primary"], towards, 0.12)
    colours["primary_pressed"] = mix(colours["primary"], towards, 0.22)
    return colours


_STYLESHEET = Template("""
QWidget {
    color: $text;
    font-family: "$font_family";
    font-size: ${body_px}px;
}
QMainWindow, QDialog {
    background-color: $background;
}
QMenuBar {
    background-color: $surface;
    border-bottom: 1px solid $border;
    padding: 2px 6px;
}
QMenuBar::item {
    background: transparent;
    padding: 5px 10px;
    border-radius: $control_radius;
    color: $text;
}
QMenuBar::item:selected, QMenuBar::item:pressed {
    background-color: $selected_bg;
    color: $selected_text;
}
QMenu {
    background-color: $surface;
    border: 1px solid $border;
    border-radius: $panel_radius;
    padding: 4px;
}
QMenu::item {
    padding: 6px 28px 6px 12px;
    border-radius: $control_radius;
    background: transparent;
    color: $text;
}
QMenu::item:selected {
    background-color: $selected_bg;
    color: $selected_text;
}
QMenu::item:disabled {
    color: $muted_text;
}
QMenu::separator {
    height: 1px;
    background: $border;
    margin: 4px 8px;
}
QListWidget#navigation {
    background-color: $surface;
    border: none;
    border-right: 1px solid $border;
    border-radius: 0px;
    padding: 8px 6px;
    font-size: 15px;
    outline: 0px;
}
QListWidget#navigation::item {
    padding: 9px 12px;
    margin: 1px 0px;
    border-radius: $control_radius;
    color: $text;
}
QListWidget#navigation::item:disabled {
    color: $muted_text;
    font-weight: 600;
    margin-top: 8px;
    padding: 6px 12px 4px 8px;
}
QListWidget#navigation::item:hover {
    background-color: $surface_alt;
}
QListWidget#navigation::item:selected {
    background-color: $selected_bg;
    color: $selected_text;
    font-weight: 600;
}
QTabWidget::pane {
    background-color: $background;
    border: none;
    border-top: 1px solid $border;
    padding: 12px;
    top: 0px;
}
QTabBar {
    background: transparent;
}
QTabBar::tab {
    background: transparent;
    color: $muted_text;
    border: none;
    border-bottom: 2px solid transparent;
    padding: 8px 12px;
    margin-right: 2px;
    font-size: 14px;
    font-weight: 500;
}
QTabBar::tab:hover {
    color: $text;
}
QTabBar::tab:selected {
    color: $text;
    border-bottom: 2px solid $primary;
    font-weight: 600;
}
QTabBar::close-button {
    image: url($close_icon);
    subcontrol-position: right;
    border-radius: 4px;
}
QTabBar::close-button:hover {
    image: url($close_icon_hover);
    background-color: $surface_alt;
}
QGroupBox {
    background-color: $surface;
    border: 1px solid $border;
    border-radius: $panel_radius;
    margin-top: 10px;
    padding: 12px 12px 10px 12px;
    font-weight: 600;
}
QGroupBox::title {
    subcontrol-origin: margin;
    subcontrol-position: top left;
    left: 12px;
    padding: 0px 6px;
    background-color: $background;
    color: $text;
}
QLabel#warning {
    color: $danger_text;
    font-weight: 600;
}
QLabel#version-scope-notice {
    background-color: $surface_alt;
    color: $muted_text;
    border: 1px solid $border;
    border-radius: $panel_radius;
    padding: 10px 12px;
    font-size: 14px;
}
QTableView, QTableWidget, QTreeWidget, QTreeView {
    background-color: $surface;
    alternate-background-color: $surface_alt;
    color: $text;
    border: 1px solid $border;
    border-radius: $panel_radius;
    gridline-color: $surface_alt;
    font-size: ${data_px}px;
    selection-background-color: $selected_bg;
    selection-color: $selected_text;
    outline: 0px;
}
QTableView::item, QTableWidget::item {
    padding: 5px 8px;
    border: none;
}
QTreeWidget::item, QTreeView::item {
    padding: 4px 2px;
    border: none;
}
QListWidget {
    background-color: $surface;
    color: $text;
    border: 1px solid $border;
    border-radius: $panel_radius;
    padding: 4px;
    font-size: ${data_px}px;
    outline: 0px;
}
QListWidget::item {
    padding: 5px 8px;
    border-radius: $control_radius;
}
QListWidget::item:selected {
    background-color: $selected_bg;
    color: $selected_text;
}
QHeaderView::section {
    background-color: $surface_alt;
    color: $muted_text;
    padding: 6px 8px;
    border: none;
    border-bottom: 1px solid $border;
    font-weight: 600;
    font-size: 13px;
}
QTableCornerButton::section {
    background-color: $surface_alt;
    border: none;
    border-bottom: 1px solid $border;
}
QPushButton, QToolButton {
    background-color: $surface;
    color: $text;
    border: 1px solid $control_border;
    border-radius: $control_radius;
    padding: 5px 12px;
    min-height: 20px;
    font-size: ${data_px}px;
    font-weight: 600;
}
QPushButton:hover, QToolButton:hover {
    background-color: $surface_alt;
}
QPushButton:pressed, QToolButton:pressed {
    background-color: $border;
}
QPushButton:focus, QToolButton:focus {
    border: 2px solid $focus;
    padding: 4px 11px;
}
QPushButton:disabled, QToolButton:disabled {
    background-color: $surface_alt;
    color: $muted_text;
    border-color: $border;
}
QPushButton:default, QPushButton[primary="true"] {
    background-color: $primary;
    color: $on_primary;
    border: 1px solid $primary;
}
QPushButton:default:hover, QPushButton[primary="true"]:hover {
    background-color: $primary_hover;
    border-color: $primary_hover;
}
QPushButton:default:pressed, QPushButton[primary="true"]:pressed {
    background-color: $primary_pressed;
    border-color: $primary_pressed;
}
QPushButton:default:focus, QPushButton[primary="true"]:focus {
    border: 2px solid $text;
    padding: 4px 11px;
}
QPushButton:default:disabled, QPushButton[primary="true"]:disabled {
    background-color: $surface_alt;
    color: $muted_text;
    border-color: $border;
}
QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox, QDateEdit, QDateTimeEdit, QPlainTextEdit, QTextEdit {
    background-color: $surface;
    color: $text;
    border: 1px solid $control_border;
    border-radius: $control_radius;
    padding: 4px 8px;
    min-height: 20px;
    font-size: ${data_px}px;
    selection-background-color: $selected_bg;
    selection-color: $selected_text;
}
QLineEdit:hover, QComboBox:hover, QSpinBox:hover, QDoubleSpinBox:hover, QDateEdit:hover,
QDateTimeEdit:hover, QPlainTextEdit:hover, QTextEdit:hover {
    border-color: $primary;
}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus, QDateEdit:focus,
QDateTimeEdit:focus, QPlainTextEdit:focus, QTextEdit:focus {
    border: 2px solid $focus;
    padding: 3px 7px;
}
QLineEdit:disabled, QComboBox:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled,
QDateEdit:disabled, QDateTimeEdit:disabled, QPlainTextEdit:disabled, QTextEdit:disabled {
    background-color: $surface_alt;
    color: $muted_text;
    border-color: $border;
}
QComboBox::drop-down {
    border: none;
    width: 24px;
    background: transparent;
}
QComboBox::down-arrow {
    image: url("$combo_icon");
    width: 12px;
    height: 12px;
}
QComboBox QAbstractItemView {
    background-color: $surface;
    color: $text;
    border: 1px solid $border;
    border-radius: $control_radius;
    padding: 4px;
    outline: 0px;
    selection-background-color: $selected_bg;
    selection-color: $selected_text;
}
QScrollBar:vertical {
    background: transparent;
    width: 12px;
    margin: 0px;
}
QScrollBar::handle:vertical {
    background-color: $control_border;
    border-radius: 4px;
    min-height: 28px;
    margin: 2px 3px;
}
QScrollBar::handle:vertical:hover {
    background-color: $muted_text;
}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
    height: 0px;
    background: none;
    border: none;
}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {
    background: transparent;
}
QScrollBar:horizontal {
    background: transparent;
    height: 12px;
    margin: 0px;
}
QScrollBar::handle:horizontal {
    background-color: $control_border;
    border-radius: 4px;
    min-width: 28px;
    margin: 3px 2px;
}
QScrollBar::handle:horizontal:hover {
    background-color: $muted_text;
}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {
    width: 0px;
    background: none;
    border: none;
}
QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {
    background: transparent;
}
QAbstractScrollArea::corner {
    background: transparent;
}
QSplitter::handle {
    background-color: transparent;
    width: 4px;
}
QStatusBar {
    background-color: $surface;
    border-top: 1px solid $border;
    color: $muted_text;
    font-size: 13px;
}
QStatusBar::item {
    border: none;
}
QStatusBar QLabel {
    color: $muted_text;
    padding: 2px 8px;
    font-size: 13px;
}
QToolTip {
    background-color: $text;
    color: $background;
    border: 1px solid $text;
    padding: 4px 8px;
}
""")


def stylesheet(theme, accent=None):
    """Qt style sheet for a resolved theme ('light' or 'dark') and optional accent colour."""
    colours = resolved(theme, accent)
    font = TOKENS["font"]
    assets = asset_dir()
    return _STYLESHEET.substitute(
        colours,
        combo_icon=(assets / "combo-arrow.png").as_posix(),
        close_icon=(assets / "tab-close.png").as_posix(),
        close_icon_hover=(assets / "tab-close-hover.png").as_posix(),
        font_family=font["body"][0],
        body_px=font["body_px"],
        data_px=font["data_px"],
        control_radius=f"{TOKENS['radii_px']['control']}px",
        panel_radius=f"{TOKENS['radii_px']['panel']}px",
    )
