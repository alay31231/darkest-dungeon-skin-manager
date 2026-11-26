"""Resolve a skin, its animation variants and the atlas pages used by one slot."""
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
import re
import shutil

from preview_workspace import BASES, RUNAWAY_SKILLS, _default_clips, core, safe_file


@dataclass(frozen=True)
class Motion:
    skeleton: Path
    atlas: Path
    name: str
    section: str


def _has_skeleton(root):
    return (root / "anim").is_dir() and any((root / "anim").glob("*.skel"))


def skin_roots(game, catalog, pack, slot):
    hero = pack["hero"]
    source = Path(pack["path"])
    if source.name != hero or slot not in pack["original_slots"] or not (source / f"{hero}_{slot}").is_dir():
        raise ValueError(f"资料库找不到 {hero} 的 {slot} 槽，请重新扫描。")
    slot_dir = source / f"{hero}_{slot}"
    if not core._skin_has_runtime_files(slot_dir):
        if any(slot_dir.glob("*portrait*.png")):
            raise ValueError(f"{hero} 的 {slot} 槽只提供头像，缺少动画使用的皮肤贴图。")
        raise ValueError(f"{hero} 的 {slot} 槽缺少 anim 目录中的皮肤贴图或骨骼文件。")
    roots = [source]
    layout = core.detect_layout(game)
    original = layout.dlc_root.parent / "heroes" / hero
    if hero in core.DIRECT_DLC_HERO_TARGETS:
        try:
            original = core._direct_hero_original_backup(game, hero)
        except core.SkinManagerError:
            if not _has_skeleton(source) and not _has_skeleton(source / f"{hero}_{slot}"):
                raise ValueError(f"缺少 {hero} 的原版 DLC 素材，请准备该职业的原版备份。")
    if original.is_dir() and original != source:
        roots.append(original)
    if len(roots) == 1 and not (_has_skeleton(source) or _has_skeleton(source / f"{hero}_{slot}")):
        # A class definition identifies a base class mod. Other skins for the same hero
        # are not interchangeable skeleton providers.
        candidates = {Path(p["path"]) for p in core.all_skeleton_packs(catalog).values() if p["hero"] == hero}
        candidates.update(Path(s["path"]) / "heroes" / hero for s in catalog.get("content_sources", []) if s.get("path"))
        providers = sorted(p for p in candidates if p != source and
                           (p / f"{hero}.info.darkest").is_file() and _has_skeleton(p))
        if len(providers) == 1:
            roots.append(providers[0])
        elif len(providers) > 1:
            raise ValueError(f"{hero} 有多个职业本体，请核对前置 Mod：" + "、".join(p.parent.parent.name for p in providers))
        else:
            raise ValueError(f"缺少 {hero} 的骨骼，请安装该英雄的原版资源或职业本体 Mod，然后重新扫描。")
    return roots


def asset_dirs(roots, hero, slot, section):
    for root in roots:
        if section == "anim":
            yield root / f"{hero}_{slot}" / section
        yield root / section


@lru_cache(maxsize=512)
def _names(path, mtime_ns, size):
    import spine_tool as spine
    return tuple(a["name"] for a in spine.read_binary(path)["animations"])


