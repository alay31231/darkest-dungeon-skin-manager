from __future__ import annotations

import json
import tempfile
import unittest
from hashlib import sha256
from unittest.mock import patch
from pathlib import Path

from skin_manager import (
    CapacityError,
    CatalogError,
    ExternalResourceConflictError,
    SkinManagerError,
    SharedResourceError,
    build_mod,
    default_output_path,
    detect_layout,
    all_skeleton_packs,
    apply_direct_dlc_content,
    resolve_base_mod_sources,
    detect_import_kind,
    import_content_source,
    import_skin_source,
    remove_imported_skin,
    rename_imported_skin,
    scan_catalog,
    selected_skins,
    validate_active_packs,
    with_config_updates,
)
from skin_manager.skin_manager import (
    DIRECT_DLC_HERO_TARGETS,
    content_preview_path,
    migrate_dlc_content,
    remove_content_source,
    rename_content_source,
    scan_content_library,
    selected_content_sources,
    toggle_content_source,
)


def make_mod(root: Path, name: str, hero: str, slots: str, shared: bool = False) -> Path:
    mod = root / name
    mod.mkdir()
    (mod / "project.xml").write_text(
        f"<project><Title>{name}</Title><PublishedFileId/></project>", encoding="utf-8"
    )
    for slot in slots:
        skin = mod / "heroes" / hero / f"{hero}_{slot}" / "anim"
        skin.mkdir(parents=True)
        (skin / f"{hero}.sprite.idle.png").write_bytes(f"{name}-{slot}".encode())
    if shared:
        shared_anim = mod / "heroes" / hero / "anim"
        shared_anim.mkdir(parents=True)
        (shared_anim / f"{hero}.sprite.idle.atlas").write_text("custom", encoding="utf-8")
        fx = mod / "heroes" / hero / "fx"
        fx.mkdir()
        (fx / "shared.png").write_bytes(b"shared")
    return mod


def make_skeleton_mod(
    root: Path,
    name: str,
    hero: str,
    external: str | None = None,
    other_hero: str | None = None,
) -> Path:
    mod = root / name
    mod.mkdir()
    (mod / "project.xml").write_text(
        f"<project><Title>{name}</Title><PublishedFileId/></project>", encoding="utf-8"
    )
    hero_dir = mod / "heroes" / hero
    (hero_dir / f"{hero}_A" / "anim").mkdir(parents=True)
    (hero_dir / f"{hero}_A" / "anim" / "hero.sprite.png").write_bytes(b"texture")
    (hero_dir / "anim").mkdir()
    (hero_dir / "anim" / "hero.skel").write_bytes(b"skel")
    (hero_dir / "anim" / "hero.atlas").write_bytes(b"atlas")
    (hero_dir / "fx").mkdir()
    (hero_dir / "fx" / "hero.fx").write_bytes(b"fx")
    (hero_dir / f"{hero}.art.darkest").write_text("art", encoding="utf-8")
    (hero_dir / f"{hero}.info.darkest").write_text("info", encoding="utf-8")
    (hero_dir / "icon.png").write_bytes(b"icon")
    (hero_dir / "source.psd").write_bytes(b"psd")
    (hero_dir / ".hidden").write_bytes(b"hidden")
    (hero_dir / "upload.log").write_bytes(b"log")
    if other_hero is not None:
        other = mod / "heroes" / other_hero / f"{other_hero}_A" / "anim"
        other.mkdir(parents=True)
        (other / "other.png").write_bytes(b"other")
    if external is not None:
        (mod / "colours").mkdir()
        (mod / "colours" / "hero.colours.darkest").write_text(external, encoding="utf-8")
    return mod


