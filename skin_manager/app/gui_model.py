"""Display-independent helpers used by :mod:`skin_manager.web_gui`.

The command line manager stores deliberately small JSON records.  This module
turns those records into the labels and groups needed by the GUI without
importing Tk (or otherwise requiring a display).  Keeping these operations
here also makes the slightly messy backwards-compatible catalog format easy
to test in a headless Python process.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence

from .hero_rules import OFFICIAL_HERO_IDS


# The game uses these lower-case identifiers.  Keep this list explicit rather
# than inferring "official" from a display name: a Workshop Mod can reuse a
# familiar name, and new Mod heroes must remain visible in their own section.
OFFICIAL_HERO_ORDER = {hero: index for index, hero in enumerate(OFFICIAL_HERO_IDS)}

# Chinese names are only a convenience for the list; an unknown/custom hero
# remains searchable by its original identifier.
HERO_DISPLAY_NAMES = {
    "astralfs": "黯星法师",
    "astraljk": "黯星JK",
    "hotaru": "夜萤",
    "mikof": "妖狐巫女",
    "ayamiko": "风佑之狐",
    "red_sikadi": "红斯卡蒂",
    "stars": "黯焰星魂",
    "abomination": "变形者",
    "antiquarian": "古董商",
    "arbalest": "弩手",
    "bounty_hunter": "赏金猎人",
    "crusader": "十字军",
    "duelist": "决斗家",
    "grave_robber": "盗墓贼",
    "hellion": "恶女",
    "highwayman": "强盗",
    "houndmaster": "驯兽师",
    "jester": "小丑",
    "man_at_arms": "老兵",
    "occultist": "神秘学者",
    "plague_doctor": "瘟疫医生",
    "runaway": "逃离者",
    "vestal": "修女",
    "leper": "麻风病人",
    "musketeer": "火枪手",
    "shieldbreaker": "破盾者",
    "flagellant": "苦修者",
    "dismas": "强盗",
    "rey": "十字军",
}


def hero_display_name(hero: Any) -> str:
    """Return a friendly label while retaining an unknown hero's ID."""

    value = str(hero or "").strip()
    if not value:
        return "未命名英雄"
    return HERO_DISPLAY_NAMES.get(value.lower(), value.replace("_", " ").title())


def _hero_id(value: Any) -> str:
    """Extract a hero identifier from either a string or a catalog record."""

    if isinstance(value, Mapping):
        for key in ("hero", "hero_id", "identifier", "id", "name"):
            candidate = _as_text(value.get(key))
            if candidate:
                return candidate
        return ""
    return _as_text(value)


def _source_hero_values(source: Mapping[str, Any]) -> list[Any]:
    """Read hero references from source records without losing display labels."""

    values: Any = source.get("heroes", source.get("hero_ids", []))
    if isinstance(values, Mapping) or isinstance(values, (str, bytes)):
        values = [values]
    if not isinstance(values, (list, tuple, set)) or not values:
        skins = source.get("skins", [])
        values = [
            item.get("hero", item.get("hero_id", "")) if isinstance(item, Mapping) else item
            for item in skins
        ] if isinstance(skins, list) else []
    return list(values) if isinstance(values, (list, tuple, set)) else []


def source_hero_ids(source: Mapping[str, Any]) -> List[str]:
    """Return unique hero IDs from a source's flexible catalog fields.

    Library records produced by different manager versions may store heroes
    as IDs, hero objects, or omit the field and expose only per-skin records.
    Keeping this normalization in the display model means the web UI can show
    the same location information for all of those records.
    """

    values = _source_hero_values(source)
    seen: set[str] = set()
    result: List[str] = []
    for value in values:
        hero = _hero_id(value)
        key = hero.casefold()
        if hero and key not in seen:
            result.append(hero)
            seen.add(key)
    return sorted(
        result,
        key=lambda value: (
            0 if value.casefold() in OFFICIAL_HERO_ORDER else 1,
            OFFICIAL_HERO_ORDER.get(value.casefold(), len(OFFICIAL_HERO_IDS)),
            value.casefold(),
        ),
    )


