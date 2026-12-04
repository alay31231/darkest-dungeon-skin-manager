"""Render a catalogued Spine clip for the manager's inline video element."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from preview_workspace import GAME, ROOT, core
from preview_runtime import find_ffmpeg, renderer_command
from viewer import QUIET_PROCESS
from motion_sources import action_list, motion_pages, skin_roots, stage_motion


class UnplayableClip(ValueError):
    """A different action from this skin can still work."""


def only_transparent_textures(roots, hero, slot, actions):
    pages = set()
    for motion in actions.values():
        if motion.section == "anim":
            try:
                pages.update(motion_pages(roots, hero, slot, motion).values())
            except (ValueError, FileNotFoundError):
                continue
    if not pages:
        return False
    check = subprocess.run(renderer_command("--check-alpha", *map(str, sorted(pages))), cwd=ROOT,
                           capture_output=True, timeout=45, **QUIET_PROCESS)
    return check.returncode == 0 and check.stdout.strip() == b"transparent"


def encode(skeleton, output, animation):
    ffmpeg = find_ffmpeg()
    command = renderer_command(str(skeleton), animation)
    with tempfile.TemporaryFile() as errors, subprocess.Popen(
            command, cwd=ROOT, stdout=subprocess.PIPE, stderr=errors, **QUIET_PROCESS) as frames:
        try:
            video = subprocess.run(
                [ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", "-f", "rawvideo",
                 "-pix_fmt", "rgb24", "-s", "480x320", "-r", "24", "-i", "pipe:0", "-an",
                 "-c:v", "libx264", "-threads", "2", "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p",
                 "-movflags", "+faststart", str(output)],
                stdin=frames.stdout, capture_output=True, timeout=50, **QUIET_PROCESS)
            frames.stdout.close()
            if frames.wait(timeout=3):
                errors.seek(0)
                first_line = errors.readline(600).decode(errors="replace").strip()
                if "动作没有可见" in first_line or "动作贴图完全透明" in first_line:
                    raise UnplayableClip(first_line.split(": ")[-1])
                if "ClassNotFound" in first_line or "Could not find" in first_line:
                    raise RuntimeError("内嵌动画组件缺失，请重新安装预览工具。")
                raise UnplayableClip("骨骼或贴图无法读取：" + first_line)
            if video.returncode or not output.stat().st_size:
                raise ValueError("视频编码失败：" + video.stderr[:350].decode(errors="replace"))
        finally:
            if frames.poll() is None:
                frames.kill()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--hero", required=True)
    parser.add_argument("--slot", required=True, choices=list("ABCDEFGHIJKLMNOPQRSTUVWXYZ"))
    parser.add_argument("--pack-id", required=True)
    parser.add_argument("--action")
    args = parser.parse_args()
    if args.pack_id == "original:crusader" and args.hero == "crusader":
        catalog = {}
        root = core.detect_layout(GAME).dlc_root.parent / "heroes/crusader"
        pack = {"id": args.pack_id, "hero": "crusader", "original_slots": ["A"], "path": str(root)}
    else:
        catalog = core.load_catalog(GAME / "skin_manager/catalog.json")
        pack = core.all_skeleton_packs(catalog).get(args.pack_id)
    if not pack or pack["hero"] != args.hero:
        raise ValueError("资料库找不到这个英雄皮肤，请重新扫描。")
    roots = skin_roots(GAME, catalog, pack, args.slot)
    actions = action_list(roots, args.hero, args.slot, args.pack_id)
    if args.action is None:
        print(json.dumps(list(actions), ensure_ascii=False))
        return
    if args.action not in actions:
        raise ValueError("这一槽位没有所选动作。")
    with tempfile.TemporaryDirectory(prefix="dd-skin-preview-") as temp:
        motion = actions[args.action]
        try:
            staged = stage_motion(Path(temp), roots, args.hero, args.slot, motion)
        except (FileNotFoundError, ValueError) as error:
            raise UnplayableClip(str(error)) from error
        output = Path(temp) / "loop.mp4"
        try:
            encode(staged, output, motion.name)
        except UnplayableClip as error:
            if str(error) == "动作贴图完全透明" and motion.section == "anim":
                if only_transparent_textures(roots, args.hero, args.slot, actions):
                    raise ValueError(f"{args.hero} 的 {args.slot} 槽可读取的人物贴图全部透明，请补充可见的皮肤贴图。") from error
            raise
        with output.open("rb") as stream:
            shutil.copyfileobj(stream, sys.stdout.buffer)


if __name__ == "__main__":
    try:
        main()
    except UnplayableClip as error:
        print(error, file=sys.stderr)
        sys.exit(3)
    except Exception as error:
        print(error, file=sys.stderr)
        sys.exit(1)
