import json
import http.client
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from skin_manager import SkinManagerError, build_mod, import_content_source
from skin_manager.web_gui import SkinManagerHTTPServer, SkinManagerService


class WebGuiServiceTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        manager = self.root / "skin_manager"
        manager.mkdir()
        source = self.root / "source_mod"
        hero_dir = source / "heroes" / "crusader"
        slot = hero_dir / "crusader_A"
        slot.mkdir(parents=True)
        (slot / "crusader_portrait_roster.png").write_bytes(b"not-a-real-png")
        pack = {
            "id": "local:demo:crusader",
            "hero": "crusader",
            "source_id": "local:demo",
            "source_name": "Demo Pack",
            "source_mod": str(source),
            "path": str(hero_dir),
            "original_slots": ["A"],
            "warnings": [],
        }
        catalog = {
            "schema_version": 1,
            "sources": [{"id": "local:demo", "name": "Demo Pack", "path": str(source)}],
            "packs": [pack],
            "skin_count": 1,
            "warnings": [],
        }
        (manager / "catalog.json").write_text(json.dumps(catalog), encoding="utf-8")
        (manager / "config.json").write_text(
            json.dumps({"schema_version": 1, "selections": {}, "active_packs": {}}),
            encoding="utf-8",
        )
        self.service = SkinManagerService(self.root)

    def tearDown(self):
        self.temporary.cleanup()

    def _append_direct_hero_pack(self, hero: str, target_relative: str):
        source = self.root / "mods" / f"{hero}-direct"
        hero_dir = source / "heroes" / hero
        (hero_dir / f"{hero}_A" / "anim").mkdir(parents=True)
        (hero_dir / f"{hero}_A" / "anim" / f"{hero}.png").write_bytes(b"new")
        target = self.root / "_osx/Darkest.app/Contents/Resources/data/dlc" / Path(target_relative)
        (target / f"{hero}_A" / "anim").mkdir(parents=True)
        (target / f"{hero}_A" / "anim" / f"{hero}.png").write_bytes(b"original")

        catalog_path = self.root / "skin_manager" / "catalog.json"
        catalog = json.loads(catalog_path.read_text(encoding="utf-8"))
        pack = {
            "id": f"mods:{hero}-direct:{hero}",
            "hero": hero,
            "source_id": f"mods:{hero}-direct",
            "source_mod": str(source),
            "path": str(hero_dir),
            "original_slots": ["A"],
            "skins": [],
            "warnings": [],
        }
        catalog["packs"].append(pack)
        catalog["sources"].append(
            {
                "id": f"mods:{hero}-direct",
                "kind": "mods",
                "name": f"{hero.title()} Direct",
                "path": str(source),
                "heroes": [],
                "packs": [pack],
                "skins": [],
            }
        )
        catalog_path.write_text(json.dumps(catalog), encoding="utf-8")
        return pack, target, catalog

    def test_last_build_packs_are_independent_of_saved_selection(self):
        manifest = self.service.output_path / "manifest.json"
        self.assertIsNone(self.service.state()["last_build_packs"])
        manifest.parent.mkdir(parents=True, exist_ok=True)
        manifest.write_text('{"active_packs": {}}')
        self.service.activate("crusader", "local:demo:crusader")
        state = self.service.state()
        self.assertTrue(state["packs"]["crusader"][0]["active"])
        self.assertEqual(state["last_build_packs"], {})
        manifest.write_text('{"active_packs": {"crusader": "local:demo:crusader"}}')
        self.assertEqual(self.service.state()["last_build_packs"]["crusader"], "local:demo:crusader")
        manifest.write_text("{")
        self.assertIsNone(self.service.state()["last_build_packs"])

    def test_state_is_ready_for_browser_frontend(self):
        state = self.service.state()
        self.assertEqual(state["stats"]["packs"], 1)
        self.assertEqual(len(state["heroes"]), 20)
        self.assertIn("crusader", [row["hero"] for row in state["heroes"]])
        pack = state["packs"]["crusader"][0]
        self.assertEqual(pack["title"], "Demo Pack")
        self.assertTrue(pack["has_preview"])
        self.assertIn("pack_id=local%3Ademo%3Acrusader", pack["preview_url"])

    def test_activate_and_deactivate_persist(self):
        state = self.service.activate("crusader", "local:demo:crusader")
        crusader = next(row for row in state["heroes"] if row["hero"] == "crusader")
        self.assertEqual(crusader["active_pack_id"], "local:demo:crusader")
        saved = json.loads((self.root / "skin_manager" / "config.json").read_text(encoding="utf-8"))
        self.assertEqual(saved["active_packs"]["crusader"], "local:demo:crusader")
        state = self.service.deactivate("crusader")
        crusader = next(row for row in state["heroes"] if row["hero"] == "crusader")
        self.assertFalse(crusader["active"])

    def test_flagellant_activation_direct_installs_and_deactivation_restores_backup(self):
        source = self.root / "mods" / "flagellant-direct"
        hero_dir = source / "heroes" / "flagellant"
        (hero_dir / "flagellant_A" / "anim").mkdir(parents=True)
        (hero_dir / "flagellant_A" / "anim" / "flagellant.png").write_bytes(b"new")
        target = self.root / "_osx/Darkest.app/Contents/Resources/data/dlc/580100_crimson_court/features/flagellant/heroes/flagellant"
        (target / "flagellant_A" / "anim").mkdir(parents=True)
        (target / "flagellant_A" / "anim" / "flagellant.png").write_bytes(b"original")
        catalog_path = self.root / "skin_manager" / "catalog.json"
        catalog = json.loads(catalog_path.read_text(encoding="utf-8"))
        pack = {
            "id": "mods:flagellant-direct:flagellant",
            "hero": "flagellant",
            "source_id": "mods:flagellant-direct",
            "source_mod": str(source),
            "path": str(hero_dir),
            "original_slots": ["A"],
            "skins": [],
            "warnings": [],
        }
        catalog["packs"].append(pack)
        catalog["sources"].append({"id": "mods:flagellant-direct", "kind": "mods", "name": "Flagellant Direct", "path": str(source), "heroes": [], "packs": [pack], "skins": []})
        catalog_path.write_text(json.dumps(catalog), encoding="utf-8")
        self.service = SkinManagerService(self.root)

        with patch.object(self.service, "game_is_running", return_value=False):
            activated = self.service.activate("flagellant", pack["id"])
            self.assertEqual("new", (target / "flagellant_A/anim/flagellant.png").read_bytes().decode())
            self.assertTrue(Path(activated["direct_dlc"]["backup_path"]).is_dir())
            self.assertTrue(activated["direct_dlc"]["single_slot"])
            manifest = build_mod(catalog, {}, self.root / "generated", active_packs={"flagellant": pack["id"]}, base_mods=[])
            self.assertIn("flagellant", manifest["skipped_direct_dlc_heroes"])
            self.assertFalse((self.root / "generated/heroes/flagellant").exists())
            deactivated = self.service.deactivate("flagellant")
        self.assertEqual("original", (target / "flagellant_A/anim/flagellant.png").read_bytes().decode())
        self.assertNotIn("flagellant", json.loads((self.root / "skin_manager/config.json").read_text())["active_packs"])
        self.assertIn("state", deactivated)

    def test_duelist_activation_direct_installs_and_deactivation_restores_backup(self):
        source = self.root / "mods" / "duelist-direct"
        hero_dir = source / "heroes" / "duelist"
        (hero_dir / "duelist_A" / "anim").mkdir(parents=True)
        (hero_dir / "duelist_A" / "anim" / "duelist.png").write_bytes(b"new")
        target = self.root / "_osx/Darkest.app/Contents/Resources/data/dlc/4964110_fires_edge/features/duelist/heroes/duelist"
        (target / "duelist_A" / "anim").mkdir(parents=True)
        (target / "duelist_A" / "anim" / "duelist.png").write_bytes(b"original")

        catalog_path = self.root / "skin_manager" / "catalog.json"
        catalog = json.loads(catalog_path.read_text(encoding="utf-8"))
        pack = {
            "id": "mods:duelist-direct:duelist",
            "hero": "duelist",
            "source_id": "mods:duelist-direct",
            "source_mod": str(source),
            "path": str(hero_dir),
            "original_slots": ["A"],
            "skins": [],
            "warnings": [],
        }
        catalog["packs"].append(pack)
        catalog["sources"].append(
            {
                "id": "mods:duelist-direct",
                "kind": "mods",
                "name": "Duelist Direct",
                "path": str(source),
                "heroes": [],
                "packs": [pack],
                "skins": [],
            }
        )
        catalog_path.write_text(json.dumps(catalog), encoding="utf-8")
        self.service = SkinManagerService(self.root)

        with patch.object(self.service, "game_is_running", return_value=False):
            activated = self.service.activate("duelist", pack["id"])
            self.assertEqual("new", (target / "duelist_A/anim/duelist.png").read_bytes().decode())
            self.assertEqual("duelist", activated["direct_dlc"]["hero"])
            self.assertTrue(Path(activated["direct_dlc"]["backup_path"]).is_dir())

            manifest = build_mod(
                catalog,
                {},
                self.root / "generated",
                active_packs={"duelist": pack["id"]},
                base_mods=[],
            )
            self.assertIn("duelist", manifest["skipped_direct_dlc_heroes"])
            self.assertFalse((self.root / "generated/heroes/duelist").exists())

            deactivated = self.service.deactivate("duelist")
        self.assertEqual("original", (target / "duelist_A/anim/duelist.png").read_bytes().decode())
        self.assertNotIn("duelist", json.loads((self.root / "skin_manager/config.json").read_text())["active_packs"])
        self.assertIn("state", deactivated)

    def test_shieldbreaker_and_runaway_activation_direct_installs_and_restores_backup(self):
        targets = {
            "shieldbreaker": "702540_shieldbreaker/heroes/shieldbreaker",
            "runaway": "4964110_fires_edge/features/runaway/heroes/runaway",
        }
        for hero, target_relative in targets.items():
            with self.subTest(hero=hero):
                pack, target, catalog = self._append_direct_hero_pack(hero, target_relative)
                self.service = SkinManagerService(self.root)

                with patch.object(self.service, "game_is_running", return_value=False):
                    activated = self.service.activate(hero, pack["id"])
                    marker = target / f"{hero}_A/anim/{hero}.png"
                    self.assertEqual(b"new", marker.read_bytes())
                    self.assertEqual(hero, activated["direct_dlc"]["hero"])
                    backup = Path(activated["direct_dlc"]["backup_path"])
                    self.assertTrue(backup.is_dir())
                    self.assertEqual(b"original", (backup / f"{hero}_A/anim/{hero}.png").read_bytes())

                    manifest = build_mod(
                        catalog,
                        {},
                        self.root / "generated",
                        active_packs={hero: pack["id"]},
                        base_mods=[],
                    )
                    self.assertIn(hero, manifest["skipped_direct_dlc_heroes"])
                    self.assertFalse((self.root / f"generated/heroes/{hero}").exists())

                    deactivated = self.service.deactivate(hero)
                self.assertEqual(b"original", marker.read_bytes())
                self.assertNotIn(hero, json.loads((self.root / "skin_manager/config.json").read_text())["active_packs"])
                self.assertIn("state", deactivated)

    def test_flagellant_activation_is_blocked_while_game_is_running(self):
        source = self.root / "mods" / "flagellant-running"
        hero_dir = source / "heroes" / "flagellant"
        (hero_dir / "flagellant_A" / "anim").mkdir(parents=True)
        (hero_dir / "flagellant_A" / "anim" / "flagellant.png").write_bytes(b"new")
        target = self.root / "_osx/Darkest.app/Contents/Resources/data/dlc/580100_crimson_court/features/flagellant/heroes/flagellant"
        target.mkdir(parents=True)
        pack = {
            "id": "mods:flagellant-running:flagellant",
            "hero": "flagellant",
            "source_id": "mods:flagellant-running",
            "source_mod": str(source),
            "path": str(hero_dir),
            "original_slots": ["A"],
            "skins": [],
            "warnings": [],
        }
        catalog_path = self.root / "skin_manager" / "catalog.json"
        catalog = json.loads(catalog_path.read_text(encoding="utf-8"))
        catalog["packs"].append(pack)
        catalog_path.write_text(json.dumps(catalog), encoding="utf-8")
        self.service = SkinManagerService(self.root)
        with patch.object(self.service, "game_is_running", return_value=True):
            with self.assertRaisesRegex(SkinManagerError, "运行"):
                self.service.activate("flagellant", pack["id"])
        self.assertEqual({}, json.loads((self.root / "skin_manager/config.json").read_text())["active_packs"])

    def test_import_skin_returns_recognition_and_fresh_state(self):
        source = self.root / "downloaded"
        skin = source / "heroes" / "crusader" / "crusader_A" / "anim"
        skin.mkdir(parents=True)
        (skin / "crusader.png").write_bytes(b"png")
        result = self.service.import_skin(source)
        self.assertEqual("library", result["recognition"]["source_kind"])
        self.assertEqual(1, result["recognition"]["skin_count"])
        self.assertEqual(1, result["state"]["stats"]["library_sources"])
        self.assertTrue(Path(result["recognition"]["library_path"]).is_dir())
        library_source = next(item for item in result["state"]["sources"] if item["kind"] == "library")
        self.assertEqual(["crusader"], library_source["heroes"])
        self.assertEqual(library_source["path"], library_source["library_path"])
        self.assertEqual(1, len(library_source["skin_locations"]))
        self.assertTrue(Path(library_source["skin_locations"][0]["path"]).is_dir())

    def test_config_unknown_fields_survive_web_activation(self):
        config_path = self.root / "skin_manager" / "config.json"
        config = json.loads(config_path.read_text(encoding="utf-8"))
        config["base_mods"] = ["ui", "translation"]
        config_path.write_text(json.dumps(config), encoding="utf-8")
        self.service.activate("crusader", "local:demo:crusader")
        saved = json.loads(config_path.read_text(encoding="utf-8"))
        self.assertEqual(["ui", "translation"], saved["base_mods"])

    def test_import_skin_http_endpoint_accepts_test_path(self):
        source = self.root / "downloaded-http"
        skin = source / "heroes" / "crusader" / "crusader_A" / "anim"
        skin.mkdir(parents=True)
        (skin / "crusader.png").write_bytes(b"png")
        server = SkinManagerHTTPServer(("127.0.0.1", 0), self.service, "test-token")
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            connection = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=5)
            body = json.dumps({"path": str(source)}).encode("utf-8")
            connection.request(
                "POST",
                "/api/import-skin",
                body=body,
                headers={"X-Skin-Manager-Token": "test-token", "Content-Type": "application/json"},
            )
            response = connection.getresponse()
            payload = json.loads(response.read().decode("utf-8"))
            connection.close()
            self.assertEqual(200, response.status)
            self.assertEqual("library", payload["recognition"]["source_kind"])
            self.assertIn("state", payload)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)

    def _make_import_source(self, name: str, hero: str = "crusader", valid: bool = True) -> Path:
        source = self.root / name
        slot = source / "heroes" / hero / f"{hero}_A" / "anim"
        slot.mkdir(parents=True)
        if valid:
            (slot / f"{hero}.png").write_bytes(name.encode("utf-8"))
        else:
            (slot / "readme.txt").write_text("not a runtime asset", encoding="utf-8")
        return source

    def test_import_skins_imports_multiple_sources_and_refreshes_state(self):
        first = self._make_import_source("batch-one", "crusader")
        second = self._make_import_source("batch-two", "vestal")
        result = self.service.import_skins([first, second])
        self.assertEqual(2, result["counts"]["imported"])
        self.assertEqual(0, result["counts"]["failed"])
        self.assertEqual(2, len(result["imported"]))
        self.assertEqual({"crusader", "vestal"}, {
            hero
            for item in result["imported"]
            for hero in item["recognition"]["heroes"]
        })
        self.assertEqual(2, result["state"]["stats"]["library_sources"])

    def test_import_skins_keeps_success_when_one_source_fails(self):
        valid = self._make_import_source("batch-valid", "crusader")
        invalid = self._make_import_source("batch-invalid", "vestal", valid=False)
        result = self.service.import_skins([valid, invalid])
        self.assertEqual(1, result["counts"]["imported"])
        self.assertEqual(1, result["counts"]["failed"])
        self.assertEqual(str(valid.resolve()), result["imported"][0]["path"])
        self.assertEqual(str(invalid.resolve()), result["failed"][0]["path"])
        self.assertIn("完整皮肤", result["failed"][0]["error"])
        self.assertEqual(1, result["state"]["stats"]["library_sources"])

    def test_import_skins_deduplicates_equivalent_paths(self):
        source = self._make_import_source("batch-duplicate", "crusader")
        result = self.service.import_skins([source, source, source / "."])
        self.assertEqual(3, result["counts"]["requested"])
        self.assertEqual(1, result["counts"]["unique"])
        self.assertEqual(2, result["counts"]["duplicates"])
        self.assertEqual(1, result["counts"]["imported"])
        self.assertEqual(1, result["state"]["stats"]["library_sources"])

    def test_import_skins_empty_array_uses_multi_folder_chooser(self):
        first = self._make_import_source("batch-picker-one", "crusader")
        second = self._make_import_source("batch-picker-two", "vestal")
        with patch("skin_manager.web_gui.choose_import_folders", return_value=[first, second]):
            result = self.service.import_skins([])
        self.assertEqual(2, result["counts"]["requested"])
        self.assertEqual(2, result["counts"]["imported"])

    def test_import_skins_http_endpoint_accepts_paths_array(self):
        first = self._make_import_source("batch-http-one", "crusader")
        second = self._make_import_source("batch-http-two", "vestal")
        server = SkinManagerHTTPServer(("127.0.0.1", 0), self.service, "test-token")
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            connection = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=5)
            body = json.dumps({"paths": [str(first), str(second)]}).encode("utf-8")
            connection.request(
                "POST",
                "/api/import-skins",
                body=body,
                headers={"X-Skin-Manager-Token": "test-token", "Content-Type": "application/json"},
            )
            response = connection.getresponse()
            payload = json.loads(response.read().decode("utf-8"))
            connection.close()
            self.assertEqual(200, response.status)
            self.assertEqual(2, payload["counts"]["imported"])
            self.assertEqual([], payload["failed"])
            self.assertIn("state", payload)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)

    def test_import_mods_auto_detects_hero_and_content_with_partial_failure(self):
        hero = self._make_import_source("unified-hero", "vestal")
        content = self.root / "unified-ui"
        panel = content / "panels" / "main_menu"
        panel.mkdir(parents=True)
        (panel / "background.png").write_bytes(b"ui")
        invalid = self.root / "unified-invalid"
        invalid.mkdir()
        (invalid / "README.txt").write_text("notes only", encoding="utf-8")

        result = self.service.import_mods([hero, content, invalid])
        self.assertEqual(2, result["counts"]["imported"])
        self.assertEqual(1, result["counts"]["hero_skins"])
        self.assertEqual(1, result["counts"]["content"])
        self.assertEqual(1, result["counts"]["failed"])
        self.assertEqual({"hero_skin", "content"}, {item["kind"] for item in result["imported"]})
        content_result = next(item for item in result["imported"] if item["kind"] == "content")
        self.assertEqual("ui", content_result["recognition"]["category"])
        self.assertTrue(content.is_dir(), "external content source must be copied, not moved")
        self.assertEqual(1, result["state"]["stats"]["library_sources"])
        self.assertEqual(1, result["state"]["stats"]["content_sources"])

    def test_import_mods_http_endpoint_accepts_multiple_paths(self):
        hero = self._make_import_source("unified-http-hero", "crusader")
        content = self.root / "unified-http-audio"
        audio = content / "audio"
        audio.mkdir(parents=True)
        (audio / "music.bank").write_bytes(b"audio")
        server = SkinManagerHTTPServer(("127.0.0.1", 0), self.service, "test-token")
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            connection = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=5)
            body = json.dumps({"paths": [str(hero), str(content)]}).encode("utf-8")
            connection.request(
                "POST",
                "/api/import-mods",
                body=body,
                headers={"X-Skin-Manager-Token": "test-token", "Content-Type": "application/json"},
            )
            response = connection.getresponse()
            payload = json.loads(response.read().decode("utf-8"))
            connection.close()
            self.assertEqual(200, response.status)
            self.assertEqual(2, payload["counts"]["imported"])
            self.assertEqual(1, payload["counts"]["hero_skins"])
            self.assertEqual(1, payload["counts"]["content"])
            self.assertEqual([], payload["failed"])
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)

    def test_state_reports_default_base_mod_profile_and_manual_warning(self):
        source_root = self.root / "_osx/Darkest.app/Contents/Resources/data/dlc"
        (source_root / "A (1)" / "fe_flow").mkdir(parents=True)
        (source_root / "A (1)" / "fe_flow/value.txt").write_text("flow", encoding="utf-8")
        state = self.service.state()
        self.assertIn("A (1)", state["base_mods"]["ids"])
        a1 = next(item for item in state["base_mods"]["sources"] if item["id"] == "A (1)")
        self.assertTrue(a1["found"])
        self.assertTrue(any(item["type"] == "manual_only" for item in state["base_mods"]["warnings"]))

    def test_rename_skin_http_endpoint_keeps_source_id(self):
        source = self.root / "downloaded-rename"
        skin = source / "heroes" / "crusader" / "crusader_A" / "anim"
        skin.mkdir(parents=True)
        (skin / "crusader.png").write_bytes(b"png")
        imported = self.service.import_skin(source)
        source_id = imported["recognition"]["source_id"]
        server = SkinManagerHTTPServer(("127.0.0.1", 0), self.service, "test-token")
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            connection = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=5)
            body = json.dumps({"source_id": source_id, "name": "新名称"}).encode("utf-8")
            connection.request(
                "POST",
                "/api/rename-skin",
                body=body,
                headers={"X-Skin-Manager-Token": "test-token", "Content-Type": "application/json"},
            )
            response = connection.getresponse()
            payload = json.loads(response.read().decode("utf-8"))
            connection.close()
            self.assertEqual(200, response.status)
            self.assertTrue(payload["renamed"])
            self.assertEqual(source_id, payload["source_id"])
            renamed = next(item for item in payload["state"]["sources"] if item["id"] == source_id)
            self.assertEqual("新名称", renamed["name"])
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)

    def test_remove_skin_http_endpoint_moves_source_to_recovery_area(self):
        source = self.root / "downloaded-remove"
        skin = source / "heroes" / "crusader" / "crusader_A" / "anim"
        skin.mkdir(parents=True)
        (skin / "crusader.png").write_bytes(b"png")
        imported = self.service.import_skin(source)
        source_id = imported["recognition"]["source_id"]
        server = SkinManagerHTTPServer(("127.0.0.1", 0), self.service, "test-token")
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            connection = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=5)
            body = json.dumps({"source_id": source_id}).encode("utf-8")
            connection.request(
                "POST",
                "/api/remove-skin",
                body=body,
                headers={"X-Skin-Manager-Token": "test-token", "Content-Type": "application/json"},
            )
            response = connection.getresponse()
            payload = json.loads(response.read().decode("utf-8"))
            connection.close()
            self.assertEqual(200, response.status)
            self.assertTrue(payload["removed"])
            self.assertTrue(Path(payload["recovery_path"]).is_dir())
            self.assertEqual(0, payload["state"]["stats"]["library_sources"])
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)

    def test_build_is_blocked_while_game_is_running(self):
        with patch.object(self.service, "game_is_running", return_value=True):
            with self.assertRaisesRegex(SkinManagerError, "正在运行"):
                self.service.build()

    def test_direct_dlc_toggle_is_blocked_while_game_is_running(self):
        source = self.root / "running-direct-content"
        (source / "monsters").mkdir(parents=True)
        (source / "monsters" / "monster.png").write_bytes(b"monster")
        (source / ".skin_manager.json").write_text(
            json.dumps({
                "variant_group": "cc-monsters",
                "variant_label": "SFW",
                "direct_dlc_target": "580100_crimson_court/features/crimson_court/monsters",
            }),
            encoding="utf-8",
        )
        imported = import_content_source(source, self.root)
        source_id = imported["recognition"]["source_id"]
        config_path = self.root / "skin_manager" / "config.json"
        config = json.loads(config_path.read_text(encoding="utf-8"))
        config["content_selections"][source_id] = False
        config_path.write_text(json.dumps(config), encoding="utf-8")
        with patch.object(self.service, "game_is_running", return_value=True):
            with self.assertRaisesRegex(SkinManagerError, "正在运行"):
                self.service.toggle_content(source_id, True)
        saved = json.loads(config_path.read_text(encoding="utf-8"))
        self.assertFalse(saved["content_selections"][source_id])


if __name__ == "__main__":
    unittest.main()