def source_hero_rows(source: Mapping[str, Any]) -> List[Dict[str, Any]]:
    """Return UI-ready hero records for one source."""

    labels: Dict[str, str] = {}
    for value in _source_hero_values(source):
        hero = _hero_id(value)
        if not hero or not isinstance(value, Mapping):
            continue
        label = _as_text(value.get("display_name")) or _as_text(value.get("displayName")) or _as_text(value.get("title"))
        if label:
            labels.setdefault(hero.casefold(), label)
    return [
        {
            "hero": hero,
            "id": hero,
            "display_name": labels.get(hero.casefold(), hero_display_name(hero)),
            "official": hero.casefold() in OFFICIAL_HERO_ORDER,
            "category": "official" if hero.casefold() in OFFICIAL_HERO_ORDER else "mod",
        }
        for hero in source_hero_ids(source)
    ]


def _source_count(source: Mapping[str, Any], count_keys: Sequence[str], list_keys: Sequence[str]) -> int:
    for key in count_keys:
        value = source.get(key)
        if isinstance(value, bool):
            continue
        try:
            count = int(value)
        except (TypeError, ValueError):
            continue
        if count >= 0:
            return count
    for key in list_keys:
        value = source.get(key)
        if isinstance(value, (list, tuple, set)):
            return len(value)
    return 0


def library_source_rows(catalog: Mapping[str, Any], hero: Any = None) -> List[Dict[str, Any]]:
    """Normalize manager-owned ``library`` sources for the library dialog.

    ``hero`` is optional for backwards compatibility.  Supplying it lets a
    caller render the same focused view as the hero workspace while retaining
    the complete source record for the advanced "view all" mode.
    """

    rows: List[Dict[str, Any]] = []
    wanted_hero = _as_text(hero).casefold()
    sources = catalog.get("sources", [])
    if not isinstance(sources, list):
        return rows
    for source in sources:
        if not isinstance(source, Mapping) or _as_text(source.get("kind")).casefold() != "library":
            continue
        hero_rows_value = source_hero_rows(source)
        if wanted_hero and wanted_hero not in {row["hero"].casefold() for row in hero_rows_value}:
            continue
        locations = source.get("skin_locations", [])
        normalized_locations = [dict(item) for item in locations if isinstance(item, Mapping)] if isinstance(locations, list) else []
        rows.append(
            {
                "id": _as_text(source.get("id")),
                "name": _as_text(source.get("name")) or _as_text(source.get("title")) or "未命名来源",
                "path": _as_text(source.get("library_path")) or _as_text(source.get("path")) or _as_text(source.get("source_path")),
                "heroes": hero_rows_value,
                "hero_ids": [row["hero"] for row in hero_rows_value],
                "hero_count": len(hero_rows_value) or _source_count(source, ("hero_count",), ("heroes",)),
                "skin_count": _source_count(source, ("skin_count", "skins_count"), ("skins",)),
                "pack_count": _source_count(source, ("pack_count", "packs_count"), ("packs",)),
                "skin_locations": normalized_locations,
                "removable": source.get("removable", True) is not False,
            }
        )
    rows.sort(key=lambda item: (str(item["name"]).casefold(), str(item["id"]).casefold()))
    return rows


def _as_text(value: Any) -> str:
    return str(value).strip() if value is not None else ""


def _pack_records(catalog: Mapping[str, Any]) -> List[Dict[str, Any]]:
    """Read explicit packs and old source-local packs, de-duplicated by ID."""

    records: List[Dict[str, Any]] = []
    seen = set()
    explicit = catalog.get("packs", [])
    if isinstance(explicit, list):
        for item in explicit:
            if not isinstance(item, Mapping) or not item.get("id"):
                continue
            key = _as_text(item.get("id"))
            if key not in seen:
                records.append(dict(item))
                seen.add(key)
    sources = catalog.get("sources", [])
    if isinstance(sources, list):
        for source in sources:
            if not isinstance(source, Mapping):
                continue
            source_packs = source.get("packs", [])
            if not isinstance(source_packs, list):
                continue
            for item in source_packs:
                if not isinstance(item, Mapping) or not item.get("id"):
                    continue
                key = _as_text(item.get("id"))
                if key not in seen:
                    records.append(dict(item))
                    seen.add(key)
    return records


