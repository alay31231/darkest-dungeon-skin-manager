import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from skin_manager import deployment, environment, skin_manager as core
from skin_manager.web_gui import SkinManagerService


class PortableLayoutTests(unittest.TestCase):
    def test_first_apply_then_remove_from_fresh_windows_layout(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve() / "游戏 目录"
            (root / "heroes").mkdir(parents=True)
            (root / "dlc").mkdir()
            self.assertTrue(environment.game_present(root))
            source = root.parent / "皮肤 示例"
            skin = source / "heroes/crusader/crusader_A/anim"
            skin.mkdir(parents=True)
            (skin / "crusader.sprite.combat.png").write_bytes(b"demo")
            (source / "heroes/crusader/crusader.art.darkest").write_text("demo")
            svc = SkinManagerService(root)
            svc.import_skin(source)
            catalog = svc._catalog()
            pack = catalog["packs"][0]
            svc.activate("crusader", pack["id"], apply_immediately=False)
            plan = svc.prepare_deployment()["plan"]
            self.assertFalse((root / "mods").exists())
            svc.apply_deployment(plan["id"])
            target = root / "mods/skin_manager_generated"
            self.assertTrue((target / "heroes/crusader/crusader_A/anim/crusader.sprite.combat.png").is_file())
            svc.scan()
            self.assertEqual([r["id"] for r in svc._catalog()["packs"]], [pack["id"]])
            svc.deactivate("crusader", apply_immediately=False)
            svc.apply_deployment(svc.prepare_deployment()["plan"]["id"])
            self.assertFalse((target / "heroes/crusader").exists())

    def test_cross_process_lock_is_exclusive(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            code = ("from skin_manager import deployment; from pathlib import Path; import sys; "
                    "lock=deployment._exclusive(Path(sys.argv[1])); lock.__enter__(); lock.__exit__(None,None,None)")
            with deployment._exclusive(root):
                proc = subprocess.run([sys.executable, "-B", "-c", code, temp], capture_output=True)
                self.assertNotEqual(proc.returncode, 0)
                self.assertIn(b"SkinManagerError", proc.stderr)
            subprocess.run([sys.executable, "-B", "-c", code, temp], check=True)

    @unittest.skipUnless(os.name == "nt", "NTFS directory junction")
    def test_junction_rejected_in_source_and_live_tree(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            source, other = base / "source", base / "external"
            source.mkdir()
            other.mkdir()
            subprocess.run(["cmd", "/d", "/c", "mklink", "/J", str(source / "link"), str(other)], check=True)
            with self.assertRaises(core.SkinManagerError):
                core._assert_no_symlinks(source)
            with self.assertRaises(core.SkinManagerError):
                deployment._tree_state(source)