class SkinManagerTests(unittest.TestCase):
    def roots(self, root: Path) -> tuple[Path, Path]:
        workshop = root / "workshop"
        mods = root / "mods"
        workshop.mkdir()
        mods.mkdir()
        return workshop, mods

    def test_mac_layout_is_preferred(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            mac_mods = root / "_osxnosteam/Darkest.app/Contents/mods"
            mac_mods.mkdir(parents=True)
            layout = detect_layout(root)
            self.assertEqual(mac_mods.resolve(), layout.mods_root)

    def test_mac_steam_output_uses_shared_dlc_tree(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            mac_mods = root / "_osxnosteam/Darkest.app/Contents/mods"
            mac_mods.mkdir(parents=True)
            steam_dlc = root / "_osx/Darkest.app/Contents/Resources/data/dlc"
            steam_dlc.mkdir(parents=True)
            layout = detect_layout(root)
            self.assertEqual((steam_dlc / "skin_manager_generated").resolve(), default_output_path(layout))

    def test_direct_dlc_hero_targets_are_exactly_allowlisted(self):
        self.assertEqual(
            {
                "flagellant": "580100_crimson_court/features/flagellant/heroes/flagellant",
                "musketeer": "445700_musketeer/heroes/musketeer",
                "duelist": "4964110_fires_edge/features/duelist/heroes/duelist",
                "runaway": "4964110_fires_edge/features/runaway/heroes/runaway",
                "shieldbreaker": "702540_shieldbreaker/heroes/shieldbreaker",
            },
            DIRECT_DLC_HERO_TARGETS,
        )

    def test_base_sources_prefer_steam_dlc_then_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            steam = root / "_osx/Darkest.app/Contents/Resources/data/dlc/A (1)"
            nosteam = root / "_osxnosteam/Darkest.app/Contents/Resources/data/dlc/A (1)"
            mods = root / "_osxnosteam/Darkest.app/Contents/mods/A (1)"
            steam.mkdir(parents=True)
            nosteam.mkdir(parents=True)
            mods.mkdir(parents=True)
            (steam / "source.txt").write_text("steam", encoding="utf-8")
            (nosteam / "source.txt").write_text("nosteam-dlc", encoding="utf-8")
            (mods / "source.txt").write_text("mods", encoding="utf-8")
            resolved = resolve_base_mod_sources(root, ["A (1)"])
            self.assertEqual(str(steam.resolve()), resolved["sources"][0]["path"])
            steam.rename(steam.with_name("A (1).disabled"))
            resolved = resolve_base_mod_sources(root, ["A (1)"])
            self.assertEqual(str(nosteam.resolve()), resolved["sources"][0]["path"])
            nosteam.rename(nosteam.with_name("A (1).disabled"))
            resolved = resolve_base_mod_sources(root, ["A (1)"])
            self.assertEqual(str(mods.resolve()), resolved["sources"][0]["path"])

    def test_base_mods_merge_in_order_filter_metadata_and_report_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            base_one = root / "base-one"
            base_two = root / "base-two"
            base_one.mkdir()
            base_two.mkdir()
            (base_one / "shared").mkdir()
            (base_two / "shared").mkdir()
            (base_one / "shared/value.txt").write_text("first", encoding="utf-8")
            (base_two / "shared/value.txt").write_text("second", encoding="utf-8")
            (base_two / "shared/equal.txt").write_text("equal", encoding="utf-8")
            (base_one / "shared/equal.txt").write_text("equal", encoding="utf-8")
            (base_one / "runtime.txt").write_text("keep", encoding="utf-8")
            for name in ("project.xml", "modfiles.txt", "preview_icon.png", ".DS_Store", "Hints.xml", "old.psd", "upload.log"):
                (base_one / name).write_text("metadata", encoding="utf-8")
            (base_one / "readme.txt").write_text("instructions", encoding="utf-8")
            (base_one / "temporary.tmp").write_text("temporary", encoding="utf-8")
            (base_one / "tests").mkdir()
            (base_one / "tests" / "fixture.png").write_bytes(b"fixture")
            (base_one / "preview").mkdir()
            (base_one / "preview" / "card.png").write_bytes(b"metadata")
            catalog = {"schema_version": 1, "game_root": str(root), "sources": [], "packs": [], "warnings": []}
            manifest = build_mod(
                catalog,
                {},
                root / "generated",
                base_mod_sources=[("A (2)", base_one), ("B (12)", base_two), ("B (19)", root / "missing")],
            )
            self.assertEqual(["A (2)", "B (12)", "B (19)"], manifest["base_mods"])
            self.assertEqual("second", (root / "generated/shared/value.txt").read_text(encoding="utf-8"))
            self.assertEqual("equal", (root / "generated/shared/equal.txt").read_text(encoding="utf-8"))
            for name in ("modfiles.txt", ".DS_Store", "Hints.xml", "old.psd", "upload.log", "preview", "readme.txt", "runtime.txt", "temporary.tmp", "tests"):
                self.assertFalse((root / "generated" / name).exists(), name)
            self.assertIn("Skin Manager Generated", (root / "generated/project.xml").read_text(encoding="utf-8"))
            self.assertTrue((root / "generated/preview_icon.png").is_file())
            self.assertEqual(1, len(manifest["base_mod_overrides"]))
            self.assertEqual(1, len(manifest["base_mod_deduplicated"]))
            self.assertEqual(["B (19)"], [item["id"] for item in manifest["base_mod_missing"]])
            self.assertGreater(manifest["base_mod_total_bytes"], 0)

    def test_manual_only_base_mod_is_reported_but_not_emitted(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "A (1)"
            (source / "fe_flow").mkdir(parents=True)
            (source / "fe_flow/ugc.layout.darkest").write_text("menu", encoding="utf-8")
            catalog = {
                "schema_version": 1,
                "game_root": str(root),
                "sources": [],
                "packs": [],
                "warnings": [],
            }
            manifest = build_mod(
                catalog,
                {},
                root / "generated",
                base_mod_sources=[("A (1)", source)],
            )
            self.assertFalse((root / "generated/fe_flow").exists())
            self.assertEqual(0, manifest["base_mod_sources"][0]["file_count"])
            self.assertTrue(any(item["base_mod_id"] == "A (1)" for item in manifest["base_mod_skipped"]))

    def test_selected_skeleton_runtime_overrides_base_mod_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            workshop, mods = self.roots(root)
            base = root / "base"
            (base / "colours").mkdir(parents=True)
            (base / "colours/hero.colours.darkest").write_text("base", encoding="utf-8")
            make_skeleton_mod(mods, "skeleton", "crusader", external="skin")
            catalog = scan_catalog(workshop, [mods], root)
            manifest = build_mod(
                catalog,
                {},
                root / "generated",
                active_packs={"crusader": "mods:skeleton:crusader"},
                base_mod_sources=[("A (2)", base)],
            )
            self.assertEqual("skin", (root / "generated/colours/hero.colours.darkest").read_text(encoding="utf-8"))
            self.assertTrue(any(item.get("overridden_by") == "mods:skeleton" for item in manifest["base_mod_overrides"]))

    def test_duplicate_source_letters_are_remapped_to_e_f(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            workshop, mods = self.roots(root)
            make_mod(mods, "one", "crusader", "A")
            make_mod(mods, "two", "crusader", "A")
            catalog = scan_catalog(workshop, [mods], root)
            skins = [skin for source in catalog["sources"] for skin in source["skins"]]
            selections = {"crusader": [skin["id"] for skin in skins]}
            output = root / "generated"
            manifest = build_mod(catalog, selections, output)
            self.assertEqual(["E", "F"], [item["target_letter"] for item in manifest["mappings"]])
            self.assertTrue((output / "heroes/crusader/crusader_E/anim/crusader.sprite.idle.png").is_file())
            self.assertTrue((output / "heroes/crusader/crusader_F/anim/crusader.sprite.idle.png").is_file())
            self.assertTrue((output / "preview_icon.png").is_file())
            self.assertFalse((output / "modfiles.txt").exists())

    def test_shared_resources_are_rejected_by_default(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            workshop, mods = self.roots(root)
            make_mod(mods, "custom", "vestal", "AB", shared=True)
            catalog = scan_catalog(workshop, [mods], root)
            ids = [skin["id"] for source in catalog["sources"] for skin in source["skins"]]
            selections = {"vestal": ids}
            with self.assertRaises(SharedResourceError):
                build_mod(catalog, selections, root / "generated")
            manifest = build_mod(catalog, selections, root / "unsafe", allow_unsafe_shared=True)
            self.assertEqual(2, len(manifest["mappings"]))
            self.assertFalse((root / "unsafe/heroes/vestal/anim").exists())

    def test_skeleton_pack_copies_complete_hero_tree_and_preserves_slots(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            workshop, mods = self.roots(root)
            make_skeleton_mod(mods, "skeleton", "crusader")
            catalog = scan_catalog(workshop, [mods], root)
            packs = all_skeleton_packs(catalog)
            pack_id = "mods:skeleton:crusader"
            self.assertEqual(["A"], packs[pack_id]["original_slots"])
            output = root / "generated"
            manifest = build_mod(catalog, {}, output, active_packs={"crusader": pack_id})
            self.assertEqual("skeleton-profile", manifest["selection_mode"])
            self.assertTrue((output / "heroes/crusader/crusader_A/anim/hero.sprite.png").is_file())
            self.assertTrue((output / "heroes/crusader/anim/hero.skel").is_file())
            self.assertTrue((output / "heroes/crusader/anim/hero.atlas").is_file())
            self.assertTrue((output / "heroes/crusader/crusader.art.darkest").is_file())
            self.assertTrue((output / "heroes/crusader/crusader.info.darkest").is_file())
            self.assertTrue((output / "heroes/crusader/icon.png").is_file())
            self.assertFalse((output / "heroes/crusader/source.psd").exists())
            self.assertFalse((output / "heroes/crusader/.hidden").exists())
            self.assertFalse((output / "heroes/crusader/upload.log").exists())

    def test_skeleton_build_copies_only_selected_heroes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            workshop, mods = self.roots(root)
            make_skeleton_mod(mods, "both", "crusader", other_hero="vestal")
            catalog = scan_catalog(workshop, [mods], root)
            output = root / "generated"
            build_mod(catalog, {}, output, active_packs={"crusader": "mods:both:crusader"})
            self.assertTrue((output / "heroes/crusader").is_dir())
            self.assertFalse((output / "heroes/vestal").exists())

    def test_skeleton_build_copies_external_colours(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            workshop, mods = self.roots(root)
            make_skeleton_mod(mods, "external", "crusader", external="same")
            catalog = scan_catalog(workshop, [mods], root)
            output = root / "generated"
            build_mod(catalog, {}, output, active_packs={"crusader": "mods:external:crusader"})
            self.assertEqual("same", (output / "colours/hero.colours.darkest").read_text(encoding="utf-8"))

    def test_selected_skeleton_runtime_overrides_optional_content(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            workshop, mods = self.roots(root)
            make_skeleton_mod(mods, "hero-choice", "crusader", external="hero")
            content = root / "skin_manager/content_library/ui-pack/colours"
            content.mkdir(parents=True)
            (content / "hero.colours.darkest").write_text("content", encoding="utf-8")
            catalog = scan_catalog(workshop, [mods], root)
            output = root / "generated"
            build_mod(
                catalog,
                {},
                output,
                active_packs={"crusader": "mods:hero-choice:crusader"},
                content_selections={"content:ui-pack": True},
            )
            self.assertEqual("hero", (output / "colours/hero.colours.darkest").read_text(encoding="utf-8"))

    def test_identical_external_files_are_deduplicated(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            workshop, mods = self.roots(root)
            make_skeleton_mod(mods, "one", "crusader", external="same")
            make_skeleton_mod(mods, "two", "vestal", external="same")
            catalog = scan_catalog(workshop, [mods], root)
            output = root / "generated"
            manifest = build_mod(
                catalog,
                {},
                output,
                active_packs={"crusader": "mods:one:crusader", "vestal": "mods:two:vestal"},
            )
            self.assertEqual(1, len([item for item in manifest["files"] if item["destination"].startswith("colours/")]))
            self.assertEqual(1, len(manifest["deduplicated_external_resources"]))

    def test_different_external_files_are_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            workshop, mods = self.roots(root)
            make_skeleton_mod(mods, "one", "crusader", external="one")
            make_skeleton_mod(mods, "two", "vestal", external="two")
            catalog = scan_catalog(workshop, [mods], root)
            with self.assertRaises(ExternalResourceConflictError):
                build_mod(
                    catalog,
                    {},
                    root / "generated",
                    active_packs={"crusader": "mods:one:crusader", "vestal": "mods:two:vestal"},
                )

    def test_different_translation_reports_do_not_conflict(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            workshop, mods = self.roots(root)
            for name, hero in (("one", "crusader"), ("two", "vestal")):
                make_skeleton_mod(mods, name, hero)
                localization = mods / name / "localization"
                localization.mkdir()
                for report in ("missing_files.txt", "missing_strings.csv"):
                    (localization / report).write_text(name, encoding="utf-8")
                (localization / f"{name}_schinese.loc2").write_bytes(name.encode())
            catalog = scan_catalog(workshop, [mods], root)
            output = root / "generated"
            build_mod(catalog, {}, output, active_packs={
                "crusader": "mods:one:crusader", "vestal": "mods:two:vestal",
            })
            self.assertEqual(
                {"one_schinese.loc2", "two_schinese.loc2"},
                {path.name for path in (output / "localization").iterdir()},
            )

    def test_reviewed_external_variant_wins_in_either_order(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            workshop, mods = self.roots(root)
            make_skeleton_mod(mods, "one", "crusader", external="one")
            make_skeleton_mod(mods, "two", "vestal", external="two")
            catalog = scan_catalog(workshop, [mods], root)
            output = root / "generated"
            relative = "colours/hero.colours.darkest"
            for winner, older in (("one", "two"), ("two", "one")):
                hashes = tuple(sha256(value.encode()).hexdigest() for value in (winner, older))
                with self.subTest(winner=winner), patch.dict(
                    "skin_manager.skin_manager._REVIEWED_EXTERNAL_VARIANTS", {relative: hashes},
                ):
                    manifest = build_mod(catalog, {}, output, active_packs={
                        "crusader": "mods:one:crusader", "vestal": "mods:two:vestal",
                    })
                    self.assertEqual(winner, (output / relative).read_text(encoding="utf-8"))
                    self.assertEqual(
                        [f"mods:{winner}"],
                        [item["source_id"] for item in manifest["files"] if item["destination"] == relative],
                    )

    def test_active_pack_validation(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            workshop, mods = self.roots(root)
            make_skeleton_mod(mods, "one", "crusader")
            catalog = scan_catalog(workshop, [mods], root)
            validate_active_packs(catalog, {"crusader": "mods:one:crusader"})
            with self.assertRaises(CatalogError):
                validate_active_packs(catalog, {"crusader": "mods:one:missing"})
            with self.assertRaises(CatalogError):
                validate_active_packs(catalog, {"vestal": "mods:one:crusader"})

    def test_skeleton_atomic_rebuild_removes_stale_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            workshop, mods = self.roots(root)
            make_skeleton_mod(mods, "one", "crusader")
            catalog = scan_catalog(workshop, [mods], root)
            output = root / "generated"
            active = {"crusader": "mods:one:crusader"}
            build_mod(catalog, {}, output, active_packs=active)
            (output / "stale.txt").write_text("stale", encoding="utf-8")
            build_mod(catalog, {}, output, active_packs=active)
            self.assertFalse((output / "stale.txt").exists())

    def test_capacity_limit(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            workshop, mods = self.roots(root)
            for number in range(23):
                make_mod(mods, f"mod-{number:02}", "highwayman", "A")
            catalog = scan_catalog(workshop, [mods], root)
            with self.assertRaises(CapacityError):
                selected_skins(catalog, {}, include_all=True)

    def test_atomic_rebuild_removes_stale_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            workshop, mods = self.roots(root)
            make_mod(mods, "only", "hellion", "A")
            catalog = scan_catalog(workshop, [mods], root)
            skin = catalog["sources"][0]["skins"][0]
            selections = {"hellion": [skin["id"]]}
            output = root / "generated"
            build_mod(catalog, selections, output)
            (output / "stale.txt").write_text("old", encoding="utf-8")
            build_mod(catalog, selections, output)
            self.assertFalse((output / "stale.txt").exists())
            manifest = json.loads((output / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(1, len(manifest["mappings"]))

    def test_import_mod_without_project_xml_to_managed_library_and_rescan(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "downloaded-skin-pack"
            skin = source / "heroes" / "crusader" / "crusader_A" / "anim"
            skin.mkdir(parents=True)
            (skin / "crusader.sprite.png").write_bytes(b"texture")
            result = import_skin_source(source, root)
            recognition = result["recognition"]
            self.assertEqual("mod", recognition["mode"])
            self.assertEqual("library", recognition["source_kind"])
            self.assertEqual(1, recognition["skin_count"])
            destination = Path(recognition["library_path"])
            self.assertTrue((destination / "project.xml").is_file())
            self.assertTrue((destination / "heroes/crusader/crusader_A/anim/crusader.sprite.png").is_file())
            self.assertEqual("library", result["source"]["kind"])
            catalog = scan_catalog(root / "workshop", [root / "mods"], root)
            self.assertEqual(1, len([s for s in catalog["sources"] if s["kind"] == "library"]))

    def test_import_external_content_copies_and_selects_source(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "downloaded-monster-pack"
            asset = source / "monsters" / "brigand" / "brigand_A"
            asset.mkdir(parents=True)
            (asset / "brigand.png").write_bytes(b"monster")

            self.assertEqual("content", detect_import_kind(source))
            result = import_content_source(source, root)
            recognition = result["recognition"]
            destination = Path(recognition["library_path"])
            self.assertEqual("content", recognition["kind"])
            self.assertEqual("monster_skin", recognition["category"])
            self.assertEqual("copied", recognition["mode"])
            self.assertTrue(source.is_dir())
            self.assertTrue((destination / "monsters/brigand/brigand_A/brigand.png").is_file())
            saved = json.loads((root / "skin_manager/config.json").read_text(encoding="utf-8"))
            self.assertTrue(saved["content_selections"][recognition["source_id"]])
            with self.assertRaisesRegex(SkinManagerError, "再次导入"):
                import_content_source(destination, root)

    def test_import_content_direct_dlc_child_is_moved(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dlc = root / "_osx/Darkest.app/Contents/Resources/data/dlc"
            source = dlc / "custom-town-pack"
            asset = source / "campaign" / "town" / "buildings"
            asset.mkdir(parents=True)
            (asset / "guild.png").write_bytes(b"town")

            result = import_content_source(source, root)
            recognition = result["recognition"]
            self.assertEqual("moved_from_dlc", recognition["mode"])
            self.assertEqual("town_building", recognition["category"])
            self.assertFalse(source.exists())
            self.assertTrue(Path(recognition["library_path"]).is_dir())

    def test_import_hero_root_preserves_complete_hero_resources(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "source" / "heroes" / "vestal"
            (source / "vestal_A" / "anim").mkdir(parents=True)
            (source / "vestal_A" / "anim" / "vestal.png").write_bytes(b"A")
            (source / "vestal_B" / "anim").mkdir(parents=True)
            (source / "vestal_B" / "anim" / "vestal.png").write_bytes(b"B")
            (source / "anim").mkdir()
            (source / "anim" / "vestal.skel").write_bytes(b"skeleton")
            (source / "fx").mkdir()
            (source / "fx" / "vestal.fx").write_bytes(b"fx")
            (source / "vestal.art.darkest").write_text("art", encoding="utf-8")
            result = import_skin_source(source, root)
            destination = Path(result["recognition"]["library_path"])
            imported = destination / "heroes" / "vestal"
            self.assertTrue((imported / "anim/vestal.skel").is_file())
            self.assertTrue((imported / "fx/vestal.fx").is_file())
            self.assertTrue((imported / "vestal.art.darkest").is_file())
            self.assertTrue((imported / "vestal_A/anim/vestal.png").is_file())
            self.assertTrue((imported / "vestal_B/anim/vestal.png").is_file())

    def test_import_single_skin_preserves_hero_root_but_not_siblings(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "source" / "heroes" / "highwayman"
            selected = source / "highwayman_C"
            (selected / "anim").mkdir(parents=True)
            (selected / "anim" / "highwayman.png").write_bytes(b"C")
            (source / "highwayman_A" / "anim").mkdir(parents=True)
            (source / "highwayman_A" / "anim" / "highwayman.png").write_bytes(b"A")
            (source / "anim").mkdir()
            (source / "anim" / "highwayman.skel").write_bytes(b"skeleton")
            result = import_skin_source(selected, root)
            imported = Path(result["recognition"]["library_path"]) / "heroes" / "highwayman"
            self.assertTrue((imported / "anim/highwayman.skel").is_file())
            self.assertTrue((imported / "highwayman_C/anim/highwayman.png").is_file())
            self.assertFalse((imported / "highwayman_A").exists())

    def test_import_rejects_incomplete_skin_and_symlink(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            incomplete = root / "heroes" / "crusader" / "crusader_A" / "anim"
            incomplete.mkdir(parents=True)
            (incomplete / "readme.txt").write_text("not a runtime asset", encoding="utf-8")
            with self.assertRaisesRegex(SkinManagerError, "完整皮肤"):
                import_skin_source(root / "heroes" / "crusader", root)
            outside = root / "outside.png"
            outside.write_bytes(b"outside")
            valid = root / "valid" / "heroes" / "crusader" / "crusader_A" / "anim"
            valid.mkdir(parents=True)
            try:
                (valid / "escape.png").symlink_to(outside)
            except (OSError, NotImplementedError):
                self.skipTest("当前文件系统不支持符号链接")
            with self.assertRaisesRegex(SkinManagerError, "符号链接"):
                import_skin_source(valid.parents[2], root)

    def test_remove_imported_source_moves_to_trash_and_cleans_config(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "downloaded-skin-pack"
            skin = source / "heroes" / "crusader" / "crusader_A" / "anim"
            skin.mkdir(parents=True)
            (skin / "crusader.sprite.png").write_bytes(b"texture")
            imported = import_skin_source(source, root)
            source_id = imported["recognition"]["source_id"]
            destination = Path(imported["recognition"]["library_path"])
            config_path = root / "skin_manager" / "config.json"
            config_path.write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "selections": {
                            "crusader": [f"{source_id}:crusader:A", "mods:keep:crusader:A"]
                        },
                        "active_packs": {"crusader": f"{source_id}:crusader"},
                        "base_mods": ["ui", "speed"],
                    }
                ),
                encoding="utf-8",
            )

            result = remove_imported_skin(source_id, root)
            self.assertTrue(result["removed"])
            self.assertFalse(destination.exists())
            recovery = Path(result["recovery_path"])
            self.assertTrue(recovery.is_dir())
            self.assertEqual(["crusader"], result["active_packs_removed"])
            self.assertEqual(["crusader"], result["selections_removed"])
            saved = json.loads(config_path.read_text(encoding="utf-8"))
            self.assertEqual({}, saved["active_packs"])
            self.assertEqual({"crusader": ["mods:keep:crusader:A"]}, saved["selections"])
            self.assertEqual(["ui", "speed"], saved["base_mods"])
            catalog = scan_catalog(root / "workshop", [root / "mods"], root)
            self.assertEqual([], [item for item in catalog["sources"] if item["kind"] == "library"])
            self.assertNotIn(".trash", [item["id"] for item in catalog["sources"]])

    def test_remove_rejects_non_library_and_symlink_sources(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            workshop, mods = self.roots(root)
            make_skeleton_mod(mods, "installed", "crusader")
            catalog = scan_catalog(workshop, [mods], root)
            (root / "skin_manager" / "catalog.json").parent.mkdir(exist_ok=True)
            (root / "skin_manager" / "catalog.json").write_text(json.dumps(catalog), encoding="utf-8")
            with self.assertRaisesRegex(SkinManagerError, "只能移除"):
                remove_imported_skin("mods:installed", root)

            source = root / "downloaded"
            skin = source / "heroes" / "vestal" / "vestal_A" / "anim"
            skin.mkdir(parents=True)
            (skin / "vestal.png").write_bytes(b"texture")
            imported = import_skin_source(source, root)
            destination = Path(imported["recognition"]["library_path"])
            destination.rename(root / "outside-library")
            try:
                destination.symlink_to(root / "outside-library", target_is_directory=True)
            except (OSError, NotImplementedError):
                self.skipTest("当前文件系统不支持符号链接")
            with self.assertRaisesRegex(SkinManagerError, "符号链接"):
                remove_imported_skin(imported["recognition"]["source_id"], root)

    def test_rename_imported_source_keeps_id_path_and_other_project_fields(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "downloaded"
            skin = source / "heroes" / "vestal" / "vestal_A" / "anim"
            skin.mkdir(parents=True)
            (skin / "vestal.png").write_bytes(b"texture")
            imported = import_skin_source(source, root)
            source_id = imported["recognition"]["source_id"]
            destination = Path(imported["recognition"]["library_path"])
            project = destination / "project.xml"
            original = project.read_text(encoding="utf-8")
            project.write_text(original.replace("<Language>english</Language>", "<Language>schinese</Language>"), encoding="utf-8")
            renamed = rename_imported_skin(source_id, "我的圣女皮肤", root)
            self.assertTrue(renamed["renamed"])
            self.assertEqual(source_id, renamed["source_id"])
            self.assertEqual(str(destination), renamed["catalog"]["sources"][0]["path"])
            project_text = project.read_text(encoding="utf-8")
            self.assertIn("<Title>我的圣女皮肤</Title>", project_text)
            self.assertIn("<Language>schinese</Language>", project_text)
            with self.assertRaisesRegex(SkinManagerError, "名称不能为空"):
                rename_imported_skin(source_id, "\n", root)
            with self.assertRaisesRegex(SkinManagerError, "控制字符"):
                rename_imported_skin(source_id, "bad\x00name", root)

    def test_config_updates_keep_unknown_future_fields(self):
        config = {
            "schema_version": 1,
            "selections": {"crusader": ["old"]},
            "active_packs": {},
            "base_mods": ["ui", "speed"],
        }
        updated = with_config_updates(config, active_packs={"crusader": "pack"})
        self.assertEqual(["ui", "speed"], updated["base_mods"])
        self.assertEqual({"crusader": ["old"]}, updated["selections"])

    def test_dlc_content_migrates_classifies_and_defaults_selected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            workshop, mods = self.roots(root)
            dlc = root / "_osx/Darkest.app/Contents/Resources/data/dlc"
            monster = dlc / "monster pack"
            (monster / "monsters").mkdir(parents=True)
            (monster / "monsters/giant.png").write_bytes(b"monster")
            (monster / "preview_icon.png").write_bytes(b"preview")
            town = dlc / "npc nude"
            (town / "campaign/town").mkdir(parents=True)
            (town / "campaign/town/building.png").write_bytes(b"town")
            audio = dlc / "Dan - Custom Sounds"
            (audio / "audio").mkdir(parents=True)
            (audio / "audio/load_order.campaign.json").write_text("{}", encoding="utf-8")
            tutorial = dlc / "NSFW Tutorials"
            (tutorial / "shared/tutorial_popup").mkdir(parents=True)
            (tutorial / "shared/tutorial_popup/town_activity.png").write_bytes(b"ui")
            official = dlc / "580100_crimson_court"
            (official / "official.txt").mkdir(parents=True)
            baseline = dlc / "A (1)"
            (baseline / "base.txt").mkdir(parents=True)
            generated = dlc / "skin_manager_generated"
            generated.mkdir(parents=True)
            result = migrate_dlc_content(root)
            self.assertEqual(4, len(result["migrated"]))
            self.assertTrue((root / "skin_manager/content_library/monster pack").is_dir())
            self.assertTrue(official.is_dir())
            self.assertTrue(baseline.is_dir())
            records = scan_content_library(root / "skin_manager/content_library", {item["source_id"]: True for item in result["migrated"]})
            by_name = {item["name"]: item for item in records}
            self.assertEqual("monster_skin", by_name["monster pack"]["category"])
            self.assertEqual("town_building", by_name["npc nude"]["category"])
            self.assertEqual("audio", by_name["Dan - Custom Sounds"]["category"])
            self.assertEqual("ui", by_name["NSFW Tutorials"]["category"])
            self.assertTrue(by_name["monster pack"]["selected"])
            self.assertEqual((root / "skin_manager/content_library/monster pack/preview_icon.png").resolve(), content_preview_path("content:monster pack", root))

    def test_dlc_migration_protects_fires_edge_and_shieldbreaker_official_folders(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dlc = root / "_osx/Darkest.app/Contents/Resources/data/dlc"
            user_pack = dlc / "user content"
            (user_pack / "monsters").mkdir(parents=True)
            (user_pack / "monsters/one.png").write_bytes(b"user")

            # Numeric prefixes are the canonical Steam folder names.
            fires_edge = dlc / "4964110_fires_edge"
            shieldbreaker = dlc / "702540_shieldbreaker"
            fires_edge.mkdir()
            shieldbreaker.mkdir()
            virtual_features = [
                dlc / "4964110_feature_duelist",
                dlc / "4964110_feature_runaway",
                dlc / "4964110_feature_fires_edge",
            ]
            for feature in virtual_features:
                feature.mkdir()

            # The other two forms exercise the independent protection paths:
            # PublishedFileId survives a renamed folder, while a bare known
            # name token remains protected even without project.xml.
            published = dlc / "renamed-fire-edge"
            published.mkdir()
            (published / "project.xml").write_text(
                "<project><Title>Fire's Edge</Title><PublishedFileId>4964110</PublishedFileId></project>",
                encoding="utf-8",
            )
            token = dlc / "shieldbreaker"
            token.mkdir()

            result = migrate_dlc_content(root)

            self.assertEqual(["content:user content"], [item["source_id"] for item in result["migrated"]])
            for protected in (fires_edge, shieldbreaker, *virtual_features, published, token):
                self.assertTrue(protected.is_dir())
                self.assertFalse((root / "skin_manager/content_library" / protected.name).exists())

    def test_content_library_scan_skips_protected_official_dlc_copies(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            content_root = root / "skin_manager/content_library"
            for name in (
                "4964110_fires_edge",
                "4964110_feature_duelist",
                "4964110_feature_runaway",
                "702540_shieldbreaker",
            ):
                source = content_root / name / "monsters"
                source.mkdir(parents=True)
                (source / "should-not-build.png").write_bytes(b"official")
            user_source = content_root / "user-pack" / "monsters"
            user_source.mkdir(parents=True)
            (user_source / "keep.png").write_bytes(b"user")

            records = scan_content_library(content_root)

            self.assertEqual(["user-pack"], [record["name"] for record in records])

    def test_content_build_merges_later_source_and_records_collision(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            workshop, mods = self.roots(root)
            content_root = root / "skin_manager/content_library"
            first = content_root / "a"
            second = content_root / "b"
            (first / "panels").mkdir(parents=True)
            (second / "panels").mkdir(parents=True)
            (first / "panels/shared.txt").write_text("first", encoding="utf-8")
            (first / "panels/equal.txt").write_text("same", encoding="utf-8")
            (second / "panels/shared.txt").write_text("second", encoding="utf-8")
            (second / "panels/equal.txt").write_text("same", encoding="utf-8")
            catalog = scan_catalog(workshop, [mods], root)
            manifest = build_mod(catalog, {}, root / "generated")
            self.assertEqual("second", (root / "generated/panels/shared.txt").read_text(encoding="utf-8"))
            self.assertEqual("same", (root / "generated/panels/equal.txt").read_text(encoding="utf-8"))
            self.assertEqual(1, len(manifest["content_overrides"]))
            self.assertEqual(1, len(manifest["content_deduplicated"]))
            self.assertEqual(["content:a", "content:b"], [item["id"] for item in manifest["content_sources"]])

    def test_content_build_only_emits_game_data_roots(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "skin_manager/content_library/mixed"
            (source / "monsters/valid").mkdir(parents=True)
            (source / "monsters/valid/runtime.png").write_bytes(b"runtime")
            (source / "occultist_A/anim").mkdir(parents=True)
            (source / "occultist_A/anim/unused.png").write_bytes(b"wrong-level")
            (source / "tests").mkdir()
            (source / "tests/fixture.png").write_bytes(b"fixture")
            (source / "readme.txt").write_text("instructions", encoding="utf-8")
            (source / "collection preview.png").write_bytes(b"preview")
            catalog = {
                "schema_version": 1,
                "game_root": str(root),
                "content_library_root": str(source.parent),
                "content_sources": [
                    {
                        "id": "content:mixed",
                        "kind": "content",
                        "path": str(source),
                        "selected": True,
                    }
                ],
                "sources": [],
                "packs": [],
                "warnings": [],
            }
            output = root / "generated"
            build_mod(
                catalog,
                {},
                output,
                content_selections={"content:mixed": True},
                base_mods=[],
            )
            self.assertTrue((output / "monsters/valid/runtime.png").is_file())
            self.assertFalse((output / "occultist_A").exists())
            self.assertFalse((output / "tests").exists())
            self.assertFalse((output / "readme.txt").exists())
            self.assertFalse((output / "collection preview.png").exists())

    def test_content_mutations_keep_id_and_move_to_trash(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            content = root / "skin_manager/content_library/rooms"
            (content / "dungeons").mkdir(parents=True)
            (content / "dungeons/room.png").write_bytes(b"room")
            (content / "project.xml").write_text("<project><Title>Rooms</Title><Language>english</Language></project>", encoding="utf-8")
            catalog = scan_content_library(root / "skin_manager/content_library")
            manager = root / "skin_manager"
            manager.mkdir(exist_ok=True)
            (manager / "catalog.json").write_text(json.dumps({"schema_version": 1, "game_root": str(root), "content_library_root": str(root / "skin_manager/content_library"), "sources": [], "packs": [], "warnings": [], "content_sources": catalog}), encoding="utf-8")
            (manager / "config.json").write_text(json.dumps({"schema_version": 1, "selections": {}, "active_packs": {}, "content_selections": {"content:rooms": True}, "future": 7}), encoding="utf-8")
            toggled = toggle_content_source("content:rooms", False, root)
            self.assertFalse(toggled["selected"])
            renamed = rename_content_source("content:rooms", "Town Rooms", root)
            self.assertTrue(renamed["renamed"])
            removed = remove_content_source("content:rooms", root)
            self.assertTrue(removed["removed"])
            self.assertTrue(Path(removed["recovery_path"]).is_dir())
            saved = json.loads((manager / "config.json").read_text(encoding="utf-8"))
            self.assertNotIn("content:rooms", saved["content_selections"])
            self.assertEqual(7, saved["future"])

    def test_content_variant_metadata_is_preserved_and_toggle_is_mutually_exclusive(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)

            def make_variant(name: str, label: str) -> Path:
                source = root / name
                (source / "monsters").mkdir(parents=True)
                (source / "monsters" / f"{name}.png").write_bytes(name.encode())
                (source / ".skin_manager.json").write_text(
                    json.dumps({"variant_group": "monster-pack", "variant_label": label, "variant_order": 0 if label == "NSFW" else 1}),
                    encoding="utf-8",
                )
                return source

            nsfw = import_content_source(make_variant("monster-nsfw", "NSFW"), root)
            sfw = import_content_source(make_variant("monster-sfw", "SFW"), root)
            sfw_id = sfw["recognition"]["source_id"]
            nsfw_id = nsfw["recognition"]["source_id"]
            library_sfw = Path(sfw["recognition"]["library_path"])
            self.assertEqual("monster-pack", sfw["source"]["variant_group"])
            self.assertEqual("SFW", sfw["source"]["variant_label"])
            self.assertTrue((library_sfw / ".skin_manager.json").is_file())

            toggled = toggle_content_source(sfw_id, True, root)
            self.assertTrue(toggled["selected"])
            saved = json.loads((root / "skin_manager/config.json").read_text(encoding="utf-8"))
            self.assertTrue(saved["content_selections"][sfw_id])
            self.assertFalse(saved["content_selections"][nsfw_id])
            with self.assertRaisesRegex(SkinManagerError, "唯一选中的版本"):
                toggle_content_source(sfw_id, False, root)

    def test_direct_dlc_target_is_allowlisted_and_copies_monsters_without_hashing(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dlc = root / "_osx/Darkest.app/Contents/Resources/data/dlc"
            target = dlc / "580100_crimson_court/features/crimson_court/monsters"
            target.mkdir(parents=True)
            stable = root / "skin_manager/backups/direct_dlc_monsters_before_CC_COM_20260904/580100_crimson_court/features/crimson_court/monsters"
            stable.mkdir(parents=True)
            (stable / "vanilla.png").write_bytes(b"vanilla")
            source = root / "cc-sfw"
            (source / "monsters").mkdir(parents=True)
            (source / "monsters" / "cc.png").write_bytes(b"new")
            (source / ".skin_manager.json").write_text(
                json.dumps({
                    "variant_group": "cc-monsters",
                    "variant_label": "SFW",
                    "direct_dlc_target": "580100_crimson_court/features/crimson_court/monsters",
                }),
                encoding="utf-8",
            )
            imported = import_content_source(source, root)
            result = apply_direct_dlc_content(imported["recognition"]["source_id"], root)
            self.assertEqual(1, result["copied_files"])
            self.assertEqual(b"new", (target / "cc.png").read_bytes())
            manifest = build_mod(
                imported["catalog"],
                {},
                root / "generated",
                content_selections={imported["recognition"]["source_id"]: True},
            )
            self.assertNotIn(imported["recognition"]["source_id"], {item["id"] for item in manifest["content_sources"]})
            self.assertEqual(
                [imported["recognition"]["source_id"]],
                [item["id"] for item in manifest["content_direct_dlc_sources"]],
            )
            self.assertFalse((root / "generated/monsters/cc.png").exists())

            invalid_source = root / "invalid-target"
            (invalid_source / "monsters").mkdir(parents=True)
            (invalid_source / "monsters" / "bad.png").write_bytes(b"bad")
            (invalid_source / ".skin_manager.json").write_text(
                json.dumps({"direct_dlc_target": "../../outside"}), encoding="utf-8"
            )
            invalid = import_content_source(invalid_source, root)
            with self.assertRaisesRegex(SkinManagerError, "允许列表"):
                apply_direct_dlc_content(invalid["recognition"]["source_id"], root)

    def test_direct_dlc_requires_fixed_original_backup_without_promoting_target(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "_osx/Darkest.app/Contents/Resources/data/dlc/580100_crimson_court/features/crimson_court/monsters"
            target.mkdir(parents=True)
            (target / "already-modified.png").write_bytes(b"modified")

            source = root / "cc-sfw"
            (source / "monsters").mkdir(parents=True)
            (source / "monsters" / "new.png").write_bytes(b"new")
            (source / ".skin_manager.json").write_text(
                json.dumps({
                    "variant_group": "cc-monsters",
                    "variant_label": "SFW",
                    "direct_dlc_target": "580100_crimson_court/features/crimson_court/monsters",
                }),
                encoding="utf-8",
            )
            imported = import_content_source(source, root)

            with self.assertRaisesRegex(SkinManagerError, "固定原版备份"):
                apply_direct_dlc_content(imported["recognition"]["source_id"], root)

            self.assertEqual(b"modified", (target / "already-modified.png").read_bytes())
            self.assertFalse((target / "new.png").exists())
            self.assertFalse(
                (root / "skin_manager/backups/direct_dlc_monsters_before_CC_COM_20260904").exists()
            )

    def test_direct_dlc_failure_restores_current_target_and_keeps_fixed_backup(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "_osx/Darkest.app/Contents/Resources/data/dlc/580100_crimson_court/features/crimson_court/monsters"
            target.mkdir(parents=True)
            (target / "old-variant.png").write_bytes(b"old")
            stable = root / "skin_manager/backups/direct_dlc_monsters_before_CC_COM_20260904/580100_crimson_court/features/crimson_court/monsters"
            stable.mkdir(parents=True)
            (stable / "vanilla.png").write_bytes(b"vanilla")

            source = root / "cc-sfw"
            (source / "monsters").mkdir(parents=True)
            (source / "monsters" / "new-variant.png").write_bytes(b"new")
            (source / ".skin_manager.json").write_text(
                json.dumps({
                    "variant_group": "cc-monsters",
                    "variant_label": "SFW",
                    "direct_dlc_target": "580100_crimson_court/features/crimson_court/monsters",
                }),
                encoding="utf-8",
            )
            imported = import_content_source(source, root)

            with patch(
                "skin_manager.skin_manager._copy_direct_dlc_tree",
                side_effect=SkinManagerError("simulated copy failure"),
            ):
                with self.assertRaisesRegex(SkinManagerError, "simulated copy failure"):
                    apply_direct_dlc_content(imported["recognition"]["source_id"], root)

            self.assertEqual(b"old", (target / "old-variant.png").read_bytes())
            self.assertFalse((target / "vanilla.png").exists())
            self.assertFalse((target / "new-variant.png").exists())
            self.assertEqual(b"vanilla", (stable / "vanilla.png").read_bytes())

    def test_direct_dlc_switch_replaces_previous_variant_from_stable_backup(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "_osx/Darkest.app/Contents/Resources/data/dlc/580100_crimson_court/features/crimson_court/monsters"
            target.mkdir(parents=True)
            (target / "old-variant.png").write_bytes(b"old")
            stable = root / "skin_manager/backups/direct_dlc_monsters_before_CC_COM_20260904/580100_crimson_court/features/crimson_court/monsters"
            stable.mkdir(parents=True)
            (stable / "vanilla.png").write_bytes(b"vanilla")

            source = root / "cc-sfw"
            (source / "monsters").mkdir(parents=True)
            (source / "monsters" / "new-variant.png").write_bytes(b"new")
            (source / ".skin_manager.json").write_text(
                json.dumps({
                    "variant_group": "cc-monsters",
                    "variant_label": "SFW",
                    "direct_dlc_target": "580100_crimson_court/features/crimson_court/monsters",
                }),
                encoding="utf-8",
            )
            imported = import_content_source(source, root)
            result = apply_direct_dlc_content(imported["recognition"]["source_id"], root)

            self.assertTrue(result["replaced_target"])
            self.assertEqual(b"vanilla", (target / "vanilla.png").read_bytes())
            self.assertEqual(b"new", (target / "new-variant.png").read_bytes())
            self.assertFalse((target / "old-variant.png").exists())

    def test_content_migration_rejects_symlink_library_root(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dlc = root / "_osx/Darkest.app/Contents/Resources/data/dlc"
            source = dlc / "monster pack"
            (source / "monsters").mkdir(parents=True)
            (source / "monsters/one.png").write_bytes(b"monster")
            manager = root / "skin_manager"
            manager.mkdir()
            external = root / "external-content"
            external.mkdir()
            (manager / "content_library").symlink_to(external, target_is_directory=True)
            with self.assertRaisesRegex(SkinManagerError, "content_library.*符号链接"):
                migrate_dlc_content(root)
            self.assertTrue(source.is_dir())
            self.assertEqual([], list(external.iterdir()))

    def test_content_migration_preserves_corrupt_config_before_moving(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "_osx/Darkest.app/Contents/Resources/data/dlc/ui pack"
            (source / "panels").mkdir(parents=True)
            (source / "panels/one.png").write_bytes(b"ui")
            manager = root / "skin_manager"
            manager.mkdir()
            config_path = manager / "config.json"
            corrupt = b"{this is not valid json"
            config_path.write_bytes(corrupt)
            with self.assertRaises(CatalogError):
                migrate_dlc_content(root)
            self.assertEqual(corrupt, config_path.read_bytes())
            self.assertTrue(source.is_dir())


if __name__ == "__main__":
    unittest.main()
