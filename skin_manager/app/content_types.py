"""Describe content for selection without changing import or build semantics."""
from __future__ import annotations

import re
from pathlib import PurePosixPath
from typing import Iterable


CATEGORY_LABELS = {
    "rules": "玩法调整",
    "trinket": "饰品与装备",
    "quirk": "怪癖与养成",
    "enemy": "敌人与战斗扩展",
    "patch": "遭遇与规则补丁",
    "hero_addon": "角色附加皮肤",
    "monster_skin": "怪物外观",
    "town_building": "城镇与建筑",
    "ui": "界面与加载图",
    "dungeon": "地牢场景",
    "audio": "音频",
    "other": "其他内容",
}


CONTENT_NOTES = {
    "1439812609": "每位英雄可装备 4 件饰品，冒险与补给背包扩至 24 格。可与物品堆叠一起启用。缩回原版槽位前，先在庄园卸下第 3、4 格饰品。",
    "840387268": "调整任务物品、木柴、狗粮等物品的堆叠上限。可与 4 饰品槽／24 格背包一起启用。",
    "840391233": "解除高等级英雄对低级任务的等级限制。",
    "2455714793": "增加好感度怪癖、信物与掉落。含这些内容的存档应保留此包。",
    "1111555280": "正负怪癖各最多 7 个，各可锁定 7 个。可与 4 饰品槽／24 格背包一起启用。",
    "963550890": "四类传家宝按 1∶1 兑换，并含农庄碎片兑换文件。农庄部分待游戏验证。",
    "2519188875": "需要先勾选「谢肉祭游荡 Boss」，用于降低其遭遇概率。",
    "2424241079": "与「星空夜愿 2.5」有重复饰品编号，请二选一。",
    "2661919646": "与旧版「星空夜愿」二选一。此版也带怪物、遭遇及地牢资源。",
    "2655362191": "作者要求 Skadi 职业。七件饰品中有六件限定 skadi，红斯卡蒂的职业 ID 为 red_sikadi。",
    "2826736669": "37 件饰品中有一件限定黯焰星魂（stars）。该职业有本地来源，未加入已验证预设。",
    "3006239689": "33 件饰品中有 11 件限定职业。作者还列出 Glossary Compatibility Fix，用于显示新增词条。风佑之狐有本地来源，未加入已验证预设。",
}


def content_selection_issue(selected_workshop_ids: set[str], changed_id: str | None = None) -> str:
    if changed_id in (None, "2508871194", "2519188875"):
        if "2519188875" in selected_workshop_ids and "2508871194" not in selected_workshop_ids:
            return "「谢肉祭降低出现率」需要「谢肉祭游荡 Boss」。请先启用主体，或取消补丁。"
    if changed_id in (None, "2424241079", "2661919646"):
        if {"2424241079", "2661919646"} <= selected_workshop_ids:
            return "「星空夜愿」旧版与 2.5 版包含相同饰品编号，请只选择其中一版。"
    return ""


