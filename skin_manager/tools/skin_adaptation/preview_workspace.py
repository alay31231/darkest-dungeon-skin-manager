#!/usr/bin/env python3
"""Export a read-only, flat Skeleton Viewer workspace from an active skin."""

import argparse
import copy
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import threading
import time
import uuid

ROOT = Path(__file__).resolve().parent
GAME = Path(os.environ.get("DD_SKIN_GAME_ROOT") or ROOT.parents[2])
sys.dont_write_bytecode = True
sys.path.insert(0, str(ROOT.parents[2]))
from skin_manager import skin_manager as core

BASES = [("战斗待机", "combat", "combat"), ("城镇待机", "idle", "idle"),
         ("行走", "walk", "walk"), ("扎营", "camp", "camp"),
         ("互动", "investigate", "investigate"), ("受击", "defend", "defend"),
         ("死亡", "defend", "death"), ("美德", "heroic", "heroic"),
         ("折磨", "afflicted", "afflicted")]
RUNAWAY_SKILLS = {"searing_strike": "灼热打击", "firefly": "萤火", "run_and_hide": "逃匿",
                  "ransack": "洗劫", "hearthlight": "炉光", "controlled_burn": "烈焰缠绕", "backdraft": "殃及"}
MARKER = "preview-workspace.json"


def safe_file(path, roots):
    path = Path(path)
    if path.is_symlink():
        raise ValueError(f"预览来源不能是符号链接：{path}")
    resolved = path.resolve()
    if not any(resolved.is_relative_to(root.resolve()) for root in roots):
        raise ValueError(f"预览来源超出角色范围：{path}")
    if not path.is_file():
        raise FileNotFoundError(f"预览缺少配套文件：{path}")
    return path


def select_roots(hero, slot, pack_id=None):
    catalog = core.load_catalog(GAME / "skin_manager/catalog.json")
    config = core.load_config(GAME / "skin_manager/config.json")
    pack_id = pack_id or config.get("active_packs", {}).get(hero)
    if not pack_id:
        raise ValueError("此角色尚未选择皮肤，请先在管理器选择要预览的来源")
    pack = core.all_skeleton_packs(catalog)[pack_id]
    if Path(pack["path"]).name != hero:
        raise ValueError("预览来源与所选职业不匹配")
    source = Path(pack["path"])
    if not (source / f"{hero}_{slot}").is_dir():
        raise ValueError(f"所选皮肤没有 {slot} 槽，请选择实际提供的槽位")
    # Official fallback is needed by visual-only DLC skins such as the trial.
    baseline = core._direct_hero_original_backup(GAME, hero) if hero in core.DIRECT_DLC_HERO_TARGETS else source
    for directory in {source, baseline}:
        core._assert_no_symlinks(directory)
    return source, baseline, pack_id


def fingerprint(paths):
    return {str(p): (p.stat().st_size, p.stat().st_mtime_ns, p.stat().st_ctime_ns)
            for p in paths}


