import os
import errno
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from skin_manager import deployment, deduplication
from skin_manager import skin_manager as core
from skin_manager.web_gui import SkinManagerService


class DeploymentTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name).resolve()
        self.manager = self.root / "skin_manager"
        self.manager.mkdir()
        self.source = self.root / "mods/pack/heroes/flagellant"
        self.source.mkdir(parents=True)
        (self.source / "flagellant_A/anim").mkdir(parents=True)
        (self.source / "flagellant_A/anim/skin.png").write_bytes(b"selected")
        (self.root / "mods/pack/project.xml").write_text(core._project_xml_for_title("Test Pack"))
        self.target = self.root / "_osx/Darkest.app/Contents/Resources/data/dlc" / core.FLAGELLANT_DIRECT_DLC_TARGET
        self.target.mkdir(parents=True)
        (self.target / "base.txt").write_bytes(b"original")
        baseline = self.manager / "backups/dlc/flagellant_original"
        shutil.copytree(self.target, baseline)
        (self.target / "leftover.png").write_bytes(b"old pack")
        self.config = {"schema_version": 1, "active_packs": {"flagellant": "mods:pack:flagellant"},
                       "selections": {}, "content_selections": {}, "base_mods": [], "future_field": {"keep": True}}
        core.write_json_atomic(self.manager / "config.json", self.config)
        core.scan_and_write(core.detect_layout(self.root), self.manager / "catalog.json")
        self.output = core.default_output_path(core.detect_layout(self.root))
        self.output.mkdir()
        (self.output / "old.png").write_bytes(b"previous build")

    def tearDown(self):
        self.temporary.cleanup()

    def _install_official_default(self):
        baseline = self.manager / "backups" / core.OFFICIAL_DLC_BASELINE_ROOT
        for relative in [*core.DIRECT_DLC_HERO_TARGETS.values(), *core.DIRECT_DLC_TARGETS]:
            target = baseline / "dlc" / relative
            target.mkdir(parents=True, exist_ok=True)
            (target / "base.txt").write_bytes(b"updated official")
        core.write_json_atomic(baseline / "baseline.json", {"schema_version": 1, "version": "new"})
        return baseline

    def test_prepare_then_apply_restores_baseline_and_selection(self):
        plan = deployment.prepare(self.root)
        entry = next(item for item in plan["entries"] if item["key"] == "flagellant")
        self.assertIn("leftover.png", entry["differences"]["removed"])
        self.assertTrue((self.target / "leftover.png").exists())
        config_before = (self.manager / "config.json").read_bytes()
        deployment.apply(self.root, plan["id"])
        self.assertFalse((self.target / "leftover.png").exists())
        self.assertEqual((self.target / "base.txt").read_bytes(), b"original")
        self.assertEqual((self.target / "flagellant_A/anim/skin.png").read_bytes(), b"selected")
        self.assertEqual((self.manager / "config.json").read_bytes(), config_before)
        self.assertTrue((self.output / "manifest.json").exists())
        self.assertFalse((self.manager / "operations" / plan["id"] / "previous").exists())

    def test_unselected_hero_restores_original(self):
        self.config["active_packs"] = {}
        core.write_json_atomic(self.manager / "config.json", self.config)
        plan = deployment.prepare(self.root)
        deployment.apply(self.root, plan["id"])
        self.assertEqual(list(path.name for path in self.target.iterdir()), ["base.txt"])

    def test_missing_baseline_fails_without_promoting_current_material(self):
        shutil.rmtree(self.manager / "backups/dlc/flagellant_original")
        with self.assertRaisesRegex(core.SkinManagerError, "原版备份"):
            deployment.prepare(self.root)
        self.assertTrue((self.target / "leftover.png").exists())
        journals = list((self.manager / "operations").glob("*/journal.json"))
        self.assertEqual(len(journals), 1)
        self.assertEqual(core.load_json(journals[0])["status"], "prepare_failed")
        self.assertFalse((journals[0].parent / "prepared").exists())

    def test_changed_config_or_target_rejects_stale_preview(self):
        plan = deployment.prepare(self.root)
        self.config["future_field"] = 2
        core.write_json_atomic(self.manager / "config.json", self.config)
        with self.assertRaisesRegex(core.SkinManagerError, "选择或恢复文件已变化"):
            deployment.apply(self.root, plan["id"])
        deployment.discard(self.root, plan["id"])
        plan = deployment.prepare(self.root)
        (self.target / "new.png").write_bytes(b"external change")
        with self.assertRaisesRegex(core.SkinManagerError, "游戏文件已变化"):
            deployment.apply(self.root, plan["id"])

    def test_failure_in_later_target_rolls_back_earlier_targets(self):
        plan = deployment.prepare(self.root)
        original_replace = os.replace

        def fail_generated(source, destination):
            if Path(destination) == self.output and Path(source).parent.name == "prepared":
                raise OSError("simulated failure")
            return original_replace(source, destination)

        with patch.object(deployment.os, "replace", side_effect=fail_generated):
            with self.assertRaisesRegex(OSError, "simulated"):
                deployment.apply(self.root, plan["id"])
        self.assertTrue((self.target / "leftover.png").exists())
        self.assertFalse((self.target / "flagellant_A").exists())
        self.assertEqual((self.output / "old.png").read_bytes(), b"previous build")
        self.assertFalse(deployment.pending_operations(self.root))

    def test_interruption_between_renames_can_be_recovered(self):
        plan = deployment.prepare(self.root)
        original_replace = os.replace

        def interrupt_install(source, destination):
            if Path(destination) == self.target and Path(source).parent.name == "prepared":
                raise KeyboardInterrupt()
            return original_replace(source, destination)

        with patch.object(deployment.os, "replace", side_effect=interrupt_install):
            with self.assertRaises(KeyboardInterrupt):
                deployment.apply(self.root, plan["id"])
        self.assertEqual(deployment.pending_operations(self.root), [plan["id"]])
        deployment.recover(self.root, plan["id"])
        self.assertTrue((self.target / "leftover.png").exists())
        self.assertTrue((self.output / "old.png").exists())

    def test_symlink_target_and_forged_journal_are_rejected(self):
        plan = deployment.prepare(self.root)
        path = self.manager / "operations" / plan["id"] / "journal.json"
        journal = core.load_json(path)
        journal["entries"][0]["target"] = str(self.root / "outside")
        core.write_json_atomic(path, journal)
        with self.assertRaisesRegex(core.SkinManagerError, "目标无效"):
            deployment.apply(self.root, plan["id"])
        deployment.discard(self.root, plan["id"])
        self.target.rename(self.target.with_name("saved"))
        self.target.symlink_to(self.target.with_name("saved"), target_is_directory=True)
        with self.assertRaises(core.SkinManagerError):
            deployment.prepare(self.root)

    def test_deferred_web_selection_and_game_running_guard(self):
        service = SkinManagerService(self.root)
        before = (self.target / "leftover.png").read_bytes()
        service.deactivate("flagellant", apply_immediately=False)
        service.activate("flagellant", "mods:pack:flagellant", apply_immediately=False)
        self.assertEqual((self.target / "leftover.png").read_bytes(), before)
        with patch.object(service, "game_is_running", return_value=True):
            with self.assertRaisesRegex(core.SkinManagerError, "退出游戏"):
                service.prepare_deployment()

    def test_generated_output_symlink_is_rejected(self):
        saved = self.output.with_name("saved-output")
        self.output.rename(saved)
        self.output.symlink_to(saved, target_is_directory=True)
        with self.assertRaises(core.SkinManagerError):
            deployment.prepare(self.root)

    @patch.object(SkinManagerService, "game_is_running", return_value=False)
    def test_legacy_hero_switch_cleans_stale_files_and_config_failure_rolls_back(self, _game_running):
        service = SkinManagerService(self.root)
        with patch("skin_manager.web_gui.write_json_atomic", side_effect=OSError("config failed")):
            with self.assertRaisesRegex(OSError, "config failed"):
                service.activate("flagellant", "mods:pack:flagellant")
        self.assertTrue((self.target / "leftover.png").exists())
        self.assertFalse((self.target / "target").exists())
        service.activate("flagellant", "mods:pack:flagellant")
        self.assertFalse((self.target / "leftover.png").exists())

    def test_duplicate_matching_compares_bytes_and_keeps_active_sources(self):
        local = self.manager / "library/copy"
        shutil.copytree(self.root / "mods/pack", local)
        catalog = core.scan_and_write(core.detect_layout(self.root), self.manager / "catalog.json")
        groups = deduplication.duplicate_groups(catalog)
        self.assertEqual(groups, [["library:copy", "mods:pack"]])
        aliases = deduplication.duplicate_aliases(groups, self.config)
        self.assertEqual(aliases, {"library:copy": "mods:pack"})
        (local / "heroes/flagellant/flagellant_A/anim/skin.png").write_bytes(b"differnt")
        self.assertEqual(deduplication.duplicate_groups(catalog), [])

    def test_equal_assets_with_different_variant_metadata_stay_separate(self):
        records = []
        for name in ("SFW", "NSFW"):
            directory = self.manager / "content_library" / name
            (directory / "monsters/demo").mkdir(parents=True)
            (directory / "monsters/demo/skin.png").write_bytes(b"same image")
            core.write_json_atomic(directory / ".skin_manager.json",
                                   {"variant_group": "test", "variant_label": name})
            records.append({"id": "content:" + name, "kind": "content", "path": str(directory)})
        self.assertEqual(deduplication.duplicate_groups({"content_sources": records}), [])

    def test_modified_prepared_files_are_rejected(self):
        plan = deployment.prepare(self.root)
        stage = self.manager / "operations" / plan["id"] / "prepared/0"
        (stage / "unexpected.png").write_bytes(b"unexpected")
        with self.assertRaisesRegex(core.SkinManagerError, "待应用文件已变化"):
            deployment.apply(self.root, plan["id"])

    def test_transient_prepared_metadata_change_rebuilds_from_source_once(self):
        compare = deployment._compare_states
        injected = False

        def change_once(before, after):
            nonlocal injected
            result = compare(before, after)
            if not injected:
                asset = after["flagellant_A/anim/skin.png"][0]
                status = asset.stat()
                os.utime(asset, ns=(status.st_atime_ns, status.st_mtime_ns + 10**9))
                injected = True
            return result

        with patch.object(deployment, "_compare_states", side_effect=change_once):
            plan = deployment.prepare(self.root)
        self.assertTrue(plan["prepare_rebuilt_once"])
        logs = [core.load_json(p) for p in (self.manager / "operations").glob("*/journal.json")]
        failure = next(log for log in logs if log["status"] == "prepare_failed")
        details = failure["failure_details"]
        self.assertEqual(details["side"], "prepared")
        self.assertEqual(details["files"][0]["file"], "flagellant_A/anim/skin.png")
        self.assertIn("st_mtime_ns", details["files"][0]["attributes"])
        self.assertEqual((self.output / "old.png").read_bytes(), b"previous build")
        deployment.apply(self.root, plan["id"])
        self.assertEqual((self.target / "flagellant_A/anim/skin.png").read_bytes(), b"selected")

    def test_transient_prepared_content_change_is_discarded_and_rebuilt(self):
        compare = deployment._compare_states
        damaged = []

        def change_once(before, after):
            result = compare(before, after)
            if not damaged:
                asset = after["flagellant_A/anim/skin.png"][0]
                asset.write_bytes(b"unexpected bytes")
                damaged.append(asset)
            return result

        with patch.object(deployment, "_compare_states", side_effect=change_once):
            plan = deployment.prepare(self.root)
        self.assertFalse(damaged[0].exists())
        rebuilt = self.manager / "operations" / plan["id"] / "prepared/0/flagellant_A/anim/skin.png"
        self.assertEqual(rebuilt.read_bytes(), b"selected")
        self.assertEqual((self.source / "flagellant_A/anim/skin.png").read_bytes(), b"selected")
        self.assertTrue((self.target / "leftover.png").exists())

    def test_persistent_prepared_change_stops_after_one_rebuild_with_details(self):
        compare = deployment._compare_states

        def change_every_time(before, after):
            result = compare(before, after)
            after["flagellant_A/anim/skin.png"][0].write_bytes(b"external change")
            return result

        with patch.object(deployment, "_compare_states", side_effect=change_every_time):
            with self.assertRaisesRegex(core.SkinManagerError, "待应用文件发生变化.*flagellant.*skin.png"):
                deployment.prepare(self.root)
        logs = [core.load_json(p) for p in (self.manager / "operations").glob("*/journal.json")]
        self.assertEqual(len(logs), 2)
        self.assertTrue(all(log["status"] == "prepare_failed" for log in logs))
        self.assertTrue(all(log["failure_details"]["changed_file_count"] == 1 for log in logs))
        self.assertEqual((self.output / "old.png").read_bytes(), b"previous build")
        self.assertFalse(deployment.pending_operations(self.root))

    def test_live_change_during_prepare_is_not_retried(self):
        compare = deployment._compare_states

        def change_target(before, after):
            result = compare(before, after)
            (self.target / "base.txt").write_bytes(b"external edit")
            return result

        with patch.object(deployment, "_compare_states", side_effect=change_target):
            with self.assertRaisesRegex(core.SkinManagerError, "游戏文件发生变化.*base.txt"):
                deployment.prepare(self.root)
        logs = [core.load_json(p) for p in (self.manager / "operations").glob("*/journal.json")]
        self.assertEqual(len(logs), 1)
        self.assertEqual(logs[0]["failure_details"]["side"], "target")
        self.assertEqual((self.target / "base.txt").read_bytes(), b"external edit")

    def test_finder_metadata_changes_do_not_invalidate_preview(self):
        plan = deployment.prepare(self.root)
        stage = self.manager / "operations" / plan["id"] / "prepared/0"
        (stage / ".DS_Store").write_bytes(b"Finder opened preview")
        (stage / "flagellant_A/._skin.png").write_bytes(b"AppleDouble")
        (self.target / ".DS_Store").write_bytes(b"Finder opened game folder")
        deployment.apply(self.root, plan["id"])
        self.assertEqual((self.target / "flagellant_A/anim/skin.png").read_bytes(), b"selected")

    def test_comparison_ignores_only_known_finder_files(self):
        current, desired = self.root / "current", self.root / "desired"
        current.mkdir()
        desired.mkdir()
        (current / ".DS_Store").write_bytes(b"old")
        (desired / ".DS_Store").write_bytes(b"new")
        (desired / "._asset.png").write_bytes(b"metadata")
        (desired / ".runtime-config").write_bytes(b"real configuration")
        changes = deployment.compare_trees(current, desired)
        self.assertEqual(changes["added"], [".runtime-config"])
        self.assertEqual(changes["changed"], [])
        self.assertEqual(changes["removed"], [])

    def test_same_size_prepared_edit_with_restored_mtime_is_rejected(self):
        plan = deployment.prepare(self.root)
        asset = self.manager / "operations" / plan["id"] / "prepared/0/flagellant_A/anim/skin.png"
        before = asset.stat()
        asset.write_bytes(b"tampered")
        os.utime(asset, ns=(before.st_atime_ns, before.st_mtime_ns))
        with self.assertRaisesRegex(core.SkinManagerError, "待应用文件已变化"):
            deployment.apply(self.root, plan["id"])

    def test_same_size_live_edit_with_restored_mtime_is_rejected(self):
        plan = deployment.prepare(self.root)
        asset = self.target / "base.txt"
        before = asset.stat()
        asset.write_bytes(b"external")
        os.utime(asset, ns=(before.st_atime_ns, before.st_mtime_ns))
        with self.assertRaisesRegex(core.SkinManagerError, "游戏文件已变化"):
            deployment.apply(self.root, plan["id"])

    def test_metadata_named_symlink_is_still_rejected(self):
        plan = deployment.prepare(self.root)
        stage = self.manager / "operations" / plan["id"] / "prepared/0"
        (stage / ".DS_Store").symlink_to(self.target / "base.txt")
        with self.assertRaisesRegex(core.SkinManagerError, "符号链接"):
            deployment.apply(self.root, plan["id"])

    def test_old_preview_requests_a_fresh_comparison(self):
        plan = deployment.prepare(self.root)
        path = self.manager / "operations" / plan["id"] / "journal.json"
        journal = core.load_json(path)
        del journal["tree_stamp_version"]
        core.write_json_atomic(path, journal)
        with self.assertRaisesRegex(core.SkinManagerError, "比对方式已更新"):
            deployment.apply(self.root, plan["id"])

    def test_discard_retries_finder_race_and_retains_cancelled_journal(self):
        plan = deployment.prepare(self.root)
        path = self.manager / "operations" / plan["id"] / "journal.json"
        original_remove = shutil.rmtree
        attempts = []

        def finder_race(directory, *args, **kwargs):
            directory = Path(directory)
            if directory == path.parent / "prepared":
                attempts.append(directory)
                self.assertEqual(core.load_json(path)["status"], "discarded")
                if len(attempts) == 1:
                    original_remove(directory, *args, **kwargs)
                    directory.mkdir()
                    (directory / ".DS_Store").write_bytes(b"Finder recreated metadata")
                    raise OSError(errno.ENOTEMPTY, "Directory not empty", "prepared")
            return original_remove(directory, *args, **kwargs)

        with patch.object(deployment.shutil, "rmtree", side_effect=finder_race):
            deployment.discard(self.root, plan["id"])
        self.assertEqual(len(attempts), 2)
        self.assertEqual(core.load_json(path)["cleanup_pending"], [])
        self.assertTrue(path.is_file())
        self.assertTrue((self.target / "leftover.png").exists())
        self.assertNotEqual(deployment.prepare(self.root)["id"], plan["id"])

    def test_persistent_cleanup_failure_does_not_block_new_preview(self):
        plan = deployment.prepare(self.root)
        path = self.manager / "operations" / plan["id"] / "journal.json"
        with patch.object(deployment.shutil, "rmtree", side_effect=OSError(errno.ENOTEMPTY, "Finder race", "prepared")) as remove:
            deployment.discard(self.root, plan["id"])
            self.assertEqual(remove.call_count, 3)
        journal = core.load_json(path)
        self.assertEqual(journal["status"], "discarded")
        self.assertEqual(journal["cleanup_pending"], ["prepared"])
        self.assertNotEqual(deployment.prepare(self.root)["id"], plan["id"])
        self.assertTrue((self.target / "leftover.png").exists())

    def test_cleanup_failure_does_not_mask_preparation_error(self):
        with patch.object(core, "build_mod", side_effect=core.SkinManagerError("actual build failure")):
            with patch.object(deployment.shutil, "rmtree", side_effect=OSError(errno.ENOTEMPTY, "Finder race", "prepared")):
                with self.assertRaisesRegex(core.SkinManagerError, "actual build failure"):
                    deployment.prepare(self.root)
        path = next((self.manager / "operations").glob("*/journal.json"))
        journal = core.load_json(path)
        self.assertEqual(journal["status"], "prepare_failed")
        self.assertEqual(journal["error"], "actual build failure")
        self.assertEqual(journal["cleanup_pending"], ["prepared"])
        self.assertTrue((self.target / "leftover.png").exists())

    def test_cleanup_failure_after_commit_keeps_applied_result(self):
        plan = deployment.prepare(self.root)
        original_remove = shutil.rmtree

        def finder_race(directory, *args, **kwargs):
            if Path(directory).name == "prepared":
                raise OSError(errno.ENOTEMPTY, "Finder race", "prepared")
            return original_remove(directory, *args, **kwargs)

        with patch.object(deployment.shutil, "rmtree", side_effect=finder_race):
            journal = deployment.apply(self.root, plan["id"])
        self.assertEqual(journal["status"], "applied")
        self.assertEqual(journal["cleanup_pending"], ["prepared"])
        self.assertEqual((self.target / "flagellant_A/anim/skin.png").read_bytes(), b"selected")
        self.assertEqual(deployment.pending_operations(self.root), [])

    def test_cleanup_never_follows_a_symlink(self):
        operation = self.manager / "operations/cleanup-test"
        operation.mkdir(parents=True)
        (operation / "prepared").symlink_to(self.target, target_is_directory=True)
        self.assertEqual(deployment._cleanup_working_trees(operation), ["prepared"])
        self.assertTrue((self.target / "leftover.png").exists())

    def test_cli_build_passes_saved_content_selections(self):
        self.config["content_selections"] = {"content:chosen": True, "content:disabled": False}
        core.write_json_atomic(self.manager / "config.json", self.config)
        with patch.object(core, "build_mod", return_value={"mappings": [], "warnings": []}) as build:
            with patch("builtins.print"):
                self.assertEqual(core.main(["--game-root", str(self.root), "build"]), 0)
        self.assertEqual(build.call_args.kwargs["content_selections"], self.config["content_selections"])

    def test_hero_deactivation_uses_official_default(self):
        baseline = self._install_official_default()
        result = core.restore_direct_hero_original(self.root, "flagellant")
        self.assertEqual((self.target / "base.txt").read_bytes(), b"updated official")
        self.assertTrue(result["backup_path"].startswith(str(baseline)))
        self.assertEqual((self.manager / "backups/dlc/flagellant_original/base.txt").read_bytes(), b"original")
        core._cleanup_direct_dlc_rollback(result)

    def test_prepared_deployment_uses_official_default(self):
        self._install_official_default()
        plan = deployment.prepare(self.root)
        entry = next(item for item in plan["entries"] if item["key"] == "flagellant")
        staged = self.manager / "operations" / plan["id"] / "prepared" / entry["prepared"]
        self.assertEqual((staged / "base.txt").read_bytes(), b"updated official")
        self.assertEqual((staged / "flagellant_A/anim/skin.png").read_bytes(), b"selected")

    def test_missing_default_target_fails_without_using_legacy_backup(self):
        baseline = self._install_official_default()
        shutil.rmtree(baseline / "dlc" / core.FLAGELLANT_DIRECT_DLC_TARGET)
        with self.assertRaisesRegex(core.SkinManagerError, "缺少恢复文件"):
            core._direct_hero_original_backup(self.root, "flagellant")
        self.assertTrue((self.target / "leftover.png").exists())

    def test_default_symlink_is_rejected(self):
        baseline = self._install_official_default()
        directory = baseline / "dlc" / core.FLAGELLANT_DIRECT_DLC_TARGET
        saved = directory.with_name("saved")
        directory.rename(saved)
        directory.symlink_to(saved, target_is_directory=True)
        with self.assertRaisesRegex(core.SkinManagerError, "符号链接"):
            core._direct_hero_original_backup(self.root, "flagellant")

    def test_baseline_update_invalidates_old_preview(self):
        plan = deployment.prepare(self.root)
        self._install_official_default()
        with self.assertRaisesRegex(core.SkinManagerError, "选择或恢复文件已变化"):
            deployment.apply(self.root, plan["id"])

    def test_monster_direct_install_uses_official_default(self):
        baseline = self._install_official_default()
        relative = "580100_crimson_court/features/crimson_court/monsters"
        target = core.detect_layout(self.root).dlc_root / relative
        target.mkdir(parents=True)
        (target / "old.png").write_bytes(b"old")
        source = self.root / "cc-source"
        (source / "monsters").mkdir(parents=True)
        (source / "monsters/mod.png").write_bytes(b"selected")
        core.write_json_atomic(source / ".skin_manager.json", {"direct_dlc_target": relative})
        imported = core.import_content_source(source, self.root)
        result = core.apply_direct_dlc_content(imported["recognition"]["source_id"], self.root)
        self.assertEqual((target / "base.txt").read_bytes(), b"updated official")
        self.assertEqual((target / "mod.png").read_bytes(), b"selected")
        self.assertFalse((target / "old.png").exists())
        self.assertEqual(Path(result["backup_path"]), baseline / "dlc" / relative)
        core._cleanup_direct_dlc_rollback(result)


if __name__ == "__main__":
    unittest.main()