def action_list(roots, hero, slot, pack_id=None):
    labels = {name: label for label, suffix, name in BASES}
    labels.update(fade_in="出现", loop="持续", fade_out="消退")
    skill_labels = {}
    effects = {}
    for root in reversed(roots):
        art = root / f"{hero}.art.darkest"
        if not art.is_file():
            continue
        for line in safe_file(art, roots).read_text(errors="replace").splitlines():
            if not line.lstrip().startswith("combat_skill:"):
                continue
            values = dict(re.findall(r'\.([\w]+)\s+"([^"\n]*)"', line))
            skill = values.get("id", "")
            if hero == "runaway":
                skill = RUNAWAY_SKILLS.get(skill, skill)
            if skill and values.get("anim"):
                skill_labels[values["anim"]] = "技能-" + skill
            for key, kind in (("fx","自身特效"), ("targfx","目标特效"), ("targchestfx","命中特效")):
                if skill and values.get(key):
                    effects.setdefault(values[key], f"特效-{skill}-{kind}")
    actions = []
    issues = []
    preferred_actions = {"combat": (0, "战斗待机"), "walk": (1, "行走"), "idle": (2, "城镇待机")}
    prefix = f"{hero}.sprite."
    for section in ("anim", "fx"):
        directories = list(asset_dirs(roots, hero, slot, section))
        files = {}
        for folder in directories:
            for path in sorted(folder.glob("*.skel")):
                if path.name.casefold().startswith(prefix.casefold()):
                    files.setdefault(path.name.casefold(), path)
        for path in files.values():
            suffix = path.name[len(prefix):-5]
            # Mixing a skin's replacement skeleton with a different provider's atlas
            # can draw the wrong parts. Only inherit an atlas for the same file name.
            atlas = next((d / path.with_suffix(".atlas").name for d in directories
                          if (d / path.with_suffix(".atlas").name).is_file()), None)
            if atlas is None:
                issues.append(f"缺少 {path.with_suffix('.atlas').name}")
                continue
            try:
                safe_file(path, roots)
                safe_file(atlas, roots)
                stat = path.stat()
                names = _names(path, stat.st_mtime_ns, stat.st_size)
            except (Exception, SystemExit) as error:
                issues.append(f"{path.name} 的骨骼格式暂不支持：{error}")
                continue
            for name in names:
                if section == "fx":
                    label = effects.get(suffix, "特效-" + suffix)
                    if suffix == "rank_target" and hero == "runaway":
                        label = "特效-位置火焰"
                    if len(names) > 1 or suffix == "rank_target":
                        label += "-" + labels.get(name, name)
                    priority = 5
                else:
                    label = labels.get(name, skill_labels.get(suffix, name))
                    priority = {"combat":0, "walk":1, "idle":2}.get(name.casefold(), 4)
                    for stem, (rank, title) in preferred_actions.items():
                        file_key, clip_key = suffix.casefold(), name.casefold()
                        if not file_key.startswith(stem):
                            continue
                        if not clip_key.startswith(stem) and len(names) != 1:
                            continue
                        form = name[len(stem):].strip("_-") if clip_key.startswith(stem) else ""
                        if form.casefold().startswith(hero.casefold() + "_"):
                            form = form[len(hero)+1:]
                        form = form or suffix[len(stem):].strip("_-")
                        label = title + (" · " + form if form else "")
                        priority = rank
                        if any(tag in clip_key for tag in ("backup", "back_up", "bacup")):
                            priority = 8
                        break
                actions.append((priority, label, Motion(path, atlas, name, section)))
    result = {}
    for _, label, motion in sorted(actions, key=lambda item: (item[0],item[1])):
        if label in result:
            label = f"{label}（{motion.skeleton.stem[len(prefix):]} · {motion.name}）"
        result[label] = motion
    # Keep the existing ADX action menu, which deliberately omits authoring backups.
    if pack_id == "library:Hotaru to Runaway - ADX V1 Nine Skins:runaway":
        by_clip = {(m.section, m.skeleton.stem[len(prefix):], m.name): m for m in result.values()}
        curated = {}
        def add(label, section, suffix, name):
            motion = by_clip.get((section, suffix, name))
            if motion:
                curated[label] = motion
        def resolve(paths):
            return safe_file(next(p for p in paths if p.is_file()), roots)
        if any((root / f"{hero}.art.darkest").is_file() for root in roots):
            _default_clips(hero, roots[0], roots[-1], resolve, add)
        if curated:
            result = dict(sorted(curated.items(), key=lambda item: {"战斗待机":0, "行走":1, "城镇待机":2}.get(item[0], 3)))
    if not result:
        raise ValueError(issues[0] if issues else f"找不到 {hero} 的配套骨骼与图集，请检查皮肤和职业前置 Mod。")
    return result


def motion_pages(roots, hero, slot, motion):
    pages = re.split(r"\n\s*\n", motion.atlas.read_text(encoding="utf-8-sig").strip())
    directories = list(asset_dirs(roots, hero, slot, motion.section))
    if len(roots) > 1 and motion.section == "anim":
        directories.append(roots[-1] / f"{hero}_A" / "anim")
    slot_root = roots[0] / f"{hero}_{slot}"
    selected_texture = False
    resolved = {}
    for page in pages:
        name = page.splitlines()[0].strip()
        if Path(name).name != name or not name.lower().endswith(".png"):
            raise ValueError(f"图集的贴图名称无法识别：{name}")
        texture = next((d/name for d in directories if (d/name).is_file()), None)
        if texture is None:
            raise ValueError(f"{hero} 的 {slot} 槽缺少贴图 {name}，请检查皮肤包或职业前置 Mod。")
        safe_file(texture, roots)
        selected_texture |= texture.is_relative_to(slot_root)
        resolved[name] = texture
    if motion.section == "anim" and not selected_texture and not (motion.skeleton.is_relative_to(slot_root) or motion.atlas.is_relative_to(slot_root)):
        raise ValueError(f"{hero} 的 {slot} 槽没有与这个动作匹配的皮肤贴图。")
    return resolved


def stage_motion(folder, roots, hero, slot, motion):
    # Keep the original binary intact: the runtime selects the named clip.
    textures = motion_pages(roots, hero, slot, motion)
    staged = folder / "motion.skel"
    shutil.copyfile(motion.skeleton, staged)
    shutil.copyfile(motion.atlas, staged.with_suffix(".atlas"))
    for name, texture in textures.items():
        shutil.copyfile(texture, folder/name)
    return staged
