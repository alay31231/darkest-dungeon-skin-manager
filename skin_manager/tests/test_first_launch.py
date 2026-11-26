import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from skin_manager import environment
from skin_manager.web_gui import SkinManagerService

TOOLS = Path(__file__).resolve().parents[1] / "tools/skin_adaptation"


class FirstLaunchTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.steam = self.root / "Steam"
        self.prefs = self.root / "location.json"

    def game(self, path):
        (path / "data/heroes").mkdir(parents=True)
        (path / "data/dlc").mkdir()
        return path

    def test_external_steam_library_and_saved_location(self):
        library = self.root / "External Library"
        game = self.game(library / "steamapps/common/DarkestDungeon")
        (self.steam / "steamapps").mkdir(parents=True)
        (self.steam / "steamapps/libraryfolders.vdf").write_text(f'"1" {{ "path" "{library}" }}')
        self.prefs.write_text("unreadable prefs")
        self.assertEqual(environment.find_game(self.root, self.steam, self.prefs), game)
        preferred = self.game(self.root / "another copy")
        self.prefs.write_text(json.dumps({"game_root": str(preferred)}))
        self.assertEqual(environment.find_game(self.root, self.steam, self.prefs), preferred)

    def test_browsing_fresh_install_does_not_migrate_dlc(self):
        game = self.game(self.root / "game")
        original = game / "data/dlc/custom-user-content"
        original.mkdir()
        for launch in range(2):
            service = SkinManagerService(game)
            self.assertEqual(service.first_launch, launch == 0)
            self.assertFalse(service._catalog()["packs"])
            service.scan()
            self.assertTrue(original.is_dir())

    def test_dependency_failures_report_each_component(self):
        with patch.object(sys, "path", [str(TOOLS), *sys.path]):
            import preview_runtime
            with patch.object(preview_runtime, "find_java", side_effect=ValueError("缺少 Java")), \
                 patch.object(preview_runtime, "find_ffmpeg", side_effect=ValueError("缺少 FFmpeg")), \
                 patch.object(preview_runtime, "validate_jar", side_effect=ValueError("缺少 JAR")):
                checks = preview_runtime.inspect()
        self.assertEqual([c["ok"] for c in checks], [False, False, False])
        for row, tool in zip(checks, ["Java", "Skeleton Viewer", "FFmpeg"]):
            self.assertIn(tool, row["detail"])
