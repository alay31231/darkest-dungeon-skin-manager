"""Local browser UI for the Darkest Dungeon skeleton-pack manager.

The server only listens on 127.0.0.1, uses a random bearer token, and has no
third-party Python dependencies.  It deliberately reuses the tested scanner
and builder from :mod:`skin_manager.skin_manager`.
"""

from __future__ import annotations

import argparse
from contextvars import ContextVar
import json
import mimetypes
import os
import secrets
import signal
import subprocess
import sys
import threading
import urllib.parse
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, Mapping, Optional, Sequence


try:  # pragma: no cover - depends on invocation style
    from . import hero_presets
    from .gui_model import active_config_summary, group_packs_by_hero, hero_rows, pack_details
    from .skin_manager import (
        SCHEMA_VERSION,
        SkinManagerError,
        DIRECT_DLC_HEROES,
        _cleanup_direct_dlc_rollback,
        _rollback_direct_dlc_content_change,
        _rollback_direct_hero_change,
        _rollback_direct_flagellant_change,
        apply_direct_hero_pack,
        apply_direct_flagellant_pack,
        build_mod,
        default_catalog_path,
        default_config_path,
        default_output_path,
        detect_layout,
        base_mod_summary,
        apply_direct_dlc_content,
        content_preview_path,
        content_selection_map,
        detect_import_kind,
        import_content_source,
        import_skin_source,
        MAX_BATCH_IMPORTS,
        remove_imported_skin,
        remove_content_source,
        rename_imported_skin,
        rename_content_source,
        restore_direct_hero_original,
        restore_direct_flagellant_original,
        scan_content_library,
        load_catalog,
        load_config,
        scan_and_write,
        toggle_content_source,
        validate_active_packs,
        with_config_updates,
        write_json_atomic,
    )
except ImportError:  # pragma: no cover - direct ``python web_gui.py``
    _PACKAGE_DIR = Path(__file__).resolve().parent.parent
    sys.path.insert(0, str(_PACKAGE_DIR.parent))
    from skin_manager.gui_model import active_config_summary, group_packs_by_hero, hero_rows, pack_details  # type: ignore
    from skin_manager import hero_presets
    from skin_manager.skin_manager import (  # type: ignore
        SCHEMA_VERSION,
        SkinManagerError,
        DIRECT_DLC_HEROES,
        _cleanup_direct_dlc_rollback,
        _rollback_direct_dlc_content_change,
        _rollback_direct_hero_change,
        _rollback_direct_flagellant_change,
        apply_direct_hero_pack,
        apply_direct_flagellant_pack,
        build_mod,
        default_catalog_path,
        default_config_path,
        default_output_path,
        detect_layout,
        base_mod_summary,
        apply_direct_dlc_content,
        content_preview_path,
        content_selection_map,
        detect_import_kind,
        import_content_source,
        import_skin_source,
        MAX_BATCH_IMPORTS,
        remove_imported_skin,
        remove_content_source,
        rename_imported_skin,
        rename_content_source,
        restore_direct_hero_original,
        restore_direct_flagellant_original,
        scan_content_library,
        load_catalog,
        load_config,
        scan_and_write,
        toggle_content_source,
        validate_active_packs,
        with_config_updates,
        write_json_atomic,
    )


MANAGER_DIR = Path(__file__).resolve().parent.parent
ADX_PREVIEW_PACK = "library:Hotaru to Runaway - ADX V1 Nine Skins:runaway"
WEB_DIR = Path(__file__).resolve().parent / "web"

from skin_manager import deployment, deduplication, environment, python_worker
from skin_manager.file_ops import is_link


def derive_game_root() -> Path:
    return MANAGER_DIR.parent


def _json_safe(value: Any) -> Any:
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, Mapping):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_json_safe(item) for item in value]
    return value


def _windows_folders(prompt, multiple):
    dialog = _desktop_folder_dialog.get()
    if dialog:
        selected = [Path(path) for path in dialog(multiple) or ()]
    else:
        from skin_manager import windows
        try:
            selected = windows.folders(prompt, multiple, english=_picker_english.get())
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            raise SkinManagerError("无法打开文件夹选择器，请确认已安装带 Tcl/Tk 的完整版 Python。") from error
    if not selected:
        raise SkinManagerError("已取消选择")
    return selected


_picker_english = ContextVar("picker_english", default=False)
_desktop_folder_dialog = ContextVar("desktop_folder_dialog", default=None)


def choose_import_folder(*, game=False) -> Path:
    """Open the native macOS folder chooser used by the Import button."""

    if os.name == "nt":
        return _windows_folders("选择 Steam 的 DarkestDungeon 游戏文件夹" if game else "选择 Mod 文件夹", False)[0]
    if sys.platform != "darwin":
        raise SkinManagerError("自动选择文件夹仅支持 macOS；API 测试或其他平台请在请求中传入 path")
    prompt = "选择 Steam 的 DarkestDungeon 游戏文件夹" if game else "选择要导入的 Mod、英雄目录或皮肤目录"
    if _picker_english.get():
        prompt = "Choose your DarkestDungeon game folder" if game else "Choose a mod, hero or skin folder"
    script = f'POSIX path of (choose folder with prompt "{prompt}")'
    try:
        result = subprocess.run(
            ["/usr/bin/osascript", "-e", script],
            capture_output=True,
            text=True,
            check=False,
            timeout=300,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise SkinManagerError(f"无法打开 macOS 文件夹选择器: {exc}") from exc
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "用户取消选择").strip()
        if "User canceled" in detail or "用户取消" in detail:
            raise SkinManagerError("已取消选择")
        raise SkinManagerError(f"文件夹选择失败: {detail}")
    selected = (result.stdout or "").strip()
    if not selected:
        raise SkinManagerError("未选择导入目录")
    return Path(selected).expanduser()


def choose_import_folders() -> list[Path]:
    """Open the native macOS chooser and return every selected folder.

    ``osascript`` prints one POSIX path per line.  We intentionally avoid
    AppleScript's default list formatting (which joins aliases with commas),
    since commas and spaces are both valid in macOS folder names.  Empty
    trailing lines produced by ``linefeed`` are ignored while all other path
    characters are preserved.
    """

    if os.name == "nt":
        return _windows_folders("选择要导入的 Mod 文件夹", True)
    if sys.platform != "darwin":
        raise SkinManagerError("多选 Mod 文件夹仅支持 macOS；API 测试或其他平台请在请求中传入 paths 数组")
    script = r'''
set chosenFolders to choose folder with prompt "选择一个或多个 Mod 文件夹（可按住 Command 或 Shift 多选）" with multiple selections allowed
set pathLines to ""
repeat with chosenFolder in chosenFolders
    set pathLines to pathLines & (POSIX path of chosenFolder) & linefeed
end repeat
return pathLines
'''
    if _picker_english.get():
        script = script.replace("选择一个或多个 Mod 文件夹（可按住 Command 或 Shift 多选）", "Choose mod folders (hold Command or Shift for multiple folders)")
    try:
        result = subprocess.run(
            ["/usr/bin/osascript", "-e", script],
            capture_output=True,
            text=True,
            check=False,
            timeout=300,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise SkinManagerError(f"无法打开 macOS 文件夹选择器: {exc}") from exc
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "用户取消选择").strip()
        if "User canceled" in detail or "用户取消" in detail:
            raise SkinManagerError("已取消 Mod 导入")
        raise SkinManagerError(f"Mod 文件夹选择失败: {detail}")
    # ``splitlines`` handles osascript's LF/CRLF output.  Do not strip each
    # line: leading/trailing spaces can be part of a valid POSIX filename.
    paths = [line for line in (result.stdout or "").splitlines() if line]
    if not paths:
        raise SkinManagerError("未选择导入目录")
    return [Path(path).expanduser() for path in paths]