def describe_content(paths: Iterable[str], title: str = "", *, variant: bool = False) -> dict:
    """Use runtime file evidence; labels are descriptions, not compatibility checks.

    An info file alone cannot distinguish an enemy skin from a new enemy.
    Encounter/AI definitions are stronger evidence of a battle extension.
    """
    files = [PurePosixPath(str(p).replace("\\", "/")) for p in paths]
    names = [p.as_posix().casefold() for p in files]
    roots = {p.parts[0].casefold() for p in files if p.parts}
    trinkets = any(n.endswith(".entries.trinkets.json") for n in names)
    quirks = any(n.endswith((".quirk_library.json", ".quirk_act_outs.json")) for n in names)
    encounters = any(n.endswith(".mash.darkest") for n in names)
    rules = any(
        (n.startswith("inventory/") and ".inventory." in n)
        or n.endswith(("quest.restriction.json", "heirloom_exchange.json", ".rules.json"))
        for n in names
    )
    brains = any(n.endswith(".monster_brains.json") for n in names)
    enemies = "monsters" in roots
    hero_files = [p for p in files if p.parts and p.parts[0].casefold() == "heroes"]
    hero_ids = sorted({p.parts[1] for p in hero_files if len(p.parts) > 2})
    hero_info = any(n.startswith("heroes/") and n.endswith(".info.darkest") for n in names)
    visuals = {p.parts[0].casefold() for p in files if p.suffix.casefold() in {".png", ".jpg", ".jpeg", ".webp"}}
    ui = bool(visuals.intersection({"panels", "loading_screen", "overlays", "fonts", "shared"})) or "fe_flow" in roots
    scenery = "dungeons" in visuals
    town = any(n.startswith("campaign/town/") for n in names)
    audio = "audio" in roots or any(p.suffix.casefold() in {".bank", ".fev", ".fsb", ".ogg", ".wav", ".mp3"} for p in files)
    unadapted = any(len(p.parts) > 3 and p.parts[2].startswith("Z_") and p.parts[3] == "anim" for p in hero_files)
    standard_slot = any(len(p.parts) > 3 and re.fullmatch(re.escape(p.parts[1]) + r"_[A-Z]", p.parts[2]) and p.parts[3] == "anim" for p in hero_files)

    if quirks and not trinkets:
        category = "quirk"
    elif quirks and encounters:
        category = "quirk"
    elif enemies and encounters:
        category = "enemy"
    elif trinkets:
        category = "trinket"
    elif rules:
        category = "rules"
    elif hero_files:
        category = "hero_addon"
    elif enemies:
        category = "enemy" if brains and not variant else "monster_skin"
    elif encounters and not (ui or scenery or town):
        category = "patch"
    elif town:
        category = "town_building"
    elif audio:
        category = "audio"
    elif ui:
        category = "ui"
    elif "dungeons" in roots:
        category = "dungeon"
    else:
        words = set(re.sub(r"[^a-z0-9]+", " ", title.casefold()).split())
        if words.intersection({"trinket", "trinkets"}):
            category = "trinket"
        elif words.intersection({"monster", "monsters", "hag", "gargoyle", "ectoplasm", "slimegirl"}):
            category = "monster_skin"
        elif words.intersection({"sound", "sounds", "music", "voice", "audio"}):
            category = "audio"
        else:
            category = "other"

    features = []
    for present, label in [
        (trinkets, "饰品"), (quirks, "怪癖"),
        (enemies, "敌人资源"), (brains, "战斗 AI"), (encounters, "遭遇规则"),
        (rules, "游戏规则"),
        (bool(hero_files), "角色资源"), (town, "城镇"), (ui, "界面"),
        (scenery, "地牢场景"), (audio, "音频"),
    ]:
        if present:
            features.append(label)
    gameplay = trinkets or quirks or encounters or brains or hero_info or rules
    summaries = {
        "rules": "调整背包、装备栏、任务、怪癖上限或兑换规则。",
        "trinket": "增加或修改饰品，可能同时带有特效、怪癖或战斗配套内容。",
        "quirk": "增加或修改怪癖及相关玩法，按完整包启用。",
        "enemy": "包含敌人和战斗配置，会影响战斗或遭遇内容。",
        "patch": "修改遭遇或规则；启用前请核对需要配合的主体。",
        "hero_addon": "角色的附加资源，需要与对应职业主体配套使用。",
        "monster_skin": "以怪物外观为主，可能附带模型及配套定义。",
        "town_building": "包含城镇、建筑或相关界面资源。",
        "ui": "包含界面或加载画面资源。",
        "dungeon": "包含地牢场景或地图资源。",
        "audio": "包含音效、语音或音乐资源。",
        "other": "尚未确定主要用途，选择前请查看包含内容。",
    }
    summary = summaries[category]
    if gameplay and category in {"ui", "dungeon", "audio", "town_building", "monster_skin"}:
        summary += "同时包含玩法配置，请查看内容标签。"
    needs_adaptation = category == "hero_addon" and unadapted and not standard_slot and not hero_info
    return {
        "category": category,
        "category_label": CATEGORY_LABELS[category],
        "content_tags": features,
        "content_summary": summary,
        "has_gameplay": bool(gameplay),
        "needs_adaptation": needs_adaptation,
        "related_heroes": hero_ids if category == "hero_addon" else [],
        "selection_note": "原包使用非标准皮肤槽，请在角色总览选择已经适配的完整组合。" if needs_adaptation else "",
    }