def _source_by_id(catalog: Mapping[str, Any]) -> Dict[str, Mapping[str, Any]]:
    result: Dict[str, Mapping[str, Any]] = {}
    sources = catalog.get("sources", [])
    if not isinstance(sources, list):
        return result
    for source in sources:
        if isinstance(source, Mapping) and source.get("id"):
            result[_as_text(source.get("id"))] = source
    return result


def _warning_list(pack: Mapping[str, Any]) -> List[Dict[str, Any]]:
    raw = pack.get("shared_resource_warnings", pack.get("warnings", []))
    if not isinstance(raw, list):
        return []
    return [dict(item) for item in raw if isinstance(item, Mapping)]


def external_resource_roots(pack: Mapping[str, Any]) -> List[str]:
    """Return top-level non-``heroes`` resource roots for a pack.

    Newer catalogs may carry a precomputed list.  For existing catalogs we
    inspect only direct children, which is cheap even for a large Workshop
    Mod and is enough to warn that global files such as ``colours`` may
    conflict when several heroes are combined.
    """

    for key in ("external_resource_roots", "external_resources"):
        value = pack.get(key)
        if isinstance(value, list):
            return sorted({_as_text(item) for item in value if _as_text(item)})
    source_mod = _as_text(pack.get("source_mod", ""))
    if not source_mod:
        return []
    try:
        root = Path(source_mod)
        if not root.is_dir():
            return []
        excluded = {"heroes", ".git", "__pycache__"}
        names = [entry.name for entry in root.iterdir() if entry.is_dir() and entry.name.lower() not in excluded]
    except OSError:
        return []
    return sorted(names, key=str.lower)


def enrich_pack(pack: Mapping[str, Any], catalog: Optional[Mapping[str, Any]] = None) -> Dict[str, Any]:
    """Add source title/path and normalized warning fields without mutation."""

    result = dict(pack)
    source_id = _as_text(result.get("source_id"))
    source = _source_by_id(catalog or {}).get(source_id)
    if source is not None:
        result.setdefault("source_kind", _as_text(source.get("kind")))
        result.setdefault("source_title", _as_text(source.get("name")))
        result.setdefault("source_path", _as_text(source.get("path")))
        result.setdefault("published_file_id", _as_text(source.get("published_file_id")))
    result.setdefault("source_title", _as_text(result.get("source_name")) or source_id or "未知 Mod")
    result.setdefault("source_path", _as_text(result.get("source_mod")))
    result["shared_warnings"] = _warning_list(result)
    result["shared_resource_count"] = len(result["shared_warnings"])
    result["external_resource_roots"] = external_resource_roots(result)
    result["original_slots"] = [
        _as_text(slot)
        for slot in result.get("original_slots", result.get("slots", []))
        if _as_text(slot)
    ]
    result.update(pack_completeness(result))
    return result


