"""User settings stored in the user's config folder, never in the company file."""
import json
import os
import re
from dataclasses import asdict, dataclass, replace
from pathlib import Path

_HEX = re.compile(r"#[0-9a-fA-F]{6}\Z")
_THEMES = ("system", "light", "dark")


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


RECENT_LIMIT = 10


@dataclass(frozen=True)
class Settings:
    theme: str = "system"
    accent: str = "#2b6cb0"
    nav_visible: bool = True
    last_company: str = ""
    recent_companies: tuple = ()  # company file paths, most recent first; never demo files
    default_folder: str = ""  # where open, new and switch dialogs start; empty means the home folder
    register_order: tuple = ()  # register column titles left to right; empty means the default order
    register_hidden: tuple = ()  # register column titles the user has hidden
    register_widths: tuple = ()  # "Title=pixels" for columns the user has resized
    workspaces: tuple = ()  # "name|current|key,key" saved screen layouts

    def __post_init__(self):
        if not isinstance(self.default_folder, str):
            raise SettingsError("default_folder must be a path")
        if self.theme not in _THEMES:
            raise SettingsError("theme must be system, light or dark")
        if not isinstance(self.accent, str) or not _HEX.match(self.accent):
            raise SettingsError("accent must be a #RRGGBB colour")
        if not isinstance(self.nav_visible, bool):
            raise SettingsError("nav_visible must be a boolean")
        if not isinstance(self.recent_companies, tuple) or not all(isinstance(p, str) for p in self.recent_companies):
            raise SettingsError("recent_companies must be a list of paths")
        for names in (self.register_order, self.register_hidden, self.register_widths, self.workspaces):
            if not isinstance(names, tuple) or not all(isinstance(n, str) for n in names):
                raise SettingsError("register columns must be a list of column names")


def with_recent_company(settings, path):
    """Move path to the front of the recent list (no duplicates, capped at RECENT_LIMIT)."""
    path = str(path)
    kept = tuple(p for p in settings.recent_companies if p != path)
    return replace(settings, last_company=path, recent_companies=((path,) + kept)[:RECENT_LIMIT])


def load_settings(folder):
    path = Path(folder) / "settings.json"
    if not path.is_file():
        return Settings()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except ValueError:
        raise SettingsError("settings file is not valid JSON") from None
    if not isinstance(data, dict):
        raise SettingsError("settings file must hold a JSON object")
    unknown = set(data) - set(asdict(Settings()))
    if unknown:
        raise SettingsError(f"unknown settings: {', '.join(sorted(unknown))}")
    for key in ("recent_companies", "register_order", "register_hidden", "register_widths",
                "workspaces"):
        if isinstance(data.get(key), list):
            data[key] = tuple(data[key])
    return Settings(**data)


def save_settings(folder, settings):
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "settings.json"
    path.write_text(json.dumps(asdict(settings), sort_keys=True, indent=2), encoding="utf-8")
    return path
