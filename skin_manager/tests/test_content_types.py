import json
import tempfile
import unittest
from pathlib import Path

from skin_manager.content_types import describe_content
from skin_manager.skin_manager import SkinManagerError, scan_content_library, selected_content_sources


class ContentTypeTests(unittest.TestCase):
    def test_inventory_and_exchange_configs_are_gameplay(self):
        for path in ("inventory/base.inventory.system_configs.darkest",
                     "dlc/735730_color_of_madness/campaign/heirloom_exchange/com.heirloom_exchange.json"):
            with self.subTest(path=path):
                result = describe_content([path, "panels/icon.png"])
                self.assertEqual("rules", result["category"])
                self.assertTrue(result["has_gameplay"])

    def test_gameplay_dependencies_and_patch_order_survive_renaming(self):
        boss = {"id": "content:boss", "published_file_id": "2508871194", "name": "zzz"}
        patch = {"id": "content:patch", "published_file_id": "2519188875", "name": "aaa"}
        old = {"id": "content:old", "published_file_id": "2424241079"}
        new = {"id": "content:new", "published_file_id": "2661919646"}
        catalog = {"content_sources": [patch, boss, old, new]}
        self.assertEqual([boss, patch], selected_content_sources(catalog, [boss["id"], patch["id"]]))
        with self.assertRaisesRegex(SkinManagerError, "需要.*谢肉祭"):
            selected_content_sources(catalog, [patch["id"]])
        with self.assertRaisesRegex(SkinManagerError, "只选择其中一版"):
            selected_content_sources(catalog, [old["id"], new["id"]])

    def test_trinkets_with_summoned_monsters_are_gameplay_not_monster_skins(self):
        result = describe_content([
            "trinkets/night.entries.trinkets.json",
            "monsters/night/night_A/night_A.info.darkest",
            "raid/ai/night.monster_brains.json", "panels/trinket.png",
        ], "Night Skin")
        self.assertEqual("trinket", result["category"])
        self.assertTrue(result["has_gameplay"])
        self.assertIn("敌人资源", result["content_tags"])

    def test_quirk_and_boss_expansions_are_distinct(self):
        boss = ["monsters/boss/boss_A/boss_A.info.darkest", "dungeons/cove/extra.mash.darkest"]
        self.assertEqual("enemy", describe_content(boss + ["trinkets/boss.entries.trinkets.json"])["category"])
        self.assertEqual("quirk", describe_content(boss + ["shared/quirk/new.quirk_library.json"])["category"])
        self.assertEqual("patch", describe_content([boss[1]])["category"])

    def test_nonstandard_hero_addon_is_described_without_monster_fallback(self):
        result = describe_content(["heroes/Astralfs/Z_Astralfs_E/anim/attack.png"], "Mage NSFW Skin")
        self.assertEqual("hero_addon", result["category"])
        self.assertEqual(["Astralfs"], result["related_heroes"])
        self.assertTrue(result["needs_adaptation"])
        self.assertFalse(result["has_gameplay"])
        standard = describe_content(["heroes/Astralfs/Astralfs_E/anim/attack.png"])
        self.assertFalse(standard["needs_adaptation"])

    def test_monster_info_alone_does_not_claim_new_enemy(self):
        paths = ["monsters/ghoul/ghoul_A/ghoul_A.info.darkest", "monsters/ghoul/anim/idle.png"]
        result = describe_content(paths, variant=True)
        self.assertEqual("monster_skin", result["category"])
        self.assertFalse(result["has_gameplay"])
        self.assertIn("配套定义", result["content_summary"])

    def test_loading_pack_with_encounter_rules_is_marked_mixed(self):
        result = describe_content(["loading_screen/image.png", "dungeons/cove/changed.mash.darkest"])
        self.assertEqual("ui", result["category"])
        self.assertTrue(result["has_gameplay"])
        self.assertIn("遭遇规则", result["content_tags"])
        self.assertIn("玩法配置", result["content_summary"])

    def test_ui_images_and_audio_keep_their_types(self):
        for paths, category in [
            (["shared/tutorial_popup/help.png"], "ui"),
            (["campaign/town/building.png"], "town_building"),
            (["dungeons/crypts/room.png"], "dungeon"),
            (["audio/voice.bank"], "audio"),
        ]:
            with self.subTest(category=category):
                self.assertEqual(category, describe_content(paths)["category"])

    def test_scan_preserves_identity_variants_and_selection(self):
        with tempfile.TemporaryDirectory() as tmp:
            library = Path(tmp)
            source = library / "stable-folder"
            (source / "monsters/ghoul").mkdir(parents=True)
            (source / "monsters/ghoul/picture.png").write_bytes(b"image")
            (source / ".skin_manager.json").write_text(json.dumps({"variant_group": "universal", "variant_label": "NSFW", "variant_order": 0}))
            record = scan_content_library(library, {"content:stable-folder": False})[0]
            self.assertEqual("content:stable-folder", record["id"])
            self.assertEqual("universal", record["variant_group"])
            self.assertFalse(record["selected"])
            self.assertEqual("monster_skin", record["category"])
            self.assertIn("content_summary", record)


if __name__ == "__main__":
    unittest.main()