def pack_completeness(pack: Mapping[str, Any]) -> Dict[str, Any]:
    """Describe the parts of a skeleton pack that can be inferred safely.

    Slot coverage is deliberately kept separate from resource completeness:
    a four-slot pack is broad in colour variation coverage, but it does not
    prove that the author supplied every optional icon or external resource.
    """

    raw_slots = pack.get("original_slots", pack.get("slots", []))
    values = raw_slots if isinstance(raw_slots, (list, tuple, set)) else []
    slots: list[str] = []
    seen: set[str] = set()
    for value in values:
        slot = _as_text(value).upper()
        if slot and slot not in seen:
            slots.append(slot)
            seen.add(slot)
    ordered_slots = sorted(slots, key=lambda value: (value not in {"A", "B", "C", "D"}, value))
    slot_count = len(ordered_slots)
    if set(ordered_slots) >= {"A", "B", "C", "D"}:
        coverage = "full"
        label = "四槽完整" if slot_count == 4 else f"四槽完整（共{slot_count}槽）"
        hint = "覆盖 A-D 四个原版槽位，槽位覆盖最完整。"
    elif slot_count >= 2:
        coverage = "multi"
        label = f"多槽（{slot_count} 槽）"
        hint = "提供多个槽位；未提供的槽位不会从旧皮肤自动补齐。"
    elif slot_count == 1:
        coverage = "single"
        label = f"单槽（{ordered_slots[0]}）"
        hint = "只提供一个槽位，不会自动复制到其他槽位。"
    else:
        coverage = "unknown"
        label = "槽位未知"
        hint = "没有读取到明确槽位信息，选择前建议先预览或检查来源。"

    shared = bool(pack.get("shared_warnings", pack.get("shared_resource_warnings", pack.get("warnings", []))))
    external = bool(pack.get("external_resource_roots", []))
    feature_tags = ["完整骨骼包"]
    if shared:
        feature_tags.append("含共享骨骼/特效")
    if external:
        feature_tags.append("含额外目录资源")
    return {
        "slot_count": slot_count,
        "slot_coverage": coverage,
        "completeness_label": label,
        "completeness_hint": hint,
        "feature_tags": feature_tags,
        "has_shared_resources": shared,
        "has_external_resources": external,
    }


def group_packs_by_hero(
    catalog: Mapping[str, Any], active_packs: Optional[Mapping[str, str]] = None
) -> Dict[str, List[Dict[str, Any]]]:
    """Group available complete skeleton packs by hero in stable order."""

    del active_packs  # accepted for callers that already have the config handy
    groups: Dict[str, List[Dict[str, Any]]] = {}
    for raw in _pack_records(catalog):
        hero = _as_text(raw.get("hero"))
        if not hero:
            continue
        groups.setdefault(hero, []).append(enrich_pack(raw, catalog))
    for hero, packs in groups.items():
        packs.sort(key=lambda item: (_as_text(item.get("source_title")).lower(), _as_text(item.get("id"))))
    return dict(sorted(groups.items(), key=lambda item: item[0].lower()))


def hero_rows(catalog: Mapping[str, Any], active_packs: Optional[Mapping[str, str]] = None) -> List[Dict[str, Any]]:
    """Build rows for the left-hand hero selector."""

    active = active_packs or {}
    groups = group_packs_by_hero(catalog, active)
    # Keep the complete official roster visible even before a skin pack has
    # been imported.  This gives the UI a stable place for newly installed
    # DLC heroes (and for future imports) instead of making them appear only
    # after their first selectable pack is discovered.
    heroes = set(OFFICIAL_HERO_IDS)
    heroes.update(groups)
    for hero in active:
        if _as_text(hero):
            heroes.add(_as_text(hero))
    rows: List[Dict[str, Any]] = []
    # Mod heroes are ordered after the fixed official roster.  The secondary
    # order is based on the stable hero ID so a rescan cannot reshuffle the UI.
    mod_heroes = sorted(
        (hero for hero in heroes if hero.casefold() not in OFFICIAL_HERO_ORDER),
        key=lambda value: value.casefold(),
    )
    mod_order = {hero: len(OFFICIAL_HERO_IDS) + index for index, hero in enumerate(mod_heroes)}
    for hero in sorted(
        heroes,
        key=lambda value: (
            0 if value.casefold() in OFFICIAL_HERO_ORDER else 1,
            OFFICIAL_HERO_ORDER.get(value.casefold(), mod_order.get(value, len(OFFICIAL_HERO_IDS))),
            value.casefold(),
        ),
    ):
        active_id = _as_text(active.get(hero))
        official = hero.casefold() in OFFICIAL_HERO_ORDER
        rows.append(
            {
                "hero": hero,
                "display_name": hero_display_name(hero),
                "official": official,
                "category": "official" if official else "mod",
                "order": OFFICIAL_HERO_ORDER.get(hero.casefold(), mod_order.get(hero, len(OFFICIAL_HERO_IDS))),
                "pack_count": len(groups.get(hero, [])),
                "active_pack_id": active_id,
                "active": bool(active_id),
                "label": f"{hero_display_name(hero)} ({hero})" + ("  ✓ 已活动" if active_id else ""),
            }
        )
    return rows


