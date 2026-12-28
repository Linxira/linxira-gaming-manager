from pathlib import Path
import tempfile
import unittest
from unittest import mock

from linxira_gaming_manager.discovery import discover_steam


class DiscoveryTests(unittest.TestCase):
    def test_discovers_manifest_from_primary_library(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            steamapps = root / "steamapps"
            steamapps.mkdir()
            (steamapps / "appmanifest_42.acf").write_text("fixture", encoding="utf-8")
            (steamapps / "common" / "Test").mkdir(parents=True)
            with mock.patch("linxira_gaming_manager.discovery._load_vdf") as load:
                load.side_effect = [
                    {"AppState": {"appid": "42", "name": "Test Game", "installdir": "Test", "StateFlags": "4"}}
                ]
                games = discover_steam([root])
        self.assertEqual(games[0]["external_id"], "42")
        self.assertEqual(games[0]["source"], "steam")

    def test_incomplete_or_missing_install_is_ignored(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            steamapps = root / "steamapps"
            steamapps.mkdir()
            (steamapps / "common" / "Missing").mkdir(parents=True)
            for manifest in ("appmanifest_1.acf", "appmanifest_2.acf", "appmanifest_3.acf"):
                (steamapps / manifest).write_text("fixture", encoding="utf-8")
            with mock.patch("linxira_gaming_manager.discovery._load_vdf") as load:
                load.side_effect = [
                    {"AppState": {"appid": "not-a-number", "name": "Bad", "installdir": "Missing", "StateFlags": "4"}},
                    {"AppState": {"appid": "1", "name": "Updating", "installdir": "Missing", "StateFlags": "2"}},
                    {"AppState": {"appid": "2", "name": "Gone", "installdir": "Gone", "StateFlags": "4"}},
                ]
                self.assertEqual(discover_steam([root]), [])

    def test_malformed_manifest_is_ignored(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            steamapps = root / "steamapps"
            steamapps.mkdir()
            (steamapps / "appmanifest_bad.acf").write_text("fixture", encoding="utf-8")
            with mock.patch("linxira_gaming_manager.discovery._load_vdf", return_value={}):
                self.assertEqual(discover_steam([root]), [])