def export(hero, slot, directory, source=None, baseline=None, pack_id=None, clip_specs=None):
    import spine_tool as spine
    from spAtlas import readAtlasFile

    if source is None:
        source, baseline, pack_id = select_roots(hero, slot)
    source, baseline = Path(source), Path(baseline)
    roots = [source, baseline]
    directory = Path(directory).absolute()
    if (ROOT / "previews").is_symlink():
        raise ValueError("预览目录不能是符号链接")
    if not directory.resolve().is_relative_to((ROOT / "previews").resolve()):
        raise ValueError("预览输出必须位于本工具的 previews 目录")
    if directory.is_symlink():
        raise ValueError("预览输出不能是符号链接")
    previous = None
    if directory.exists():
        marker = directory / MARKER
        if marker.is_symlink() or not marker.is_file():
            raise ValueError("已有目录不是本工具创建的预览，拒绝覆盖")
        previous = json.loads(marker.read_text())
        if (previous.get("schema_version") != 1 or previous.get("source") != str(source)
                or previous.get("hero") != hero or previous.get("slot") != slot):
            raise ValueError("已有预览与当前来源不一致，请创建新预览")
    else:
        directory.mkdir(parents=True)
    owned = set(previous.get("written_files", [])) if previous else set()
    watched = set()
    written = set()
    texture_bytes = {}

    def resolve(candidates):
        for path in candidates:
            if path.is_file() or path.is_symlink():
                path = safe_file(path, roots)
                watched.add(path)
                return path
        raise FileNotFoundError("预览缺少配套资源：" + str(candidates[0]))

    def write(name, content):
        if Path(name).name != name:
            raise ValueError("预览输出名称无效")
        path = directory / name
        if path.is_symlink() or (path.exists() and name not in owned):
            raise ValueError(f"预览中有未授权覆盖的文件：{path}")
        with tempfile.NamedTemporaryFile(prefix=".preview-", dir=directory, delete=False) as temp:
            temp.write(content)
            staged = Path(temp.name)
        try:
            os.replace(staged, path)
        finally:
            staged.unlink(missing_ok=True)
        written.add(name)

    def clip(label, section, suffix, animation):
        filename = f"{hero}.sprite.{suffix}.skel"
        locations = ([source / f"{hero}_{slot}" / section / filename, source / section / filename,
                      baseline / f"{hero}_{slot}" / section / filename, baseline / section / filename])
        skeleton = resolve(locations)
        atlas = resolve([skeleton.with_suffix(".atlas")])
        data = spine.read_binary(skeleton)
        selected = [a for a in data["animations"] if a["name"] == animation]
        if len(selected) != 1:
            raise ValueError(f"{label} 没有可唯一匹配的动画 {animation}")
        # Preview copies have exactly one selectable clip; game/source files stay intact.
        data = copy.deepcopy(data)
        data["animations"] = selected
        for page in readAtlasFile(str(atlas)):
            name = page["name"]
            if Path(name).name != name:
                raise ValueError("预览只接受角色内的图集贴图名称")
            if section == "anim":
                choices = [source / f"{hero}_{slot}/anim" / name, source / "anim" / name,
                           baseline / f"{hero}_{slot}/anim" / name, baseline / "anim" / name]
            else:
                choices = [source / section / name, baseline / section / name]
            texture = resolve(choices)
            pixels = texture.read_bytes()
            if name in texture_bytes and texture_bytes[name] != pixels:
                raise ValueError(f"不同图集提供了内容不同的同名贴图：{name}")
            if name not in texture_bytes:
                write(name, pixels)
                texture_bytes[name] = pixels
        index = len(clips)
        alias = f"{index:02d}-{label}"
        with tempfile.TemporaryDirectory(prefix="dd-preview-data-") as temp:
            binary = Path(temp) / "clip.skel"
            spine.write_binary(data, binary)
            write(alias + ".skel", binary.read_bytes())
        write(alias + ".atlas", atlas.read_bytes())
        clips.append({"label": label, "file": alias + ".skel", "animation": animation,
                      "source": str(skeleton), "section": section})

    clips = []
    if clip_specs is not None:
        for label, section, suffix, animation in clip_specs:
            clip(label, section, suffix, animation)
    else:
        _default_clips(hero, source, baseline, resolve, clip)
    lines = ["这是本地独立动画预览；不会应用皮肤或修改游戏。",
             "查看器打开后，用 Browse 选择本目录按中文命名的 .skel 文件切换动作。",
             "人物和独立 FX 分别预览；此工具不模拟游戏站位、技能移动、伤害或特效同步。",
             ""]
    lines.extend(f"{c['file']}：{c['animation']}" for c in clips)
    write("预览说明.txt", "\n".join(lines).encode("utf-8"))
    result = {"schema_version": 1, "hero": hero, "slot": slot, "source": str(source),
              "baseline": str(baseline), "pack_id": pack_id, "clips": clips,
              "watched_files": sorted(map(str, watched)), "written_files": sorted(written)}
    # Marker is the sole permitted pre-existing metadata file.
    owned.add(MARKER)
    write(MARKER, (json.dumps(result, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
    return result


def _default_clips(hero, source, baseline, resolve, clip):
    for label, suffix, animation in BASES:
        clip(label, "anim", suffix, animation)
    art = resolve([source / f"{hero}.art.darkest", baseline / f"{hero}.art.darkest"])
    effects = {}
    for line in art.read_text().splitlines():
        if not line.startswith("combat_skill:"):
            continue
        values = dict(re.findall(r'\.([\w]+)\s+"([^"\n]*)"', line))
        label = RUNAWAY_SKILLS.get(values["id"], values["id"])
        clip("技能-" + label, "anim", values["anim"], values["anim"])
        for field, kind in (("fx", "自身特效"), ("targfx", "目标特效"), ("targchestfx", "命中特效")):
            effect = values.get(field)
            if effect and effect != "blood_splatter":
                effects.setdefault(effect, label + "-" + kind)
    for effect, label in effects.items():
        clip("特效-" + label, "fx", effect, effect)
    if hero == "runaway":
        for name, label in (("fade_in", "出现"), ("loop", "持续"), ("fade_out", "消退")):
            clip("特效-位置火焰-" + label, "fx", "rank_target", name)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--hero", default="runaway")
    parser.add_argument("--slot", choices=list("ABCDEFGHIJKLMNOPQRSTUVWXYZ"), default="A")
    parser.add_argument("--pack-id", help="预览指定来源，无需设为活动")
    parser.add_argument("--open", action="store_true", help="导出并打开独立查看器，监测来源变化")
    parser.add_argument("--session", action="store_true", help="关闭预览后清理本次临时文件")
    args = parser.parse_args()
    lifetime = ExitStack()
    try:
        source, baseline, pack_id = select_roots(args.hero, args.slot, args.pack_id)
        directory = ROOT / "previews" / f"{args.hero}-{args.slot}-{uuid.uuid4().hex[:8]}"
        if args.session:
            parent = directory.parent
            if parent.is_symlink():
                raise ValueError("预览目录不能是符号链接")
            parent.mkdir(exist_ok=True)
            session = lifetime.enter_context(tempfile.TemporaryDirectory(prefix="player-", dir=parent))
            directory = Path(session) / "clips"
        result = export(args.hero, args.slot, directory, source, baseline, pack_id)
        print(str(directory), flush=True)
        print(f"已准备 {len(result['clips'])} 个独立动画片段。", flush=True)
        if not args.open:
            return 0
        stopped = threading.Event()

        def watch():
            current = fingerprint(map(Path, result["watched_files"]))
            while not stopped.wait(0.75):
                try:
                    if fingerprint(map(Path, result["watched_files"])) != current:
                        updated = export(args.hero, args.slot, directory, source, baseline, pack_id)
                        result.update(updated)
                        current = fingerprint(map(Path, result["watched_files"]))
                        print("预览副本已更新。", flush=True)
                except Exception as error:
                    print(f"预览更新失败：{error}", file=sys.stderr, flush=True)

        thread = threading.Thread(target=watch, daemon=True)
        thread.start()
        try:
            command = [sys.executable, "-B", str(ROOT / "viewer.py"), str(directory / result["clips"][0]["file"])]
            if args.session:
                command.extend(["--session-settings", "--title", f"{source.parent.parent.name} · {args.slot} 槽"])
            return subprocess.run(command).returncode
        finally:
            stopped.set()
            thread.join(timeout=2)
    except Exception as error:
        print(f"无法准备预览：{error}", file=sys.stderr)
        return 1
    finally:
        lifetime.close()


if __name__ == "__main__":
    raise SystemExit(main())
