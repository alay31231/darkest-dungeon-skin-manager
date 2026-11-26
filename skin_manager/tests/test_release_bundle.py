import json
import tempfile
import unittest
from pathlib import Path

from skin_manager.release_bundle import MANAGER_FILES, BundleError, build_bundle, write_draft_manifest


class ReleaseBundleTests(unittest.TestCase):
    def make_fixture(self, root: Path) -> tuple[Path, Path]:
        game = root / "game"
        manager = game / "skin_manager"
        (manager / "app/web").mkdir(parents=True)
        (manager / "Darkest Dungeon Skin Manager.app").mkdir()
        for name in MANAGER_FILES:
            (manager / name).parent.mkdir(parents=True, exist_ok=True)
            (manager / name).write_text(name, encoding="utf-8")
        (manager / "app/web/index.html").write_text("web", encoding="utf-8")
        (manager / "Darkest Dungeon Skin Manager.app/Contents").write_text("app", encoding="utf-8")

        normal = manager / "library/normal"
        direct = manager / "library/direct"
        content = manager / "content_library/direct-content"
        untracked_official = manager / "content_library/4964110_fires_edge"
        workshop_root = root / "workshop"
        external = workshop_root / "123"
        for path, marker in (
            (normal, "normal"), (direct, "direct"), (content, "content"),
            (untracked_official, "official-must-not-copy"), (external, "external"),
        ):
            path.mkdir(parents=True)
            (path / "marker.txt").write_text(marker, encoding="utf-8")
        (direct / "project.xml").write_text(
            "<project><ItemDescription>Do not reupload this mod.</ItemDescription></project>",
            encoding="utf-8",
        )

        catalog = {
            "workshop_root": str(workshop_root),
            "mods_roots": [],
            "sources": [
                {"id": "library:normal", "name": "Normal", "path": str(normal)},
                {"id": "library:direct", "name": "Direct", "path": str(direct)},
                {"id": "workshop:123", "name": "External", "path": str(external), "published_file_id": "123"},
            ],
            "content_sources": [{
                "id": "content:direct-content", "name": "Direct content", "path": str(content),
                "direct_dlc_target": "735730_color_of_madness/monsters",
            }],
        }
        config = {
            "active_packs": {
                "crusader": "library:normal:crusader",
                "flagellant": "library:direct:flagellant",
                "jester": "workshop:123:jester",
            },
            "content_selections": {"content:direct-content": True},
            "base_mods": ["A (1)"],
            "selections": {},
        }
        (manager / "catalog.json").write_text(json.dumps(catalog), encoding="utf-8")
        (manager / "config.json").write_text(json.dumps(config), encoding="utf-8")

        manifest = {
            "schema_version": 1,
            "release": {"title": "Test", "version": "1.0", "content_rating": "18+"},
            "sources": [
                {"id": "library:normal", "include": True, "permission": "authorized", "author": "A"},
                {"id": "library:direct", "include": True, "permission": "authorized", "author": "B"},
                {"id": "workshop:123", "include": True, "permission": "authorized", "author": "C"},
            ],
            "content_sources": [{
                "id": "content:direct-content", "include": True,
                "permission": "authorized", "author": "D",
            }],
            "base_mods": [],
        }
        manifest_path = root / "share-manifest.json"
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        return game, manifest_path

    def test_manifest_export_copies_only_authorized_catalog_sources(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            game, manifest = self.make_fixture(root)
            output = root / "release.v1"
            build_bundle(game, output, manifest_path=manifest, make_zip=True)

            self.assertTrue((output / "skin_manager/library/normal/marker.txt").is_file())
            self.assertTrue((output / "skin_manager/library/direct/marker.txt").is_file())
            bundled_external = list((output / "skin_manager/library").glob("bundle_*/marker.txt"))
            self.assertEqual(1, len(bundled_external))
            self.assertFalse((output / "skin_manager/content_library/4964110_fires_edge").exists())
            self.assertFalse((output / "skin_manager/base_mods").exists())
            self.assertTrue((output.parent / f"{output.name}.zip").is_file())

            preset = json.loads((output / "skin_manager/presets/recommended.json").read_text())
            self.assertIn("crusader", preset["active_packs"])
            self.assertIn("jester", preset["active_packs"])
            self.assertNotIn("flagellant", preset["active_packs"])
            self.assertFalse(preset["content_selections"]["content:direct-content"])
            self.assertTrue((game / "skin_manager/content_library/4964110_fires_edge/marker.txt").is_file())

            notices = (output / "THIRD_PARTY_NOTICES.md").read_text(encoding="utf-8")
            self.assertIn("Author: A", notices)
            self.assertIn("Author: D", notices)
            skin_list = (output / "SKIN_LIST.md").read_text(encoding="utf-8")
            self.assertIn("英雄皮肤", skin_list)
            self.assertIn("怪物皮肤", skin_list)
            self.assertIn("Direct content", skin_list)

    def test_included_unapproved_source_is_rejected_before_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            game, manifest_path = self.make_fixture(root)
            manifest = json.loads(manifest_path.read_text())
            manifest["sources"][0]["permission"] = "needs-review"
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            output = root / "release"
            with self.assertRaisesRegex(BundleError, "未标记为 authorized"):
                build_bundle(game, output, manifest_path=manifest_path)
            self.assertFalse(output.exists())
            self.assertTrue((game / "skin_manager/library/normal/marker.txt").is_file())

    def test_draft_is_non_authorizing_inventory(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            game, _manifest = self.make_fixture(root)
            draft = root / "draft.json"
            write_draft_manifest(game, draft)
            value = json.loads(draft.read_text())
            self.assertTrue(value["sources"])
            self.assertTrue(all(not item["include"] for item in value["sources"]))
            self.assertTrue(all(item["permission"] != "authorized" for item in value["sources"]))
            workshop = next(item for item in value["sources"] if item["id"] == "workshop:123")
            self.assertIn("id=123", workshop["source_url"])
            normal = next(item for item in value["sources"] if item["id"] == "library:normal")
            self.assertTrue(normal["currently_recommended"])
            direct = next(item for item in value["sources"] if item["id"] == "library:direct")
            self.assertEqual("prohibited-by-source", direct["permission"])

            recommended = root / "recommended.json"
            write_draft_manifest(game, recommended, recommended_only=True)
            selected = json.loads(recommended.read_text())
            self.assertEqual(3, len(selected["sources"]))
            self.assertEqual(1, len(selected["content_sources"]))
            self.assertTrue(all(item["currently_recommended"] for item in selected["sources"]))

    def test_output_guard_rejects_manager_and_game_parent(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            game, manifest = self.make_fixture(root)
            with self.assertRaises(BundleError):
                build_bundle(game, game / "skin_manager", manifest_path=manifest, force=True)
            with self.assertRaises(BundleError):
                build_bundle(game, root, manifest_path=manifest, force=True)


if __name__ == "__main__":
    unittest.main()
