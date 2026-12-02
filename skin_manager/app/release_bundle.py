"""Create a manifest-driven, portable skin-manager release bundle.

Nothing is exported merely because it happens to be installed. Every asset
source must be listed with ``include: true`` and ``permission: authorized`` in
the release manifest. This also prevents accidental copying of official DLC
remnants from a managed library.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import sys
import tempfile
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

if __package__ in {None, ""}:  # direct ``python app/release_bundle.py``
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from skin_manager.file_ops import is_link

SCHEMA_VERSION = 1
DIRECT_DLC_HEROES = frozenset({"flagellant", "musketeer", "duelist", "runaway", "shieldbreaker"})
MANAGER_FILES = (
    "LICENSE", "README.md", "docs/SHARING.md", "__init__.py", "app/__main__.py",
    "app/skin_manager.py", "app/gui_model.py", "app/web_gui.py", "app/release_bundle.py",
    "app/environment.py", "app/hero_presets.py", "app/hero_rules.py", "app/content_types.py",
    "app/deployment.py", "app/deduplication.py", "app/file_ops.py", "app/windows.py", "app/localization.py",
    "tools/skin_adaptation/README.md", "tools/skin_adaptation/preview_runtime.py",
    "tools/skin_adaptation/inline_clip.py", "tools/skin_adaptation/motion_sources.py",
    "tools/skin_adaptation/preview_workspace.py", "tools/skin_adaptation/spine_tool.py",
    "tools/skin_adaptation/viewer.py", "tools/skin_adaptation/java/InlineClip.java",
    "tools/skin_adaptation/java/ViewerLauncher.java", "tools/skin_adaptation/java/classes/InlineClip.class",
    "tools/skin_adaptation/java/classes/InlineClip$Page.class", "tools/skin_adaptation/java/classes/ViewerLauncher.class",
    "scripts/launch_web_gui.zsh", "启动皮肤管理器.command", "app/app_icon.svg",
)
MANAGER_DIRS = ("app/web", "Darkest Dungeon Skin Manager.app")


class BundleError(RuntimeError):
    """A release cannot be produced without risking an incomplete bundle."""


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise BundleError(f"无法读取 JSON: {path}: {exc}") from exc


def _write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def _safe_source_tree(source: Path) -> None:
    if not source.is_dir() or is_link(source):
        raise BundleError(f"来源目录不存在或是符号链接: {source}")
    for current, dirs, files in os.walk(source, topdown=True, followlinks=False):
        current_path = Path(current)
        for name in (*dirs, *files):
            candidate = current_path / name
            if is_link(candidate):
                raise BundleError(f"来源包含符号链接，已停止导出: {candidate}")


def _copy_tree(source: Path, target: Path) -> None:
    _safe_source_tree(source)
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(source, target, symlinks=False)


def _clean_name(value: str) -> str:
    text = re.sub(r"[^A-Za-z0-9._-]+", "_", value).strip("._")
    return text[:64] or "source"


def _bundle_name(source_id: str) -> str:
    digest = hashlib.sha256(source_id.encode("utf-8")).hexdigest()[:12]
    return f"bundle_{_clean_name(source_id.split(':', 1)[0])}_{digest}"


def _under(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except ValueError:
        return False


def _workshop_url(record: Mapping[str, Any]) -> str:
    published = str(record.get("published_file_id", "") or "").strip()
    if published.isdigit():
        return f"https://steamcommunity.com/sharedfiles/filedetails/?id={published}"
    source_id = str(record.get("id", ""))
    workshop_id = source_id.removeprefix("workshop:") if source_id.startswith("workshop:") else ""
    if workshop_id.isdigit():
        return f"https://steamcommunity.com/sharedfiles/filedetails/?id={workshop_id}"
    return ""


def _permission_hint(record: Mapping[str, Any]) -> tuple[str, str]:
    """Flag explicit anti-redistribution language for human review."""
    source_path = Path(str(record.get("path", ""))).expanduser()
    project = source_path / "project.xml"
    try:
        text = project.read_text(encoding="utf-8", errors="ignore").casefold()
    except OSError:
        return "needs-review", ""
    phrases = {
        "not possible to authorize any reproduction": "来源说明写明无法授权再复制",
        "请不要随意传播": "来源说明要求不要随意传播",
        "do not reupload": "来源说明禁止重新上传",
        "no reupload": "来源说明禁止重新上传",
        "禁止转载": "来源说明禁止转载",
    }
    for phrase, note in phrases.items():
        if phrase in text:
            return "prohibited-by-source", note
    return "needs-review", ""


def write_draft_manifest(
    game_root: Path | str, destination: Path | str, *, recommended_only: bool = False
) -> Path:
    """Write a review inventory. Draft entries are never exportable as-is."""
    root = Path(game_root).expanduser().resolve()
    manager = root / "skin_manager"
    catalog = _read_json(manager / "catalog.json")
    config = _read_json(manager / "config.json")
    active_source_ids = {
        str(pack_id).rsplit(":", 1)[0]
        for pack_id in dict(config.get("active_packs", {})).values()
        if ":" in str(pack_id)
    }
    selected_content_ids = {
        str(source_id)
        for source_id, selected in dict(config.get("content_selections", {})).items()
        if selected
    }

    def entries(key: str) -> list[dict[str, Any]]:
        result: list[dict[str, Any]] = []
        for raw in catalog.get(key, []):
            if not isinstance(raw, Mapping) or not raw.get("id"):
                continue
            source_id = str(raw["id"])
            currently_recommended = (
                source_id in active_source_ids if key == "sources" else source_id in selected_content_ids
            )
            if recommended_only and not currently_recommended:
                continue
            permission, permission_note = _permission_hint(raw)
            result.append({
                "id": source_id,
                "name": str(raw.get("name", source_id)),
                "include": False,
                "permission": permission,
                "author": "",
                "source_url": _workshop_url(raw),
                "permission_note": permission_note,
                "content_rating": "unknown",
                "currently_recommended": currently_recommended,
            })
        return result

    value = {
        "schema_version": SCHEMA_VERSION,
        "release": {
            "title": "Darkest Dungeon Skin Collection",
            "version": "0.1.0",
            "platform": "macos-steam",
            "content_rating": "unrated",
        },
        "sources": entries("sources"),
        "content_sources": entries("content_sources"),
        "base_mods": [],
        "notes": [
            "把确认可再分发的条目设为 include=true、permission=authorized，并填写作者与来源。",
            "整合版或修复版需要确认授权覆盖其包含的全部第三方素材。",
        ],
    }
    target = Path(destination).expanduser().resolve()
    _write_json(target, value)
    return target


def _manifest_entries(manifest: Mapping[str, Any], key: str) -> list[Mapping[str, Any]]:
    raw_entries = manifest.get(key, [])
    if not isinstance(raw_entries, list):
        raise BundleError(f"发布清单 {key} 必须是列表")
    included: list[Mapping[str, Any]] = []
    seen: set[str] = set()
    for raw in raw_entries:
        if not isinstance(raw, Mapping):
            raise BundleError(f"发布清单 {key} 含无效条目")
        source_id = str(raw.get("id", "")).strip()
        if not source_id:
            raise BundleError(f"发布清单 {key} 含空来源 ID")
        if source_id in seen:
            raise BundleError(f"发布清单重复来源: {source_id}")
        seen.add(source_id)
        if not bool(raw.get("include", False)):
            continue
        if str(raw.get("permission", "")).casefold() != "authorized":
            raise BundleError(f"来源已勾选但未标记为 authorized: {source_id}")
        if not str(raw.get("author", "")).strip():
            raise BundleError(f"来源已勾选但未填写作者: {source_id}")
        included.append(raw)
    return included


def _catalog_index(catalog: Mapping[str, Any], key: str) -> dict[str, Mapping[str, Any]]:
    return {
        str(raw["id"]): raw
        for raw in catalog.get(key, [])
        if isinstance(raw, Mapping) and raw.get("id")
    }


def _allowed_source_roots(game_root: Path, catalog: Mapping[str, Any]) -> list[Path]:
    manager = game_root / "skin_manager"
    roots = [manager / "library", manager / "content_library"]
    workshop = str(catalog.get("workshop_root", "") or "").strip()
    if workshop:
        roots.append(Path(workshop).expanduser())
    roots.extend(Path(str(item)).expanduser() for item in catalog.get("mods_roots", []) if str(item).strip())
    return [path.resolve() for path in roots]


def _copy_selected_sources(
    game_root: Path,
    catalog: Mapping[str, Any],
    manifest: Mapping[str, Any],
    key: str,
    target_root: Path,
) -> tuple[dict[str, str], list[dict[str, Any]]]:
    catalog_by_id = _catalog_index(catalog, key)
    allowed_roots = _allowed_source_roots(game_root, catalog)
    managed_root = game_root / "skin_manager" / ("library" if key == "sources" else "content_library")
    prefix = "library" if key == "sources" else "content"
    source_map: dict[str, str] = {}
    notices: list[dict[str, Any]] = []
    for entry in _manifest_entries(manifest, key):
        source_id = str(entry["id"])
        record = catalog_by_id.get(source_id)
        if record is None:
            raise BundleError(f"发布清单来源不在当前 catalog: {source_id}")
        source_path = Path(str(record.get("path", ""))).expanduser().resolve()
        if not any(_under(source_path, root) for root in allowed_roots):
            raise BundleError(f"来源不在允许的管理库、Workshop 或 Mods 根目录: {source_id}")
        if _under(source_path, managed_root):
            relative = source_path.relative_to(managed_root.resolve())
            if len(relative.parts) != 1:
                raise BundleError(f"管理库来源不是直接子目录: {source_id}")
            target_name = relative.name
            translated_id = source_id
        else:
            target_name = _bundle_name(source_id)
            translated_id = f"{prefix}:{target_name}"
        _copy_tree(source_path, target_root / target_name)
        source_map[source_id] = translated_id
        notices.append({
            "id": source_id,
            "bundled_id": translated_id,
            "name": str(entry.get("name") or record.get("name") or source_id),
            "author": str(entry.get("author", "")).strip(),
            "source_url": str(entry.get("source_url", "") or _workshop_url(record)).strip(),
            "permission": "authorized",
            "permission_note": str(entry.get("permission_note", "")).strip(),
            "content_rating": str(entry.get("content_rating", "unknown")),
            "direct_dlc_target": str(record.get("direct_dlc_target", "") or ""),
            "variant_label": str(record.get("variant_label", "") or ""),
            "category": str(record.get("category", "") or ""),
            "profiles": [
                {
                    "hero": str(pack.get("hero", "")),
                    "slots": [str(slot) for slot in pack.get("slots", [])],
                }
                for pack in record.get("packs", [])
                if isinstance(pack, Mapping) and pack.get("hero")
            ],
        })
    return source_map, notices


def _translate_pack_id(pack_id: str, source_map: Mapping[str, str]) -> str | None:
    parts = str(pack_id).split(":")
    if len(parts) < 3:
        return None
    source_id = ":".join(parts[:-1])
    translated = source_map.get(source_id)
    return f"{translated}:{parts[-1]}" if translated else None


def _recommended_config(
    config: Mapping[str, Any],
    catalog: Mapping[str, Any],
    source_map: Mapping[str, str],
    content_map: Mapping[str, str],
    base_mods: Sequence[str],
) -> dict[str, Any]:
    active: dict[str, str] = {}
    for hero, pack_id in dict(config.get("active_packs", {})).items():
        if str(hero).casefold() in DIRECT_DLC_HEROES:
            continue
        translated = _translate_pack_id(str(pack_id), source_map)
        if translated:
            active[str(hero)] = translated
    content_index = _catalog_index(catalog, "content_sources")
    content: dict[str, bool] = {}
    selections = dict(config.get("content_selections", {}))
    for source_id, translated_id in content_map.items():
        selected = bool(selections.get(source_id, False))
        if str(content_index.get(source_id, {}).get("direct_dlc_target", "") or ""):
            selected = False
        content[translated_id] = selected
    return {
        "schema_version": SCHEMA_VERSION,
        "selections": {},
        "active_packs": active,
        "content_selections": content,
        "base_mods": list(base_mods),
    }


def _copy_manager(game_root: Path, bundle_root: Path) -> None:
    source_root = game_root / "skin_manager"
    target_root = bundle_root / "skin_manager"
    target_root.mkdir(parents=True, exist_ok=True)
    for filename in MANAGER_FILES:
        source = source_root / filename
        if not source.is_file():
            raise BundleError(f"管理器文件缺失: {source}")
        destination = target_root / filename
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, destination)
    for dirname in MANAGER_DIRS:
        source = source_root / dirname
        if not source.is_dir():
            raise BundleError(f"管理器目录缺失: {source}")
        _copy_tree(source, target_root / dirname)
    (target_root / "library").mkdir()
    (target_root / "content_library").mkdir()


def _copy_authorized_base_mods(
    game_root: Path, manifest: Mapping[str, Any], bundle_root: Path
) -> tuple[list[str], list[dict[str, Any]]]:
    entries = _manifest_entries(manifest, "base_mods")
    if not entries:
        return [], []
    try:
        from .skin_manager import resolve_base_mod_sources  # type: ignore
    except ImportError:  # pragma: no cover
        from skin_manager.skin_manager import resolve_base_mod_sources  # type: ignore
    identifiers = [str(entry["id"]) for entry in entries]
    resolution = resolve_base_mod_sources(game_root, identifiers)
    records = {str(record.get("id", "")): record for record in resolution.get("sources", [])}
    target_root = bundle_root / "skin_manager" / "base_mods"
    notices: list[dict[str, Any]] = []
    for entry in entries:
        identifier = str(entry["id"])
        record = records.get(identifier)
        if not record or not record.get("found"):
            raise BundleError(f"已授权基础 Mod 不可用: {identifier}")
        _copy_tree(Path(str(record["path"])), target_root / identifier)
        notices.append({
            "id": identifier,
            "name": str(entry.get("name", identifier)),
            "author": str(entry.get("author", "")).strip(),
            "source_url": str(entry.get("source_url", "")).strip(),
            "permission": "authorized",
            "permission_note": str(entry.get("permission_note", "")).strip(),
            "content_rating": str(entry.get("content_rating", "unknown")),
        })
    return identifiers, notices


def _write_notices(bundle_root: Path, notices: Iterable[Mapping[str, Any]]) -> None:
    lines = ["# Third-party content notices", "", "Only entries explicitly marked as authorized were bundled.", ""]
    for item in notices:
        lines.extend([
            f"## {item.get('name') or item.get('id')}", "",
            f"- ID: `{item.get('id', '')}`",
            f"- Author: {item.get('author', '')}",
            f"- Source: {item.get('source_url', '') or 'not recorded'}",
            f"- Permission: {item.get('permission', '')}",
            f"- Permission note: {item.get('permission_note', '') or 'not recorded'}",
            f"- Content rating: {item.get('content_rating', 'unknown')}", "",
        ])
    (bundle_root / "THIRD_PARTY_NOTICES.md").write_text("\n".join(lines), encoding="utf-8")


def _slot_summary(slots: Sequence[Any]) -> str:
    values = [str(slot).upper() for slot in slots if str(slot).strip()]
    if values[:4] == ["A", "B", "C", "D"] and len(values) == 4:
        return "A–D（四槽完整）"
    if len(values) == 1:
        return f"{values[0]}（单槽）"
    return f"{', '.join(values)}（多槽）" if values else "槽位未标明"


def _write_skin_list(
    bundle_root: Path,
    hero_notices: Sequence[Mapping[str, Any]],
    content_notices: Sequence[Mapping[str, Any]],
) -> None:
    try:
        from .gui_model import HERO_DISPLAY_NAMES, OFFICIAL_HERO_ORDER  # type: ignore
    except ImportError:  # pragma: no cover
        from gui_model import HERO_DISPLAY_NAMES, OFFICIAL_HERO_ORDER  # type: ignore

    grouped: dict[str, list[tuple[Mapping[str, Any], Mapping[str, Any]]]] = {}
    for notice in hero_notices:
        for profile in notice.get("profiles", []):
            if not isinstance(profile, Mapping) or not profile.get("hero"):
                continue
            hero = str(profile["hero"])
            grouped.setdefault(hero, []).append((notice, profile))

    lines = [
        "# 皮肤列表",
        "",
        f"本包包含 **{len(hero_notices)} 个英雄皮肤来源**和 **{len(content_notices)} 个怪物皮肤来源**。",
        "",
        "推荐组合只会自动选择普通英雄；苦修者、火枪手、决斗家、逃离者、破盾者以及 CC/COM 怪物内容需要按安装说明另行处理。",
        "",
        "## 英雄皮肤",
        "",
    ]
    hero_order = lambda item: (OFFICIAL_HERO_ORDER.get(item[0].casefold(), 999), item[0].casefold())
    for hero, records in sorted(grouped.items(), key=hero_order):
        display = HERO_DISPLAY_NAMES.get(hero.casefold(), hero)
        direct = " · 官方 DLC 直装" if hero.casefold() in DIRECT_DLC_HEROES else ""
        lines.extend([f"### {display} (`{hero}`){direct}", ""])
        for notice, profile in sorted(records, key=lambda item: str(item[0].get("name", "")).casefold()):
            name = str(notice.get("name") or notice.get("id"))
            slots = _slot_summary(profile.get("slots", []))
            url = str(notice.get("source_url", "") or "")
            source = f" · [原始页面]({url})" if url else ""
            lines.append(f"- {name} — {slots}{source}")
        lines.append("")

    lines.extend(["## 怪物皮肤", ""])
    for notice in sorted(content_notices, key=lambda item: str(item.get("name", "")).casefold()):
        name = str(notice.get("name") or notice.get("id"))
        label = str(notice.get("variant_label", "") or notice.get("content_rating", "unknown"))
        target = str(notice.get("direct_dlc_target", "") or "")
        direct = " · CC/COM 官方 DLC 直装" if target else ""
        url = str(notice.get("source_url", "") or "")
        source = f" · [原始页面]({url})" if url else ""
        lines.append(f"- {name} — {label}{direct}{source}")
    lines.extend([
        "",
        "## 说明",
        "",
        "- `四槽完整` 表示该来源提供 A–D；单槽或多槽来源不会被自动复制成其他槽位。",
        "- 同一英雄可以有多个来源，打开管理器即可查看预览并选择喜欢的版本。",
        "- 详细作者、授权与稳定来源 ID 见 `THIRD_PARTY_NOTICES.md` 和 `release-manifest.json`。",
    ])
    (bundle_root / "SKIN_LIST.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def _write_bundle_readme(bundle_root: Path, release: Mapping[str, Any]) -> None:
    title = str(release.get("title", "Darkest Dungeon Skin Collection"))
    version = str(release.get("version", "unversioned"))
    rating = str(release.get("content_rating", "unrated"))
    lines = [
        f"# {title}", "", f"Version: {version}  ", f"Content rating: {rating}", "",
        "适用于 macOS Steam 版 Darkest Dungeon 1。把本目录中的 `skin_manager/` 复制到游戏根目录。", "",
        "首次启动后先重新扫描，再构建普通英雄和普通怪物内容。五个官方 DLC 直装英雄不会预先设为活动；请在完全退出游戏后逐个手动激活。CC/COM 怪物直装内容也不会默认启用。", "",
        "本包不包含游戏本体、官方 DLC、用户备份、回收区、当前机器配置或未列入授权清单的来源。作者和来源见 `THIRD_PARTY_NOTICES.md`。",
        "",
        "完整收录列表见 `SKIN_LIST.md`。",
    ]
    (bundle_root / "README.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def _validate_output(game_root: Path, output: Path) -> None:
    protected = [
        game_root / "skin_manager", game_root / "_osx", game_root / "_osxnosteam",
        game_root / "original_dlc_A-I_backup_2026-09-02",
    ]
    if output == game_root or _under(game_root, output) or any(_under(output, root) for root in protected):
        raise BundleError("输出目录不能是游戏根、其父目录、管理器、游戏数据或备份目录")
    if _under(output, game_root) and output.parent != game_root:
        raise BundleError("游戏根内的输出目录必须是游戏根的直接子目录")


def build_bundle(
    game_root: Path | str,
    output: Path | str,
    *,
    manifest_path: Path | str,
    make_zip: bool = False,
    force: bool = False,
) -> Path:
    game_root = Path(game_root).expanduser().resolve()
    output = Path(output).expanduser().resolve()
    manifest_file = Path(manifest_path).expanduser().resolve()
    manager_root = game_root / "skin_manager"
    if not game_root.is_dir():
        raise BundleError(f"游戏根目录不存在: {game_root}")
    _validate_output(game_root, output)
    if output.exists() and not force:
        raise BundleError(f"输出已存在（如需覆盖请使用 --force）: {output}")
    catalog = _read_json(manager_root / "catalog.json")
    config = _read_json(manager_root / "config.json")
    manifest = _read_json(manifest_file)
    if not isinstance(manifest, Mapping) or manifest.get("schema_version") != SCHEMA_VERSION:
        raise BundleError("发布清单 schema_version 不受支持")
    _manifest_entries(manifest, "sources")
    _manifest_entries(manifest, "content_sources")
    _manifest_entries(manifest, "base_mods")

    output.parent.mkdir(parents=True, exist_ok=True)
    staging: Path | None = Path(tempfile.mkdtemp(prefix=f".{output.name}.staging-", dir=output.parent))
    try:
        _copy_manager(game_root, staging)
        source_map, hero_notices = _copy_selected_sources(
            game_root, catalog, manifest, "sources", staging / "skin_manager" / "library"
        )
        content_map, content_notices = _copy_selected_sources(
            game_root, catalog, manifest, "content_sources", staging / "skin_manager" / "content_library"
        )
        base_mods, base_notices = _copy_authorized_base_mods(game_root, manifest, staging)
        preset = {
            **_recommended_config(config, catalog, source_map, content_map, base_mods),
            "preset_schema": 1,
            "id": "recommended",
            "title": "推荐完整体验",
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "source_map": source_map,
            "content_source_map": content_map,
        }
        _write_json(staging / "skin_manager" / "presets" / "recommended.json", preset)
        notices = [*hero_notices, *content_notices, *base_notices]
        _write_notices(staging, notices)
        _write_skin_list(staging, hero_notices, content_notices)
        release = manifest.get("release", {}) if isinstance(manifest.get("release", {}), Mapping) else {}
        _write_bundle_readme(staging, release)
        _write_json(staging / "release-manifest.json", {
            "schema_version": SCHEMA_VERSION,
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "release": dict(release),
            "sources": notices,
            "source_count": len(hero_notices),
            "content_source_count": len(content_notices),
            "base_mods": base_mods,
            "safety": {
                "direct_dlc_heroes_preselected": False,
                "direct_dlc_content_preselected": False,
                "official_dlc_bundled": False,
                "backups_bundled": False,
            },
        })
        if output.exists():
            shutil.rmtree(output)
        os.replace(staging, output)
        staging = None
    finally:
        if staging is not None and staging.exists():
            shutil.rmtree(staging, ignore_errors=True)
    if make_zip:
        archive = output.parent / f"{output.name}.zip"
        if archive.exists() and not force:
            raise BundleError(f"压缩包已存在（如需覆盖请使用 --force）: {archive}")
        temporary = archive.with_suffix(".zip.tmp")
        if temporary.exists():
            temporary.unlink()
        try:
            with zipfile.ZipFile(temporary, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6, allowZip64=True) as handle:
                for path in sorted(output.rglob("*")):
                    if path.is_file():
                        handle.write(path, path.relative_to(output.parent))
            os.replace(temporary, archive)
        finally:
            temporary.unlink(missing_ok=True)
    return output


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="按授权清单导出 Darkest Dungeon 皮肤合集")
    parser.add_argument("--game-root", type=Path, default=Path.cwd(), help="当前游戏根目录")
    parser.add_argument("--write-draft", type=Path, help="生成待审核发布清单后退出")
    parser.add_argument("--recommended-only", action="store_true", help="草稿只列出当前推荐组合引用的来源")
    parser.add_argument("--manifest", type=Path, help="已经审核的发布清单")
    parser.add_argument("--output", type=Path, help="新的发行目录")
    parser.add_argument("--zip", action="store_true", help="同时生成 zip")
    parser.add_argument("--force", action="store_true", help="允许替换同名发行目录/压缩包")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.write_draft:
            if args.manifest or args.output or args.zip:
                raise BundleError("--write-draft 不能与 --manifest、--output 或 --zip 同时使用")
            result = write_draft_manifest(
                args.game_root, args.write_draft, recommended_only=args.recommended_only
            )
            print(f"待审核发布清单已生成: {result}")
            return 0
        if args.recommended_only:
            raise BundleError("--recommended-only 只能与 --write-draft 一起使用")
        if not args.manifest or not args.output:
            raise BundleError("正式导出必须同时提供 --manifest 和 --output")
        result = build_bundle(
            args.game_root, args.output, manifest_path=args.manifest,
            make_zip=args.zip, force=args.force,
        )
    except BundleError as exc:
        print(f"导出失败: {exc}")
        return 2
    print(f"发行包已生成: {result}")
    if args.zip:
        print(f"压缩包已生成: {result.parent / (result.name + '.zip')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
