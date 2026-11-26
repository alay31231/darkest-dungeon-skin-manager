import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

TOOLS = Path(__file__).resolve().parents[1] / "tools/skin_adaptation"
sys.path.insert(0, str(TOOLS))
from motion_sources import Motion, action_list, skin_roots, stage_motion


class MotionSourceTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.game = self.root / "game"
        self.base = self.game / "data/heroes/demo"
        (self.game / "data/dlc").mkdir(parents=True)
        self.source = self.root / "skin/heroes/demo"
        self.slot = self.source / "demo_E/anim"
        self.slot.mkdir(parents=True)
        (self.slot / "body.png").write_bytes(b"skin texture")
        self.pack = {"id":"skin:demo", "hero":"demo", "path":str(self.source), "original_slots":["E"]}

    def make_base(self, root):
        (root / "anim").mkdir(parents=True)
        (root / "demo.info.darkest").touch()
        skeleton = root / "anim/demo.sprite.combat.skel"
        skeleton.write_bytes(b"skeleton")
        atlas = skeleton.with_suffix(".atlas")
        atlas.write_text("\nbody.png\nsize: 4,4\n")
        return Motion(skeleton, atlas, "combat", "anim")

    def test_palette_uses_own_slot_and_vanilla_skeleton(self):
        motion = self.make_base(self.base)
        roots = skin_roots(self.game, {}, self.pack, "E")
        out = self.root / "preview"
        out.mkdir()
        stage_motion(out, roots, "demo", "E", motion)
        self.assertEqual((out/"body.png").read_bytes(), b"skin texture")
        self.assertEqual((out/"motion.skel").read_bytes(), b"skeleton")

    def test_identifies_missing_unique_and_ambiguous_class_mod(self):
        catalog = {"packs":[]}
        with self.assertRaisesRegex(ValueError,"demo.*职业本体"):
            skin_roots(self.game, catalog, self.pack, "E")
        for name in ("class1", "class2"):
            provider = self.root / name / "heroes/demo"
            self.make_base(provider)
            catalog["packs"].append({"id":name, "hero":"demo","path":str(provider)})
            if name == "class1":
                self.assertEqual(skin_roots(self.game, catalog, self.pack,"E"), [self.source,provider])
        with self.assertRaisesRegex(ValueError, "多个职业本体"):
            skin_roots(self.game,catalog,self.pack,"E")

    def test_portrait_only_slot_has_actionable_error(self):
        (self.slot / "body.png").unlink()
        (self.slot.parent / "demo_portrait_roster.png").touch()
        with self.assertRaisesRegex(ValueError,"E 槽只提供头像"):
            skin_roots(self.game,{},self.pack,"E")

    def test_borrowed_base_cannot_stand_in_for_missing_skin_texture(self):
        motion = self.make_base(self.base)
        motion.atlas.write_text("\nother.png\nsize: 4,4\n")
        (self.base/"anim/other.png").touch()
        out = self.root / "preview"
        out.mkdir()
        with self.assertRaisesRegex(ValueError,"匹配的皮肤贴图"):
            stage_motion(out,[self.source,self.base],"demo","E",motion)

    def test_named_forms_are_selectable_and_slot_skeleton_wins(self):
        self.make_base(self.base)
        files = {
            "combat": ("combat_demo_A", "combat_demo_B"),
            "walk": ("walk",),
            "idle": ("idle",),
        }
        for suffix in files:
            path = self.slot / f"demo.sprite.{suffix}.skel"
            path.touch()
            path.with_suffix(".atlas").touch()

        def names(path, mtime, size):
            return files[path.stem.split(".")[-1]]

        with patch("motion_sources._names", side_effect=names):
            actions = action_list([self.source, self.base], "demo", "E")
        self.assertEqual(list(actions), ["战斗待机 · A", "战斗待机 · B", "行走", "城镇待机"])
        self.assertEqual(actions["战斗待机 · B"].name, "combat_demo_B")
        self.assertEqual(actions["战斗待机 · B"].skeleton.parent, self.slot)