class UnplayableMotion(SkinManagerError):
    """A valid request for an animation that cannot produce a usable preview."""


class SkinManagerService:
    """Small synchronous service layer shared by HTTP handlers and tests."""

    def __init__(self, game_root: Optional[Path] = None) -> None:
        self.game_root = Path(game_root or derive_game_root()).expanduser().resolve()
        self.layout = detect_layout(self.game_root)
        self.catalog_path = default_catalog_path(self.game_root)
        self.config_path = default_config_path(self.game_root)
        self.output_path = default_output_path(self.layout)
        self.readme_path = self.game_root / "skin_manager" / "README.md"
        self.operation_lock = threading.Lock()
        self.motion_workers = threading.BoundedSemaphore(2)
        self.prepared_deployment: str | None = None
        self.duplicate_catalog_version: tuple[int, int] | None = None
        self.duplicate_groups: list[list[str]] = []
        self._manifest_snapshot = (None, None)
        self.requires_location = False
        self.first_launch = not self.catalog_path.is_file()
        self._catalog_ready = False
        self._cached_catalog_version = None
        self._cached_catalog: Dict[str, Any] = {}
        self._indexed_packs: Dict[str, Any] = {}
        self._details_cache: Dict[str, Any] = {}
        self._preview_lock = threading.RLock()

    def environment_status(self):
        located = not self.requires_location and environment.game_present(self.game_root)
        crusader = self.layout.dlc_root.parent / "heroes/crusader"
        sample = (crusader / "anim/crusader.sprite.combat.skel").is_file() and (crusader / "crusader_A/anim").is_dir()
        checks = environment.preview_checks(self.animation_tool)
        return {"game_ready": located, "game_root": str(self.game_root) if located else "",
                "first_launch": self.first_launch, "sample_available": located and sample, "checks": checks,
                "preview_ready": located and all(c["ok"] for c in checks),
                "preview_installable": os.name == "nt" and any(not row["ok"] for row in checks)}

    def _catalog(self) -> Dict[str, Any]:
        if not self._catalog_ready:
            current = scan_content_library(self.layout.content_library_root, content_selection_map(self._config()))
            if not self.catalog_path.is_file():
                scan_and_write(self.layout, self.catalog_path)
            else:
                catalog = load_catalog(self.catalog_path)
                if "content_sources" not in catalog:
                    catalog["content_sources"] = current
                    catalog.setdefault("content_library_root", str(self.layout.content_library_root))
                    write_json_atomic(self.catalog_path, catalog)
                elif catalog["content_sources"] != current:
                    scan_and_write(self.layout, self.catalog_path)
            self._catalog_ready = True
        return self._indexed_catalog()

    def _indexed_catalog(self) -> Dict[str, Any]:
        """Image requests only consult the catalog index; they never migrate/scan."""
        with self._preview_lock:
            stat = self.catalog_path.stat()
            version = (stat.st_mtime_ns, stat.st_size)
            if version != self._cached_catalog_version:
                catalog = load_catalog(self.catalog_path)
                self._cached_catalog = catalog
                self._indexed_packs = {str(pack['id']): pack
                                       for records in group_packs_by_hero(catalog).values() for pack in records}
                self._details_cache.clear()
                self._cached_catalog_version = version
            return self._cached_catalog

    def _pack_details(self, pack_id: str) -> Dict[str, Any] | None:
        with self._preview_lock:
            catalog = self._indexed_catalog()
            record = self._indexed_packs.get(pack_id)
            if record is None:
                return None
            cached = self._details_cache.get(pack_id)
            if cached is not None:
                path = cached.get('preview_path')
                stamp = self._preview_stamp(path)
                if stamp == cached.get('_preview_stamp'):
                    return dict(cached)
            details = pack_details(record, catalog)
            path = details.get('preview_path')
            details['_preview_stamp'] = self._preview_stamp(path)
            self._details_cache[pack_id] = details
            return dict(details)

    @staticmethod
    def _preview_stamp(path: Path | None):
        try:
            stat = path.stat() if path is not None else None
            return (stat.st_mtime_ns, stat.st_ctime_ns, stat.st_size) if stat else None
        except OSError:
            return None

    @classmethod
    def _image_revision(cls, path: Path | None) -> str:
        stamp = cls._preview_stamp(path)
        return '-'.join(f'{value:x}' for value in stamp) if stamp else ''

    def _config(self) -> Dict[str, Any]:
        # A portable release may ship a translated recommendation preset but
        # deliberately omit live user state. Bootstrap only on a fresh
        # install; an existing config (including unknown future fields) wins.
        if not self.config_path.is_file():
            preset_path = self.game_root / "skin_manager" / "presets" / "recommended.json"
            if preset_path.is_file():
                preset = load_config(preset_path)
                write_json_atomic(self.config_path, preset)
                return preset
        return load_config(self.config_path)

    def game_is_running(self) -> bool:
        """Return whether either macOS Darkest executable is currently live."""

        if os.name == "nt":
            from . import windows
            try:
                return windows.game_running()
            except (OSError, subprocess.SubprocessError) as error:
                raise SkinManagerError("无法读取 Windows 进程列表，请检查 tasklist 权限后重试。") from error
        if sys.platform != "darwin":
            return False
        try:
            result = subprocess.run(
                ["/usr/bin/pgrep", "-f", r"/Darkest\.app/Contents/MacOS/Darkest( NoSteam)?( |$)"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
                timeout=2,
            )
        except (OSError, subprocess.SubprocessError):
            return False
        return result.returncode == 0

    def _last_build_packs(self) -> Optional[Dict[str, str]]:
        manifest = self.output_path / "manifest.json"
        try:
            with manifest.open("rb") as stream:
                stat = os.fstat(stream.fileno())
                version = (stat.st_ino, stat.st_mtime_ns, stat.st_size)
                cached_version, packs = self._manifest_snapshot
                if version == cached_version:
                    return packs
                record = json.load(stream)
                packs = record.get("active_packs") if isinstance(record, dict) else None
                if not isinstance(packs, dict) or not all(isinstance(v, str) for v in packs.values()):
                    packs = None
                self._manifest_snapshot = (version, packs)
                return packs
        except (OSError, ValueError):
            return None

    def state(self) -> Dict[str, Any]:
        catalog = self._catalog()
        config = self._config()
        catalog_stat = self.catalog_path.stat()
        version = (catalog_stat.st_mtime_ns, catalog_stat.st_size)
        if self.duplicate_catalog_version != version:
            self.duplicate_groups = deduplication.duplicate_groups(catalog)
            self.duplicate_catalog_version = version
        duplicate_aliases = deduplication.duplicate_aliases(self.duplicate_groups, config)
        active = dict(config.get("active_packs", {}))
        mod_state = hero_presets.summary(config)
        configured_base_mods = config.get("base_mods") if "base_mods" in config else None
        baseline = base_mod_summary(self.game_root, configured_base_mods)
        groups = group_packs_by_hero(catalog, active)
        source_by_id = {
            str(source.get("id", "")): source
            for source in catalog.get("sources", [])
            if isinstance(source, Mapping) and source.get("id")
        }
        packs: Dict[str, Any] = {}
        inline_available = (self.animation_tool.parent / "java/classes/InlineClip.class").is_file()
        for hero, records in groups.items():
            rows = []
            for record in records:
                details = self._pack_details(str(record.get('id', '')))
                if details is None:
                    continue
                details.pop('_preview_stamp', None)
                pack_id = str(details.get("pack_id", ""))
                source = source_by_id.get(str(details.get("source_id", "")), {})
                preview_path = details.pop("preview_path", None)
                details["id"] = pack_id
                if os.name != "nt" and pack_id == ADX_PREVIEW_PACK and self.animation_tool.is_file():
                    details["animation_slots"] = [v for v in details["original_slots"] if v in tuple("ABCDEFGHI")]

                if inline_available and details["original_slots"]:
                    details["motion_slots"] = [slot for slot in details["original_slots"]
                                               if isinstance(slot, str) and len(slot) == 1 and "A" <= slot <= "Z"]
                details["source_kind"] = str(source.get("kind", ""))
                details["duplicate_of"] = duplicate_aliases.get(str(details.get("source_id", "")), "")
                details["source_title"] = str(source.get("name", details.get("title", "")))
                details["active"] = active.get(hero) == pack_id
                details['remembered'] = mod_state['remembered_active_packs'].get(hero) == pack_id
                details["has_preview"] = bool(preview_path and Path(preview_path).is_file())
                details["preview_url"] = (
                    "/api/preview?pack_id=" + urllib.parse.quote(pack_id, safe="") + '&v=' + self._image_revision(preview_path)
                    if details["has_preview"]
                    else ""
                )
                rows.append(_json_safe(details))
            packs[hero] = rows
        content_selections = content_selection_map(config)
        content_sources = []
        for source in catalog.get("content_sources", []):
            if not isinstance(source, Mapping):
                continue
            record = dict(source)
            source_id = str(record.get("id", ""))
            record["selected"] = bool(content_selections.get(source_id, record.get("selected", True)))
            record["duplicate_of"] = duplicate_aliases.get(source_id, "")
            if record.get("has_preview"):
                record["preview_url"] = "/api/content-preview?source_id=" + urllib.parse.quote(source_id, safe="")
                record['preview_url'] += '&v=' + self._image_revision(self.content_preview_path(source_id))
            else:
                record["preview_url"] = ""
            content_sources.append(_json_safe(record))
        heroes = hero_rows(catalog, active)
        hero_links = {
            "astralfs": "与黯星 JK 配套可触发联动。已验证的职业预设保存了两者的联动版本。",
            "astraljk": "与黯星法师配套可触发联动。拔刀剑另有两件仅限黯星 JK 的饰品。",
            "hotaru": "拔刀剑含夜萤限定饰品。逃离者的夜萤外观仍使用逃离者职业。",
            "mikof": "拔刀剑有四件饰品可由妖狐巫女或风佑之狐装备。",
            "ayamiko": "拔刀剑有四件饰品可由风佑之狐或妖狐巫女装备。",
            "stars": "樱舞散华有一件饰品限定 The Stars，其余饰品没有这一职业限制。",
            "red_sikadi": "Skadi Extra Trinket 中六件饰品限定 skadi。红斯卡蒂的职业 ID 为 red_sikadi。",
            "deovolente": "拔刀剑含 deovolente 限定饰品，Scourge 的一件自带饰品也允许此职业装备。",
            "scourge": "自带饰品中有一件也允许 deovolente、Mesmer 和 orca 装备。",
        }
        for hero in heroes:
            hero['selection_note'] = hero_links.get(hero['hero'].casefold(), '')
            choices = packs.get(hero['hero'], [])
            representative = next((p for p in choices if p['active'] and p['has_preview']), None)
            representative = representative or next((p for p in choices if p['remembered'] and p['has_preview']), None)
            representative = representative or next((p for p in choices if p['has_preview']), None)
            hero['preview_url'] = representative['preview_url'] if representative else ''
            hero['source_title'] = representative['title'] if representative else ''
        result = {
            "heroes": heroes,
            'mod_heroes': mod_state,
            "packs": packs,
            "sources": [
                self._source_state_record(source)
                for source in catalog.get("sources", [])
                if isinstance(source, Mapping)
            ],
            "content_sources": content_sources,
            "library_path": str(self.layout.library_root),
            "stats": {
                "sources": len(catalog.get("sources", [])),
                "skins": int(catalog.get("skin_count", 0) or 0),
                "packs": sum(len(items) for items in groups.values()),
                "active": len(active),
                "library_sources": sum(1 for source in catalog.get("sources", []) if source.get("kind") == "library"),
                "content_sources": len(content_sources),
                "content_selected": sum(1 for source in content_sources if source.get("selected")),
                "base_mods": len(baseline.get("ids", [])),
                "base_mods_available": sum(
                    1 for source in baseline.get("sources", []) if source.get("found")
                ),
                "python": sys.version.split()[0],
                "duplicate_sources": len(duplicate_aliases),
            },
            "base_mods": baseline,
            "output_path": str(self.output_path),
            "last_build_packs": self._last_build_packs(),
            "output_exists": self.output_path.is_dir(),
            "game_running": self.game_is_running(),
            "pending_deployments": deployment.pending_operations(self.game_root),
            "summary": active_config_summary(catalog, active, self.output_path),
        }
        return _json_safe(result)

    @staticmethod
    def _source_state_record(source: Mapping[str, Any]) -> Dict[str, Any]:
        """Return source metadata needed by the browser to identify imports.

        The catalog keeps complete nested hero/skin records for the builder,
        while the state endpoint historically exposed only counts.  Imported
        sources need their recognized hero IDs and managed location visible so
        a user can tell where an added skin landed before selecting or
        removing it.
        """

        source_id = str(source.get("id", ""))
        kind = str(source.get("kind", ""))
        path = str(source.get("path", ""))
        heroes: set[str] = set()
        records = source.get("heroes", [])
        if isinstance(records, list):
            for record in records:
                if isinstance(record, Mapping) and str(record.get("hero", "")).strip():
                    heroes.add(str(record["hero"]).strip())
        skins = source.get("skins", [])
        skin_locations: list[Dict[str, Any]] = []
        if isinstance(skins, list):
            for skin in skins:
                if not isinstance(skin, Mapping):
                    continue
                hero = str(skin.get("hero", "")).strip()
                if hero:
                    heroes.add(hero)
                if kind == "library":
                    skin_locations.append(
                        {
                            "id": str(skin.get("id", "")),
                            "hero": hero,
                            "letter": str(skin.get("letter", "")),
                            "name": str(skin.get("name", "")),
                            "path": str(skin.get("path", "")),
                        }
                    )
        packs = source.get("packs", [])
        if isinstance(packs, list):
            for pack in packs:
                if isinstance(pack, Mapping) and str(pack.get("hero", "")).strip():
                    heroes.add(str(pack["hero"]).strip())
        hero_names = sorted(heroes, key=str.casefold)
        return {
            "id": source_id,
            "kind": kind,
            "name": str(source.get("name", "")),
            "path": path,
            "library_path": path if kind == "library" else "",
            "heroes": hero_names,
            "hero_names": hero_names,
            "hero_count": len(hero_names),
            "skin_count": len(skins) if isinstance(skins, list) else 0,
            "skin_locations": skin_locations,
            "removable": kind == "library",
        }

    def scan(self) -> Dict[str, Any]:
        scan_and_write(self.layout, self.catalog_path)
        return self.state()

    def update_mod_heroes(self, action: str, *, enabled: bool | None = None,
                          preset_id: str = '', name: str = '') -> Dict[str, Any]:
        catalog = self._catalog()
        config = self._config()
        if action == 'toggle':
            updated = hero_presets.set_enabled(config, enabled)
        elif action == 'select':
            updated = hero_presets.select(config, preset_id)
        elif action == 'save':
            updated = hero_presets.save(config, name)
        else:
            raise SkinManagerError('未知的Mod角色预设操作。')
        target = hero_presets.settings(updated)
        # Validate remembered choices too, including when the mode remains off.
        remembered = target['presets'][target['selected_preset']]
        try:
            if not (action == 'toggle' and enabled is False):
                validate_active_packs(catalog, remembered.get('active_packs', {}))
                from .skin_manager import validate_selections
                validate_selections(catalog, remembered.get('selections', {}))
        except SkinManagerError as exc:
            raise SkinManagerError('预设中的部分角色来源已移除或不可用，请重新选择角色并保存预设。') from exc
        write_json_atomic(self.config_path, updated)
        return {'message': '预设已保存' if action == 'save' else '角色模式已保存，请比对并应用', 'state': self.state()}

    def activate(self, hero: str, pack_id: str, *, apply_immediately: bool = True) -> Dict[str, Any]:
        catalog = self._catalog()
        validate_active_packs(catalog, {hero: pack_id})
        config = self._config()
        active = dict(config.get("active_packs", {}))
        active[hero] = pack_id
        validate_active_packs(catalog, active)
        direct_result: Dict[str, Any] | None = None
        direct_hero = str(hero).strip().casefold()
        if direct_hero in DIRECT_DLC_HEROES and apply_immediately:
            if self.game_is_running():
                raise SkinManagerError(
                    f"检测到 Darkest Dungeon 正在运行。请完全退出游戏后再切换 {direct_hero} 皮肤。"
                )
            pack = next(
                (
                    item
                    for item in catalog.get("packs", [])
                    if isinstance(item, Mapping) and str(item.get("id", "")) == str(pack_id)
                ),
                None,
            )
            if pack is None:
                raise SkinManagerError(f"catalog 中找不到 {direct_hero} 骨骼包 ID: {pack_id}")
            direct_result = apply_direct_hero_pack(pack, self.game_root, direct_hero)
        updated = with_config_updates(config, active_packs=active)
        validate_active_packs(catalog, updated.get('active_packs', {}))
        try:
            write_json_atomic(self.config_path, updated)
        except Exception:
            if direct_result is not None:
                _rollback_direct_hero_change(direct_result, self.layout, direct_hero)
                _cleanup_direct_dlc_rollback(direct_result)
            raise
        if direct_result is None:
            return self.state()
        _cleanup_direct_dlc_rollback(direct_result)
        direct_result.pop("rollback_path", None)
        return {
            "message": f"{direct_hero} 皮肤已写入官方 DLC。"
            + (" 当前骨骼包只有一个原槽位，未复制到 B-D。" if direct_result.get("single_slot") else ""),
            "hero": direct_hero,
            "pack_id": str(pack_id),
            "direct_dlc": direct_result,
            "state": self.state(),
        }

    def deactivate(self, hero: str, *, apply_immediately: bool = True) -> Dict[str, Any]:
        config = self._config()
        active = dict(config.get("active_packs", {}))
        previous_pack = active.get(hero)
        restore_result: Dict[str, Any] | None = None
        direct_hero = str(hero).strip().casefold()
        if direct_hero in DIRECT_DLC_HEROES and previous_pack and apply_immediately:
            if self.game_is_running():
                raise SkinManagerError(
                    f"检测到 Darkest Dungeon 正在运行。请完全退出游戏后再停用 {direct_hero} 皮肤。"
                )
            restore_result = restore_direct_hero_original(self.game_root, direct_hero)
        active.pop(hero, None)
        updated = with_config_updates(config, active_packs=active)
        try:
            write_json_atomic(self.config_path, updated)
        except Exception:
            if restore_result is not None:
                _rollback_direct_hero_change(restore_result, self.layout, direct_hero)
                _cleanup_direct_dlc_rollback(restore_result)
            raise
        if restore_result is None:
            return self.state()
        _cleanup_direct_dlc_rollback(restore_result)
        restore_result.pop("rollback_path", None)
        return {
            "message": f"{direct_hero} 已停用，并恢复默认官方 DLC 文件。",
            "hero": direct_hero,
            "direct_dlc": restore_result,
            "state": self.state(),
        }

    def import_skin(self, selected_path: Path | str | None = None) -> Dict[str, Any]:
        """Import a selected source and return recognition plus fresh state."""

        if selected_path is None or not str(selected_path).strip():
            selected_path = choose_import_folder()
        result = import_skin_source(selected_path, self.game_root)
        recognition = result.get("recognition", {})
        return {
            "message": "皮肤来源已导入管理库",
            "recognition": recognition,
            # ``summary`` is kept as a friendly alias for front ends that
            # display an import result without knowing the internal name.
            "summary": recognition,
            "state": self.state(),
        }

    @staticmethod
    def _normalise_batch_paths(
        paths: Sequence[Path | str] | None,
    ) -> tuple[list[tuple[str, Path]], int, int]:
        """Validate, absolutize and de-duplicate a batch request.

        The first tuple element is the path shown in the result and the
        second is its canonical import target.  Keeping this validation in
        the service (rather than only in the HTTP handler) means callers and
        tests get the same safety guarantees as the browser endpoint.
        """

        if paths is None:
            requested = choose_import_folders()
        else:
            if isinstance(paths, (str, bytes)) or not isinstance(paths, Sequence):
                raise SkinManagerError("批量导入 paths 必须是数组")
            requested = choose_import_folders() if len(paths) == 0 else list(paths)
        if isinstance(requested, (str, bytes)) or not isinstance(requested, Sequence):
            raise SkinManagerError("批量导入 paths 必须是数组")
        if len(requested) > MAX_BATCH_IMPORTS:
            raise SkinManagerError(f"批量导入一次最多选择 {MAX_BATCH_IMPORTS} 个目录")

        unique: list[tuple[str, Path]] = []
        seen: set[str] = set()
        duplicates = 0
        for index, value in enumerate(requested):
            if isinstance(value, Path):
                raw = str(value)
            elif isinstance(value, str):
                raw = value
            else:
                raise SkinManagerError(f"paths[{index}] 必须是非空目录路径字符串")
            if not raw.strip():
                raise SkinManagerError(f"paths[{index}] 不能为空")
            path = Path(raw).expanduser()
            if not path.is_absolute():
                path = Path.cwd() / path
            # Use a resolved spelling only for duplicate detection.  Pass the
            # absolute-but-not-resolved path to ``import_skin_source`` so its
            # existing symlink rejection remains effective for a selected
            # symlink itself.
            absolute = path.absolute()
            try:
                canonical = absolute.resolve(strict=False)
            except (OSError, RuntimeError):
                # Let the existing importer produce the user-facing error for
                # an inaccessible path or a symlink loop; duplicate
                # detection should not turn it into an unrelated traceback.
                canonical = absolute
            key = os.path.normcase(str(canonical))
            if key in seen:
                duplicates += 1
                continue
            seen.add(key)
            unique.append((str(canonical), absolute))
        if not unique:
            raise SkinManagerError("未选择导入目录")
        return unique, len(requested), duplicates

    def import_skins(self, paths: Sequence[Path | str] | None = None) -> Dict[str, Any]:
        """Import several sources independently and return one batch report.

        A bad source must not discard successful imports from the same
        request.  ``import_skin_source`` already stages/publishes each source
        atomically, so calling it sequentially gives every item its own
        rollback boundary.  The final state scan is performed after all
        attempts so the UI immediately reflects every successful import.
        """

        selected, requested_count, duplicate_count = self._normalise_batch_paths(paths)
        imported: list[Dict[str, Any]] = []
        failed: list[Dict[str, Any]] = []
        for display_path, selected_path in selected:
            try:
                result = import_skin_source(selected_path, self.game_root)
                imported.append(
                    {
                        "path": display_path,
                        "recognition": result.get("recognition", {}),
                    }
                )
            except Exception as exc:  # one malformed source must not abort the batch
                failed.append(
                    {
                        "path": display_path,
                        "error": str(exc) or exc.__class__.__name__,
                    }
                )

        final_state = self.state()
        counts = {
            "requested": requested_count,
            "unique": len(selected),
            "duplicates": duplicate_count,
            "processed": len(selected),
            "imported": len(imported),
            "succeeded": len(imported),
            "failed": len(failed),
        }
        if imported and failed:
            message = f"批量导入完成：成功 {len(imported)} 个，失败 {len(failed)} 个"
        elif imported:
            message = f"批量导入完成：成功 {len(imported)} 个"
        else:
            message = f"批量导入未成功：失败 {len(failed)} 个"
        return {
            "message": message,
            "imported": imported,
            "failed": failed,
            "counts": counts,
            "state": final_state,
        }

    def import_mods(self, paths: Sequence[Path | str] | None = None) -> Dict[str, Any]:
        """Auto-detect and independently import several Mod directories."""

        selected, _, duplicate_count = self._normalise_batch_paths(paths)
        expanded = []
        for _, path in selected:
            children = []
            if path.is_dir() and not is_link(path) and not (path / "project.xml").exists():
                try:
                    folders = sorted((item for item in path.iterdir()
                                      if item.is_dir() and not item.name.startswith(".")),
                                     key=lambda item: item.name.casefold())
                    if folders and all(not is_link(item) and (item / "project.xml").is_file()
                                       and (item / "heroes").is_dir() for item in folders):
                        children = folders
                except OSError:
                    pass
            expanded.extend(children or [path])
        selected, expanded_count, expanded_duplicates = self._normalise_batch_paths(expanded)
        requested_count = expanded_count + duplicate_count
        duplicate_count += expanded_duplicates
        imported: list[Dict[str, Any]] = []
        failed: list[Dict[str, Any]] = []
        for display_path, selected_path in selected:
            try:
                kind = detect_import_kind(selected_path)
                if kind == "hero_skin":
                    result = import_skin_source(selected_path, self.game_root)
                    recognition = dict(result.get("recognition", {}))
                    recognition["kind"] = "hero_skin"
                else:
                    result = import_content_source(selected_path, self.game_root)
                    recognition = dict(result.get("recognition", {}))
                imported.append(
                    {
                        "path": display_path,
                        "kind": recognition.get("kind", kind),
                        "recognition": recognition,
                    }
                )
            except Exception as exc:  # each selected folder has its own rollback boundary
                failed.append(
                    {
                        "path": display_path,
                        "error": str(exc) or exc.__class__.__name__,
                    }
                )

        final_state = self.state()
        counts = {
            "requested": requested_count,
            "unique": len(selected),
            "duplicates": duplicate_count,
            "processed": len(selected),
            "imported": len(imported),
            "succeeded": len(imported),
            "failed": len(failed),
            "hero_skins": sum(1 for item in imported if item.get("kind") == "hero_skin"),
            "content": sum(1 for item in imported if item.get("kind") == "content"),
        }
        if imported and failed:
            message = f"Mod 导入完成：成功 {len(imported)} 个，失败 {len(failed)} 个"
        elif imported:
            message = f"Mod 导入完成：成功 {len(imported)} 个"
        else:
            message = f"Mod 导入未成功：失败 {len(failed)} 个"
        return {
            "message": message,
            "imported": imported,
            "failed": failed,
            "counts": counts,
            "state": final_state,
        }

    def remove_skin(self, source_id: str) -> Dict[str, Any]:
        """Remove one manager-imported source and refresh browser state."""

        result = remove_imported_skin(source_id, self.game_root)
        return {
            "message": "皮肤来源已移除（已移动到管理库回收区，可手动恢复）",
            "removed": bool(result.get("removed")),
            "source_id": result.get("source_id", str(source_id)),
            "source_name": result.get("source_name", ""),
            "heroes": result.get("heroes", []),
            "original_path": result.get("original_path", ""),
            "recovery_path": result.get("recovery_path", ""),
            "active_packs_removed": result.get("active_packs_removed", []),
            "selections_removed": result.get("selections_removed", []),
            "state": self.state(),
        }

    def build(self) -> Dict[str, Any]:
        if self.game_is_running():
            raise SkinManagerError("检测到 Darkest Dungeon 正在运行。请完全退出游戏后再构建，以免 DLC 文件被占用或只加载一部分。")
        catalog = self._catalog()
        config = self._config()
        manifest = build_mod(
            catalog,
            config.get("selections", {}),
            self.output_path,
            active_packs=config.get("active_packs", {}),
            base_mods=config.get("base_mods") if "base_mods" in config else None,
            content_selections=content_selection_map(config),
            include_mod_heroes=hero_presets.enabled(config),
        )
        return {
            "message": "生成 Mod 构建完成",
            "selection_mode": manifest.get("selection_mode", ""),
            "output_path": str(self.output_path),
            "base_mods": {
                "ids": manifest.get("base_mods", []),
                "sources": manifest.get("base_mod_sources", []),
                "missing": manifest.get("base_mod_missing", []),
                "overrides": manifest.get("base_mod_overrides", []),
                "deduplicated": manifest.get("base_mod_deduplicated", []),
                "total_bytes": manifest.get("base_mod_total_bytes", 0),
            },
            "state": self.state(),
        }

    def prepare_deployment(self) -> Dict[str, Any]:
        if self.game_is_running():
            raise SkinManagerError("请完全退出游戏后再比对和应用 Mod。")
        self._catalog()
        if self.prepared_deployment:
            deployment.discard(self.game_root, self.prepared_deployment)
            self.prepared_deployment = None
        plan = deployment.prepare(self.game_root)
        self.prepared_deployment = plan["id"]
        return {"plan": plan}

    def apply_deployment(self, operation_id: str) -> Dict[str, Any]:
        if self.game_is_running():
            raise SkinManagerError("请完全退出游戏后再应用 Mod。")
        if operation_id != self.prepared_deployment:
            raise SkinManagerError("请先比对当前选择，再应用 Mod。")
        journal = deployment.apply(self.game_root, operation_id)
        self.prepared_deployment = None
        return {"message": "已按当前选择应用 Mod", "operation": journal, "state": self.state()}

    def cancel_deployment(self, operation_id: str) -> Dict[str, Any]:
        if operation_id == self.prepared_deployment:
            deployment.discard(self.game_root, operation_id)
            self.prepared_deployment = None
        return {"message": "已取消应用"}

    def recover_deployment(self) -> Dict[str, Any]:
        if self.game_is_running():
            raise SkinManagerError("请完全退出游戏后再恢复中断操作。")
        recovered = [deployment.recover(self.game_root, operation_id)
                     for operation_id in deployment.pending_operations(self.game_root)]
        return {"message": "中断操作已恢复", "recovered": recovered, "state": self.state()}

    def rename_skin(self, source_id: str, name: str) -> Dict[str, Any]:
        """Rename one manager-imported source and return fresh browser state."""

        result = rename_imported_skin(source_id, name, self.game_root)
        return {
            "message": "皮肤来源名称已更新",
            "renamed": bool(result.get("renamed")),
            "source_id": result.get("source_id", str(source_id)),
            "old_name": result.get("old_name", ""),
            "new_name": result.get("new_name", str(name)),
            "state": self.state(),
        }

    def toggle_content(self, source_id: str, selected: bool, *, apply_immediately: bool = True) -> Dict[str, Any]:
        """Toggle content, applying approved direct-DLC variants first."""

        requested_id = str(source_id or "").strip()
        catalog = self._catalog()
        source = next(
            (
                item
                for item in catalog.get("content_sources", [])
                if isinstance(item, Mapping) and str(item.get("id", "")) == requested_id
            ),
            None,
        )
        if source is None:
            # Let the core mutation produce its established user-facing error.
            toggle_content_source(requested_id, selected, self.game_root)
            return self.state()

        direct_target = str(source.get("direct_dlc_target", "") or "").strip()
        direct_result: Dict[str, Any] | None = None
        if selected and direct_target and apply_immediately:
            if self.game_is_running():
                raise SkinManagerError("检测到 Darkest Dungeon 正在运行。请完全退出游戏后再切换官方 DLC 皮肤。")
            # Apply before persisting the selection.  If copying fails, the
            # config is untouched and the failed variant cannot appear active.
            direct_result = apply_direct_dlc_content(requested_id, self.game_root)
        try:
            mutation = toggle_content_source(requested_id, selected, self.game_root)
        except Exception:
            if direct_result is not None:
                _rollback_direct_dlc_content_change(direct_result, self.layout)
                _cleanup_direct_dlc_rollback(direct_result)
            raise
        result: Dict[str, Any] = {
            **mutation,
            "state": self.state(),
        }
        if direct_result is not None:
            _cleanup_direct_dlc_rollback(direct_result)
            direct_result.pop("rollback_path", None)
            result["direct_dlc"] = direct_result
        return result

    def rename_content(self, source_id: str, name: str) -> Dict[str, Any]:
        """Rename one generic DLC source's project title and refresh state."""

        result = rename_content_source(source_id, name, self.game_root)
        return {
            "message": "内容来源名称已更新",
            "renamed": bool(result.get("renamed")),
            "source_id": result.get("source_id", str(source_id)),
            "old_name": result.get("old_name", ""),
            "new_name": result.get("new_name", str(name)),
            "state": self.state(),
        }

    def remove_content(self, source_id: str) -> Dict[str, Any]:
        """Move one generic DLC source to its recoverable trash area."""

        result = remove_content_source(source_id, self.game_root)
        return {
            "message": "内容来源已移除（已移动到管理库回收区，可手动恢复）",
            "removed": bool(result.get("removed")),
            "source_id": result.get("source_id", str(source_id)),
            "source_name": result.get("source_name", ""),
            "original_path": result.get("original_path", ""),
            "recovery_path": result.get("recovery_path", ""),
            "state": self.state(),
        }

    def preview_path(self, pack_id: str) -> Optional[Path]:
        details = self._pack_details(pack_id)
        path = details.get('preview_path') if details else None
        if path is not None:
            try:
                boundary = details.get('hero_dir') or details.get('source_dir')
                if not boundary:
                    return None
                path.resolve().relative_to(Path(boundary).resolve())
            except (OSError, ValueError):
                return None
        return path

    def content_preview_path(self, source_id: str) -> Optional[Path]:
        catalog = self._indexed_catalog()
        source = next((s for s in catalog.get('content_sources', []) if str(s.get('id', '')) == source_id), None)
        if source is None:
            return None
        preview = source.get('preview_path')
        if not preview:
            return None
        path, root = Path(preview), Path(source['path'])
        try:
            path.resolve().relative_to(root.resolve())
        except (OSError, ValueError):
            return None
        return path if path.is_file() else None

    @property
    def animation_tool(self) -> Path:
        return MANAGER_DIR / "tools/skin_adaptation/preview_workspace.py"

    def open_animation(self, pack_id: str, slot: str) -> Dict[str, Any]:
        if os.name == "nt" or pack_id != ADX_PREVIEW_PACK or slot not in tuple("ABCDEFGHI"):
            raise SkinManagerError("请选择夜萤 ADX 第一版提供的槽位。")
        details = self._pack_details(pack_id)
        if not details or slot not in details["original_slots"]:
            raise SkinManagerError("本机资料库中找不到该皮肤或槽位，请重新扫描。")
        if not self.animation_tool.is_file():
            raise SkinManagerError("本机尚未安装骨骼预览工具。")
        viewer_dir = self.animation_tool.parent
        if not (viewer_dir / "vendor/skeletonViewer-2.1.27.jar").is_file():
            raise SkinManagerError("本机缺少 Skeleton Viewer 2.1.27，请先安装查看器。")
        command = [sys.executable, "-B", str(self.animation_tool), "--hero", "runaway",
                   "--slot", slot, "--pack-id", pack_id, "--session", "--open"]
        player = subprocess.Popen(command, env=dict(os.environ, DD_SKIN_GAME_ROOT=str(self.game_root)), cwd=viewer_dir, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                  text=True, errors="replace", start_new_session=True)
        started = threading.Event()
        result = {"ready": False, "error": ""}
        def follow_player():
            with player.stdout as output:
                for message in output:
                    line = message.strip()
                    if line == "DD_ANIMATION_WINDOW_READY":
                        result["ready"] = True
                        started.set()
                    elif line.startswith(("无法准备预览：", "查看器准备失败：", "查看器被系统中止")):
                        result["error"] = line
            player.wait()
            started.set()

        threading.Thread(target=follow_player, daemon=True).start()
        if not started.wait(90):
            try:
                os.killpg(player.pid, signal.SIGINT)
            except ProcessLookupError:
                pass
            raise SkinManagerError("动画查看器启动超时，请重试。")
        if not result["ready"]:
            raise SkinManagerError(result["error"] or "动画窗口未能启动，请检查本机 Java 查看器。")
        return {"message": f"{slot} 槽动画窗口已打开，可用 Browse 切换动作。"}

    def inline_motion(self, pack_id: str, slot: str, action: Optional[str]) -> bytes:
        if pack_id == "original:crusader":
            pack = {"hero": "crusader", "original_slots": ["A"]}
        else:
            pack = self._pack_details(pack_id)
        if not pack or len(slot) != 1 or not ("A" <= slot <= "Z") or slot not in pack["original_slots"]:
            raise SkinManagerError("找不到所选皮肤或槽位。")
        helper = self.animation_tool.with_name("inline_clip.py")
        if not helper.is_file():
            raise SkinManagerError("本机尚未安装动画预览组件。")
        arguments = ["--hero", pack["hero"], "--pack-id", pack_id, "--slot", slot]
        if action is not None:
            arguments.extend(["--action", action])
        with self.motion_workers:
            clip = python_worker.run("inline-clip", *arguments,
                                     env=dict(os.environ, DD_SKIN_GAME_ROOT=str(self.game_root)),
                                     capture_output=True, timeout=75)
        if clip.returncode:
            problem = UnplayableMotion if clip.returncode == 3 else SkinManagerError
            raise problem(clip.stderr.decode(errors="replace").strip()[-800:] or "此动作暂时无法预览。")
        return clip.stdout

    def open_output(self) -> Dict[str, Any]:
        if not self.output_path.exists():
            raise SkinManagerError("尚未生成 Mod，请先点击“构建生成 Mod”。")
        if os.name == "nt":
            os.startfile(self.output_path)
        else:
            subprocess.Popen(["open", str(self.output_path)])
        return {"message": "已在 Finder 中打开生成目录"}


class SkinManagerHTTPServer(ThreadingHTTPServer):
    # server_close waits for in-flight requests, including an apply transaction.
    daemon_threads = False
    folder_dialog = None

    def __init__(self, address: tuple[str, int], service: SkinManagerService, token: str) -> None:
        self.service = service
        self.token = token
        super().__init__(address, SkinManagerHandler)

    def get_request(self):
        connection, address = super().get_request()
        connection.settimeout(5)
        return connection, address


class SkinManagerHandler(BaseHTTPRequestHandler):
    server: SkinManagerHTTPServer

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return

    def _authorized(self) -> bool:
        parsed = urllib.parse.urlparse(self.path)
        query_token = urllib.parse.parse_qs(parsed.query).get("token", [""])[0]
        return secrets.compare_digest(self.headers.get("X-Skin-Manager-Token", "") or query_token, self.server.token)

    def _send_json(self, status: int, value: Any) -> None:
        body = json.dumps(_json_safe(value), ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _send_file(self, path: Path, content_type: Optional[str] = None, *, cache: bool = False) -> None:
        try:
            stat = path.stat()
            etag = f'"{stat.st_mtime_ns:x}-{stat.st_ctime_ns:x}-{stat.st_size:x}"'
            if cache and self.headers.get('If-None-Match') == etag:
                self.send_response(HTTPStatus.NOT_MODIFIED)
                self.send_header('ETag', etag)
                self.send_header('Cache-Control', 'private, max-age=86400')
                self.end_headers()
                return
            body = path.read_bytes()
        except OSError:
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        kind = content_type or mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "private, max-age=86400" if cache else "no-store")
        if cache:
            self.send_header('ETag', etag)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def _read_json(self) -> Dict[str, Any]:
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError as exc:
            raise SkinManagerError("请求长度无效") from exc
        if length > 64 * 1024:
            raise SkinManagerError("请求内容过大")
        raw = self.rfile.read(length) if length else b"{}"
        try:
            value = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise SkinManagerError("请求 JSON 无效") from exc
        if not isinstance(value, dict):
            raise SkinManagerError("请求 JSON 必须是对象")
        return value

    def do_GET(self) -> None:  # noqa: N802
        parsed = urllib.parse.urlparse(self.path)
        route = parsed.path
        if route == "/":
            self._send_file(WEB_DIR / "index.html", "text/html; charset=utf-8")
            return
        if route in {"/styles.css", "/app.js", "/motion.js", "/i18n.js"}:
            self._send_file(WEB_DIR / route.lstrip("/"))
            return
        if route.startswith("/api/") and not self._authorized():
            self._send_json(HTTPStatus.FORBIDDEN, {"error": "无效的本地管理器令牌"})
            return
        try:
            if route == "/api/environment":
                self._send_json(HTTPStatus.OK, self.server.service.environment_status())
                return
            if self.server.service.requires_location:
                raise SkinManagerError("请先选择有效的 DarkestDungeon 游戏目录。")
            if route == "/api/state":
                with self.server.service.operation_lock:
                    self._send_json(HTTPStatus.OK, self.server.service.state())
                return
            if route == "/api/inline-motion":
                query = urllib.parse.parse_qs(parsed.query)
                action = query.get("action", [None])[0]
                body = self.server.service.inline_motion(query.get("pack_id", [""])[0], query.get("slot", [""])[0], action)
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "video/mp4" if action is not None else "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                try:
                    self.wfile.write(body)
                except (BrokenPipeError, ConnectionResetError):
                    pass
                return
            if route == "/api/preview":
                pack_id = urllib.parse.parse_qs(parsed.query).get("pack_id", [""])[0]
                preview = self.server.service.preview_path(pack_id)
                if not preview or not preview.is_file():
                    self.send_error(HTTPStatus.NOT_FOUND)
                    return
                self._send_file(preview, "image/png", cache=True)
                return
            if route == "/api/content-preview":
                source_id = urllib.parse.parse_qs(parsed.query).get("source_id", [""])[0]
                preview = self.server.service.content_preview_path(source_id)
                if not preview or not preview.is_file():
                    self.send_error(HTTPStatus.NOT_FOUND)
                    return
                self._send_file(preview, cache=True)
                return
            self.send_error(HTTPStatus.NOT_FOUND)
        except UnplayableMotion as exc:
            self._send_json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": str(exc), "try_next": True})
        except Exception as exc:  # user-facing local API boundary
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})

    def do_POST(self) -> None:  # noqa: N802
        parsed = urllib.parse.urlparse(self.path)
        if not self._authorized():
            self._send_json(HTTPStatus.FORBIDDEN, {"error": "无效的本地管理器令牌"})
            return
        lock = self.server.service.operation_lock
        if not lock.acquire(blocking=False):
            self._send_json(HTTPStatus.CONFLICT, {"error": "另一个操作正在进行，请稍候。"})
            return
        language_token = _picker_english.set(self.headers.get("Accept-Language", "").lower().startswith("en"))
        dialog_token = _desktop_folder_dialog.set(self.server.folder_dialog)
        try:
            if parsed.path == "/api/quit":
                self._send_json(HTTPStatus.OK, {"message": "管理器已退出，可以关闭此页面。"})
                threading.Thread(target=self.server.shutdown, daemon=True).start()
                return
            if parsed.path == "/api/install-preview":
                if os.name != "nt":
                    raise SkinManagerError("一键安装仅支持 Windows。")
                from skin_manager import preview_install
                tool = self.server.service.animation_tool
                preview_install.install(tool.parent, environment.preview_checks(tool))
                self._send_json(HTTPStatus.OK, self.server.service.environment_status())
                return
            payload = self._read_json()
            if parsed.path == "/api/choose-game":
                if not self.server.service.requires_location:
                    raise SkinManagerError("已经找到游戏目录。")
                path = Path(payload["path"]).expanduser() if payload.get("path") else choose_import_folder(game=True)
                if not environment.game_present(path):
                    raise SkinManagerError("该文件夹内找不到英雄和 DLC 目录。请选择 Steam 中的 DarkestDungeon 文件夹。")
                replacement = SkinManagerService(path)
                environment.remember_game(replacement.game_root)
                self.server.service = replacement
                result = {"ok": True}
            elif self.server.service.requires_location:
                raise SkinManagerError("请先选择有效的 DarkestDungeon 游戏目录。")
            elif parsed.path == "/api/scan":
                result = self.server.service.scan()
            elif parsed.path == '/api/mod-heroes/toggle':
                result = self.server.service.update_mod_heroes('toggle', enabled=payload.get('enabled'))
            elif parsed.path == '/api/mod-heroes/preset':
                result = self.server.service.update_mod_heroes('select', preset_id=str(payload.get('preset_id', '')))
            elif parsed.path == '/api/mod-heroes/save-preset':
                result = self.server.service.update_mod_heroes('save', name=str(payload.get('name', '')))
            elif parsed.path == "/api/activate":
                result = self.server.service.activate(str(payload.get("hero", "")), str(payload.get("pack_id", "")))
            elif parsed.path == "/api/select-pack":
                result = self.server.service.activate(str(payload.get("hero", "")), str(payload.get("pack_id", "")), apply_immediately=False)
            elif parsed.path == "/api/deactivate":
                result = self.server.service.deactivate(str(payload.get("hero", "")))
            elif parsed.path == "/api/deselect-pack":
                result = self.server.service.deactivate(str(payload.get("hero", "")), apply_immediately=False)
            elif parsed.path == "/api/import-skin":
                raw_path = payload.get("path", payload.get("selected_path", ""))
                selected_path = str(raw_path).strip() if raw_path is not None else ""
                result = self.server.service.import_skin(selected_path or None)
            elif parsed.path == "/api/import-skins":
                # An omitted or empty array opens the native multi-select
                # chooser.  Non-array values are rejected before they can be
                # interpreted as a path string.
                raw_paths = payload.get("paths")
                if raw_paths is not None and (
                    isinstance(raw_paths, (str, bytes)) or not isinstance(raw_paths, list)
                ):
                    raise SkinManagerError("批量导入 paths 必须是数组")
                result = self.server.service.import_skins(raw_paths)
            elif parsed.path == "/api/import-mods":
                raw_paths = payload.get("paths")
                if raw_paths is not None and (
                    isinstance(raw_paths, (str, bytes)) or not isinstance(raw_paths, list)
                ):
                    raise SkinManagerError("Mod 导入 paths 必须是数组")
                result = self.server.service.import_mods(raw_paths)
            elif parsed.path == "/api/remove-skin":
                source_id = str(payload.get("source_id", "")).strip()
                result = self.server.service.remove_skin(source_id)
            elif parsed.path == "/api/rename-skin":
                source_id = str(payload.get("source_id", "")).strip()
                name = str(payload.get("name", ""))
                result = self.server.service.rename_skin(source_id, name)
            elif parsed.path in {"/api/toggle-content", "/api/select-content"}:
                source_id = str(payload.get("source_id", "")).strip()
                raw_selected = payload.get("selected")
                if not isinstance(raw_selected, bool):
                    raise SkinManagerError("selected 必须是布尔值")
                result = self.server.service.toggle_content(source_id, raw_selected,
                    apply_immediately=parsed.path == "/api/toggle-content")
            elif parsed.path == "/api/rename-content":
                source_id = str(payload.get("source_id", "")).strip()
                name = str(payload.get("name", ""))
                result = self.server.service.rename_content(source_id, name)
            elif parsed.path == "/api/remove-content":
                source_id = str(payload.get("source_id", "")).strip()
                result = self.server.service.remove_content(source_id)
            elif parsed.path == "/api/build":
                result = self.server.service.build()
            elif parsed.path == "/api/deployment-prepare":
                result = self.server.service.prepare_deployment()
            elif parsed.path == "/api/deployment-apply":
                result = self.server.service.apply_deployment(str(payload.get("id", "")))
            elif parsed.path == "/api/deployment-cancel":
                result = self.server.service.cancel_deployment(str(payload.get("id", "")))
            elif parsed.path == "/api/deployment-recover":
                result = self.server.service.recover_deployment()
            elif parsed.path == "/api/animation-preview":
                result = self.server.service.open_animation(str(payload.get("pack_id", "")), str(payload.get("slot", "")))
            elif parsed.path == "/api/open-output":
                result = self.server.service.open_output()
            else:
                self.send_error(HTTPStatus.NOT_FOUND)
                return
            self._send_json(HTTPStatus.OK, result)
        except Exception as exc:  # user-facing local API boundary
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
        finally:
            _desktop_folder_dialog.reset(dialog_token)
            _picker_english.reset(language_token)
            lock.release()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Darkest Dungeon 本地 Mod 整合器")
    parser.add_argument("--port", type=int, default=0, help="本地端口；默认自动选择")
    parser.add_argument("--no-browser", action="store_true", help="不自动打开浏览器")
    parser.add_argument("--check", action="store_true", help="读取状态后退出，用于安装检查")
    return parser


