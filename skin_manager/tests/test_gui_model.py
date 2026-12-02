from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from skin_manager.gui_model import (
    OFFICIAL_HERO_IDS,
    active_config_summary,
    filter_hero_rows,
    find_preview_path,
    group_packs_by_hero,
    hero_rows,
    library_source_rows,
    pack_details,
    preview_dimensions,
    preview_shape,
    source_hero_ids,
)


class GuiModelTests(unittest.TestCase):
    def _catalog(self, root: Path):
        mod_one = root / "mod-one"
        mod_two = root / "mod-two"
        portrait = mod_one / "heroes" / "crusader" / "crusader_A" / "crusader_portrait_roster.png"
        portrait.parent.mkdir(parents=True)
        portrait.write_bytes(b"png")
        (mod_two / "heroes" / "vestal" / "vestal_A").mkdir(parents=True)
        return {
            "packs": [
                {
                    "id": "mods:one:crusader",
                    "source_id": "mods:one",
                    "source_mod": str(mod_one),
                    "path": str(mod_one / "heroes" / "crusader"),
                    "hero": "crusader",
                    "original_slots": ["A", "B"],
                    "shared_resource_warnings": [{"path": "heroes/crusader/anim"}],
                    "skins": [],
                },
                {
                    "id": "mods:two:vestal",
                    "source_id": "mods:two",
                    "source_mod": str(mod_two),
                    "path": str(mod_two / "heroes" / "vestal"),
                    "hero": "vestal",
                    "slots": ["A"],
                    "warnings": [],
                    "skins": [],
                },
            ],
            "sources": [
                {"id": "mods:one", "name": "十字军骨骼", "path": str(mod_one)},
                {"id": "mods:two", "name": "修女骨骼", "path": str(mod_two)},
            ],
        }

    def test_group_rows_and_filter_include_active_state(self):
        with tempfile.TemporaryDirectory() as temp:
            catalog = self._catalog(Path(temp))
            groups = group_packs_by_hero(catalog)
            self.assertEqual(["crusader"], list(groups)[0:1])
            rows = hero_rows(catalog, {"crusader": "mods:one:crusader"})
            crusader = next(row for row in rows if row["hero"] == "crusader")
            self.assertTrue(crusader["active"])
            self.assertIn("已活动", crusader["label"])
            self.assertEqual(["crusader"], [row["hero"] for row in filter_hero_rows(rows, "十字军")])
            self.assertEqual(["vestal"], [row["hero"] for row in filter_hero_rows(rows, "vestal")])

    def test_pack_details_normalize_slots_resources_title_and_preview(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            catalog = self._catalog(root)
            pack = group_packs_by_hero(catalog)["crusader"][0]
            details = pack_details(pack, catalog)
            self.assertEqual("十字军骨骼", details["title"])
            self.assertEqual("A, B", details["slot_label"])
            self.assertEqual(1, details["shared_resource_count"])
            self.assertEqual(Path(pack["path"]) / "crusader_A" / "crusader_portrait_roster.png", details["preview_path"])
            self.assertEqual("多槽（2 槽）", details["completeness_label"])
            self.assertEqual("multi", details["slot_coverage"])
            self.assertIn("含共享骨骼/特效", details["feature_tags"])

    def test_pack_completeness_distinguishes_four_multi_and_single_slots(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            catalog = {"packs": [], "sources": []}
            four = pack_details({"id": "four", "hero": "vestal", "source_id": "four", "original_slots": ["A", "B", "C", "D"]}, catalog)
            multi = pack_details({"id": "multi", "hero": "vestal", "source_id": "multi", "original_slots": ["A", "C", "D"]}, catalog)
            single = pack_details({"id": "single", "hero": "vestal", "source_id": "single", "original_slots": ["A"]}, catalog)
            self.assertEqual("四槽完整", four["completeness_label"])
            self.assertEqual("多槽（3 槽）", multi["completeness_label"])
            self.assertEqual("单槽（A）", single["completeness_label"])
            self.assertIn("不会自动复制", single["completeness_hint"])

    def test_preview_missing_is_safe_and_summary_is_deterministic(self):
        catalog = {
            "packs": [{"id": "x:hero", "hero": "custom_hero", "source_id": "x", "source_name": "Custom", "path": "/does/not/exist"}],
            "sources": [],
        }
        self.assertIsNone(find_preview_path(catalog["packs"][0]))
        summary = active_config_summary(catalog, {"custom_hero": "x:hero"}, "/tmp/generated")
        self.assertIn("Custom Hero", summary)
        self.assertIn("x:hero", summary)
        self.assertIn(str(Path("/tmp/generated")), summary)

    def test_preview_accepts_uppercase_png_and_reports_native_shape(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "heroes" / "vestal" / "vestal_A"
            root.mkdir(parents=True)
            preview = root / "vestal_portrait_roster.PNG"
            # PNG signature + IHDR header are enough for the lightweight
            # dimension reader; the file need not be decoded by the model.
            preview.write_bytes(
                b"\x89PNG\r\n\x1a\n"
                b"\x00\x00\x00\x0dIHDR"
                b"\x00\x00\x00\x55\x00\x00\x00\x55"
                b"\x08\x06\x00\x00\x00"
            )
            pack = {"path": str(Path(temp) / "heroes" / "vestal")}
            self.assertEqual(preview, find_preview_path(pack))
            self.assertEqual((85, 85), preview_dimensions(preview))
            self.assertEqual("square", preview_shape(preview))

    def test_hero_rows_mark_categories_and_prioritize_official_roster(self):
        catalog = {
            "packs": [
                {"id": "mod:z", "hero": "zombie_knight", "source_id": "mod:z"},
                {"id": "official:vestal", "hero": "vestal", "source_id": "official:vestal"},
                {"id": "official:crusader", "hero": "crusader", "source_id": "official:crusader"},
                {"id": "mod:a", "hero": "arcane_knight", "source_id": "mod:a"},
            ],
            "sources": [],
        }
        rows = hero_rows(catalog)
        self.assertEqual(len(OFFICIAL_HERO_IDS), 20)
        self.assertEqual(
            list(OFFICIAL_HERO_IDS),
            [row["hero"] for row in rows if row["official"]],
        )
        self.assertEqual(
            ["arcane_knight", "zombie_knight"],
            [row["hero"] for row in rows if not row["official"]],
        )
        self.assertTrue(rows[0]["official"])
        self.assertEqual("official", rows[0]["category"])
        self.assertEqual(0, rows[0]["order"])
        duelist = next(row for row in rows if row["hero"] == "duelist")
        runaway = next(row for row in rows if row["hero"] == "runaway")
        self.assertEqual("决斗家", duelist["display_name"])
        self.assertEqual("逃离者", runaway["display_name"])
        self.assertEqual(0, duelist["pack_count"])
        self.assertEqual(0, runaway["pack_count"])
        self.assertFalse(duelist["active"])
        self.assertFalse(runaway["active"])
        self.assertFalse(rows[-2]["official"])
        self.assertEqual("mod", rows[-2]["category"])
        self.assertGreater(rows[-2]["order"], rows[-3]["order"])

    def test_library_source_rows_accept_hero_ids_or_objects_and_keep_library_only(self):
        catalog = {
            "sources": [
                {
                    "id": "library:skins",
                    "kind": "library",
                    "name": "本地皮肤",
                    "path": "/tmp/library/local",
                    "heroes": [
                        "houndmaster",
                        {"hero": "crusader", "display_name": "十字军"},
                        {"hero": "houndmaster"},
                    ],
                    "skins": [{"hero": "crusader"}, {"hero": "houndmaster"}],
                    "packs": [{"id": "a"}],
                },
                {"id": "mods:source", "kind": "mods", "name": "游戏 Mod"},
            ]
        }
        self.assertEqual(["crusader", "houndmaster"], source_hero_ids(catalog["sources"][0]))
        rows = library_source_rows(catalog)
        self.assertEqual(1, len(rows))
        self.assertEqual("library:skins", rows[0]["id"])
        self.assertEqual("/tmp/library/local", rows[0]["path"])
        self.assertEqual(["crusader", "houndmaster"], rows[0]["hero_ids"])
        self.assertEqual("十字军", rows[0]["heroes"][0]["display_name"])
        self.assertEqual(2, rows[0]["hero_count"])
        self.assertEqual(2, rows[0]["skin_count"])
        self.assertEqual(1, rows[0]["pack_count"])

    def test_library_source_rows_can_focus_on_current_hero_and_keep_management_metadata(self):
        catalog = {
            "sources": [
                {
                    "id": "library:houndmaster",
                    "kind": "library",
                    "name": "驯兽师皮肤合集",
                    "path": "/tmp/library/houndmaster",
                    "heroes": ["houndmaster", "vestal"],
                    "skin_locations": [
                        {"id": "skin:a", "hero": "houndmaster", "letter": "A", "name": "Red Hood"},
                    ],
                },
                {
                    "id": "library:vestal",
                    "kind": "library",
                    "name": "修女皮肤",
                    "heroes": ["vestal"],
                },
            ]
        }
        rows = library_source_rows(catalog, "houndmaster")
        self.assertEqual(["library:houndmaster"], [row["id"] for row in rows])
        self.assertTrue(rows[0]["removable"])
        self.assertEqual("skin:a", rows[0]["skin_locations"][0]["id"])

    def test_pack_details_marks_manager_owned_pack_removable(self):
        catalog = {
            "packs": [{"id": "library:one:houndmaster", "hero": "houndmaster", "source_id": "library:one"}],
            "sources": [{"id": "library:one", "kind": "library", "name": "本地皮肤"}],
        }
        details = pack_details(catalog["packs"][0], catalog)
        self.assertEqual("library", details["source_kind"])
        self.assertTrue(details["removable"])

    def test_library_source_rows_fall_back_to_skin_heroes_and_safe_empty_catalog(self):
        source = {
            "id": "library:one",
            "kind": "library",
            "title": "Imported",
            "library_path": "/tmp/library/one",
            "skins": [{"hero": "vestal"}, {"hero": "vestal"}, {"hero": "arcane_knight"}],
            "skin_count": 3,
        }
        rows = library_source_rows({"sources": [source]})
        self.assertEqual(["vestal", "arcane_knight"], rows[0]["hero_ids"])
        self.assertEqual("Imported", rows[0]["name"])
        self.assertEqual("/tmp/library/one", rows[0]["path"])
        self.assertEqual([], library_source_rows({"sources": "invalid"}))


if __name__ == "__main__":
    unittest.main()