def filter_hero_rows(rows: Sequence[Mapping[str, Any]], query: Any) -> List[Dict[str, Any]]:
    """Filter hero rows by Chinese display name or original identifier."""

    needle = _as_text(query).casefold()
    if not needle:
        return [dict(row) for row in rows]
    return [
        dict(row)
        for row in rows
        if needle in _as_text(row.get("hero")).casefold()
        or needle in _as_text(row.get("display_name")).casefold()
        or needle in _as_text(row.get("label")).casefold()
    ]


def find_preview_path(pack: Mapping[str, Any]) -> Optional[Path]:
    """Find the first roster-portrait PNG in deterministic path order."""

    candidates: List[Path] = []
    raw_path = _as_text(pack.get("path"))
    if raw_path:
        candidates.append(Path(raw_path))
    for skin in pack.get("skins", []) if isinstance(pack.get("skins", []), list) else []:
        if isinstance(skin, Mapping) and _as_text(skin.get("path")):
            candidates.append(Path(_as_text(skin.get("path"))))
    seen = set()
    for root in candidates:
        try:
            resolved = root.resolve()
        except OSError:
            resolved = root
        if resolved in seen or not root.is_dir():
            continue
        seen.add(resolved)
        try:
            # Standard portraits live directly in a skin folder; avoid walking
            # every animation and FX file just to locate one small portrait.
            direct = sorted(root.glob("*portrait_roster*.png"), key=lambda item: item.as_posix().lower())
            slots = sorted((p for p in root.iterdir() if p.is_dir() and p.name.startswith(str(pack.get("hero", "")) + "_")),
                           key=lambda item: item.name.lower())
            files = direct + [p for slot in slots for p in sorted(slot.glob("*portrait_roster*.png"))]
            if not files:
                files = sorted((p for p in root.rglob('*')
                                if 'portrait_roster' in p.name.casefold() and p.suffix.casefold() == '.png'),
                               key=lambda item: item.as_posix().lower())
        except OSError:
            continue
        for path in files:
            if "portrait_roster" in path.name.casefold() and path.suffix.casefold() == ".png" and path.is_file():
                try:
                    path.resolve().relative_to(resolved)
                except (ValueError, OSError):
                    continue
                return path
    return None


def preview_dimensions(path: Optional[Path]) -> Optional[tuple[int, int]]:
    """Read PNG dimensions without adding an image-library dependency.

    Roster previews are small PNG files.  Reading only the signature and IHDR
    header keeps scanning cheap while allowing the web UI to retain optional
    native-shape metadata for future styling.
    """

    if path is None or not path.is_file():
        return None
    try:
        with path.open("rb") as handle:
            header = handle.read(24)
    except OSError:
        return None
    if len(header) < 24 or header[:8] != b"\x89PNG\r\n\x1a\n" or header[12:16] != b"IHDR":
        return None
    width = int.from_bytes(header[16:20], "big")
    height = int.from_bytes(header[20:24], "big")
    return (width, height) if width > 0 and height > 0 else None


def preview_shape(path: Optional[Path]) -> Optional[str]:
    """Return a coarse native orientation used as an optional CSS hook."""

    dimensions = preview_dimensions(path)
    if not dimensions:
        return None
    width, height = dimensions
    ratio = width / height
    if ratio >= 1.25:
        return "wide"
    if ratio <= 0.8:
        return "tall"
    return "square"


def pack_label(pack: Mapping[str, Any]) -> str:
    """Short radio/list label containing the Mod title and source ID."""

    title = _as_text(pack.get("source_title")) or _as_text(pack.get("source_name")) or "未知 Mod"
    source_id = _as_text(pack.get("source_id"))
    return f"{title}  [{source_id or '无 ID'}]"


