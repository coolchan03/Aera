import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from aera.ui.settings import Settings, SettingsError, config_dir, load_settings, save_settings


class SettingsTests(unittest.TestCase):
    def test_defaults_when_no_file(self):
        with tempfile.TemporaryDirectory() as folder:
            self.assertEqual(load_settings(folder), Settings())

    def test_round_trip_in_config_folder(self):
        with tempfile.TemporaryDirectory() as folder:
            s = Settings(theme="dark", accent="#aa3300", nav_visible=False, last_company="x")
            path = save_settings(folder, s)
            self.assertEqual(path.name, "settings.json")
            self.assertEqual(load_settings(folder), s)

    def test_system_theme_is_valid_and_default(self):
        self.assertEqual(Settings().theme, "system")
        for choice in ("system", "light", "dark"):
            self.assertEqual(Settings(theme=choice).theme, choice)

    def test_invalid_values_rejected(self):
        with self.assertRaises(SettingsError):
            Settings(theme="neon")
        with self.assertRaises(SettingsError):
            Settings(accent="blue")
        with self.assertRaises(SettingsError):
            Settings(nav_visible="yes")

    def test_unknown_keys_and_bad_json_rejected(self):
        with tempfile.TemporaryDirectory() as folder:
            Path(folder, "settings.json").write_text(json.dumps({"secret": 1}), encoding="utf-8")
            with self.assertRaises(SettingsError):
                load_settings(folder)
            Path(folder, "settings.json").write_text("{not json", encoding="utf-8")
            with self.assertRaises(SettingsError):
                load_settings(folder)

    def test_override_env_selects_config_dir(self):
        with mock.patch.dict(os.environ, {"AERA_CONFIG_DIR": "/synthetic/aera-config"}):
            self.assertEqual(config_dir(), Path("/synthetic/aera-config"))
