"""User settings stored in the user's config folder, never in the company file."""
import json
import os
import re
from dataclasses import asdict, dataclass
from pathlib import Path

_HEX = re.compile(r"#[0-9a-fA-F]{6}\Z")
_THEMES = ("light", "dark")


class SettingsError(ValueError):
    pass


def config_dir():
    override = os.environ.get("AERA_CONFIG_DIR")
    if override:
        return Path(override)
    if os.name == "nt":
        base = os.environ.get("APPDATA")
        if base:
            return Path(base) / "Aera"
    return Path.home() / ".config" / "aera"


@dataclass(frozen=True)
class Settings:
    theme: str = "light"
    accent: str = "#2b6cb0"
    nav_visible: bool = True
    last_company: str = ""

    def __post_init__(self):
        if self.theme not in _THEMES:
            raise SettingsError("theme must be light or dark")
        if not isinstance(self.accent, str) or not _HEX.match(self.accent):
            raise SettingsError("accent must be a #RRGGBB colour")
        if not isinstance(self.nav_visible, bool):
            raise SettingsError("nav_visible must be a boolean")


def load_settings(folder):
    path = Path(folder) / "settings.json"
    if not path.is_file():
        return Settings()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except ValueError:
        raise SettingsError("settings file is not valid JSON") from None
    unknown = set(data) - set(asdict(Settings()))
    if unknown:
        raise SettingsError(f"unknown settings: {', '.join(sorted(unknown))}")
    return Settings(**data)


def save_settings(folder, settings):
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "settings.json"
    path.write_text(json.dumps(asdict(settings), sort_keys=True, indent=2), encoding="utf-8")
    return path