def pack_details(pack: Mapping[str, Any], catalog: Optional[Mapping[str, Any]] = None) -> Dict[str, Any]:
    """Return normalized, UI-ready details for one skeleton pack."""

    value = enrich_pack(pack, catalog)
    slots = value.get("original_slots", [])
    warnings = value.get("shared_warnings", [])
    preview_path = find_preview_path(value)
    dimensions = preview_dimensions(preview_path)
    return {
        "hero": _as_text(value.get("hero")),
        "title": _as_text(value.get("source_title")) or "未知 Mod",
        "source_id": _as_text(value.get("source_id")),
        "source_kind": _as_text(value.get("source_kind")),
        "pack_id": _as_text(value.get("id")),
        "source_dir": _as_text(value.get("source_path")) or _as_text(value.get("source_mod")),
        "hero_dir": _as_text(value.get("path")),
        "original_slots": list(slots),
        "slot_label": ", ".join(slots) if slots else "无",
        "shared_warnings": warnings,
        "shared_resource_count": len(warnings),
        "shared_resource_paths": [_as_text(item.get("path")) for item in warnings if _as_text(item.get("path"))],
        "external_resource_roots": list(value.get("external_resource_roots", [])),
        "slot_count": int(value.get("slot_count", len(slots)) or 0),
        "slot_coverage": _as_text(value.get("slot_coverage")),
        "completeness_label": _as_text(value.get("completeness_label")) or "槽位未知",
        "completeness_hint": _as_text(value.get("completeness_hint")),
        "feature_tags": list(value.get("feature_tags", ["完整骨骼包"])),
        "has_shared_resources": bool(value.get("has_shared_resources")),
        "has_external_resources": bool(value.get("has_external_resources")),
        "preview_path": preview_path,
        "preview_dimensions": list(dimensions) if dimensions else [],
        "preview_shape": preview_shape(preview_path),
        "label": pack_label(value),
        "removable": _as_text(value.get("source_kind")).casefold() == "library",
    }


def active_config_summary(
    catalog: Mapping[str, Any],
    active_packs: Optional[Mapping[str, str]],
    output_path: Optional[Any] = None,
) -> str:
    """Produce the concise summary shown before a build and in the GUI."""

    active = active_packs or {}
    by_id = {_as_text(pack.get("id")): enrich_pack(pack, catalog) for pack in _pack_records(catalog)}
    lines = ["当前活动骨骼配置"]
    if not active:
        lines.append("（没有活动骨骼包；构建时将不会生成骨骼配置）")
    else:
        for hero in sorted(active, key=str.lower):
            pack_id = _as_text(active.get(hero))
            pack = by_id.get(pack_id)
            if pack is None:
                lines.append(f"- {hero_display_name(hero)} ({hero})：找不到 {pack_id or '空 ID'}")
                continue
            title = _as_text(pack.get("source_title")) or _as_text(pack.get("source_name")) or "未知 Mod"
            slots = ", ".join(_as_text(item) for item in pack.get("original_slots", [])) or "无"
            lines.append(f"- {hero_display_name(hero)} ({hero})：{title}；原槽位 {slots}")
            lines.append(f"  ID：{pack_id}")
    if output_path is not None:
        lines.append(f"生成目录：{Path(output_path)}")
    return "\n".join(lines)


# Small aliases make the model convenient for callers and keep the public
# vocabulary readable in tests and future front ends.
group_packs = group_packs_by_hero
build_active_summary = active_config_summary
choose_preview = find_preview_path


__all__ = [
    "HERO_DISPLAY_NAMES",
    "OFFICIAL_HERO_IDS",
    "OFFICIAL_HERO_ORDER",
    "active_config_summary",
    "build_active_summary",
    "choose_preview",
    "enrich_pack",
    "external_resource_roots",
    "filter_hero_rows",
    "find_preview_path",
    "group_packs",
    "group_packs_by_hero",
    "hero_display_name",
    "hero_rows",
    "library_source_rows",
    "pack_details",
    "pack_completeness",
    "pack_label",
    "preview_dimensions",
    "preview_shape",
    "source_hero_ids",
    "source_hero_rows",
]