def create_local_server(service, port=0):
    token = secrets.token_urlsafe(24)
    server = SkinManagerHTTPServer(("127.0.0.1", port), service, token)
    return server, f"http://127.0.0.1:{server.server_port}/?token={urllib.parse.quote(token)}"


def close_local_server(server):
    server.server_close()
    if server.service.prepared_deployment:
        server.service.cancel_deployment(server.service.prepared_deployment)


def main(argv: Optional[list[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    detected = environment.find_game(derive_game_root())
    service = SkinManagerService(detected or derive_game_root())
    service.requires_location = detected is None
    if args.check:
        if service.requires_location:
            print("未找到游戏目录，请打开管理器并选择 DarkestDungeon 文件夹。")
            return 2
        state = service.state()
        print(json.dumps({"ok": True, "stats": state["stats"], "python": sys.executable}, ensure_ascii=False))
        return 0
    if not (WEB_DIR / "index.html").is_file():
        print("网页前端文件缺失：" + str(WEB_DIR), file=sys.stderr)
        return 2
    server, url = create_local_server(service, args.port)
    print("暗黑地牢 Mod 整合器：" + url, flush=True)
    if not args.no_browser:
        threading.Timer(0.2, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever(poll_interval=0.25)
    except KeyboardInterrupt:
        pass
    finally:
        close_local_server(server)
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
