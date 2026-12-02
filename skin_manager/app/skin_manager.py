"""Darkest Dungeon 1 skin manager.

This module intentionally uses only Python's standard library.  It scans
Workshop and local mod folders, keeps a small JSON catalog/configuration, and
builds one local mod containing either selected palette skins or one complete
skeleton pack per hero.  The latter is deliberately a launch-time profile:
all files belonging to a selected hero are copied together so that its
skeleton, animations and effects remain coherent.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import string
import struct
import sys
import tempfile
import uuid
import xml.etree.ElementTree as ET
import zlib
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping, Optional, Sequence

from . import hero_presets
from .content_types import CATEGORY_LABELS, CONTENT_NOTES, content_selection_issue, describe_content
from .file_ops import copy_build_file
from .hero_rules import is_official_hero, is_mod_hero_path
from .localization import DLC_TRANSLATION, FEMININE_NAMES, remove_overlapping_hero_names


SCHEMA_VERSION = 1
ORIGINAL_SKIN_LETTERS = tuple("ABCD")
TARGET_SKIN_LETTERS = tuple(string.ascii_uppercase[4:])  # E-Z, 22 slots
MAX_SELECTABLE_SKINS = len(TARGET_SKIN_LETTERS)
# Keep the batch import endpoint bounded.  Imports copy complete Mod trees, so
# an unbounded request could otherwise tie up the local manager (and fill the
# managed library) for an accidental amount of time.
MAX_BATCH_IMPORTS = 100
SKIN_NAME_RE = re.compile(r"^(?P<hero>.+)_(?P<letter>[A-Z])$")

# A skeleton profile copies resource directories that live beside ``heroes``
# in a source Mod.  The set documents the common DD1 resource roots while the
# builder also accepts other non-administrative top-level directories: Mods
# occasionally introduce a new runtime root, and silently dropping it would
# make a skeleton profile incomplete.
KNOWN_RUNTIME_ROOTS = frozenset(
    {
        "audio",
        "colours",
        "effects",
        "fx",
        "localization",
        "panels",
        "raid",
        "shared",
    }
)
EXCLUDED_TOP_LEVEL_ROOTS = frozenset({"heroes"})
EXCLUDED_FILENAMES = frozenset(
    {
        "modfiles.txt",
        "project.xml",
        "preview_icon.png",
        "preview_icon.jpg",
        "preview_icon.jpeg",
        "preview_icon.tga",
    }
)
LOG_DIR_NAMES = frozenset({"log", "logs", "upload", "uploads", "upload_log", "upload_logs"})
LOG_FILE_RE = re.compile(r"(?:^|[_.-])(log|logs)(?:$|[_.-])", re.IGNORECASE)
# Direct children below the manager-owned library are user imports.  Internal
# directories are intentionally kept inside the same filesystem so a removal
# can be published with one atomic rename, but they must never become catalog
# sources themselves.
LIBRARY_INTERNAL_DIR_NAMES = frozenset({".trash"})

# Generic DLC content is kept separate from hero skin imports.  The game ships
# a small set of official DLC folders beside Workshop-style user content; the
# latter is migrated out of ``data/dlc`` so the generated Mod can own its load
# order without touching the game's bundled files.
CONTENT_LIBRARY_INTERNAL_DIR_NAMES = frozenset({".trash"})
CONTENT_SOURCE_KIND = "content"
CONTENT_CATEGORY_LABELS = CATEGORY_LABELS
CONTENT_CATEGORY_ORDER = tuple(CONTENT_CATEGORY_LABELS)
# Official DD1 DLC folder names used by Steam/macOS builds.  Detection also
# checks the PublishedFileId in project.xml, so a renamed official directory
# remains protected.
OFFICIAL_DLC_NAME_PREFIXES = frozenset(
    {
        "262060_",
        "445700_",
        "4964110_",
        "580100_",
        "702540_",
        "735730_",
    }
)
OFFICIAL_DLC_NAME_TOKENS = frozenset(
    {
        "crimson_court",
        "color_of_madness",
        "colour_of_madness",
        "fires_edge",
        "musketeer",
        "darkest_dungeon",
        "shieldbreaker",
        "official",
    }
)
OFFICIAL_DLC_PUBLISHED_IDS = frozenset({"262060", "445700", "4964110", "580100", "702540", "735730"})
CONTENT_PREVIEW_FILENAMES = frozenset(
    {
        "preview_icon.png",
        "preview_icon.jpg",
        "preview_icon.jpeg",
        "preview_icon.tga",
        "preview.png",
        "preview.jpg",
        "preview.jpeg",
        "preview.tga",
    }
)
CONTENT_IMAGE_SUFFIXES = frozenset({".png", ".jpg", ".jpeg", ".tga", ".webp"})
CONTENT_RUNTIME_ROOTS = frozenset(
    {
        "activity_log",
        "audio",
        "campaign",
        "colours",
        "curios",
        "cursors",
        "dlc",
        "dungeons",
        "effects",
        "fe_flow",
        "fonts",
        "fx",
        "game_over",
        "heroes",
        "inventory",
        "loading_screen",
        "localization",
        "loot",
        "maps",
        "modes",
        "monsters",
        "overlays",
        "panels",
        "props",
        "quests",
        "raid",
        "raid_results",
        "scripts",
        "scrolls",
        "shaders",
        "shared",
        "trinkets",
        "upgrades",
        "user_information",
        "video",
    }
)
CONTENT_RUNTIME_SUFFIXES = frozenset(
    {
        ".atlas",
        ".bank",
        ".darkest",
        ".fev",
        ".fsb",
        ".ogg",
        ".png",
        ".skel",
        ".tga",
        ".wav",
    }
)

# Optional metadata owned by the manager.  It deliberately lives in a hidden
# root file so a generated Mod never treats the UI-only variant declaration as
# a Darkest Dungeon runtime asset.
CONTENT_VARIANT_METADATA_FILENAME = ".skin_manager.json"
CONTENT_VARIANT_METADATA_MAX_BYTES = 16 * 1024
CONTENT_VARIANT_METADATA_FIELDS = frozenset(
    {"variant_group", "variant_label", "variant_order", "direct_dlc_target"}
)
# These are the only two official DLC destinations that a content package is
# ever allowed to write.  Keep the values exact: accepting path-like aliases
# here would make the protection much harder to audit.
DIRECT_DLC_TARGETS = frozenset(
    {
        "580100_crimson_court/features/crimson_court/monsters",
        "735730_color_of_madness/monsters",
    }
)
# Legacy snapshots used when no user-supplied official baseline is installed.
# Keep their name stable for historical recovery and earlier installations.
DIRECT_DLC_CONTENT_BACKUP_ROOT = "direct_dlc_monsters_before_CC_COM_20260904"
# These heroes' vanilla data is loaded from their official DLC directly, so a
# selected complete skeleton pack must be installed there instead of inside
# the generated optional Mod.  Keep this mapping exact: the target is also a
# security boundary for all filesystem writes made by the web service.
FLAGELLANT_DIRECT_DLC_TARGET = "580100_crimson_court/features/flagellant/heroes/flagellant"
MUSKETEER_DIRECT_DLC_TARGET = "445700_musketeer/heroes/musketeer"
DUELIST_DIRECT_DLC_TARGET = "4964110_fires_edge/features/duelist/heroes/duelist"
RUNAWAY_DIRECT_DLC_TARGET = "4964110_fires_edge/features/runaway/heroes/runaway"
SHIELDBREAKER_DIRECT_DLC_TARGET = "702540_shieldbreaker/heroes/shieldbreaker"
DIRECT_DLC_HERO_TARGETS = {
    "flagellant": FLAGELLANT_DIRECT_DLC_TARGET,
    "musketeer": MUSKETEER_DIRECT_DLC_TARGET,
    "duelist": DUELIST_DIRECT_DLC_TARGET,
    "runaway": RUNAWAY_DIRECT_DLC_TARGET,
    "shieldbreaker": SHIELDBREAKER_DIRECT_DLC_TARGET,
}
DIRECT_DLC_HEROES = frozenset(DIRECT_DLC_HERO_TARGETS)
OFFICIAL_DLC_BASELINE_ROOT = "official_default"

# The user's fixed baseline profile.  These folders are the numbered parts
# of the previously integrated pack; the number is part of the stable
# identifier because the containing letter only describes the old install
# order.  Keep this tuple ordered: later entries intentionally win when two
# baseline Mods provide the same runtime path.
DEFAULT_BASE_MODS = (
    "A (1)",
    "A (2)",
    "A (3)",
    "A (4)",
    "A (5)",
    "A (6)",
    "A (7)",
    "A (8)",
    "A (9)",
    "B (12)",
    "B (14)",
    "B (15)",
    "B (19)",
)
BASE_MOD_META_FILENAMES = frozenset({"project.xml", "modfiles.txt", "hints.xml"})
BASE_MOD_META_DIR_NAMES = frozenset({"preview"})
BASE_MOD_MANUAL_ONLY_IDS = frozenset({"A (1)"})
BASE_MOD_ID_RE = re.compile(r"^(?P<group>[A-Za-z])\s*\(\s*(?P<number>\d+)\s*\)$")
NON_RUNTIME_DIR_NAMES = frozenset(
    {
        "__pycache__",
        ".mypy_cache",
        ".pytest_cache",
        "test",
        "tests",
        "temp",
        "tmp",
    }
)
NON_RUNTIME_FILE_SUFFIXES = frozenset(
    {
        ".7z",
        ".aseprite",
        ".backup",
        ".bak",
        ".blend",
        ".kra",
        ".md",
        ".orig",
        ".py",
        ".pyc",
        ".rar",
        ".rej",
        ".swo",
        ".swp",
        ".temp",
        ".tmp",
        ".xcf",
        ".zip",
    }
)
DOCUMENT_FILE_RE = re.compile(
    r"^(?:read[ _-]?me|change[ _-]?log|license|credits)(?:$|[ ._-])",
    re.IGNORECASE,
)
PREVIEW_FILE_RE = re.compile(r"(?:^|[ ._-])preview(?:$|[ ._-])", re.IGNORECASE)


class SkinManagerError(Exception):
    """Expected user-facing error (bad catalog/configuration, etc.)."""


class CapacityError(SkinManagerError):
    """A hero has more than the 22 available E-Z slots."""


class CatalogError(SkinManagerError):
    """The catalog is missing or malformed."""


class SharedResourceError(SkinManagerError):
    """A selected skin depends on hero-level resources we cannot slot safely."""


class ExternalResourceConflictError(SharedResourceError):
    """Two selected skeleton packs provide different global resource files."""


@dataclass(frozen=True)
class Layout:
    game_root: Path
    workshop_root: Path
    mods_roots: tuple[Path, ...]
    mods_root: Path

    @property
    def library_root(self) -> Path:
        """Managed import library owned by the skin manager.

        Imported sources intentionally live outside the game's active Mod
        directory.  They are catalogued as ``library`` sources and copied
        into the generated DLC Mod only when the user activates a pack.
        """

        return self.game_root / "skin_manager" / "library"

    @property
    def content_library_root(self) -> Path:
        """Managed library for non-hero DLC content sources."""

        return self.game_root / "skin_manager" / "content_library"

    @property
    def dlc_root(self) -> Path:
        """Steam data/dlc root, preferring the executable's Steam bundle."""

        candidates = (
            self.game_root / "_osx" / "Darkest.app" / "Contents" / "Resources" / "data" / "dlc",
            self.game_root / "_osxnosteam" / "Darkest.app" / "Contents" / "Resources" / "data" / "dlc",
            self.game_root / "data" / "dlc",
            self.game_root / "dlc",
        )
        for candidate in candidates:
            if candidate.is_dir():
                return _resolved(candidate)
        return _resolved(self.game_root / "dlc" if os.name == "nt" else candidates[0])


def _resolved(path: Path | str) -> Path:
    return Path(path).expanduser().resolve()


def detect_layout(
    game_root: Path | str | None = None,
    workshop_root: Path | str | None = None,
    mods_root: Path | str | None = None,
) -> Layout:
    """Detect the Steam/Mac layout used by this installation.

    ``_osxnosteam/Darkest.app/Contents/mods`` is preferred when present.  It
    is the layout used by the current Mac installation, while the ordinary
    ``<game>/mods`` directory remains a scan candidate and fallback.
    """

    root = _resolved(game_root or Path.cwd())
    if workshop_root is None:
        workshop = root.parent.parent / "workshop" / "content" / "262060"
        # Keep the explicit relative form as a fallback for unusual symlinked
        # layouts; both resolve to the same path in a normal Steam install.
        if not workshop.exists():
            workshop = _resolved(root / ".." / ".." / "workshop" / "content" / "262060")
    else:
        workshop = _resolved(workshop_root)

    if mods_root is not None:
        candidates = [_resolved(mods_root)]
    else:
        candidates = [
            root / "_osxnosteam" / "Darkest.app" / "Contents" / "mods",
            root / "mods",
            root / "_osx" / "Darkest.app" / "Contents" / "mods",
            root / "_osx" / "Darkest.app" / "Contents" / "Resources" / "data" / "mods",
            root / "_osxnosteam" / "Darkest.app" / "Contents" / "Resources" / "data" / "mods",
        ]
    normalized: list[Path] = []
    for candidate in candidates:
        candidate = _resolved(candidate)
        if candidate not in normalized and (candidate.exists() or mods_root is not None):
            normalized.append(candidate)
    if not normalized:
        # A new install may not have created mods yet.  Prefer the canonical
        # root path for a future build in that case.
        normalized = [_resolved(root / "mods")]
    return Layout(root, workshop, tuple(normalized), normalized[0])


def default_catalog_path(game_root: Path | str | None = None) -> Path:
    return _resolved(game_root or Path.cwd()) / "skin_manager" / "catalog.json"


def default_config_path(game_root: Path | str | None = None) -> Path:
    return _resolved(game_root or Path.cwd()) / "skin_manager" / "config.json"


def default_content_library_path(game_root: Path | str | None = None) -> Path:
    """Return the manager-owned generic DLC content library."""

    return _resolved(game_root or Path.cwd()) / "skin_manager" / "content_library"


def default_output_path(layout: Layout) -> Path:
    # Steam launches ``_osx/Darkest.app`` on macOS.  This installation keeps
    # locally injected skin packs in the app's shared data/dlc tree; the
    # NoSteam bundle merely symlinks back to the same data directory.  A Mod
    # built under ``_osxnosteam/.../Contents/mods`` is therefore invisible to
    # the Steam executable even though that directory happens to exist.
    mac_steam_dlc = layout.game_root / "_osx" / "Darkest.app" / "Contents" / "Resources" / "data" / "dlc"
    if mac_steam_dlc.is_dir():
        return _resolved(mac_steam_dlc / "skin_manager_generated")
    return layout.mods_root / "skin_manager_generated"


def _normalise_base_mod_id(value: Any) -> str:
    """Return the stable display ID used for one baseline Mod.

    Config files written by early development builds sometimes used a bare
    number (for example ``15``) or omitted spaces in ``B(15)``.  Accept those
    spellings while keeping the manifest and lookup paths canonical.  Unknown
    names remain intact so a future user-provided allowlist can still be
    resolved by exact folder name.
    """

    if isinstance(value, Mapping):
        value = value.get("id", value.get("name", ""))
    if isinstance(value, bool):
        return ""
    if isinstance(value, int):
        text = str(value)
    else:
        text = str(value or "").strip()
    if not text:
        return ""
    match = BASE_MOD_ID_RE.fullmatch(text)
    if match:
        return f"{match.group('group').upper()} ({int(match.group('number'))})"
    if text.isdigit():
        number = int(text)
        for candidate in DEFAULT_BASE_MODS:
            candidate_match = BASE_MOD_ID_RE.fullmatch(candidate)
            if candidate_match and int(candidate_match.group("number")) == number:
                return candidate
    return text


def normalise_base_mod_ids(base_mods: Sequence[Any] | None = None) -> list[str]:
    """Normalise a configured baseline allowlist while retaining its order."""

    values: Sequence[Any] = DEFAULT_BASE_MODS if base_mods is None else base_mods
    if isinstance(values, (str, bytes)) or not isinstance(values, Sequence):
        raise SkinManagerError("config base_mods 必须是 Mod 名称列表")
    result: list[str] = []
    seen: set[str] = set()
    for value in values:
        identifier = _normalise_base_mod_id(value)
        if not identifier or identifier in seen:
            continue
        seen.add(identifier)
        result.append(identifier)
    return result


def _base_mod_search_roots(game_root: Path) -> list[Path]:
    """Return baseline lookup roots in the Steam-first priority order."""

    root = _resolved(game_root)
    layout = detect_layout(root)
    candidates = [
        root / "_osx" / "Darkest.app" / "Contents" / "Resources" / "data" / "dlc",
        root / "_osxnosteam" / "Darkest.app" / "Contents" / "Resources" / "data" / "dlc",
        # Portable release bundles keep baseline Mods under the manager so a
        # fresh install does not need to write into the active Mod directory.
        root / "skin_manager" / "base_mods",
        root / "_osxnosteam" / "Darkest.app" / "Contents" / "mods",
        *layout.mods_roots,
        root / "mods",
        root / "_osx" / "Darkest.app" / "Contents" / "mods",
        root / "_osx" / "Darkest.app" / "Contents" / "Resources" / "data" / "mods",
        root / "_osxnosteam" / "Darkest.app" / "Contents" / "Resources" / "data" / "mods",
    ]
    result: list[Path] = []
    for candidate in candidates:
        resolved = _resolved(candidate)
        if resolved not in result:
            result.append(resolved)
    return result


def resolve_base_mod_sources(
    game_root: Path | str | None = None,
    base_mods: Sequence[Any] | None = None,
    base_mod_sources: Sequence[Path | str] | Mapping[str, Path | str] | None = None,
) -> dict[str, Any]:
    """Resolve baseline Mod folders and report missing entries.

    When explicit paths are supplied (primarily useful for tests and future
    advanced profiles), their order is authoritative.  Otherwise each ID is
    looked up in the first existing candidate root, preferring Steam DLC and
    then the NoSteam DLC/mod layouts.
    """

    identifiers = normalise_base_mod_ids(base_mods)
    records: list[dict[str, Any]] = []
    if base_mod_sources is not None:
        if isinstance(base_mod_sources, Mapping):
            explicit_items: list[tuple[str, Path | str]] = [
                (str(key), value) for key, value in base_mod_sources.items()
            ]
        else:
            explicit_items = []
            for index, value in enumerate(base_mod_sources):
                if isinstance(value, Mapping):
                    identifier = _normalise_base_mod_id(value.get("id", value.get("name", "")))
                    path_value = value.get("path", "")
                elif isinstance(value, (tuple, list)) and len(value) == 2:
                    identifier = _normalise_base_mod_id(value[0])
                    path_value = value[1]
                else:
                    path_value = value
                    identifier = ""
                path_text = str(path_value or "").strip()
                if not identifier:
                    identifier = _normalise_base_mod_id(Path(path_text).name) or f"base-{index + 1}"
                explicit_items.append((identifier, path_text))
        for identifier_raw, path_value in explicit_items:
            identifier = _normalise_base_mod_id(identifier_raw) or str(identifier_raw).strip()
            path = _resolved(path_value) if str(path_value).strip() else None
            found = bool(path and path.is_dir() and not path.is_symlink())
            records.append(
                {
                    "id": identifier,
                    "path": str(path) if path else "",
                    "found": found,
                    "manual_only": identifier in BASE_MOD_MANUAL_ONLY_IDS,
                    "lookup": "explicit",
                }
            )
    else:
        roots = _base_mod_search_roots(_resolved(game_root)) if game_root is not None else []
        for identifier in identifiers:
            found_path: Path | None = None
            found_root: Path | None = None
            for root in roots:
                candidate = root / identifier
                if candidate.is_dir() and not candidate.is_symlink():
                    found_path = _resolved(candidate)
                    found_root = root
                    break
            records.append(
                {
                    "id": identifier,
                    "path": str(found_path) if found_path else "",
                    "found": found_path is not None,
                    "manual_only": identifier in BASE_MOD_MANUAL_ONLY_IDS,
                    "lookup": str(found_root) if found_root else "",
                }
            )
    missing = [record for record in records if not record["found"]]
    return {
        "ids": [str(record["id"]) for record in records],
        "sources": records,
        "missing": missing,
        "search_roots": [str(root) for root in (_base_mod_search_roots(_resolved(game_root)) if game_root is not None and base_mod_sources is None else [])],
    }


def base_mod_summary(
    game_root: Path | str | None = None,
    base_mods: Sequence[Any] | None = None,
    base_mod_sources: Sequence[Path | str] | Mapping[str, Path | str] | None = None,
) -> dict[str, Any]:
    """Return the user-facing baseline profile status without copying files."""

    resolution = resolve_base_mod_sources(game_root, base_mods, base_mod_sources)
    warnings = [
        {
            "id": str(record.get("id", "")),
            "type": "manual_only",
            "message": "A (1) 只能在普通 Mod 加载前生效，已从生成 DLC 排除；如需使用请按原方式手动启用。",
        }
        for record in resolution.get("sources", [])
        if str(record.get("id", "")) in BASE_MOD_MANUAL_ONLY_IDS
    ]
    return {
        "enabled": bool(resolution.get("ids")),
        "ids": list(resolution.get("ids", [])),
        "sources": [dict(record) for record in resolution.get("sources", [])],
        "missing": [dict(record) for record in resolution.get("missing", [])],
        "search_roots": list(resolution.get("search_roots", [])),
        "warnings": warnings,
    }


def _text(element: ET.Element, name: str, fallback: str = "") -> str:
    child = element.find(name)
    return (child.text or "").strip() if child is not None else fallback


def read_project_metadata(project_file: Path) -> dict[str, Any]:
    try:
        tree = ET.parse(project_file)
    except (ET.ParseError, OSError) as exc:
        raise CatalogError(f"无法读取 project.xml: {project_file}: {exc}") from exc
    project = tree.getroot()
    return {
        "title": _text(project, "Title", project_file.parent.name),
        "published_file_id": _text(project, "PublishedFileId"),
        "language": _text(project, "Language"),
        "project_file": str(project_file),
    }


def _source_id(kind: str, directory: Path) -> str:
    # Workshop IDs are normally numeric, while local mod folder names may
    # contain spaces.  Keeping the directory name makes IDs readable and
    # stable across repeated scans.
    return f"{kind}:{directory.name}"


def _content_source_id(directory: Path) -> str:
    return _source_id(CONTENT_SOURCE_KIND, directory)


def _content_category(text: str) -> str:
    return str(describe_content([], text)["category"])


def _content_category_for_source(source: Path, title: str = "") -> str:
    description = describe_content(
        (relative.as_posix() for _path, relative in _content_runtime_files(source)),
        f"{source.name} {title}",
        variant=bool(_content_variant_metadata(source).get("variant_group")),
    )
    return str(description["category"])


def _best_effort_project_metadata(project_file: Path, fallback: str) -> dict[str, str]:
    """Read title/language/PublishedFileId without hiding a usable source."""

    if not project_file.is_file() or project_file.is_symlink():
        return {"title": fallback, "language": "english", "published_file_id": ""}
    try:
        metadata = read_project_metadata(project_file)
    except CatalogError:
        return {"title": fallback, "language": "english", "published_file_id": ""}
    return {
        "title": str(metadata.get("title", "") or fallback),
        "language": str(metadata.get("language", "") or "english"),
        "published_file_id": str(metadata.get("published_file_id", "") or ""),
    }


def _is_official_dlc_dir(directory: Path, base_ids: Sequence[str] | None = None) -> bool:
    """Return whether a direct DLC child is protected from migration."""

    name = directory.name.strip()
    lower_name = name.casefold()
    if lower_name in {"skin_manager_generated", "content_library", ".trash"}:
        return True
    if any(lower_name.startswith(prefix.casefold()) for prefix in OFFICIAL_DLC_NAME_PREFIXES):
        return True
    compact_name = re.sub(r"[^a-z0-9]+", "", lower_name)
    compact_official_tokens = {
        re.sub(r"[^a-z0-9]+", "", token.casefold())
        for token in OFFICIAL_DLC_NAME_TOKENS
    }
    if compact_name in compact_official_tokens:
        return True
    candidates = set(DEFAULT_BASE_MODS)
    if base_ids is not None:
        candidates.update(normalise_base_mod_ids(base_ids))
    if name in candidates or _normalise_base_mod_id(name) in candidates:
        return True
    metadata = _best_effort_project_metadata(directory / "project.xml", name)
    published = metadata.get("published_file_id", "").strip()
    return published in OFFICIAL_DLC_PUBLISHED_IDS


def _content_runtime_files(source: Path) -> Iterable[tuple[Path, Path]]:
    """Yield safe game-root runtime files from one content source.

    Content Mods are mounted at the game's data root, so a top-level folder
    must match a real data root.  This prevents an accidentally imported hero
    subfolder (``occultist_A``/``anim``/``fx``) or an author's wrapper folder
    from being emitted at a path the game never reads.
    """

    if not source.is_dir() or source.is_symlink():
        raise SkinManagerError(f"内容来源目录不存在或不可用: {source}")
    for current, dirs, files in os.walk(source, topdown=True, followlinks=False):
        current_path = Path(current)
        relative_dir = current_path.relative_to(source)
        dirs[:] = sorted(
            name
            for name in dirs
            if not (current_path / name).is_symlink()
            and _skip_reason(relative_dir / name, skip_shared_art=False, skip_admin=True) is None
            and (bool(relative_dir.parts) or name.casefold() in CONTENT_RUNTIME_ROOTS)
        )
        for file_name in sorted(files):
            source_file = current_path / file_name
            relative = source_file.relative_to(source)
            if source_file.is_symlink():
                raise SkinManagerError(f"内容来源包含符号链接，已拒绝: {source_file}")
            if _skip_reason(relative, skip_shared_art=False, skip_admin=True) is not None:
                continue
            # DD1 runtime content belongs under a data-root directory. Root
            # files are upload notes, previews, or unpacking leftovers in the
            # managed sources we support; generated metadata is written later.
            if len(relative.parts) == 1:
                continue
            yield source_file, relative


def _content_preview_path(source: Path) -> Path | None:
    """Resolve a preview image while staying inside a managed source."""

    if not source.is_dir() or source.is_symlink():
        return None
    candidates: list[Path] = []
    try:
        for current, dirs, files in os.walk(source, topdown=True, followlinks=False):
            current_path = Path(current)
            dirs[:] = sorted(name for name in dirs if not (current_path / name).is_symlink() and not name.startswith("."))
            for file_name in sorted(files):
                file_path = current_path / file_name
                if file_path.is_symlink():
                    continue
                if file_name.casefold() in CONTENT_PREVIEW_FILENAMES:
                    candidates.append(file_path)
    except OSError:
        return None
    if not candidates:
        return None
    # Prefer a preview in the source root, then the shallowest path and a
    # stable case-insensitive spelling.
    candidates.sort(key=lambda path: (len(path.relative_to(source).parts), str(path.relative_to(source)).casefold()))
    return candidates[0]


def _content_items(source: Path) -> list[dict[str, Any]]:
    """Return a compact top-level tree for the expandable sidebar."""

    items: list[dict[str, Any]] = []
    try:
        entries = sorted((entry for entry in source.iterdir() if not entry.name.startswith(".")), key=lambda p: p.name.casefold())
    except OSError:
        return items
    runtime_files = list(_content_runtime_files(source))
    for entry in entries:
        if entry.is_symlink() or entry.name.casefold() in EXCLUDED_FILENAMES:
            continue
        if entry.is_dir():
            matching = [
                file_path
                for file_path, relative in runtime_files
                if relative.parts and relative.parts[0] == entry.name
            ]
            file_count = len(matching)
            total_bytes = sum(file_path.stat().st_size for file_path in matching)
            if not file_count:
                continue
            items.append({"name": entry.name, "path": entry.name, "kind": "directory", "file_count": file_count, "total_bytes": total_bytes})
    return items


def _content_variant_metadata(source: Path, *, strict: bool = False) -> dict[str, Any]:
    """Read and validate one manager-owned content metadata file.

    A malformed declaration must not make the whole sidebar unavailable, so
    normal catalog scans retain a short ``metadata_error`` instead of raising.
    Operations which could write official DLC call this helper with
    ``strict=True`` and therefore fail closed.
    """

    metadata_file = source / CONTENT_VARIANT_METADATA_FILENAME
    if metadata_file.is_symlink():
        message = f"{CONTENT_VARIANT_METADATA_FILENAME} 不能是符号链接"
        if strict:
            raise SkinManagerError(message)
        return {"metadata_error": message}
    if not metadata_file.exists():
        return {}

    def invalid(message: str) -> dict[str, Any]:
        if strict:
            raise SkinManagerError(message)
        return {"metadata_error": message}

    try:
        size = metadata_file.stat().st_size
    except OSError as exc:
        return invalid(f"无法读取 {CONTENT_VARIANT_METADATA_FILENAME}: {exc}")
    if size > CONTENT_VARIANT_METADATA_MAX_BYTES:
        return invalid(
            f"{CONTENT_VARIANT_METADATA_FILENAME} 过大（最多 {CONTENT_VARIANT_METADATA_MAX_BYTES} 字节）"
        )
    try:
        raw_text = metadata_file.read_text(encoding="utf-8")
        raw = json.loads(raw_text, object_pairs_hook=_unique_json_object)
    except (OSError, UnicodeError, json.JSONDecodeError, ValueError) as exc:
        return invalid(f"无法解析 {CONTENT_VARIANT_METADATA_FILENAME}: {exc}")
    if not isinstance(raw, dict):
        return invalid(f"{CONTENT_VARIANT_METADATA_FILENAME} 必须是 JSON 对象")
    unknown = sorted(set(raw) - CONTENT_VARIANT_METADATA_FIELDS)
    if unknown:
        return invalid(
            f"{CONTENT_VARIANT_METADATA_FILENAME} 包含不支持的字段: {', '.join(str(item) for item in unknown)}"
        )

    result: dict[str, Any] = {}
    for key in ("variant_group", "variant_label"):
        if key not in raw:
            continue
        value = raw[key]
        if not isinstance(value, str) or not value.strip():
            return invalid(f"{CONTENT_VARIANT_METADATA_FILENAME} 的 {key} 必须是非空字符串")
        value = value.strip()
        if len(value) > 120:
            return invalid(f"{CONTENT_VARIANT_METADATA_FILENAME} 的 {key} 过长（最多 120 个字符）")
        if any(ord(char) < 32 or ord(char) == 127 for char in value):
            return invalid(f"{CONTENT_VARIANT_METADATA_FILENAME} 的 {key} 不能包含控制字符")
        result[key] = value

    if "variant_order" in raw:
        value = raw["variant_order"]
        if isinstance(value, bool) or not isinstance(value, int) or not (-1_000_000 <= value <= 1_000_000):
            return invalid(f"{CONTENT_VARIANT_METADATA_FILENAME} 的 variant_order 必须是有限整数")
        result["variant_order"] = value

    if "direct_dlc_target" in raw:
        value = raw["direct_dlc_target"]
        if not isinstance(value, str) or value not in DIRECT_DLC_TARGETS:
            return invalid(
                f"{CONTENT_VARIANT_METADATA_FILENAME} 的 direct_dlc_target 不在允许列表中"
            )
        result["direct_dlc_target"] = value
    return result


def _unique_json_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    """Reject duplicate JSON object keys in manager metadata."""

    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"重复字段: {key}")
        result[key] = value
    return result


def _scan_content_source(source: Path, selected: bool = True) -> dict[str, Any]:
    metadata = _best_effort_project_metadata(source / "project.xml", source.name)
    variant = _content_variant_metadata(source)
    files = list(_content_runtime_files(source))
    roots = sorted({relative.parts[0] for _path, relative in files if relative.parts}, key=str.casefold)
    # Root-level runtime files are represented by their filename; this makes
    # ``roots`` useful even for a source containing only e.g. audio.bank.
    roots.extend(sorted({relative.name for _path, relative in files if len(relative.parts) == 1}, key=str.casefold))
    roots = sorted(set(roots), key=str.casefold)
    preview = _content_preview_path(source)
    description = describe_content(
        (relative.as_posix() for _path, relative in files),
        f"{source.name} {metadata['title']}",
        variant=bool(variant.get("variant_group")),
    )
    if note := CONTENT_NOTES.get(metadata["published_file_id"]):
        description["selection_note"] = note
    if metadata["published_file_id"] == "3006239689" and "饰品" in description["content_tags"]:
        description.update(category="trinket", category_label=CATEGORY_LABELS["trinket"],
                           content_summary="加入饰品，同时包含怪癖、遭遇和地牢资源。")
    record = {
        "id": _content_source_id(source),
        "kind": CONTENT_SOURCE_KIND,
        "name": metadata["title"] or source.name,
        "path": str(source),
        **description,
        "roots": roots,
        "items": _content_items(source),
        "file_count": len(files),
        "total_bytes": sum(path.stat().st_size for path, _relative in files),
        "selected": bool(selected),
        "has_preview": bool(preview and preview.is_file()),
        "preview_path": str(preview) if preview else "",
        "preview_relative": str(preview.relative_to(source).as_posix()) if preview else "",
        "published_file_id": metadata["published_file_id"],
        "language": metadata["language"],
        # Keep these fields flat for older/browser clients and to make the
        # catalog easy to inspect by hand.  ``None`` means no explicit order.
        "variant_group": str(variant.get("variant_group", "") or ""),
        "variant_label": str(variant.get("variant_label", "") or ""),
        "variant_order": variant.get("variant_order"),
        "direct_dlc_target": str(variant.get("direct_dlc_target", "") or ""),
    }
    if record["variant_group"] and record["variant_label"]:
        record["variant"] = True
    if variant.get("metadata_error"):
        record["variant_metadata_error"] = str(variant["metadata_error"])
    return record


def scan_content_library(content_library: Path | str, selections: Mapping[str, Any] | None = None) -> list[dict[str, Any]]:
    """Scan direct children of ``content_library`` into UI/build records."""

    root = _resolved(content_library)
    if not root.is_dir():
        return []
    selected_map = selections if isinstance(selections, Mapping) else {}
    records: list[dict[str, Any]] = []
    try:
        children = sorted(
            (
                path
                for path in root.iterdir()
                if path.is_dir()
                and not path.is_symlink()
                and path.name not in CONTENT_LIBRARY_INTERNAL_DIR_NAMES
                and not path.name.startswith(".")
                # A restored/previously migrated official DLC copy may still
                # live in content_library for recovery.  Keep it out of the
                # catalog so it cannot be selected and copied into the
                # generated Mod as ordinary content.
                and not _is_official_dlc_dir(path)
            ),
            key=lambda path: path.name.casefold(),
        )
    except OSError:
        return []
    for source in children:
        source_id = _content_source_id(source)
        value = selected_map.get(source_id, True)
        if isinstance(value, Mapping):
            value = value.get("selected", True)
        record = _scan_content_source(source, bool(value))
        records.append(record)
    return records


def content_selection_map(config: Mapping[str, Any] | None) -> dict[str, bool]:
    """Normalize supported config spellings for generic content selection."""

    if not isinstance(config, Mapping):
        return {}
    raw = config.get("content_selections", config.get("content_selected", {}))
    if isinstance(raw, Mapping):
        return {str(key): bool(value) for key, value in raw.items()}
    if isinstance(raw, (list, tuple, set)):
        return {str(value): True for value in raw if str(value).strip()}
    return {}


def _content_config_with_defaults(config: Mapping[str, Any], records: Sequence[Mapping[str, Any]]) -> tuple[dict[str, Any], bool]:
    """Return a config retaining unknown fields and selecting new sources."""

    selected = content_selection_map(config)
    changed = not isinstance(config.get("content_selections"), Mapping)
    for record in records:
        source_id = str(record.get("id", ""))
        if source_id and source_id not in selected:
            selected[source_id] = True
            changed = True
    updated = with_config_updates(config, content_selections=selected)
    if config.get("content_selections") != selected:
        changed = True
    return updated, changed


def migrate_dlc_content(
    game_root: Path | str,
    config_path: Path | str | None = None,
) -> dict[str, Any]:
    """Move user DLC children into ``skin_manager/content_library`` safely.

    Only direct, non-symlink children of Steam's ``data/dlc`` are candidates.
    Official DLC, baseline Mods, generated output and hidden/recovery folders
    remain untouched.  The first migration of each source is selected by
    default; explicit prior toggles are retained.
    """

    root = _resolved(game_root)
    layout = detect_layout(root)
    dlc_root = layout.dlc_root
    content_root = layout.content_library_root
    if content_root.is_symlink():
        raise SkinManagerError("content_library 不能是符号链接，已拒绝自动迁移")
    if content_root.exists() and not content_root.is_dir():
        raise SkinManagerError("content_library 已存在但不是目录，已拒绝自动迁移")
    resolved_config_path = _resolved(config_path or default_config_path(root))
    # Validate an existing config before moving any DLC directory.  A corrupt
    # config must remain untouched so the user can repair or recover it.
    config = load_config(resolved_config_path) if resolved_config_path.exists() else {
        "schema_version": SCHEMA_VERSION,
        "selections": {},
        "active_packs": {},
    }
    content_root.mkdir(parents=True, exist_ok=True)
    migrated: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    if dlc_root.is_dir() and not dlc_root.is_symlink():
        configured_base_mods = config.get("base_mods") if "base_mods" in config else None
        base_ids = normalise_base_mod_ids(configured_base_mods)
        try:
            candidates = sorted((entry for entry in dlc_root.iterdir() if entry.is_dir()), key=lambda p: p.name.casefold())
        except OSError as exc:
            candidates = []
            skipped.append({"path": str(dlc_root), "reason": str(exc)})
        for source in candidates:
            if source.is_symlink() or source.name.startswith(".") or _is_official_dlc_dir(source, base_ids):
                continue
            try:
                _assert_no_symlinks(source)
                target = _library_destination(content_root, source.name)
                os.replace(source, target)
                # A project-less content pack still needs an editable title.
                if not (target / "project.xml").exists():
                    title = target.name
                    (target / "project.xml").write_text(_project_xml_for_title(title), encoding="utf-8")
                migrated.append({"source_path": str(source), "path": str(target), "source_id": _content_source_id(target)})
            except (OSError, SkinManagerError) as exc:
                skipped.append({"path": str(source), "reason": str(exc)})
    records = scan_content_library(content_root, content_selection_map(config))
    updated_config, config_changed = _content_config_with_defaults(config, records)
    if config_changed and (resolved_config_path.is_file() or records or migrated):
        write_json_atomic(resolved_config_path, updated_config)
    return {
        "dlc_root": str(dlc_root),
        "content_library": str(content_root),
        "migrated": migrated,
        "skipped": skipped,
        "content_sources": records,
        "config": updated_config,
        "config_changed": config_changed,
    }


def _shared_warnings(mod_dir: Path, source_id: str, heroes: Iterable[dict[str, Any]]) -> list[dict[str, str]]:
    warnings: list[dict[str, str]] = []
    hero_names = {str(hero["hero"]) for hero in heroes}
    heroes_dir = mod_dir / "heroes"
    for hero in heroes:
        hero_name = str(hero["hero"])
        hero_dir = heroes_dir / hero_name
        for shared_name in ("anim", "fx"):
            shared = hero_dir / shared_name
            if shared.exists():
                warnings.append(
                    {
                        "type": "shared_resource",
                        "source_id": source_id,
                        "hero": hero_name,
                        "path": str(shared.relative_to(mod_dir).as_posix()),
                        "reason": f"heroes/{hero_name}/{shared_name} 是英雄级共享资源，不按皮肤复制",
                    }
                )
        # A hero-level art definition is shared by the hero's skins.  We also
        # report any art definition elsewhere in the mod; it is never copied
        # by the builder.
        for file_path in hero_dir.rglob("*"):
            if file_path.is_file() and file_path.name.lower().endswith(".art.darkest"):
                warnings.append(
                    {
                        "type": "shared_resource",
                        "source_id": source_id,
                        "hero": hero_name,
                        "path": str(file_path.relative_to(mod_dir).as_posix()),
                        "reason": ".art.darkest 资源可能被多个皮肤共享，不按皮肤复制",
                    }
                )
    # Avoid an unused-variable lint warning while documenting that the set is
    # intentionally built from the catalog's discovered heroes.
    del hero_names
    return sorted(warnings, key=lambda item: (item["path"], item.get("hero", "")))


def _skeleton_pack(
    mod_dir: Path,
    source_id: str,
    hero_record: Mapping[str, Any],
    warnings: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """Create the catalog record for one source Mod's complete hero tree.

    A pack is intentionally keyed by source and hero, not by an individual
    colour variation.  Skeletons and their companion resources are shared by
    every skin below ``heroes/<hero>/`` and therefore have to be selected as a
    unit at build time.
    """

    hero = str(hero_record["hero"])
    hero_dir = mod_dir / "heroes" / hero
    skins = [dict(skin) for skin in hero_record.get("skins", [])]
    slot_letters = sorted(
        {
            str(match.group("letter"))
            for entry in hero_dir.iterdir()
            if entry.is_dir()
            for match in [SKIN_NAME_RE.fullmatch(entry.name)]
            if match is not None and match.group("hero") == hero
        }
    )
    if not slot_letters:
        slot_letters = sorted({str(skin.get("letter", "")) for skin in skins if skin.get("letter")})
    pack_warnings = [
        dict(warning)
        for warning in warnings
        if not warning.get("hero") or str(warning.get("hero")) == hero
    ]
    return {
        "id": f"{source_id}:{hero}",
        "source_id": source_id,
        "source_mod": str(mod_dir),
        "source_name": str(mod_dir.name),
        "hero": hero,
        "path": str(hero_dir),
        "hero_path": f"heroes/{hero}",
        "original_slots": slot_letters,
        # ``slots`` is a short alias useful to CLI consumers; retain the
        # explicit ``original_slots`` name for machine-readable clarity.
        "slots": slot_letters,
        "skins": skins,
        "skin_ids": [str(skin["id"]) for skin in skins],
        "warnings": pack_warnings,
        "shared_resource_warnings": pack_warnings,
    }


def _discover_mod(mod_dir: Path, kind: str) -> tuple[dict[str, Any] | None, list[str]]:
    project_file = mod_dir / "project.xml"
    if not project_file.is_file():
        return None, []
    source_id = _source_id(kind, mod_dir)
    errors: list[str] = []
    try:
        metadata = read_project_metadata(project_file)
    except CatalogError as exc:
        return {
            "id": source_id,
            "kind": kind,
            "path": str(mod_dir),
            "name": mod_dir.name,
            "published_file_id": "",
            "skins": [],
            "warnings": [],
            "errors": [str(exc)],
        }, [str(exc)]
    hero_records: list[dict[str, Any]] = []
    heroes_dir = mod_dir / "heroes"
    if heroes_dir.is_dir():
        for hero_dir in sorted((path for path in heroes_dir.iterdir() if path.is_dir()), key=lambda p: p.name.lower()):
            skins: list[dict[str, Any]] = []
            for skin_dir in sorted((path for path in hero_dir.iterdir() if path.is_dir()), key=lambda p: p.name):
                match = SKIN_NAME_RE.fullmatch(skin_dir.name)
                if not match or match.group("hero") != hero_dir.name:
                    continue
                if not _skin_has_runtime_files(skin_dir):
                    # Portrait-only overrides are useful UI mods, but they are
                    # not a selectable full hero skin and must not consume a
                    # colour-variation slot.
                    continue
                letter = match.group("letter")
                skins.append(
                    {
                        "id": f"{source_id}:{hero_dir.name}:{letter}",
                        "hero": hero_dir.name,
                        "letter": letter,
                        "name": skin_dir.name,
                        "path": str(skin_dir),
                        "source_id": source_id,
                        "source_mod": str(mod_dir),
                    }
                )
            if skins:
                hero_records.append({"hero": hero_dir.name, "skins": skins})
    if not hero_records:
        return None, errors
    warnings = _shared_warnings(mod_dir, source_id, hero_records)
    packs = [_skeleton_pack(mod_dir, source_id, hero, warnings) for hero in hero_records]
    source = {
        "id": source_id,
        "kind": kind,
        "path": str(mod_dir),
        "name": metadata["title"] or mod_dir.name,
        "published_file_id": metadata["published_file_id"],
        "language": metadata["language"],
        "skins": [skin for hero in hero_records for skin in hero["skins"]],
        "heroes": hero_records,
        "packs": packs,
        "warnings": warnings,
        "errors": errors,
    }
    return source, errors


def _skin_has_runtime_files(skin_dir: Path) -> bool:
    """Return whether a skin directory looks like a complete DD1 skin.

    A portrait-only folder or an empty ``anim`` directory is not enough to
    make a selectable skeleton skin.  DD1 skin packs normally contain PNG
    textures, while a few custom packs keep Spine assets in the slot folder;
    accepting those three runtime extensions covers both layouts without
    treating arbitrary notes/metadata as a skin.
    """

    anim = skin_dir / "anim"
    if not anim.is_dir():
        return False
    try:
        return any(
            path.is_file() and path.suffix.lower() in {".png", ".skel", ".atlas"}
            for path in anim.rglob("*")
        )
    except OSError:
        return False


def _direct_skin_dirs(hero_dir: Path) -> list[Path]:
    """Find complete ``<hero>_[A-Z]`` directories below a hero root."""

    if not hero_dir.is_dir() or hero_dir.is_symlink():
        return []
    result: list[Path] = []
    try:
        children = sorted(
            (path for path in hero_dir.iterdir() if path.is_dir() and not path.is_symlink()),
            key=lambda path: path.name,
        )
    except OSError:
        return []
    for skin_dir in children:
        match = SKIN_NAME_RE.fullmatch(skin_dir.name)
        if match and match.group("hero") == hero_dir.name and _skin_has_runtime_files(skin_dir):
            result.append(skin_dir)
    return result


def _assert_no_symlinks(root: Path) -> None:
    """Reject symlinks anywhere in an imported source tree.

    The generated Mod must remain self-contained.  Following even an
    in-tree symlink would make the imported result dependent on a source
    outside the managed library and makes path-boundary auditing ambiguous,
    so imports use the stricter policy of rejecting all symlinks.
    """

    if root.is_symlink():
        raise SkinManagerError(f"导入路径不能是符号链接: {root}")
    if not root.is_dir():
        raise SkinManagerError(f"导入路径不是目录: {root}")
    for current, dirs, files in os.walk(root, topdown=True, followlinks=False):
        current_path = Path(current)
        for name in list(dirs) + list(files):
            candidate = current_path / name
            if candidate.is_symlink():
                raise SkinManagerError(f"导入内容包含符号链接，已拒绝: {candidate}")


def _import_project_title(project_file: Path | None, fallback: str) -> tuple[str, str, bool]:
    """Return title, language and whether a project file must be generated."""

    if project_file is None or not project_file.is_file():
        return fallback, "english", True
    if project_file.is_symlink():
        raise SkinManagerError(f"project.xml 不能是符号链接: {project_file}")
    metadata = read_project_metadata(project_file)
    return metadata.get("title") or fallback, metadata.get("language") or "english", False


def _project_xml_for_title(title: str, language: str = "english") -> str:
    """Build project metadata for an imported source without dependencies."""

    # XML escaping through ElementTree keeps arbitrary folder names safe while
    # retaining the same metadata shape as generated Mods.
    project = ET.Element("project")
    fields = {
        "PreviewIconFile": "preview_icon.png",
        "ItemDescriptionShort": "Imported by Darkest Dungeon Skin Manager.",
        "ModDataPath": "",
        "Title": title,
        "Language": language,
        "UpdateDetails": "",
        "Visibility": "private",
        "UploadMode": "direct_upload",
        "VersionMajor": "1",
        "VersionMinor": "0",
        "TargetBuild": "0",
    }
    for name, value in fields.items():
        child = ET.SubElement(project, name)
        child.text = value
    tags = ET.SubElement(project, "Tags")
    ET.SubElement(tags, "Tags").text = "skin"
    ET.SubElement(project, "ItemDescription").text = (
        "Imported by Skin Manager. Select one complete skeleton profile per hero."
    )
    return ET.tostring(project, encoding="unicode") + "\n"


def _copy_import_tree(
    source: Path,
    destination: Path,
    *,
    exclude_skin_dirs: set[str] | None = None,
    skip_admin: bool = True,
) -> int:
    """Copy a validated source tree while filtering Mod admin files."""

    if not source.is_dir() or source.is_symlink():
        raise SkinManagerError(f"导入目录不存在或不可用: {source}")
    exclude = exclude_skin_dirs or set()
    copied = 0
    source = source.resolve()
    destination.mkdir(parents=True, exist_ok=True)
    for current, dirs, files in os.walk(source, topdown=True, followlinks=False):
        current_path = Path(current)
        relative_dir = current_path.relative_to(source)
        if relative_dir == Path("."):
            relative_dir = Path()
        dirs[:] = sorted(
            name
            for name in dirs
            if name not in exclude
            and _skip_reason(
                relative_dir / name,
                skip_shared_art=False,
                skip_admin=skip_admin,
            )
            is None
        )
        target_dir = destination / relative_dir
        target_dir.mkdir(parents=True, exist_ok=True)
        for name in sorted(files):
            source_file = current_path / name
            relative = source_file.relative_to(source)
            if _skip_reason(relative, skip_shared_art=False, skip_admin=skip_admin) is not None:
                continue
            if source_file.is_symlink():
                raise SkinManagerError(f"导入内容包含符号链接，已拒绝: {source_file}")
            target_file = destination / relative
            target_file.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source_file, target_file)
            copied += 1
    return copied


def _library_destination(library_root: Path, requested_name: str) -> Path:
    """Choose a safe, non-colliding destination directory in the library."""

    name = requested_name.strip().replace("/", "_").replace("\\", "_")
    if not name or name in {".", ".."}:
        name = "imported-skin"
    # Folder names are user-facing labels, but control characters make logs
    # and Finder output hard to reason about.
    name = "".join(char for char in name if ord(char) >= 32).strip() or "imported-skin"
    candidate = library_root / name
    index = 2
    while candidate.exists() or candidate.is_symlink():
        candidate = library_root / f"{name} ({index})"
        index += 1
    return candidate


def import_skin_source(selected_path: Path | str, game_root: Path | str) -> dict[str, Any]:
    """Import a Mod, hero root, or single skin into ``skin_manager/library``.

    Accepted input shapes are:

    * a Mod root containing ``heroes/``;
    * a hero root containing one or more complete ``<hero>_[A-Z]`` folders;
    * one complete ``<hero>_[A-Z]`` folder.

    The source is first validated and copied to a same-filesystem staging
    directory, then atomically published under the managed library.  A fresh
    catalog is written before the summary is returned.  Existing config keys
    are intentionally untouched; future base-Mod allowlists therefore remain
    outside the import operation.
    """

    root = _resolved(game_root)
    selected = Path(selected_path).expanduser()
    if not selected.is_absolute():
        selected = (Path.cwd() / selected).absolute()
    if selected.is_symlink():
        raise SkinManagerError(f"导入路径不能是符号链接: {selected}")
    selected = selected.resolve()
    if not selected.is_dir():
        raise SkinManagerError(f"导入路径不是目录: {selected}")

    layout = detect_layout(root)
    library_root = layout.library_root
    library_root.mkdir(parents=True, exist_ok=True)
    try:
        selected.relative_to(library_root.resolve())
    except ValueError:
        pass
    else:
        raise SkinManagerError("不能把皮肤管理器 library 内的目录再次导入")
    _assert_no_symlinks(selected)

    selected_name = selected.name
    skin_match = SKIN_NAME_RE.fullmatch(selected_name)
    mode: str
    hero_names: list[str]
    skin_dirs: list[tuple[str, Path]]
    source_mod: Path | None = None
    source_project: Path | None = None
    if (selected / "heroes").is_dir() and not (selected / "heroes").is_symlink():
        mode = "mod"
        source_mod = selected
        source_project = selected / "project.xml"
        try:
            hero_dirs = sorted(
                (path for path in (selected / "heroes").iterdir() if path.is_dir() and not path.is_symlink()),
                key=lambda path: path.name.lower(),
            )
        except OSError as exc:
            raise SkinManagerError(f"无法读取 Mod 的 heroes 目录: {selected / 'heroes'}: {exc}") from exc
        skin_dirs = [(hero_dir.name, skin) for hero_dir in hero_dirs for skin in _direct_skin_dirs(hero_dir)]
        hero_names = [hero_dir.name for hero_dir in hero_dirs if _direct_skin_dirs(hero_dir)]
    elif skin_match is not None and selected.parent.name == skin_match.group("hero"):
        mode = "skin"
        hero = skin_match.group("hero")
        hero_root = selected.parent
        skin_dirs = [(hero, selected)] if _skin_has_runtime_files(selected) else []
        hero_names = [hero] if skin_dirs else []
        candidate = hero_root.parent.parent
        if candidate.is_dir() and (candidate / "heroes" / hero).resolve() == hero_root.resolve():
            source_mod = candidate
            source_project = candidate / "project.xml"
    else:
        mode = "hero"
        hero_root = selected
        skin_dirs = [(hero_root.name, skin) for skin in _direct_skin_dirs(hero_root)]
        hero_names = [hero_root.name] if skin_dirs else []
        candidate = hero_root.parent.parent
        if candidate.is_dir() and (candidate / "heroes" / hero_root.name).resolve() == hero_root.resolve():
            source_mod = candidate
            source_project = candidate / "project.xml"

    if not skin_dirs:
        raise SkinManagerError(
            "未识别到完整皮肤：需要 heroes/<hero>/<hero>_[A-Z]/anim 下包含 PNG、SKEL 或 ATLAS 文件"
        )
    if len({hero for hero, _ in skin_dirs}) != len(set(hero_names)):
        # Defensive consistency check for malformed directory trees.
        raise SkinManagerError("导入目录中的英雄结构无法唯一识别")

    # A source Mod root can carry a valid project.xml; hero/skin imports reuse
    # metadata only when their ancestors are an actual Mod root.  Otherwise a
    # manager-owned project file is generated.
    fallback_title = selected_name
    title, language, generate_project = _import_project_title(source_project, fallback_title)
    destination = _library_destination(library_root, selected_name)
    temporary = Path(tempfile.mkdtemp(prefix=f".{destination.name}.tmp-", dir=library_root))
    copied_files = 0
    published = False
    try:
        (temporary / "heroes").mkdir(parents=True, exist_ok=True)
        if mode == "mod":
            copied_files += _copy_import_tree(selected, temporary)
        else:
            # Keep global runtime roots available when the selected hero came
            # from a normal Mod directory.  This is especially important for
            # skeleton packs that use shared colours/effects/localization.
            if source_mod is not None and source_mod != selected:
                for entry in sorted(source_mod.iterdir(), key=lambda path: path.name.lower()):
                    # A hero directory can be selected directly from a raw
                    # Mod tree without project.xml.  Copy only known runtime
                    # roots in that case; otherwise selecting a hero beneath
                    # the game root could accidentally pull unrelated large
                    # directories into the managed library.
                    if (
                        entry.name.lower() not in KNOWN_RUNTIME_ROOTS
                        or not entry.is_dir()
                    ):
                        continue
                    _assert_no_symlinks(entry)
                    copied_files += _copy_import_tree(entry, temporary / entry.name)
            hero_root = selected if mode == "hero" else selected.parent
            hero_destination = temporary / "heroes" / hero_root.name
            if mode == "skin":
                # Preserve hero-level anim/fx/art/info/icon resources but do
                # not silently import sibling skins the user did not choose.
                sibling_names = {
                    path.name
                    for path in hero_root.iterdir()
                    if path.is_dir() and SKIN_NAME_RE.fullmatch(path.name)
                }
                sibling_names.discard(selected.name)
                copied_files += _copy_import_tree(
                    hero_root,
                    hero_destination,
                    exclude_skin_dirs=sibling_names,
                )
            else:
                copied_files += _copy_import_tree(hero_root, hero_destination)

        project_path = temporary / "project.xml"
        if generate_project:
            project_path.write_text(_project_xml_for_title(title, language), encoding="utf-8")
        elif source_project is not None:
            # Keep the source Mod's complete metadata when it supplied one;
            # only project-less imports receive manager-generated metadata.
            shutil.copy2(source_project, project_path)
        elif not project_path.is_file():
            project_path.write_text(_project_xml_for_title(title, language), encoding="utf-8")
        # A tiny icon makes the imported source easy to identify in tools that
        # show local Mods.  Existing source icons were filtered only if named
        # as admin files; preserve them when present.
        if not (temporary / "preview_icon.png").is_file():
            _write_preview_icon(temporary / "preview_icon.png")
        discovered, discovery_errors = _discover_mod(temporary, "library")
        if discovered is None or not discovered.get("skins"):
            detail = "; ".join(discovery_errors) or "没有完整皮肤记录"
            raise SkinManagerError(f"导入校验失败：{detail}")
        os.replace(temporary, destination)
        temporary = destination
        published = True
        catalog_path = default_catalog_path(root)
        catalog = scan_and_write(detect_layout(root), catalog_path)
        source = next(
            (item for item in catalog.get("sources", []) if _resolved(item.get("path", "")) == destination.resolve()),
            None,
        )
        if source is None:
            raise SkinManagerError("导入已发布，但重新扫描未找到 library 来源")
        recognition = {
            "mode": mode,
            "source_id": source.get("id", ""),
            "source_kind": source.get("kind", "library"),
            "title": source.get("name", title),
            "library_path": str(destination),
            "heroes": sorted({str(skin.get("hero", "")) for skin in source.get("skins", []) if skin.get("hero")}),
            "skins": [
                {
                    "id": skin.get("id", ""),
                    "hero": skin.get("hero", ""),
                    "letter": skin.get("letter", ""),
                    "name": skin.get("name", ""),
                }
                for skin in source.get("skins", [])
            ],
            "hero_count": len(source.get("heroes", [])),
            "skin_count": len(source.get("skins", [])),
            "pack_count": len(source.get("packs", [])),
            "project_xml_created": generate_project,
            "copied_files": copied_files,
        }
        return {"recognition": recognition, "source": source, "catalog": catalog}
    except Exception:
        if temporary.exists() and not published:
            shutil.rmtree(temporary, ignore_errors=True)
        elif published and destination.exists():
            # Destination names are unique, so rollback cannot remove an
            # unrelated import.  The catalog remains the previous valid file.
            shutil.rmtree(destination, ignore_errors=True)
        raise


def detect_import_kind(selected_path: Path | str) -> str:
    """Classify a selected directory as a hero-skin or generic content Mod.

    Complete hero skins take precedence.  A Mod may contain support roots
    such as ``effects`` or ``localization`` beside ``heroes``; treating that
    as two independent imports would duplicate those files and make their
    load order surprising.
    """

    selected = Path(selected_path).expanduser()
    if not selected.is_absolute():
        selected = (Path.cwd() / selected).absolute()
    if selected.is_symlink():
        raise SkinManagerError(f"导入路径不能是符号链接: {selected}")
    selected = selected.resolve()
    if not selected.is_dir():
        raise SkinManagerError(f"导入路径不是目录: {selected}")

    heroes_root = selected / "heroes"
    if heroes_root.is_dir() and not heroes_root.is_symlink():
        try:
            if any(_direct_skin_dirs(hero) for hero in heroes_root.iterdir() if hero.is_dir()):
                return "hero_skin"
        except OSError as exc:
            raise SkinManagerError(f"无法读取 Mod 的 heroes 目录: {heroes_root}: {exc}") from exc
    match = SKIN_NAME_RE.fullmatch(selected.name)
    if match is not None and selected.parent.name == match.group("hero") and _skin_has_runtime_files(selected):
        return "hero_skin"
    if _direct_skin_dirs(selected):
        return "hero_skin"
    return "content"


def import_content_source(
    selected_path: Path | str, game_root: Path | str, *, initially_selected: bool = True,
) -> dict[str, Any]:
    """Import one non-hero Mod into the managed optional-content library.

    External folders are copied so the download remains untouched.  A direct
    child of the active Steam DLC directory is moved instead: leaving a
    second live copy there would cause the game to load it even after the
    user unticks the managed source.
    """

    root = _resolved(game_root)
    layout = detect_layout(root)
    selected = Path(selected_path).expanduser()
    if not selected.is_absolute():
        selected = (Path.cwd() / selected).absolute()
    if selected.is_symlink():
        raise SkinManagerError(f"导入路径不能是符号链接: {selected}")
    selected = selected.resolve()
    if not selected.is_dir():
        raise SkinManagerError(f"导入路径不是目录: {selected}")
    _assert_no_symlinks(selected)

    content_root = layout.content_library_root
    if content_root.is_symlink():
        raise SkinManagerError("content_library 不能是符号链接，已拒绝导入")
    if content_root.exists() and not content_root.is_dir():
        raise SkinManagerError("content_library 已存在但不是目录，已拒绝导入")
    try:
        selected.relative_to(content_root.resolve())
    except ValueError:
        pass
    else:
        raise SkinManagerError("不能把 content_library 内的目录再次导入")

    config_path = default_config_path(root)
    config = load_config(config_path) if config_path.is_file() else {
        "schema_version": SCHEMA_VERSION,
        "selections": {},
        "active_packs": {},
    }
    runtime_files = list(_content_runtime_files(selected))
    recognized_files = [
        (path, relative)
        for path, relative in runtime_files
        if (
            relative.parts
            and relative.parts[0].casefold() in CONTENT_RUNTIME_ROOTS
        )
        or path.suffix.casefold() in CONTENT_RUNTIME_SUFFIXES
    ]
    if not recognized_files:
        raise SkinManagerError(
            "未识别到可用 Mod 内容：目录中需要包含 Darkest Dungeon 运行资源（如 monsters、campaign、panels、dungeons、audio、PNG 或 .darkest 文件）"
        )

    dlc_root = layout.dlc_root
    from_dlc = selected.parent.resolve() == dlc_root.resolve()
    if _path_is_within(selected, dlc_root) and not from_dlc:
        raise SkinManagerError("DLC 内的内容请选中其最外层 Mod 文件夹，不能只导入内部子目录")
    configured_base_mods = config.get("base_mods") if "base_mods" in config else None
    if from_dlc and _is_official_dlc_dir(selected, normalise_base_mod_ids(configured_base_mods)):
        raise SkinManagerError("不能导入或移动官方 DLC、基础整合包或管理器生成目录")

    content_root.mkdir(parents=True, exist_ok=True)
    destination = _library_destination(content_root, selected.name)
    temporary: Path | None = None
    published = False
    moved_from_dlc = False
    project_created = False
    preview_created = False
    copied_files = 0
    catalog_path = default_catalog_path(root)
    old_config = config_path.read_bytes() if config_path.is_file() else None
    old_catalog = catalog_path.read_bytes() if catalog_path.is_file() else None
    try:
        if from_dlc:
            os.replace(selected, destination)
            moved_from_dlc = True
        else:
            temporary = Path(tempfile.mkdtemp(prefix=f".{destination.name}.tmp-", dir=content_root))
            copied_files = _copy_import_tree(selected, temporary, skip_admin=False)
            # ``_copy_import_tree`` intentionally filters hidden files for
            # runtime safety.  Preserve only this manager-owned declaration;
            # build/runtime scans continue to exclude it through
            # ``_skip_reason``.
            metadata_file = selected / CONTENT_VARIANT_METADATA_FILENAME
            if metadata_file.is_file() and not metadata_file.is_symlink():
                shutil.copy2(metadata_file, temporary / CONTENT_VARIANT_METADATA_FILENAME)
            os.replace(temporary, destination)
            temporary = None
        published = True

        if not (destination / "project.xml").is_file():
            (destination / "project.xml").write_text(
                _project_xml_for_title(destination.name), encoding="utf-8"
            )
            project_created = True
        if _content_preview_path(destination) is None:
            _write_preview_icon(destination / "preview_icon.png")
            preview_created = True

        record = _scan_content_source(destination, selected=initially_selected)
        if not record.get("file_count"):
            raise SkinManagerError("导入校验失败：复制后没有可用的运行资源")
        records = scan_content_library(content_root, content_selection_map(config))
        updated_config, _changed = _content_config_with_defaults(config, records)
        selections = content_selection_map(updated_config)
        selections[str(record["id"])] = initially_selected
        updated_config = with_config_updates(updated_config, content_selections=selections)
        write_json_atomic(config_path, updated_config)
        catalog = scan_and_write(layout, catalog_path)
        source = next(
            (
                item
                for item in catalog.get("content_sources", [])
                if isinstance(item, Mapping) and str(item.get("id", "")) == str(record["id"])
            ),
            None,
        )
        if source is None:
            raise SkinManagerError("内容已发布，但重新扫描未找到受管理来源")
        recognition = {
            "kind": "content",
            "mode": "moved_from_dlc" if moved_from_dlc else "copied",
            "source_id": source.get("id", ""),
            "source_kind": CONTENT_SOURCE_KIND,
            "title": source.get("name", destination.name),
            "category": source.get("category", "other"),
            "category_label": source.get("category_label", CONTENT_CATEGORY_LABELS["other"]),
            "library_path": str(destination),
            "roots": list(source.get("roots", [])),
            "items": list(source.get("items", [])),
            "file_count": int(source.get("file_count", 0) or 0),
            "total_bytes": int(source.get("total_bytes", 0) or 0),
            "project_xml_created": project_created,
            "copied_files": copied_files,
        }
        return {"recognition": recognition, "source": source, "catalog": catalog}
    except Exception:
        if temporary is not None and temporary.exists():
            shutil.rmtree(temporary, ignore_errors=True)
        if published and destination.exists():
            if moved_from_dlc and not selected.exists():
                try:
                    if project_created:
                        (destination / "project.xml").unlink(missing_ok=True)
                    if preview_created:
                        (destination / "preview_icon.png").unlink(missing_ok=True)
                    os.replace(destination, selected)
                except OSError:
                    pass
            else:
                shutil.rmtree(destination, ignore_errors=True)
        if old_config is None:
            try:
                config_path.unlink()
            except FileNotFoundError:
                pass
        else:
            _restore_bytes_atomic(config_path, old_config)
        if old_catalog is None:
            try:
                catalog_path.unlink()
            except FileNotFoundError:
                pass
        else:
            _restore_bytes_atomic(catalog_path, old_catalog)
        raise


def _path_is_within(path: Path, parent: Path) -> bool:
    """Return whether *path* is inside *parent* after resolving both paths."""

    try:
        path.resolve().relative_to(parent.resolve())
    except ValueError:
        return False
    return True


def _restore_bytes_atomic(path: Path | str, payload: bytes) -> None:
    """Restore a previously captured file without exposing a partial write."""

    target = _resolved(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary: Path | None = None
    try:
        with tempfile.NamedTemporaryFile("wb", dir=target.parent, prefix=f".{target.name}.rollback-", delete=False) as handle:
            temporary = Path(handle.name)
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, target)
        temporary = None
    finally:
        if temporary is not None:
            try:
                temporary.unlink()
            except FileNotFoundError:
                pass


def _source_hero_names(source: Mapping[str, Any]) -> list[str]:
    """Extract stable hero IDs from a catalog source for API summaries."""

    names: set[str] = set()
    records = source.get("heroes", [])
    if isinstance(records, list):
        for record in records:
            if isinstance(record, Mapping) and str(record.get("hero", "")).strip():
                names.add(str(record["hero"]).strip())
    skins = source.get("skins", [])
    if isinstance(skins, list):
        for skin in skins:
            if isinstance(skin, Mapping) and str(skin.get("hero", "")).strip():
                names.add(str(skin["hero"]).strip())
    packs = source.get("packs", [])
    if isinstance(packs, list):
        for pack in packs:
            if isinstance(pack, Mapping) and str(pack.get("hero", "")).strip():
                names.add(str(pack["hero"]).strip())
    return sorted(names, key=str.casefold)


def _remove_source_references(
    config: Mapping[str, Any],
    source_id: str,
    source: Mapping[str, Any],
) -> tuple[dict[str, Any], list[str], list[str]]:
    """Remove config references to a source while retaining future fields."""

    pack_ids: set[str] = set()
    packs = source.get("packs", [])
    if isinstance(packs, list):
        pack_ids.update(
            str(pack.get("id"))
            for pack in packs
            if isinstance(pack, Mapping) and str(pack.get("id", ""))
        )
    skin_ids: set[str] = set()
    skins = source.get("skins", [])
    if isinstance(skins, list):
        skin_ids.update(
            str(skin.get("id"))
            for skin in skins
            if isinstance(skin, Mapping) and str(skin.get("id", ""))
        )

    active_raw = config.get("active_packs", {})
    active = dict(active_raw) if isinstance(active_raw, Mapping) else {}
    removed_active: list[str] = []
    for hero, pack_id in list(active.items()):
        value = str(pack_id)
        if value in pack_ids or value.startswith(source_id + ":"):
            removed_active.append(str(hero))
            del active[hero]

    selections_raw = config.get("selections", {})
    selections = dict(selections_raw) if isinstance(selections_raw, Mapping) else {}
    removed_selections: list[str] = []
    for hero, selected in list(selections.items()):
        if not isinstance(selected, (list, tuple)):
            continue
        remaining = [
            item
            for item in selected
            if str(item) not in skin_ids and not str(item).startswith(source_id + ":")
        ]
        if len(remaining) != len(selected):
            removed_selections.append(str(hero))
            if remaining:
                selections[hero] = remaining
            else:
                del selections[hero]

    updated = with_config_updates(config, selections=selections, active_packs=active)
    return hero_presets.without_source(updated, source_id), removed_active, removed_selections


def remove_imported_skin(source_id: str, game_root: Path | str) -> dict[str, Any]:
    """Remove one imported library source with a recoverable atomic move.

    Only a source currently catalogued as ``library`` can be removed.  The
    source directory must be a direct, non-symlink child of the manager-owned
    library.  It is first moved into ``library/.trash`` on the same
    filesystem, after which catalog/config updates are published.  Any
    failure restores the source and both JSON snapshots.
    """

    requested_id = str(source_id or "").strip()
    if not requested_id:
        raise SkinManagerError("缺少要移除的来源 ID")
    root = _resolved(game_root)
    layout = detect_layout(root)
    library_root = layout.library_root
    if library_root.is_symlink():
        raise SkinManagerError(f"管理库不能是符号链接，已拒绝移除: {library_root}")
    library_root = library_root.resolve()

    catalog_path = default_catalog_path(root)
    if catalog_path.is_file():
        catalog = load_catalog(catalog_path)
    else:
        catalog = scan_and_write(layout, catalog_path)
    config_path = default_config_path(root)
    config = load_config(config_path)

    source = next(
        (
            item
            for item in catalog.get("sources", [])
            if isinstance(item, Mapping) and str(item.get("id", "")) == requested_id
        ),
        None,
    )
    if source is None:
        raise SkinManagerError(f"找不到来源 {requested_id}；请先重新扫描")
    if str(source.get("kind", "")) != "library":
        raise SkinManagerError("只能移除皮肤管理器 library 中导入的来源，不能删除 Workshop、mods 或生成目录")

    raw_path = str(source.get("path", "")).strip()
    if not raw_path:
        raise SkinManagerError("来源缺少受管理路径，已拒绝移除")
    candidate = Path(raw_path).expanduser()
    if not candidate.is_absolute():
        raise SkinManagerError("来源路径必须是绝对路径，已拒绝移除")
    # Check the lexical direct-parent relationship before resolving the
    # candidate itself.  This prevents a catalog entry from pointing through
    # a symlink or ``..`` to a Mod/Workshop/generated directory.
    if candidate.is_symlink():
        raise SkinManagerError("来源目录不能是符号链接，已拒绝移除")
    if candidate.parent.resolve() != library_root:
        raise SkinManagerError("来源不是 library 的直接受管理子目录，已拒绝移除")
    if candidate.name in LIBRARY_INTERNAL_DIR_NAMES or candidate.name.startswith("."):
        raise SkinManagerError("不能移除管理库内部目录")
    if requested_id != _source_id("library", candidate):
        raise SkinManagerError("来源 ID 与受管理目录不匹配，已拒绝移除")
    if not candidate.is_dir():
        raise SkinManagerError(f"来源目录不存在: {candidate}")
    resolved_candidate = candidate.resolve()
    if resolved_candidate.parent != library_root:
        raise SkinManagerError("来源解析后越出 library，已拒绝移除")
    for protected in [layout.workshop_root, *layout.mods_roots, default_output_path(layout)]:
        protected_path = _resolved(protected)
        if _path_is_within(resolved_candidate, protected_path):
            raise SkinManagerError("不能删除 Workshop、mods 或生成目录中的内容")
    _assert_no_symlinks(candidate)

    trash_root = library_root / ".trash"
    if trash_root.is_symlink():
        raise SkinManagerError(f"library/.trash 不能是符号链接，已拒绝移除: {trash_root}")
    if trash_root.exists() and not trash_root.is_dir():
        raise SkinManagerError(f"library/.trash 不是目录，已拒绝移除: {trash_root}")
    trash_root.mkdir(parents=True, exist_ok=True)
    staging = trash_root / f"{candidate.name}-{uuid.uuid4().hex}.removed"
    if staging.exists() or staging.is_symlink():
        raise SkinManagerError("无法创建唯一的移除暂存路径")

    catalog_snapshot = catalog_path.read_bytes()
    config_snapshot = config_path.read_bytes() if config_path.is_file() else None
    updated_config, removed_active, removed_selections = _remove_source_references(config, requested_id, source)
    original_path = str(candidate)
    moved = False
    try:
        # Both paths are below the same library filesystem, so this is an
        # atomic publication of the removal from the visible source set.
        os.replace(candidate, staging)
        moved = True
        updated_catalog = scan_and_write(layout, catalog_path)
        write_json_atomic(config_path, updated_config)
    except Exception:
        rollback_errors: list[Exception] = []
        if moved:
            try:
                if candidate.exists() or candidate.is_symlink():
                    raise SkinManagerError(f"回滚目标已被占用: {candidate}")
                os.replace(staging, candidate)
            except Exception as exc:  # pragma: no cover - only on external races
                rollback_errors.append(exc)
        try:
            _restore_bytes_atomic(catalog_path, catalog_snapshot)
        except Exception as exc:  # pragma: no cover - filesystem failure
            rollback_errors.append(exc)
        if config_snapshot is None:
            try:
                if config_path.exists() or config_path.is_symlink():
                    config_path.unlink()
            except Exception as exc:  # pragma: no cover - filesystem failure
                rollback_errors.append(exc)
        else:
            try:
                _restore_bytes_atomic(config_path, config_snapshot)
            except Exception as exc:  # pragma: no cover - filesystem failure
                rollback_errors.append(exc)
        if rollback_errors:
            raise SkinManagerError("移除失败且回滚不完整，请检查 library 与 catalog/config 文件") from rollback_errors[0]
        raise

    return {
        "source_id": requested_id,
        "source_name": str(source.get("name", candidate.name)),
        "heroes": _source_hero_names(source),
        "removed": True,
        "original_path": original_path,
        "recovery_path": str(staging),
        "active_packs_removed": sorted(removed_active, key=str.casefold),
        "selections_removed": sorted(removed_selections, key=str.casefold),
        "catalog": updated_catalog,
        "config": updated_config,
    }


def _validate_imported_library_source(
    source_id: str,
    game_root: Path | str,
) -> tuple[Layout, Path, dict[str, Any], Path]:
    """Resolve and validate a manager-owned library source for mutations."""

    requested_id = str(source_id or "").strip()
    if not requested_id:
        raise SkinManagerError("缺少要操作的来源 ID")
    root = _resolved(game_root)
    layout = detect_layout(root)
    library_root = layout.library_root
    if library_root.is_symlink():
        raise SkinManagerError(f"管理库不能是符号链接，已拒绝操作: {library_root}")
    library_root = library_root.resolve()
    catalog_path = default_catalog_path(root)
    catalog = load_catalog(catalog_path) if catalog_path.is_file() else scan_and_write(layout, catalog_path)
    source = next(
        (
            item
            for item in catalog.get("sources", [])
            if isinstance(item, Mapping) and str(item.get("id", "")) == requested_id
        ),
        None,
    )
    if source is None:
        raise SkinManagerError(f"找不到来源 {requested_id}；请先重新扫描")
    if str(source.get("kind", "")) != "library":
        raise SkinManagerError("只能操作皮肤管理器 library 中导入的来源")
    raw_path = str(source.get("path", "")).strip()
    if not raw_path:
        raise SkinManagerError("来源缺少受管理路径，已拒绝操作")
    candidate = Path(raw_path).expanduser()
    if not candidate.is_absolute():
        raise SkinManagerError("来源路径必须是绝对路径，已拒绝操作")
    if candidate.is_symlink():
        raise SkinManagerError("来源目录不能是符号链接，已拒绝操作")
    if candidate.parent.resolve() != library_root:
        raise SkinManagerError("来源不是 library 的直接受管理子目录，已拒绝操作")
    if candidate.name in LIBRARY_INTERNAL_DIR_NAMES or candidate.name.startswith("."):
        raise SkinManagerError("不能操作管理库内部目录")
    if requested_id != _source_id("library", candidate):
        raise SkinManagerError("来源 ID 与受管理目录不匹配，已拒绝操作")
    if not candidate.is_dir() or candidate.resolve().parent != library_root:
        raise SkinManagerError("来源目录不存在或解析后越出 library")
    for protected in [layout.workshop_root, *layout.mods_roots, default_output_path(layout)]:
        if _path_is_within(candidate, _resolved(protected)):
            raise SkinManagerError("不能操作 Workshop、mods 或生成目录中的内容")
    _assert_no_symlinks(candidate)
    return layout, catalog_path, dict(source), candidate


def _renamed_project_bytes(project_file: Path, title: str) -> bytes:
    """Set only ``<Title>`` and serialize the managed project metadata."""

    try:
        parser = ET.XMLParser(target=ET.TreeBuilder(insert_comments=True))
        tree = ET.parse(project_file, parser=parser)
    except (ET.ParseError, OSError) as exc:
        raise SkinManagerError(f"无法修改 project.xml: {project_file}: {exc}") from exc
    project = tree.getroot()
    title_element = project.find("Title")
    if title_element is None:
        title_element = ET.SubElement(project, "Title")
    title_element.text = title
    try:
        return ET.tostring(project, encoding="utf-8", xml_declaration=True) + b"\n"
    except (ET.ParseError, TypeError, ValueError) as exc:
        raise SkinManagerError(f"无法生成 project.xml: {project_file}: {exc}") from exc


def rename_imported_skin(source_id: str, name: str, game_root: Path | str) -> dict[str, Any]:
    """Rename an imported library source without changing its directory/ID."""

    requested_name = str(name or "").strip()
    if not requested_name:
        raise SkinManagerError("名称不能为空")
    if len(requested_name) > 120:
        raise SkinManagerError("名称过长（最多 120 个字符）")
    if any(ord(char) < 32 or ord(char) == 127 for char in requested_name):
        raise SkinManagerError("名称不能包含控制字符")

    layout, catalog_path, source, candidate = _validate_imported_library_source(source_id, game_root)
    project_file = candidate / "project.xml"
    if project_file.is_symlink() or not project_file.is_file():
        raise SkinManagerError("受管理来源缺少可修改的 project.xml")
    old_bytes = project_file.read_bytes()
    old_name = str(source.get("name", candidate.name))
    if old_name == requested_name:
        return {
            "source_id": str(source_id),
            "old_name": old_name,
            "new_name": requested_name,
            "renamed": False,
            "catalog": load_catalog(catalog_path),
        }
    catalog_snapshot = catalog_path.read_bytes()
    try:
        updated_bytes = _renamed_project_bytes(project_file, requested_name)
        _restore_bytes_atomic(project_file, updated_bytes)
        updated_catalog = scan_and_write(layout, catalog_path)
        renamed_source = next(
            (
                item
                for item in updated_catalog.get("sources", [])
                if isinstance(item, Mapping) and str(item.get("id", "")) == str(source_id)
            ),
            None,
        )
        if renamed_source is None or str(renamed_source.get("name", "")) != requested_name:
            raise SkinManagerError("重命名后重新扫描未找到来源")
    except Exception:
        try:
            _restore_bytes_atomic(project_file, old_bytes)
            _restore_bytes_atomic(catalog_path, catalog_snapshot)
        except Exception as rollback_error:  # pragma: no cover - filesystem failure
            raise SkinManagerError("重命名失败且回滚不完整，请检查 library 与 catalog 文件") from rollback_error
        raise
    return {
        "source_id": str(source_id),
        "old_name": old_name,
        "new_name": requested_name,
        "renamed": True,
        "catalog": updated_catalog,
    }


def _content_catalog_for_mutation(game_root: Path | str) -> tuple[Layout, Path, dict[str, Any], dict[str, Any]]:
    """Read the managed content library and synchronize its catalog."""

    root = _resolved(game_root)
    layout = detect_layout(root)
    config = load_config(default_config_path(root))
    catalog_path = default_catalog_path(root)
    if not catalog_path.is_file():
        catalog = scan_and_write(layout, catalog_path)
    else:
        catalog = load_catalog(catalog_path)
        current = scan_content_library(layout.content_library_root, content_selection_map(config))
        if catalog.get("content_sources") != current:
            catalog = scan_and_write(layout, catalog_path)
    return layout, catalog_path, catalog, config


def _validate_content_source(
    source_id: str,
    game_root: Path | str,
) -> tuple[Layout, Path, dict[str, Any], dict[str, Any], Path]:
    """Resolve a content source and enforce the direct-library boundary."""

    requested_id = str(source_id or "").strip()
    if not requested_id:
        raise SkinManagerError("缺少要操作的内容来源 ID")
    layout, catalog_path, catalog, config = _content_catalog_for_mutation(game_root)
    source = next(
        (
            item
            for item in catalog.get("content_sources", [])
            if isinstance(item, Mapping) and str(item.get("id", "")) == requested_id
        ),
        None,
    )
    if source is None:
        raise SkinManagerError(f"找不到内容来源 {requested_id}；请先重新扫描")
    raw_path = str(source.get("path", "")).strip()
    if not raw_path:
        raise SkinManagerError("内容来源缺少受管理路径，已拒绝操作")
    candidate = Path(raw_path).expanduser()
    if not candidate.is_absolute():
        raise SkinManagerError("内容来源路径必须是绝对路径，已拒绝操作")
    raw_content_root = layout.content_library_root
    if raw_content_root.is_symlink():
        raise SkinManagerError("content_library 不能是符号链接，已拒绝操作")
    content_root = raw_content_root.resolve()
    if candidate.is_symlink():
        raise SkinManagerError("内容来源目录不能是符号链接，已拒绝操作")
    if candidate.parent.resolve() != content_root:
        raise SkinManagerError("内容来源不是 content_library 的直接受管理子目录，已拒绝操作")
    if candidate.name in CONTENT_LIBRARY_INTERNAL_DIR_NAMES or candidate.name.startswith("."):
        raise SkinManagerError("不能操作 content_library 内部目录")
    if requested_id != _content_source_id(candidate):
        raise SkinManagerError("内容来源 ID 与受管理目录不匹配，已拒绝操作")
    if not candidate.is_dir() or candidate.resolve().parent != content_root:
        raise SkinManagerError("内容来源目录不存在或解析后越出 content_library")
    for protected in [layout.dlc_root, layout.workshop_root, *layout.mods_roots, default_output_path(layout)]:
        if _path_is_within(candidate, _resolved(protected)):
            raise SkinManagerError("不能操作 Steam DLC、Workshop、mods 或生成目录中的内容")
    _assert_no_symlinks(candidate)
    return layout, catalog_path, dict(source), config, candidate


def _copy_direct_dlc_tree(source: Path, target: Path) -> int:
    """Merge one validated ``monsters`` tree into an official DLC target."""

    if source.is_symlink() or not source.is_dir():
        raise SkinManagerError("direct DLC 来源必须包含可用的目录")
    _assert_no_symlinks(source)
    if target.is_symlink():
        raise SkinManagerError("direct DLC 目标目录不能是符号链接")
    if target.exists() and not target.is_dir():
        raise SkinManagerError("direct DLC 目标路径不是目录")
    if target.exists():
        _assert_no_symlinks(target)
    target.mkdir(parents=True, exist_ok=True)
    copied = 0
    for current, dirs, files in os.walk(source, topdown=True, followlinks=False):
        current_path = Path(current)
        relative = current_path.relative_to(source)
        dirs[:] = sorted(dirs)
        for name in dirs:
            directory = current_path / name
            if directory.is_symlink():
                raise SkinManagerError(f"direct DLC 来源包含符号链接: {directory}")
            (target / relative / name).mkdir(parents=True, exist_ok=True)
        for name in sorted(files):
            source_file = current_path / name
            if source_file.is_symlink():
                raise SkinManagerError(f"direct DLC 来源包含符号链接: {source_file}")
            destination_file = target / relative / name
            destination_file.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source_file, destination_file, follow_symlinks=False)
            copied += 1
    return copied


def _direct_hero_target(layout: Layout, hero: str) -> Path:
    """Resolve an allow-listed official hero DLC destination."""

    hero_key = str(hero or "").casefold()
    target_relative = DIRECT_DLC_HERO_TARGETS.get(hero_key)
    if not target_relative:
        raise SkinManagerError(f"英雄 {hero} 没有允许的官方 DLC 直装目标")
    dlc_root = layout.dlc_root
    if dlc_root.is_symlink() or not dlc_root.is_dir():
        raise SkinManagerError(f"Steam DLC 目录不可用，已拒绝 {hero_key} 直装")
    target = dlc_root / Path(target_relative)
    cursor = dlc_root
    for part in Path(target_relative).parts:
        cursor = cursor / part
        if cursor.is_symlink():
            raise SkinManagerError(f"{hero_key} 官方 DLC 目标路径包含符号链接，已拒绝写入")
    if not _path_is_within(target, dlc_root):
        raise SkinManagerError(f"{hero_key} 官方 DLC 目标越出 Steam DLC 目录")
    return target


def _official_default_dlc_root(game_root: Path) -> Path | None:
    """Return the installed user-supplied official baseline, failing closed."""

    manager = game_root / "skin_manager"
    backups = manager / "backups"
    baseline = backups / OFFICIAL_DLC_BASELINE_ROOT
    for directory in (manager, backups, baseline):
        if directory.is_symlink():
            raise SkinManagerError("官方默认 DLC 的路径包含符号链接，请检查备份目录")
        if directory.exists() and not directory.is_dir():
            raise SkinManagerError("官方默认 DLC 的路径需要是目录")
    if not baseline.exists():
        return None
    metadata = baseline / "baseline.json"
    if metadata.is_symlink() or not metadata.is_file():
        raise SkinManagerError("官方默认 DLC 缺少有效的来源记录，请重新导入完整默认文件")
    dlc = baseline / "dlc"
    if dlc.is_symlink() or not dlc.is_dir():
        raise SkinManagerError("官方默认 DLC 文件夹缺失，请重新导入完整默认文件")
    return baseline


def _official_default_dlc_backup(game_root: Path, target_relative: str) -> Path | None:
    """Resolve only an exact approved subtree from the official baseline."""

    if target_relative not in set(DIRECT_DLC_HERO_TARGETS.values()) | DIRECT_DLC_TARGETS:
        raise SkinManagerError("该路径没有允许的官方 DLC 恢复目标")
    baseline = _official_default_dlc_root(game_root)
    if baseline is None:
        return None
    backup = baseline / "dlc"
    for part in Path(target_relative).parts:
        backup = backup / part
        if backup.is_symlink():
            raise SkinManagerError("官方默认 DLC 恢复路径包含符号链接")
    if not backup.is_dir():
        raise SkinManagerError(f"官方默认 DLC 缺少恢复文件，请补齐 {target_relative}")
    _assert_no_symlinks(backup)
    return backup


def _direct_content_backup_root(game_root: Path, *, create: bool = True) -> Path:
    """Return the protected root for stable CC/COM monster snapshots."""

    backup_root = game_root / "skin_manager" / "backups" / DIRECT_DLC_CONTENT_BACKUP_ROOT
    if backup_root.is_symlink():
        raise SkinManagerError("CC/COM 怪物备份目录不能是符号链接，已拒绝官方 DLC 直装")
    if backup_root.exists() and not backup_root.is_dir():
        raise SkinManagerError("CC/COM 怪物备份路径不是目录，已拒绝官方 DLC 直装")
    if create:
        backup_root.mkdir(parents=True, exist_ok=True)
    return backup_root


def _direct_content_original_backup(
    game_root: Path, target_relative: str, *, require_exists: bool = False
) -> Path:
    """Resolve the default official subtree, with legacy-install support."""

    if target_relative not in DIRECT_DLC_TARGETS:
        raise SkinManagerError("CC/COM 怪物没有允许的原版备份目标")
    official = _official_default_dlc_backup(game_root, target_relative)
    if official is not None:
        return official
    backup_root = _direct_content_backup_root(game_root, create=not require_exists)
    backup = backup_root / Path(target_relative)
    cursor = backup_root
    for part in Path(target_relative).parts:
        cursor = cursor / part
        if cursor.is_symlink():
            raise SkinManagerError("CC/COM 怪物原版备份路径包含符号链接，已拒绝操作")
    if not _path_is_within(backup, backup_root):
        raise SkinManagerError("CC/COM 怪物原版备份越出备份目录")
    if backup.exists() and not backup.is_dir():
        raise SkinManagerError("CC/COM 怪物原版备份不是目录")
    if require_exists:
        if not backup.is_dir() or backup.is_symlink():
            raise SkinManagerError(
                "缺少 CC/COM 怪物固定原版备份，请先准备 "
                f"{DIRECT_DLC_CONTENT_BACKUP_ROOT}/{target_relative}"
            )
        _assert_no_symlinks(backup)
    return backup


def _direct_content_target(layout: Layout, target_relative: str) -> Path:
    """Resolve an allow-listed official CC/COM monster destination."""

    if target_relative not in DIRECT_DLC_TARGETS:
        raise SkinManagerError("该内容包没有受允许的 direct DLC 目标")
    dlc_root = layout.dlc_root
    if dlc_root.is_symlink() or not dlc_root.is_dir():
        raise SkinManagerError("Steam DLC 目录不可用，已拒绝 direct DLC 写入")
    target = dlc_root / Path(target_relative)
    cursor = dlc_root
    for part in Path(target_relative).parts:
        cursor = cursor / part
        if cursor.is_symlink():
            raise SkinManagerError("direct DLC 目标路径包含符号链接，已拒绝写入")
    if not _path_is_within(target, dlc_root):
        raise SkinManagerError("direct DLC 目标越出 Steam DLC 目录")
    if target.is_symlink():
        raise SkinManagerError("direct DLC 目标目录不能是符号链接")
    if target.exists() and not target.is_dir():
        raise SkinManagerError("direct DLC 目标路径不是目录")
    if target.exists():
        _assert_no_symlinks(target)
    return target


def _flagellant_direct_target(layout: Layout) -> Path:
    return _direct_hero_target(layout, "flagellant")


def _direct_hero_backup_root(game_root: Path) -> Path:
    backup_root = game_root / "skin_manager" / "backups" / "dlc"
    if backup_root.is_symlink():
        raise SkinManagerError("DLC 备份目录不能是符号链接，已拒绝官方英雄直装")
    if backup_root.exists() and not backup_root.is_dir():
        raise SkinManagerError("DLC 备份路径不是目录，已拒绝官方英雄直装")
    backup_root.mkdir(parents=True, exist_ok=True)
    return backup_root


def _direct_hero_original_backup(game_root: Path, hero: str) -> Path:
    hero_key = str(hero or "").casefold()
    if hero_key not in DIRECT_DLC_HERO_TARGETS:
        raise SkinManagerError(f"英雄 {hero} 没有允许的原版备份目标")
    official = _official_default_dlc_backup(game_root, DIRECT_DLC_HERO_TARGETS[hero_key])
    if official is not None:
        return official
    backup = _direct_hero_backup_root(game_root) / f"{hero_key}_original"
    if backup.is_symlink():
        raise SkinManagerError(f"{hero_key} 原版备份不能是符号链接")
    if backup.exists() and not backup.is_dir():
        raise SkinManagerError(f"{hero_key} 原版备份不是目录")
    return backup


def _flagellant_backup_root(game_root: Path) -> Path:
    return _direct_hero_backup_root(game_root)


def _flagellant_original_backup(game_root: Path) -> Path:
    return _direct_hero_original_backup(game_root, "flagellant")


def _validate_direct_hero_pack_source(pack: Mapping[str, Any], layout: Layout, hero: str) -> Path:
    """Validate a catalogued pack before allowing an official-DLC write."""

    hero_key = str(hero or "").casefold()
    if hero_key not in DIRECT_DLC_HERO_TARGETS:
        raise SkinManagerError(f"英雄 {hero} 没有允许的官方 DLC 直装目标")
    if str(pack.get("hero", "")).casefold() != hero_key:
        raise SkinManagerError(f"{hero_key} 直装只能使用 {hero_key} 骨骼包")
    source_mod_raw = str(pack.get("source_mod", "")).strip()
    source_hero_raw = str(pack.get("path", "")).strip()
    if not source_mod_raw or not source_hero_raw:
        raise SkinManagerError("官方英雄骨骼包缺少来源路径，已拒绝直装")
    source_mod_path = Path(source_mod_raw).expanduser()
    source_hero_path = Path(source_hero_raw).expanduser()
    if not source_mod_path.is_absolute() or not source_hero_path.is_absolute():
        raise SkinManagerError("官方英雄骨骼包来源路径必须是绝对路径")
    if source_mod_path.is_symlink() or source_hero_path.is_symlink():
        raise SkinManagerError("官方英雄骨骼包来源不能是符号链接")
    source_mod = source_mod_path.resolve()
    source_hero = source_hero_path.resolve()
    allowed_roots = [layout.library_root, layout.workshop_root, *layout.mods_roots]
    if not any(source_mod.parent == root.resolve() for root in allowed_roots):
        raise SkinManagerError(f"{hero_key} 骨骼包来源不在受管理的 Mod/Workshop/library 目录中")
    expected = (source_mod / "heroes" / hero_key).resolve()
    if source_hero != expected:
        raise SkinManagerError(f"{hero_key} 骨骼包路径必须精确指向来源的 heroes/{hero_key}")
    if not source_hero.is_dir():
        raise SkinManagerError(f"{hero_key} 骨骼包目录不存在: {source_hero}")
    _assert_no_symlinks(source_hero)
    return source_hero


def _validate_flagellant_pack_source(pack: Mapping[str, Any], layout: Layout) -> Path:
    return _validate_direct_hero_pack_source(pack, layout, "flagellant")


def _copy_directory_snapshot(source: Path, destination: Path) -> None:
    if source.is_symlink():
        raise SkinManagerError(f"备份来源不能是符号链接: {source}")
    if not source.is_dir():
        raise SkinManagerError(f"备份来源不是目录: {source}")
    _assert_no_symlinks(source)
    if destination.exists() or destination.is_symlink():
        raise SkinManagerError(f"备份目标已存在: {destination}")
    destination.parent.mkdir(parents=True, exist_ok=True)
    try:
        shutil.copytree(source, destination, symlinks=False)
    except Exception:
        if destination.is_dir() and not destination.is_symlink():
            shutil.rmtree(destination)
        raise


def _restore_directory_snapshot(snapshot: Path | None, target: Path, *, target_should_exist: bool) -> None:
    if target.is_symlink():
        raise SkinManagerError(f"恢复目标不能是符号链接: {target}")
    if target.exists() and not target.is_dir():
        raise SkinManagerError(f"恢复目标不是目录: {target}")
    if snapshot is None and target_should_exist:
        raise SkinManagerError("缺少官方英雄 DLC 回滚备份")
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = Path(tempfile.mkdtemp(prefix=f".{target.name}.restore-", dir=target.parent))
    try:
        if snapshot is not None:
            _assert_no_symlinks(snapshot)
            if not snapshot.is_dir():
                raise SkinManagerError(f"恢复备份不存在: {snapshot}")
            shutil.copytree(snapshot, temporary, dirs_exist_ok=True)
        _replace_directory_atomically(temporary, target)
    finally:
        if temporary.exists():
            shutil.rmtree(temporary)


def _cleanup_direct_dlc_rollback(result: Mapping[str, Any] | None) -> None:
    if not isinstance(result, Mapping):
        return
    raw = str(result.get("rollback_path", "") or "").strip()
    if not raw:
        return
    path = Path(raw)
    if path.is_symlink():
        return
    if path.is_dir():
        shutil.rmtree(path, ignore_errors=True)


def _rollback_direct_dlc_content_change(result: Mapping[str, Any], layout: Layout) -> None:
    """Restore the pre-operation CC/COM target after a config-write failure."""

    raw_snapshot = str(result.get("rollback_path", "") or "").strip()
    snapshot_root = Path(raw_snapshot) if raw_snapshot else None
    rollback_snapshot = snapshot_root / "target" if snapshot_root is not None else None
    target_relative = str(result.get("direct_dlc_target", "") or "").strip()
    target = _direct_content_target(layout, target_relative)
    if rollback_snapshot is not None and (not rollback_snapshot.is_dir() or rollback_snapshot.is_symlink()):
        raise SkinManagerError("CC/COM 怪物直装回滚备份不存在")
    _restore_directory_snapshot(
        rollback_snapshot,
        target,
        target_should_exist=bool(result.get("target_existed", False)),
    )


def _rollback_direct_flagellant_change(result: Mapping[str, Any], layout: Layout) -> None:
    _rollback_direct_hero_change(result, layout, "flagellant")


def apply_direct_flagellant_pack(pack: Mapping[str, Any], game_root: Path | str) -> dict[str, Any]:
    """Install one selected Flagellant pack into Crimson Court safely.

    A stable first-install snapshot is kept for deactivation.  A temporary
    snapshot covers the small window before the caller persists active_packs,
    so a config write failure can restore the previously active resources.
    """

    root = _resolved(game_root)
    layout = detect_layout(root)
    source_hero = _validate_flagellant_pack_source(pack, layout)
    target = _flagellant_direct_target(layout)
    if target.is_symlink():
        raise SkinManagerError("苦修者官方 DLC 目标不能是符号链接")
    if target.exists() and not target.is_dir():
        raise SkinManagerError("苦修者官方 DLC 目标不是目录")
    if target.exists():
        _assert_no_symlinks(target)

    backup_root = _flagellant_backup_root(root)
    original_backup = _flagellant_original_backup(root)
    original_created = False
    if not original_backup.exists():
        if not target.is_dir():
            raise SkinManagerError("缺少苦修者官方 DLC 安装资源，请先检查游戏安装")
        _copy_directory_snapshot(target, original_backup)
        original_created = True

    rollback_path = Path(tempfile.mkdtemp(prefix=".flagellant-rollback-", dir=backup_root))
    rollback_snapshot = rollback_path / "target"
    target_existed = target.exists()
    try:
        if target_existed:
            _copy_directory_snapshot(target, rollback_snapshot)
        _restore_directory_snapshot(original_backup, target, target_should_exist=True)
        copied_files = _copy_direct_dlc_tree(source_hero, target)
    except Exception:
        try:
            _restore_directory_snapshot(
                rollback_snapshot if rollback_snapshot.exists() else None,
                target,
                target_should_exist=target_existed,
            )
        except Exception as rollback_error:  # pragma: no cover - filesystem failure
            raise SkinManagerError("苦修者直装失败且回滚不完整，请检查官方 DLC 目录") from rollback_error
        if original_created:
            shutil.rmtree(original_backup, ignore_errors=True)
        shutil.rmtree(rollback_path, ignore_errors=True)
        raise

    slots = pack.get("original_slots", pack.get("slots", []))
    original_slots = [str(slot) for slot in slots] if isinstance(slots, (list, tuple)) else []
    return {
        "hero": "flagellant",
        "pack_id": str(pack.get("id", "")),
        "source_id": str(pack.get("source_id", "")),
        "source_path": str(source_hero),
        "target_path": str(target),
        "backup_path": str(original_backup),
        "rollback_path": str(rollback_path),
        "target_existed": target_existed,
        "copied_files": copied_files,
        "original_slots": original_slots,
        "single_slot": len(original_slots) == 1,
        "message": (
            "已恢复原版并应用单槽骨骼包。游戏内请选择来源提供的槽位。"
            if len(original_slots) == 1
            else "已恢复原版并应用所选骨骼包。"
        ),
    }


def restore_direct_flagellant_original(game_root: Path | str) -> dict[str, Any]:
    """Restore the default official Flagellant tree for deactivation."""

    root = _resolved(game_root)
    layout = detect_layout(root)
    target = _flagellant_direct_target(layout)
    original_backup = _flagellant_original_backup(root)
    if not original_backup.is_dir() or original_backup.is_symlink():
        raise SkinManagerError("没有可恢复的苦修者官方 DLC 原版备份，请先激活一次苦修者骨骼包")
    if target.exists():
        if target.is_symlink() or not target.is_dir():
            raise SkinManagerError("苦修者官方 DLC 目标不可恢复")
        _assert_no_symlinks(target)
    rollback_root = Path(tempfile.mkdtemp(prefix=".flagellant-restore-", dir=_flagellant_backup_root(root)))
    rollback_snapshot = rollback_root / "target"
    target_existed = target.exists()
    try:
        if target_existed:
            _copy_directory_snapshot(target, rollback_snapshot)
        _restore_directory_snapshot(original_backup, target, target_should_exist=True)
    except Exception:
        try:
            _restore_directory_snapshot(
                rollback_snapshot if rollback_snapshot.exists() else None,
                target,
                target_should_exist=target_existed,
            )
        except Exception as rollback_error:  # pragma: no cover - filesystem failure
            raise SkinManagerError("恢复苦修者原版失败且回滚不完整，请检查官方 DLC 目录") from rollback_error
        shutil.rmtree(rollback_root, ignore_errors=True)
        raise
    return {
        "hero": "flagellant",
        "target_path": str(target),
        "backup_path": str(original_backup),
        "rollback_path": str(rollback_root),
        "target_existed": target_existed,
        "restored_files": sum(1 for _path in original_backup.rglob("*") if _path.is_file()),
    }


def _rollback_direct_hero_change(result: Mapping[str, Any], layout: Layout, hero: str) -> None:
    raw = str(result.get("rollback_path", "") or "").strip()
    snapshot = Path(raw) / "target" if raw and result.get("target_existed") else None
    if snapshot is not None and (not snapshot.is_dir() or snapshot.is_symlink()):
        raise SkinManagerError(f"{hero} 直装回滚备份不存在")
    target = _direct_hero_target(layout, hero)
    _restore_directory_snapshot(snapshot, target, target_should_exist=bool(result.get("target_existed", False)))


def apply_direct_hero_pack(pack: Mapping[str, Any], game_root: Path | str, hero: str) -> dict[str, Any]:
    """Install one selected official-DLC hero pack with a recoverable snapshot."""

    hero_key = str(hero or "").casefold()
    root = _resolved(game_root)
    layout = detect_layout(root)
    source_hero = _validate_direct_hero_pack_source(pack, layout, hero_key)
    target = _direct_hero_target(layout, hero_key)
    if target.is_symlink():
        raise SkinManagerError(f"{hero_key} 官方 DLC 目标不能是符号链接")
    if target.exists() and not target.is_dir():
        raise SkinManagerError(f"{hero_key} 官方 DLC 目标不是目录")
    if target.exists():
        _assert_no_symlinks(target)

    backup_root = _direct_hero_backup_root(root)
    original_backup = _direct_hero_original_backup(root, hero_key)
    original_created = False
    if not original_backup.exists():
        if not target.is_dir():
            raise SkinManagerError(f"缺少{hero_key}官方 DLC 安装资源，请先检查游戏安装")
        _copy_directory_snapshot(target, original_backup)
        original_created = True

    rollback_path = Path(tempfile.mkdtemp(prefix=f".{hero_key}-rollback-", dir=backup_root))
    rollback_snapshot = rollback_path / "target"
    target_existed = target.exists()
    try:
        if target_existed:
            _copy_directory_snapshot(target, rollback_snapshot)
        _restore_directory_snapshot(original_backup, target, target_should_exist=True)
        copied_files = _copy_direct_dlc_tree(source_hero, target)
    except Exception:
        try:
            _restore_directory_snapshot(
                rollback_snapshot if rollback_snapshot.exists() else None,
                target,
                target_should_exist=target_existed,
            )
        except Exception as rollback_error:  # pragma: no cover - filesystem failure
            raise SkinManagerError(f"{hero_key} 直装失败且回滚不完整，请检查官方 DLC 目录") from rollback_error
        if original_created:
            shutil.rmtree(original_backup, ignore_errors=True)
        shutil.rmtree(rollback_path, ignore_errors=True)
        raise

    slots = pack.get("original_slots", pack.get("slots", []))
    original_slots = [str(slot) for slot in slots] if isinstance(slots, (list, tuple)) else []
    return {
        "hero": hero_key,
        "pack_id": str(pack.get("id", "")),
        "source_id": str(pack.get("source_id", "")),
        "source_path": str(source_hero),
        "target_path": str(target),
        "backup_path": str(original_backup),
        "rollback_path": str(rollback_path),
        "target_existed": target_existed,
        "copied_files": copied_files,
        "original_slots": original_slots,
        "single_slot": len(original_slots) == 1,
        "message": (
            f"已恢复{hero_key}原版并应用单槽骨骼包。游戏内请选择来源提供的槽位。"
            if len(original_slots) == 1
            else f"已恢复{hero_key}原版并应用所选骨骼包。"
        ),
    }


def restore_direct_hero_original(game_root: Path | str, hero: str) -> dict[str, Any]:
    """Restore the default official-DLC tree for one direct hero."""

    hero_key = str(hero or "").casefold()
    root = _resolved(game_root)
    layout = detect_layout(root)
    target = _direct_hero_target(layout, hero_key)
    original_backup = _direct_hero_original_backup(root, hero_key)
    if not original_backup.is_dir() or original_backup.is_symlink():
        raise SkinManagerError(f"没有可恢复的{hero_key}官方 DLC 原版备份，请先激活一次{hero_key}骨骼包")
    if target.exists():
        if target.is_symlink() or not target.is_dir():
            raise SkinManagerError(f"{hero_key}官方 DLC 目标不可恢复")
        _assert_no_symlinks(target)
    rollback_root = Path(tempfile.mkdtemp(prefix=f".{hero_key}-restore-", dir=_direct_hero_backup_root(root)))
    rollback_snapshot = rollback_root / "target"
    target_existed = target.exists()
    try:
        if target_existed:
            _copy_directory_snapshot(target, rollback_snapshot)
        _restore_directory_snapshot(original_backup, target, target_should_exist=True)
    except Exception:
        try:
            _restore_directory_snapshot(
                rollback_snapshot if rollback_snapshot.exists() else None,
                target,
                target_should_exist=target_existed,
            )
        except Exception as rollback_error:  # pragma: no cover - filesystem failure
            raise SkinManagerError(f"恢复{hero_key}原版失败且回滚不完整，请检查官方 DLC 目录") from rollback_error
        shutil.rmtree(rollback_root, ignore_errors=True)
        raise
    return {
        "hero": hero_key,
        "target_path": str(target),
        "backup_path": str(original_backup),
        "rollback_path": str(rollback_root),
        "target_existed": target_existed,
        "restored_files": sum(1 for _path in original_backup.rglob("*") if _path.is_file()),
    }


def apply_direct_dlc_content(source_id: str, game_root: Path | str) -> dict[str, Any]:
    """Replace an approved official monster DLC target with one managed variant.

    The metadata target is deliberately allow-listed and the source is
    resolved through the same direct-child validation used by rename/remove.
    The default official tree is restored first so switching
    variants cannot leave files from the previous variant behind.  A temporary
    snapshot covers the small window before the caller persists the selection.
    Files are copied with ``copy2``; no full hash pass is required.
    """

    layout, _catalog_path, source, _config, candidate = _validate_content_source(source_id, game_root)
    metadata = _content_variant_metadata(candidate, strict=True)
    target_relative = metadata.get("direct_dlc_target", "")
    monsters = candidate / "monsters"
    if monsters.is_symlink() or not monsters.is_dir():
        raise SkinManagerError("direct DLC 内容包必须在受管理目录下包含 monsters 文件夹")
    _assert_no_symlinks(monsters)
    target = _direct_content_target(layout, target_relative)
    root = _resolved(game_root)
    # Resolve the official baseline before changing the target. The current
    # target may already contain another variant's resources.
    original_backup = _direct_content_original_backup(root, target_relative, require_exists=True)
    backup_root = _direct_content_backup_root(root)

    rollback_path = Path(tempfile.mkdtemp(prefix=".content-rollback-", dir=backup_root))
    rollback_snapshot = rollback_path / "target"
    target_existed = target.exists()
    try:
        if target_existed:
            _copy_directory_snapshot(target, rollback_snapshot)
        _restore_directory_snapshot(original_backup, target, target_should_exist=True)
        copied_files = _copy_direct_dlc_tree(monsters, target)
    except Exception:
        try:
            _restore_directory_snapshot(
                rollback_snapshot if rollback_snapshot.exists() else None,
                target,
                target_should_exist=target_existed,
            )
        except Exception as rollback_error:  # pragma: no cover - filesystem failure
            raise SkinManagerError("CC/COM 怪物直装失败且回滚不完整，请检查官方 DLC 目录") from rollback_error
        shutil.rmtree(rollback_path, ignore_errors=True)
        raise
    return {
        "source_id": str(source.get("id", source_id)),
        "variant_group": str(source.get("variant_group", "") or ""),
        "variant_label": str(source.get("variant_label", "") or ""),
        "direct_dlc_target": target_relative,
        "target_path": str(target),
        "backup_path": str(original_backup),
        "rollback_path": str(rollback_path),
        "target_existed": target_existed,
        "replaced_target": True,
        "copied_files": copied_files,
    }


def toggle_content_source(source_id: str, selected: bool, game_root: Path | str) -> dict[str, Any]:
    """Persist one generic DLC source's selected state.

    Sources carrying the same ``variant_group`` are radio-button-like: one
    true selection turns its siblings off.  A selected variant cannot be
    turned off when it is the group's only selected option, otherwise the
    generated Mod would silently lose that content.
    """

    _layout, _catalog_path, source, config, _candidate = _validate_content_source(source_id, game_root)
    requested_id = str(source_id or "").strip()
    # ``_validate_content_source`` returns the validated source record (not
    # the catalog); reload the already-synchronised catalog for sibling
    # variant records.
    catalog = load_catalog(_catalog_path)
    records = catalog.get("content_sources", [])
    selections = content_selection_map(config)
    group = str(source.get("variant_group", "") or "").strip()
    was_selected = bool(selections.get(requested_id, source.get("selected", True)))
    if not selected and group and was_selected:
        has_other_selected = any(
            isinstance(item, Mapping)
            and str(item.get("variant_group", "") or "").strip() == group
            and str(item.get("id", "")) != requested_id
            and bool(selections.get(str(item.get("id", "")), item.get("selected", True)))
            for item in records
        )
        if not has_other_selected:
            label = str(source.get("variant_label", "") or source.get("name", requested_id))
            raise SkinManagerError(f"“{label}”是当前唯一选中的版本，请先选择另一版本")
    if selected and group:
        for item in records:
            if not isinstance(item, Mapping):
                continue
            item_id = str(item.get("id", "")).strip()
            if item_id and str(item.get("variant_group", "") or "").strip() == group:
                selections[item_id] = item_id == requested_id
    else:
        selections[requested_id] = bool(selected)
    if issue := content_selection_issue({
        str(item.get("published_file_id", "")) for item in records
        if isinstance(item, Mapping) and selections.get(str(item.get("id", "")), item.get("selected", True))
    }, str(source.get("published_file_id", ""))):
        raise SkinManagerError(issue)
    config_path = default_config_path(game_root)
    updated = with_config_updates(config, content_selections=selections)
    write_json_atomic(config_path, updated)
    return {
        "source_id": requested_id,
        "selected": bool(selected),
        "config": updated,
        "variant": {
            "group": group,
            "label": str(source.get("variant_label", "") or ""),
            "order": source.get("variant_order"),
            "direct_dlc_target": str(source.get("direct_dlc_target", "") or ""),
        } if group else None,
    }


def rename_content_source(source_id: str, name: str, game_root: Path | str) -> dict[str, Any]:
    """Rename a content source's project title while retaining its ID/path."""

    requested_name = str(name or "").strip()
    if not requested_name:
        raise SkinManagerError("名称不能为空")
    if len(requested_name) > 120:
        raise SkinManagerError("名称过长（最多 120 个字符）")
    if any(ord(char) < 32 or ord(char) == 127 for char in requested_name):
        raise SkinManagerError("名称不能包含控制字符")
    layout, catalog_path, source, _config, candidate = _validate_content_source(source_id, game_root)
    project_file = candidate / "project.xml"
    if project_file.is_symlink():
        raise SkinManagerError("内容来源 project.xml 不能是符号链接")
    old_name = str(source.get("name", candidate.name))
    if old_name == requested_name and project_file.is_file():
        return {"source_id": str(source_id), "old_name": old_name, "new_name": requested_name, "renamed": False, "catalog": load_catalog(catalog_path)}
    old_bytes = project_file.read_bytes() if project_file.is_file() else None
    catalog_snapshot = catalog_path.read_bytes()
    try:
        if project_file.is_file():
            updated_bytes = _renamed_project_bytes(project_file, requested_name)
        else:
            updated_bytes = _project_xml_for_title(requested_name).encode("utf-8")
        _restore_bytes_atomic(project_file, updated_bytes)
        updated_catalog = scan_and_write(layout, catalog_path)
        renamed_source = next(
            (item for item in updated_catalog.get("content_sources", []) if isinstance(item, Mapping) and str(item.get("id", "")) == str(source_id)),
            None,
        )
        if renamed_source is None or str(renamed_source.get("name", "")) != requested_name:
            raise SkinManagerError("重命名后重新扫描未找到内容来源")
    except Exception:
        try:
            if old_bytes is None:
                project_file.unlink(missing_ok=True)
            else:
                _restore_bytes_atomic(project_file, old_bytes)
            _restore_bytes_atomic(catalog_path, catalog_snapshot)
        except Exception as rollback_error:  # pragma: no cover - filesystem failure
            raise SkinManagerError("重命名失败且回滚不完整，请检查 content_library 与 catalog 文件") from rollback_error
        raise
    return {"source_id": str(source_id), "old_name": old_name, "new_name": requested_name, "renamed": True, "catalog": updated_catalog}


def _remove_content_reference(config: Mapping[str, Any], source_id: str) -> dict[str, Any]:
    selections = content_selection_map(config)
    selections.pop(str(source_id), None)
    # Keep the canonical field even when the final selection is false/empty;
    # unknown future config fields remain untouched by with_config_updates.
    return with_config_updates(config, content_selections=selections)


def remove_content_source(source_id: str, game_root: Path | str) -> dict[str, Any]:
    """Move one generic content source to content_library/.trash."""

    layout, catalog_path, source, config, candidate = _validate_content_source(source_id, game_root)
    trash_root = layout.content_library_root.resolve() / ".trash"
    if trash_root.is_symlink():
        raise SkinManagerError("content_library/.trash 不能是符号链接，已拒绝移除")
    if trash_root.exists() and not trash_root.is_dir():
        raise SkinManagerError("content_library/.trash 不是目录，已拒绝移除")
    trash_root.mkdir(parents=True, exist_ok=True)
    staging = trash_root / f"{candidate.name}-{uuid.uuid4().hex}.removed"
    if staging.exists() or staging.is_symlink():
        raise SkinManagerError("无法创建唯一的内容移除暂存路径")
    catalog_snapshot = catalog_path.read_bytes()
    config_path = default_config_path(game_root)
    config_snapshot = config_path.read_bytes() if config_path.is_file() else None
    updated_config = _remove_content_reference(config, str(source_id))
    original_path = str(candidate)
    moved = False
    try:
        os.replace(candidate, staging)
        moved = True
        updated_catalog = scan_and_write(layout, catalog_path)
        write_json_atomic(config_path, updated_config)
    except Exception:
        rollback_errors: list[Exception] = []
        if moved:
            try:
                if candidate.exists() or candidate.is_symlink():
                    raise SkinManagerError(f"回滚目标已被占用: {candidate}")
                os.replace(staging, candidate)
            except Exception as exc:  # pragma: no cover - only on external races
                rollback_errors.append(exc)
        try:
            _restore_bytes_atomic(catalog_path, catalog_snapshot)
        except Exception as exc:  # pragma: no cover - filesystem failure
            rollback_errors.append(exc)
        if config_snapshot is None:
            try:
                if config_path.exists() or config_path.is_symlink():
                    config_path.unlink()
            except Exception as exc:  # pragma: no cover - filesystem failure
                rollback_errors.append(exc)
        else:
            try:
                _restore_bytes_atomic(config_path, config_snapshot)
            except Exception as exc:  # pragma: no cover - filesystem failure
                rollback_errors.append(exc)
        if rollback_errors:
            raise SkinManagerError("移除内容失败且回滚不完整，请检查 content_library 与 catalog/config 文件") from rollback_errors[0]
        raise
    return {
        "source_id": str(source_id),
        "source_name": str(source.get("name", candidate.name)),
        "removed": True,
        "original_path": original_path,
        "recovery_path": str(staging),
        "catalog": updated_catalog,
        "config": updated_config,
    }


def content_preview_path(source_id: str, game_root: Path | str) -> Path | None:
    """Return a validated preview path for a content source."""

    _layout, _catalog_path, _source, _config, candidate = _validate_content_source(source_id, game_root)
    return _content_preview_path(candidate)


def scan_catalog(
    workshop_root: Path | str,
    mods_roots: Sequence[Path | str],
    game_root: Path | str | None = None,
    library_root: Path | str | None = None,
    content_library_root: Path | str | None = None,
) -> dict[str, Any]:
    """Scan direct child Mod folders and return a JSON-serialisable catalog.

    The manager-owned library is scanned in addition to Workshop and active
    local Mod roots whenever ``game_root`` is supplied.  Keeping it as a
    separate source kind lets the UI distinguish imported material from Mods
    that are still installed/enabled in the game.
    """

    workshop = _resolved(workshop_root)
    roots = [_resolved(root) for root in mods_roots]
    resolved_game_root = _resolved(game_root) if game_root is not None else None
    managed_library = (
        _resolved(library_root)
        if library_root is not None
        else (resolved_game_root / "skin_manager" / "library" if resolved_game_root is not None else None)
    )
    managed_content_library = (
        _resolved(content_library_root)
        if content_library_root is not None
        else (resolved_game_root / "skin_manager" / "content_library" if resolved_game_root is not None else None)
    )
    sources: list[dict[str, Any]] = []
    errors: list[str] = []
    seen: set[Path] = set()
    scan_roots: list[tuple[str, Path]] = [("workshop", workshop)] + [("mods", root) for root in roots]
    if managed_library is not None:
        scan_roots.append(("library", managed_library))
    for kind, root in scan_roots:
        if not root.is_dir():
            continue
        try:
            children = sorted(
                (
                    path
                    for path in root.iterdir()
                    if path.is_dir()
                    and not (kind == "library" and path.name in LIBRARY_INTERNAL_DIR_NAMES)
                ),
                key=lambda p: p.name.lower(),
            )
        except OSError as exc:
            errors.append(f"无法扫描目录 {root}: {exc}")
            continue
        for mod_dir in children:
            resolved_mod = _resolved(mod_dir)
            if resolved_mod in seen:
                continue
            seen.add(resolved_mod)
            source, source_errors = _discover_mod(resolved_mod, kind)
            if source is not None:
                sources.append(source)
                errors.extend(source_errors)
    sources.sort(key=lambda source: (source["kind"], source["id"]))
    warnings = [warning for source in sources for warning in source.get("warnings", [])]
    packs = [pack for source in sources for pack in source.get("packs", [])]
    packs.sort(key=lambda pack: (str(pack.get("hero", "")).lower(), str(pack.get("id", ""))))
    content_sources = scan_content_library(managed_content_library) if managed_content_library is not None else []
    return {
        "schema_version": SCHEMA_VERSION,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "game_root": str(resolved_game_root) if resolved_game_root is not None else "",
        "workshop_root": str(workshop),
        "mods_roots": [str(root) for root in roots],
        "library_root": str(managed_library) if managed_library is not None else "",
        "content_library_root": str(managed_content_library) if managed_content_library is not None else "",
        "sources": sources,
        "content_sources": content_sources,
        "packs": packs,
        "warnings": warnings,
        "errors": errors,
        "skin_count": sum(len(source.get("skins", [])) for source in sources),
    }


def scan_and_write(layout: Layout, catalog_path: Path | str) -> dict[str, Any]:
    content_selections: Mapping[str, Any] = {}
    config_path = default_config_path(layout.game_root)
    if config_path.is_file():
        try:
            content_selections = content_selection_map(load_config(config_path))
        except CatalogError:
            # Catalog scans should remain useful while a user repairs an
            # unrelated malformed configuration file.
            content_selections = {}
    catalog = scan_catalog(
        layout.workshop_root,
        layout.mods_roots,
        layout.game_root,
        layout.library_root,
        layout.content_library_root,
    )
    for source in catalog.get("content_sources", []):
        source_id = str(source.get("id", ""))
        if source_id:
            source["selected"] = bool(content_selections.get(source_id, True))
    write_json_atomic(catalog_path, catalog)
    return catalog


def write_json_atomic(path: Path | str, data: Any) -> None:
    """Write JSON through a same-directory temporary file and os.replace."""

    target = _resolved(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            "w", encoding="utf-8", newline="\n", dir=target.parent, prefix=f".{target.name}.tmp-", delete=False
        ) as handle:
            temporary = Path(handle.name)
            json.dump(data, handle, ensure_ascii=False, indent=2, sort_keys=True)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, target)
        temporary = None
    finally:
        if temporary is not None:
            try:
                temporary.unlink()
            except FileNotFoundError:
                pass


def load_json(path: Path | str) -> Any:
    target = _resolved(path)
    try:
        with target.open("r", encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, json.JSONDecodeError) as exc:
        raise CatalogError(f"无法读取 JSON 文件 {target}: {exc}") from exc


def load_catalog(path: Path | str) -> dict[str, Any]:
    catalog = load_json(path)
    if not isinstance(catalog, dict) or catalog.get("schema_version") != SCHEMA_VERSION:
        raise CatalogError(f"catalog schema_version 不受支持: {path}")
    if not isinstance(catalog.get("sources"), list):
        raise CatalogError(f"catalog 缺少 sources: {path}")
    return catalog


def load_config(path: Path | str) -> dict[str, Any]:
    try:
        config = load_json(path)
    except CatalogError:
        # A missing config is equivalent to an empty one for build/listing.
        if not _resolved(path).exists():
            return {"schema_version": SCHEMA_VERSION, "selections": {}, "active_packs": {}, "content_selections": {}, "base_mods": []}
        raise
    if not isinstance(config, dict) or config.get("schema_version") != SCHEMA_VERSION:
        raise CatalogError(f"config schema_version 不受支持: {path}")
    selections = config.get("selections", {})
    if not isinstance(selections, dict):
        raise CatalogError(f"config selections 必须是对象: {path}")
    active_packs = config.get("active_packs", {})
    if not isinstance(active_packs, dict):
        raise CatalogError(f"config active_packs 必须是对象: {path}")
    content_selections = config.get("content_selections", {})
    if not isinstance(content_selections, (dict, list, tuple, set)):
        raise CatalogError(f"config content_selections 必须是对象或 ID 列表: {path}")
    if hero_presets.KEY in config:
        try:
            hero_presets.settings(config)
        except ValueError as exc:
            raise CatalogError(str(exc)) from exc
    return config


def with_config_updates(
    config: Mapping[str, Any],
    *,
    selections: Mapping[str, Sequence[str]] | None = None,
    active_packs: Mapping[str, str] | None = None,
    content_selections: Mapping[str, bool] | Sequence[str] | None = None,
) -> dict[str, Any]:
    """Return a config update while retaining unknown future-facing fields.

    Unknown fields remain intact. Once role presets are initialized, normal
    hero/skin edits also update the selected Mod-role preset; choosing a Mod
    role while disabled explicitly restores and re-enables the remembered set.
    """

    if not isinstance(config, Mapping):
        raise CatalogError("config 必须是对象")
    updated = dict(config)
    updated["schema_version"] = SCHEMA_VERSION
    if selections is not None:
        updated["selections"] = dict(selections)
    if active_packs is not None:
        updated["active_packs"] = dict(active_packs)
    if content_selections is not None:
        if isinstance(content_selections, Mapping):
            updated["content_selections"] = {str(key): bool(value) for key, value in content_selections.items()}
        else:
            updated["content_selections"] = {str(value): True for value in content_selections if str(value).strip()}
    updated.setdefault("selections", {})
    updated.setdefault("active_packs", {})
    updated.setdefault("content_selections", {})
    return hero_presets.sync_choices(updated)


def all_skins_by_id(catalog: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    result: dict[str, dict[str, Any]] = {}
    for source in catalog.get("sources", []):
        for skin in source.get("skins", []):
            if skin.get("id") in result:
                # This should only happen with a malformed hand-edited
                # catalog; retaining the first record is deterministic.
                continue
            result[str(skin["id"])] = skin
    return result


def all_skeleton_packs(catalog: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    """Return skeleton packs, with a compatibility fallback for old catalogs."""

    result: dict[str, dict[str, Any]] = {}
    explicit = catalog.get("packs", [])
    if isinstance(explicit, list):
        for pack in explicit:
            if not isinstance(pack, Mapping) or not pack.get("id"):
                continue
            result.setdefault(str(pack["id"]), dict(pack))
    for source in catalog.get("sources", []):
        if not isinstance(source, Mapping):
            continue
        source_packs = source.get("packs", [])
        if isinstance(source_packs, list) and source_packs:
            for pack in source_packs:
                if not isinstance(pack, Mapping) or not pack.get("id"):
                    continue
                result.setdefault(str(pack["id"]), dict(pack))
            continue
        # Catalogs written before skeleton packs existed can still be used for
        # activation after a scan-less upgrade.  Reconstruct the same shape
        # from their existing source/hero records.
        source_id = str(source.get("id", ""))
        source_mod = str(source.get("path", ""))
        warnings = source.get("warnings", [])
        for hero_record in source.get("heroes", []):
            if not isinstance(hero_record, Mapping) or not hero_record.get("hero"):
                continue
            hero = str(hero_record["hero"])
            pack = _skeleton_pack(_resolved(source_mod), source_id, hero_record, warnings)
            result.setdefault(str(pack["id"]), pack)
    return result


def validate_active_packs(catalog: Mapping[str, Any], active_packs: Mapping[str, str]) -> None:
    """Validate the one-active-pack-per-hero configuration mapping."""

    if not isinstance(active_packs, Mapping):
        raise CatalogError("config active_packs 必须是对象")
    by_id = all_skeleton_packs(catalog)
    for hero, pack_id in active_packs.items():
        if not isinstance(hero, str) or not hero:
            raise CatalogError("config active_packs 的 hero 必须是非空字符串")
        if not isinstance(pack_id, str) or not pack_id:
            raise CatalogError(f"英雄 {hero} 的活动骨骼包 ID 必须是非空字符串")
        pack = by_id.get(pack_id)
        if pack is None:
            raise CatalogError(f"catalog 中找不到骨骼包 ID: {pack_id}")
        pack_hero = str(pack.get("hero", ""))
        if pack_hero != hero:
            raise CatalogError(f"骨骼包 {pack_id} 属于英雄 {pack_hero}，不能放入 {hero}")


def validate_selections(catalog: Mapping[str, Any], selections: Mapping[str, Sequence[str]]) -> None:
    by_id = all_skins_by_id(catalog)
    for hero, ids in selections.items():
        if not isinstance(hero, str) or not isinstance(ids, (list, tuple)):
            raise CatalogError("config selections 的 hero/list 格式无效")
        if len(ids) > MAX_SELECTABLE_SKINS:
            raise CapacityError(f"英雄 {hero} 选择了 {len(ids)} 个皮肤，E-Z 最多 {MAX_SELECTABLE_SKINS} 个")
        seen: set[str] = set()
        for skin_id in ids:
            if skin_id in seen:
                raise CatalogError(f"英雄 {hero} 重复选择皮肤: {skin_id}")
            seen.add(skin_id)
            skin = by_id.get(str(skin_id))
            if skin is None:
                raise CatalogError(f"catalog 中找不到皮肤 ID: {skin_id}")
            if skin.get("hero") != hero:
                raise CatalogError(f"皮肤 {skin_id} 属于英雄 {skin.get('hero')}，不能放入 {hero}")


def remap_skin_letters(skins: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Map an ordered skin sequence to E-Z, independent of source letters.

    This intentionally allows two source mods to both provide ``_A`` (or any
    other letter): target letters are allocated by selection order, so source
    letter collisions cannot overwrite one another.
    """

    if len(skins) > MAX_SELECTABLE_SKINS:
        raise CapacityError(f"每个英雄最多选择 {MAX_SELECTABLE_SKINS} 个皮肤（E-Z）")
    return [
        {**dict(skin), "target_letter": TARGET_SKIN_LETTERS[index]}
        for index, skin in enumerate(skins)
    ]


def selected_skins(catalog: Mapping[str, Any], selections: Mapping[str, Sequence[str]], include_all: bool = False) -> dict[str, list[dict[str, Any]]]:
    by_id = all_skins_by_id(catalog)
    if include_all:
        grouped: dict[str, list[dict[str, Any]]] = {}
        for skin in by_id.values():
            grouped.setdefault(str(skin["hero"]), []).append(skin)
        for hero in grouped:
            grouped[hero].sort(key=lambda skin: (str(skin.get("source_id", "")), str(skin.get("letter", "")), str(skin.get("id", ""))))
        validate_selections(catalog, {hero: [skin["id"] for skin in skins] for hero, skins in grouped.items()})
        return grouped
    validate_selections(catalog, selections)
    return {hero: [by_id[str(skin_id)] for skin_id in ids] for hero, ids in selections.items() if ids}


def _skip_reason(relative: Path, *, skip_shared_art: bool, skip_admin: bool) -> str | None:
    """Return a human-readable reason for a file excluded from a build."""

    parts = relative.parts
    if any(part.startswith(".") for part in parts):
        return "隐藏文件或目录不复制"
    filename = relative.name
    lower_name = filename.lower()
    lower_dirs = {part.casefold() for part in parts[:-1]}
    if lower_dirs.intersection(NON_RUNTIME_DIR_NAMES) or (
        len(parts) == 1 and lower_name in NON_RUNTIME_DIR_NAMES
    ):
        return "测试、缓存或临时目录不复制"
    if lower_name.endswith(".psd"):
        return ".psd 源文件不复制"
    if Path(lower_name).suffix in NON_RUNTIME_FILE_SUFFIXES or lower_name.endswith("~"):
        return "源文件、压缩包或临时文件不复制"
    if DOCUMENT_FILE_RE.search(filename):
        return "说明文档不复制"
    if PREVIEW_FILE_RE.search(filename):
        return "Mod 预览文件不复制"
    if any(part.lower() in LOG_DIR_NAMES for part in parts[:-1]) or LOG_FILE_RE.search(filename):
        return "上传/运行日志不复制"
    if skip_admin and "localization" in lower_dirs and lower_name in {"missing_files.txt", "missing_strings.csv"}:
        return "本地化编译报告不进入生成 Mod"
    if skip_admin and lower_name in EXCLUDED_FILENAMES:
        return "Mod 元数据/预览文件由管理器重新生成"
    if skip_shared_art and lower_name.endswith(".art.darkest"):
        return ".art.darkest 共享资源不复制"
    return None


def _copy_tree_filtered(
    source: Path,
    destination: Path,
    manifest_files: list[dict[str, Any]],
    skipped: list[dict[str, str]],
    source_root: Path,
    *,
    skip_shared_art: bool = True,
    skip_admin: bool = False,
    manifest_root: Path | None = None,
) -> None:
    """Copy a tree while recording every included/excluded file.

    ``skip_shared_art`` retains the original palette-mode safety behavior.
    Skeleton mode sets it to ``False`` because the complete hero tree,
    including ``.art.darkest`` and ``.info.darkest``, is the unit being
    selected.
    """

    if not source.is_dir():
        raise SkinManagerError(f"皮肤目录不存在: {source}")
    if manifest_root is None:
        # Palette mode historically passed ``destination`` as a hero skin
        # destination, so its third parent is the generated Mod root.
        manifest_root = destination.parents[2]
    source_root = source_root.resolve()
    manifest_root = manifest_root.resolve()
    for current, dirs, files in os.walk(source):
        current_path = Path(current)
        dirs[:] = sorted(
            d
            for d in dirs
            if _skip_reason(Path(d), skip_shared_art=skip_shared_art, skip_admin=skip_admin) is None
        )
        for file_name in sorted(files):
            source_file = current_path / file_name
            relative = source_file.relative_to(source)
            source_rel_mod = source_file.relative_to(source_root).as_posix()
            reason = _skip_reason(relative, skip_shared_art=skip_shared_art, skip_admin=skip_admin)
            if reason is not None:
                skipped.append({"path": source_rel_mod, "reason": reason})
                continue
            destination_file = destination / relative
            destination_file.parent.mkdir(parents=True, exist_ok=True)
            if source_file.is_symlink():
                # Do not allow a skin symlink to escape the source mod.
                resolved_target = source_file.resolve()
                try:
                    resolved_target.relative_to(source_root.resolve())
                except ValueError as exc:
                    raise SkinManagerError(f"皮肤文件符号链接越过 Mod 边界: {source_file}") from exc
            copy_build_file(source_file, destination_file, follow_symlinks=True)
            manifest_files.append(
                {
                    "source": source_rel_mod,
                    "destination": destination_file.relative_to(manifest_root).as_posix(),
                    "size": destination_file.stat().st_size,
                    "sha256": _sha256(destination_file),
                }
            )


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _project_xml() -> str:
    return """<?xml version="1.0" encoding="utf-8"?>
<project>
  <PreviewIconFile>preview_icon.png</PreviewIconFile>
  <ItemDescriptionShort>Generated by Darkest Dungeon Skin Manager.</ItemDescriptionShort>
  <ModDataPath/>
  <Title>Skin Manager Generated</Title>
  <Language>english</Language>
  <UpdateDetails/>
  <Visibility>private</Visibility>
  <UploadMode>direct_upload</UploadMode>
  <VersionMajor>1</VersionMajor>
  <VersionMinor>0</VersionMinor>
  <TargetBuild>0</TargetBuild>
  <Tags><Tags>skin</Tags></Tags>
  <ItemDescription>Generated skin selection. Disable the original skin mods to avoid duplicate paths and load-order conflicts.</ItemDescription>
</project>
"""


def _png_chunk(kind: bytes, data: bytes) -> bytes:
    checksum = zlib.crc32(kind + data) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", checksum)


def _write_preview_icon(path: Path) -> None:
    """Write a tiny dependency-free, dark-red/gold local Mod icon."""
    width = height = 64
    rows: list[bytes] = []
    for y in range(height):
        row = bytearray([0])
        for x in range(width):
            border = x < 4 or y < 4 or x >= 60 or y >= 60
            crossed = 14 <= x <= 49 and (abs(x - y) < 4 or abs((x + y) - 63) < 4)
            rgba = (30, 7, 9, 255) if border else ((185, 148, 70, 255) if crossed else (77, 15, 19, 255))
            row.extend(rgba)
        rows.append(bytes(row))
    png = b"\x89PNG\r\n\x1a\n"
    png += _png_chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
    png += _png_chunk(b"IDAT", zlib.compress(b"".join(rows), 9))
    png += _png_chunk(b"IEND", b"")
    path.write_bytes(png)


def _replace_directory_atomically(temporary: Path, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    backup: Path | None = None
    if target.exists() or target.is_symlink():
        backup = target.parent / f".{target.name}.old-{uuid.uuid4().hex}"
        os.replace(target, backup)
    try:
        os.replace(temporary, target)
    except Exception:
        if backup is not None and not target.exists():
            os.replace(backup, target)
        raise
    if backup is not None:
        if backup.is_dir() and not backup.is_symlink():
            shutil.rmtree(backup)
        else:
            backup.unlink(missing_ok=True)


def _selected_shared_warnings(
    catalog: Mapping[str, Any], grouped: Mapping[str, Sequence[Mapping[str, Any]]]
) -> list[dict[str, Any]]:
    selected_pairs = {
        (str(skin.get("source_id", "")), hero)
        for hero, skins in grouped.items()
        for skin in skins
    }
    return [
        dict(warning)
        for warning in catalog.get("warnings", [])
        if warning.get("type") == "shared_resource"
        and (str(warning.get("source_id", "")), str(warning.get("hero", ""))) in selected_pairs
    ]


def selected_packs(
    catalog: Mapping[str, Any], active_packs: Mapping[str, str]
) -> dict[str, dict[str, Any]]:
    """Resolve the configured pack ID for each hero in deterministic order."""

    validate_active_packs(catalog, active_packs)
    by_id = all_skeleton_packs(catalog)
    return {
        hero: dict(by_id[str(pack_id)])
        for hero, pack_id in sorted(active_packs.items(), key=lambda item: str(item[0]).lower())
    }


def _runtime_files(source_mod: Path) -> Iterable[tuple[Path, str]]:
    """Yield filtered files from a source Mod's non-``heroes`` roots.

    A source Mod can carry more runtime roots than the common ``colours`` /
    ``effects`` /
    ``localization`` set, so every non-administrative top-level directory is
    considered.  This keeps a selected skeleton profile self-contained while
    the explicit exclusions prevent copying another hero tree or Mod upload
    metadata.
    """

    if not source_mod.is_dir():
        raise SkinManagerError(f"骨骼包来源 Mod 目录不存在: {source_mod}")
    for root_entry in sorted(source_mod.iterdir(), key=lambda path: path.name.lower()):
        root_name = root_entry.name.lower()
        if not root_entry.is_dir() or root_name in EXCLUDED_TOP_LEVEL_ROOTS:
            continue
        if _skip_reason(root_entry.name and Path(root_entry.name), skip_shared_art=False, skip_admin=True):
            continue
        for current, dirs, files in os.walk(root_entry):
            current_path = Path(current)
            dirs[:] = sorted(
                d
                for d in dirs
                if _skip_reason(
                    Path(d), skip_shared_art=False, skip_admin=True
                ) is None
            )
            for file_name in sorted(files):
                source_file = current_path / file_name
                relative = source_file.relative_to(source_mod)
                if _skip_reason(relative, skip_shared_art=False, skip_admin=True) is not None:
                    continue
                yield source_file, relative.as_posix()


def _base_mod_skip_reason(relative: Path) -> str | None:
    """Filter upload/admin files from a baseline Mod.

    Baseline Mods are copied as runtime trees, including arbitrary top-level
    files and directories.  Only known Steam Workshop metadata and editor
    artefacts are removed; this is intentionally broader than the selected
    hero copy path.
    """

    reason = _skip_reason(relative, skip_shared_art=False, skip_admin=True)
    if reason is not None:
        return reason
    parts = relative.parts
    lower_parts = {part.lower() for part in parts}
    filename = relative.name.lower()
    if lower_parts.intersection(BASE_MOD_META_DIR_NAMES):
        return "Mod 预览目录不复制"
    if filename in BASE_MOD_META_FILENAMES:
        return "Mod 元数据不复制"
    # Some workshop exports use ``preview``/``preview_*`` rather than the
    # canonical preview_icon filename.
    if filename == "preview" or filename.startswith("preview_"):
        return "Mod 预览文件不复制"
    if len(parts) == 1 and Path(filename).suffix == ".txt":
        return "根目录说明文本不复制"
    return None


def _iter_base_mod_files(
    source_mod: Path,
    source_id: str,
    skipped: list[dict[str, Any]],
) -> Iterable[tuple[Path, str]]:
    """Yield every safe runtime file in one baseline Mod, stream-friendly."""

    if not source_mod.is_dir() or source_mod.is_symlink():
        raise SkinManagerError(f"基础 Mod 目录不存在或不可用: {source_mod}")
    _assert_no_symlinks(source_mod)
    for current, dirs, files in os.walk(source_mod, topdown=True, followlinks=False):
        current_path = Path(current)
        relative_dir = current_path.relative_to(source_mod)
        dirs[:] = sorted(
            name
            for name in dirs
            if _base_mod_skip_reason(relative_dir / name) is None
            and (bool(relative_dir.parts) or name.casefold() in CONTENT_RUNTIME_ROOTS)
        )
        for file_name in sorted(files):
            source_file = current_path / file_name
            relative = source_file.relative_to(source_mod)
            reason = _base_mod_skip_reason(relative)
            if reason is not None:
                skipped.append(
                    {
                        "base_mod_id": source_id,
                        "source": relative.as_posix(),
                        "reason": reason,
                    }
                )
                continue
            if source_file.is_symlink():
                # _assert_no_symlinks above normally catches this.  Keep the
                # local guard in case a source changes during os.walk.
                raise SkinManagerError(f"基础 Mod 内容包含符号链接，已拒绝: {source_file}")
            yield source_file, relative.as_posix()


def _copy_base_mods(
    resolution: Mapping[str, Any],
    temporary: Path,
    manifest_files: list[dict[str, Any]],
    *,
    include_mod_heroes: bool = True,
) -> dict[str, Any]:
    """Merge baseline Mod files into a build staging tree in fixed order.

    Every file is copied individually.  Equal collisions are recorded as
    deduplications; different collisions are overwritten by the later
    baseline entry and recorded as overrides.  The returned ``destinations``
    map is used by the skeleton runtime merge so a selected skin pack always
    has priority over the baseline.
    """

    base_mods = [str(value) for value in resolution.get("ids", [])]
    sources = resolution.get("sources", [])
    source_by_id = {
        str(record.get("id", "")): record
        for record in sources
        if isinstance(record, Mapping)
    }
    skipped: list[dict[str, Any]] = []
    files: list[dict[str, Any]] = []
    overrides: list[dict[str, Any]] = []
    deduplicated: list[dict[str, Any]] = []
    missing: list[dict[str, Any]] = []
    destinations: dict[str, dict[str, Any]] = {}
    per_source: list[dict[str, Any]] = []
    names_path = None
    if "A (4)" in base_mods and "A (9)" in base_mods:
        names_root = source_by_id.get("A (9)", {}).get("path")
        if names_root:
            names_path = Path(names_root) / FEMININE_NAMES

    for base_id in base_mods:
        record = source_by_id.get(base_id, {"id": base_id, "path": "", "found": False})
        source_path_text = str(record.get("path", "") or "").strip()
        source_path = _resolved(source_path_text) if source_path_text else None
        if source_path is None or not source_path.is_dir() or source_path.is_symlink():
            missing_record = {
                "id": base_id,
                "path": source_path_text,
                "reason": "找不到基础 Mod 来源目录",
            }
            missing.append(missing_record)
            per_source.append(
                {
                    **dict(record),
                    "id": base_id,
                    "found": False,
                    "file_count": 0,
                    "bytes": 0,
                    "skipped_count": 0,
                }
            )
            continue
        if bool(record.get("manual_only")):
            skipped.append(
                {
                    "base_mod_id": base_id,
                    "source": ".",
                    "reason": "该基础 Mod 只能手动启用，不写入生成 DLC",
                }
            )
            per_source.append(
                {
                    **dict(record),
                    "id": base_id,
                    "found": True,
                    "file_count": 0,
                    "bytes": 0,
                    "skipped_count": 1,
                }
            )
            continue
        before_files = len(files)
        before_skipped = len(skipped)
        source_bytes = 0
        for source_file, relative in _iter_base_mod_files(source_path, base_id, skipped):
            if not include_mod_heroes and is_mod_hero_path(relative):
                skipped.append({'base_mod_id': base_id, 'source': relative, 'reason': 'Mod职业已关闭'})
                continue
            rewritten = None
            removed_names = 0
            if base_id == "A (4)" and relative == DLC_TRANSLATION and names_path and names_path.is_file():
                _assert_no_symlinks(names_path.parent.parent)
                try:
                    rewritten, removed_names = remove_overlapping_hero_names(
                        source_file.read_bytes(), names_path.read_bytes()
                    )
                except ValueError as exc:
                    raise SkinManagerError(f"无法合并 DLC 汉化与女性化人物名：{exc}") from exc
            source_size = len(rewritten) if removed_names else source_file.stat().st_size
            source_hash = hashlib.sha256(rewritten).hexdigest() if removed_names else _sha256(source_file)
            source_bytes += source_size
            previous = destinations.get(relative)
            destination_file = temporary / relative
            destination_file.parent.mkdir(parents=True, exist_ok=True)
            if previous is not None and previous["sha256"] == source_hash and previous["size"] == source_size:
                deduplicated.append(
                    {
                        "base_mod_id": base_id,
                        "previous_base_mod_id": previous.get("base_mod_id", ""),
                        "source": relative,
                        "destination": relative,
                        "sha256": source_hash,
                        "size": source_size,
                    }
                )
                continue
            if previous is not None:
                overrides.append(
                    {
                        "destination": relative,
                        "previous_base_mod_id": previous.get("base_mod_id", ""),
                        "base_mod_id": base_id,
                        "previous_sha256": previous.get("sha256", ""),
                        "sha256": source_hash,
                        "previous_size": previous.get("size", 0),
                        "size": source_size,
                    }
                )
            if removed_names:
                destination_file.write_bytes(rewritten)
            else:
                copy_build_file(source_file, destination_file, follow_symlinks=False)
            output_record = {
                "source": relative,
                "destination": relative,
                "size": source_size,
                "sha256": source_hash,
                "scope": "base_mod",
                "base_mod_id": base_id,
            }
            if removed_names:
                output_record["overlapping_hero_names_removed"] = removed_names
            destinations[relative] = output_record
            files.append(output_record)
            manifest_files.append(output_record)
        per_source.append(
            {
                **dict(record),
                "id": base_id,
                "found": True,
                "file_count": len(files) - before_files,
                "bytes": source_bytes,
                "skipped_count": len(skipped) - before_skipped,
            }
        )

    return {
        "base_mods": base_mods,
        "base_mod_sources": per_source,
        "base_mod_files": files,
        "base_mod_overrides": overrides,
        "base_mod_deduplicated": deduplicated,
        "base_mod_missing": missing,
        "base_mod_skipped": skipped,
        "base_mod_total_bytes": sum(int(record.get("size", 0) or 0) for record in destinations.values()),
        "base_mod_source_bytes": sum(int(record.get("bytes", 0) or 0) for record in per_source),
        "base_destinations": destinations,
    }


# Each reviewed pair names the preferred file and the older or narrower
# variant, by SHA-256. A changed or unrelated file still takes the normal
# conflict path. The heart definition keeps both loot codes. The fox files
# keep the linked equipment rules and their matching rarity icons.
_REVIEWED_EXTERNAL_VARIANTS = {
    "monsters/ancestor_heart/ancestor_heart_D/ancestor_heart_D.art.darkest": (
        "2aa379916bcf80093b7b751e5e683f3a969404c0c71bcddbd3bd2c17d0e654a3",
        "68c9d91940f57d2eea7f279846cf1d6dbd5067ce398ca8d52d9e7f54b4ac62bb",
    ),
    "panels/icons_equip/trinket/rarity_huhu.png": (
        "5f87a6995f778454ca34f7f53eb9871b72d227ba611d9f1c7183e88f06584e2f",
        "950c16f872632fca214ea4da47adcf95687c7e67738e44a207b09c2666bf5042",
    ),
    "panels/icons_equip/trinket/rarity_miko_TriBW.png": (
        "5f87a6995f778454ca34f7f53eb9871b72d227ba611d9f1c7183e88f06584e2f",
        "950c16f872632fca214ea4da47adcf95687c7e67738e44a207b09c2666bf5042",
    ),
    "trinkets/huhu.entries.trinkets.json": (
        "def2b823dbee161d653512f69e4e94c29ed188fb5ccdd915ad6556e3db328bdf",
        "3ab0412d5f51b6716fe02ef39bad9545ea6f4a758056068246c882d16258daa0",
    ),
    "trinkets/huhu.sets.trinkets.json": (
        "6f8bfd4282e90940594bcb4343812cdf0a04d3e4ead0f86b0701aea1547a19db",
        "053b947b200a0bef2bb3e040143398a0fe81ad18426bc01320ea74e71f9ffa72",
    ),
    "trinkets/mikoF.sets.trinkets.json": (
        "695fdd98099c0a08311f5753ea3c80f2cca766c660080aa82d3a8b8390bba161",
        "ba85fee46a45826ffaa8a2187d81c5e5afdbc5436b390b1afc5c1cc981f4e3e9",
    ),
    "trinkets/mikoFA.entries.trinkets.json": (
        "a7aa3896a373c52b8393542668a390e8f86b2c6a9c898bd0c9d61140b71e893f",
        "1934d152056d2de26e9cee9d0cee3b9b1b336dd9d62c60e9d0fce5b852a0f63e",
    ),
}


def _copy_external_runtime(
    packs: Mapping[str, Mapping[str, Any]],
    temporary: Path,
    manifest_files: list[dict[str, Any]],
    skipped: list[dict[str, str]],
    *,
    base_destinations: Mapping[str, Mapping[str, Any]] | None = None,
    base_overrides: list[dict[str, Any]] | None = None,
    include_mod_heroes: bool = True,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Copy global runtime roots and detect cross-pack path conflicts.

    Identical files at the same generated path are copied once.  Different
    bytes at that path require a reviewed compatibility choice because a DD1
    Mod has no per-hero switch for global resources.
    """

    base_destinations = base_destinations or {}
    base_overrides = base_overrides if base_overrides is not None else []
    by_destination: dict[str, dict[str, Any]] = {}
    deduplicated: list[dict[str, Any]] = []
    seen_sources: set[Path] = set()
    ordered_packs = sorted(packs.values(), key=lambda pack: (str(pack.get("source_mod", "")), str(pack.get("hero", ""))))
    for pack in ordered_packs:
        source_mod = _resolved(str(pack.get("source_mod", "")))
        if source_mod in seen_sources:
            continue
        seen_sources.add(source_mod)
        source_id = str(pack.get("source_id", ""))
        for source_file, relative in _runtime_files(source_mod):
            if not include_mod_heroes and is_mod_hero_path(relative):
                continue
            destination_file = temporary / relative
            if source_file.is_symlink():
                resolved_target = source_file.resolve()
                try:
                    resolved_target.relative_to(source_mod.resolve())
                except ValueError as exc:
                    raise SkinManagerError(f"全局资源符号链接越过 Mod 边界: {source_file}") from exc
            source_hash = _sha256(source_file)
            source_size = source_file.stat().st_size
            previous = by_destination.get(relative)
            if previous is not None:
                if previous["sha256"] == source_hash and previous["size"] == source_size:
                    deduplicated.append(
                        {"destination": relative, "source_id": source_id,
                         "source": relative, "sha256": source_hash}
                    )
                    continue
                variants = _REVIEWED_EXTERNAL_VARIANTS.get(relative, ())
                if {previous["sha256"], source_hash} != set(variants):
                    raise ExternalResourceConflictError(
                        "全局资源冲突（不同骨骼包提供了不同文件）: "
                        f"{relative}; {previous['source_id']} 与 {source_id} 内容不同"
                    )
                prefer_new = source_hash == variants[0]
                kept, omitted = (source_id, previous["source_id"]) if prefer_new else (previous["source_id"], source_id)
                skipped.append({"path": relative, "source_id": omitted,
                                "reason": f"采用已核对的联动资源版本：{kept}"})
                if not prefer_new:
                    continue
                manifest_files.remove(previous)
            base_previous = base_destinations.get(relative)
            if base_previous is not None and base_previous.get("sha256") != source_hash:
                base_overrides.append(
                    {
                        "destination": relative,
                        "previous_base_mod_id": base_previous.get("base_mod_id", ""),
                        "base_mod_id": base_previous.get("base_mod_id", ""),
                        "overridden_by": source_id,
                        "previous_sha256": base_previous.get("sha256", ""),
                        "sha256": source_hash,
                        "previous_size": base_previous.get("size", 0),
                        "size": source_size,
                        "reason": "选定骨骼/皮肤资源优先于基础 Mod",
                    }
                )
            destination_file.parent.mkdir(parents=True, exist_ok=True)
            copy_build_file(source_file, destination_file, follow_symlinks=True)
            record = {
                "source": relative,
                "destination": relative,
                "size": destination_file.stat().st_size,
                "sha256": _sha256(destination_file),
                "scope": "external_runtime",
                "source_id": source_id,
            }
            by_destination[relative] = record
            manifest_files.append(record)
    return list(by_destination.values()), deduplicated


def all_content_sources(catalog: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    """Return generic content records from current and transitional catalogs."""

    result: dict[str, dict[str, Any]] = {}
    records = catalog.get("content_sources", [])
    if isinstance(records, list):
        for record in records:
            if isinstance(record, Mapping) and record.get("id"):
                result.setdefault(str(record["id"]), dict(record))
    # A short-lived development build stored these alongside hero sources;
    # accepting that shape costs little and lets old catalogs continue to
    # build without a manual migration.
    records = catalog.get("sources", [])
    if isinstance(records, list):
        for record in records:
            if isinstance(record, Mapping) and str(record.get("kind", "")) == CONTENT_SOURCE_KIND and record.get("id"):
                result.setdefault(str(record["id"]), dict(record))
    return result


def selected_content_sources(
    catalog: Mapping[str, Any],
    content_selections: Mapping[str, Any] | Sequence[str] | None = None,
) -> list[dict[str, Any]]:
    """Resolve selected generic content in a deterministic order."""

    records = all_content_sources(catalog)
    explicit = content_selection_map({"content_selections": content_selections}) if content_selections is not None else None
    selected: list[dict[str, Any]] = []
    for source_id, source in records.items():
        value: Any
        if explicit is not None and source_id in explicit:
            value = explicit[source_id]
        elif explicit is not None:
            value = False
        else:
            value = source.get("selected", True)
        if bool(value):
            selected.append(source)
    selected.sort(key=lambda source: (
        source.get("published_file_id") == "2519188875",
        str(source.get("order", "")),
        str(source.get("name", "")).casefold(),
        str(source.get("id", "")).casefold(),
    ))
    if issue := content_selection_issue({str(source.get("published_file_id", "")) for source in selected}):
        raise SkinManagerError(issue)
    return selected


def _content_source_path_for_build(source: Mapping[str, Any], catalog: Mapping[str, Any]) -> Path:
    raw_path = str(source.get("path", "")).strip()
    if not raw_path:
        raise SkinManagerError(f"内容来源 {source.get('id', '')} 缺少路径")
    candidate = Path(raw_path).expanduser()
    if not candidate.is_absolute():
        raise SkinManagerError(f"内容来源 {source.get('id', '')} 路径必须是绝对路径")
    game_root = str(catalog.get("game_root", "") or "").strip()
    content_root_text = str(catalog.get("content_library_root", "") or "").strip()
    if content_root_text:
        raw_content_root = Path(content_root_text).expanduser()
    elif game_root:
        raw_content_root = _resolved(game_root) / "skin_manager" / "content_library"
    else:
        raw_content_root = candidate.parent
    if raw_content_root.is_symlink():
        raise SkinManagerError("content_library 不能是符号链接，已拒绝构建")
    content_root = raw_content_root.resolve()
    if candidate.is_symlink() or candidate.parent.resolve() != content_root.resolve():
        raise SkinManagerError(f"内容来源 {source.get('id', '')} 不在受管理 content_library 直接子目录中")
    if candidate.name.startswith(".") or candidate.name in CONTENT_LIBRARY_INTERNAL_DIR_NAMES:
        raise SkinManagerError(f"不能构建 content_library 内部目录: {candidate.name}")
    if str(source.get("id", "")) != _content_source_id(candidate):
        raise SkinManagerError(f"内容来源 ID 与目录不匹配: {source.get('id', '')}")
    if not candidate.is_dir() or candidate.resolve().parent != content_root.resolve():
        raise SkinManagerError(f"内容来源目录不存在或解析后越出 content_library: {candidate}")
    _assert_no_symlinks(candidate)
    return candidate


def _copy_content_sources(
    catalog: Mapping[str, Any],
    content_selections: Mapping[str, Any] | Sequence[str] | None,
    temporary: Path,
    manifest_files: list[dict[str, Any]],
    *,
    include_mod_heroes: bool = True,
) -> dict[str, Any]:
    """Merge selected generic content sources and record collisions."""

    selected = selected_content_sources(catalog, content_selections)
    # Direct-DLC variants remain selected in config/UI because that records
    # the currently active official-DLC version.  Their files are already
    # applied in-place and must not be copied into the generated Mod, where
    # they could overwrite a different version through load order.
    direct_dlc_selected = [
        dict(source)
        for source in selected
        if str(source.get("direct_dlc_target", "") or "") in DIRECT_DLC_TARGETS
    ]
    selected = [
        source
        for source in selected
        if str(source.get("direct_dlc_target", "") or "") not in DIRECT_DLC_TARGETS
    ]
    destinations: dict[str, dict[str, Any]] = {}
    for record in manifest_files:
        destination = str(record.get("destination", ""))
        if destination:
            destinations[destination] = record
    files: list[dict[str, Any]] = []
    overrides: list[dict[str, Any]] = []
    deduplicated: list[dict[str, Any]] = []
    per_source: list[dict[str, Any]] = []
    source_bytes_total = 0
    for source in selected:
        source_id = str(source.get("id", ""))
        source_path = _content_source_path_for_build(source, catalog)
        before_files = len(files)
        before_overrides = len(overrides)
        before_deduplicated = len(deduplicated)
        source_bytes = 0
        for source_file, relative_path in _content_runtime_files(source_path):
            relative = relative_path.as_posix()
            if not include_mod_heroes and is_mod_hero_path(relative):
                continue
            source_size = source_file.stat().st_size
            source_hash = _sha256(source_file)
            source_bytes += source_size
            previous = destinations.get(relative)
            destination_file = temporary / relative
            if previous is not None and previous.get("sha256") == source_hash and int(previous.get("size", 0) or 0) == source_size:
                deduplicated.append(
                    {
                        "content_source_id": source_id,
                        "previous_scope": previous.get("scope", ""),
                        "previous_source_id": previous.get("source_id", previous.get("base_mod_id", "")),
                        "source": relative,
                        "destination": relative,
                        "sha256": source_hash,
                        "size": source_size,
                    }
                )
                continue
            if previous is not None:
                overrides.append(
                    {
                        "destination": relative,
                        "previous_scope": previous.get("scope", ""),
                        "previous_source_id": previous.get("source_id", previous.get("base_mod_id", "")),
                        "content_source_id": source_id,
                        "previous_sha256": previous.get("sha256", ""),
                        "sha256": source_hash,
                        "previous_size": previous.get("size", 0),
                        "size": source_size,
                    }
                )
            destination_file.parent.mkdir(parents=True, exist_ok=True)
            copy_build_file(source_file, destination_file, follow_symlinks=False)
            output_record = {
                "source": relative,
                "destination": relative,
                "size": destination_file.stat().st_size,
                "sha256": _sha256(destination_file),
                "scope": CONTENT_SOURCE_KIND,
                "source_id": source_id,
            }
            destinations[relative] = output_record
            files.append(output_record)
            manifest_files.append(output_record)
        source_bytes_total += source_bytes
        per_source.append(
            {
                "id": source_id,
                "name": str(source.get("name", "")),
                "category": str(source.get("category", "other")),
                "file_count": len(files) - before_files,
                "source_file_count": len(files) - before_files + len(deduplicated) - before_deduplicated + len(overrides) - before_overrides,
                "source_bytes": source_bytes,
                "copied_count": len(files) - before_files,
                "deduplicated_count": len(deduplicated) - before_deduplicated,
                "override_count": len(overrides) - before_overrides,
            }
        )
    return {
        "content_sources": [dict(source) for source in selected],
        "content_direct_dlc_sources": direct_dlc_selected,
        "content_files": files,
        "content_overrides": overrides,
        "content_deduplicated": deduplicated,
        "content_source_bytes": source_bytes_total,
        "content_total_bytes": sum(int(record.get("size", 0) or 0) for record in destinations.values()),
        "content_source_summary": per_source,
        "content_destinations": destinations,
    }


def build_mod(
    catalog: Mapping[str, Any],
    selections: Mapping[str, Sequence[str]],
    output: Path | str,
    include_all: bool = False,
    allow_unsafe_shared: bool = False,
    active_packs: Mapping[str, str] | None = None,
    palette: bool = False,
    base_mod_sources: Sequence[Path | str] | Mapping[str, Path | str] | None = None,
    base_mods: Sequence[Any] | None = None,
    content_selections: Mapping[str, Any] | Sequence[str] | None = None,
    content_sources: Mapping[str, Any] | Sequence[Any] | None = None,
    include_mod_heroes: bool = True,
) -> dict[str, Any]:
    """Build a generated local Mod and atomically publish it at ``output``.

    The fixed baseline profile (or ``base_mods`` from config) is copied first
    whenever its source folders can be found under the detected game root.
    Optional content sources are copied after the baseline in stable order;
    selected hero/skeleton resources are copied last and therefore retain
    priority over broader content bundles.

    With ``active_packs`` configured, a complete skeleton profile is built by
    default.  ``palette=True`` explicitly selects the original E-Z remapping
    mode, which is useful when a user wants to keep using pure texture skins
    while an inactive profile remains in the configuration.
    """

    configured_packs = dict(active_packs or {})
    skipped_mod_heroes = sorted({hero for hero in configured_packs if not is_official_hero(hero)}, key=str.casefold) if not include_mod_heroes else []
    if not include_mod_heroes:
        configured_packs = {hero: value for hero, value in configured_packs.items() if is_official_hero(hero)}
        selections = {hero: value for hero, value in selections.items() if is_official_hero(hero)}
    requested_content_selections: Mapping[str, Any] | Sequence[str] | None = content_selections
    if requested_content_selections is None and content_sources is not None:
        if isinstance(content_sources, Mapping):
            requested_content_selections = content_sources
        else:
            ids: list[str] = []
            for item in content_sources:
                if isinstance(item, Mapping):
                    value = str(item.get("id", "")).strip()
                else:
                    value = str(item).strip()
                if value:
                    ids.append(value)
            requested_content_selections = ids
    catalog_game_root = str(catalog.get("game_root", "") or "").strip()
    base_resolution = resolve_base_mod_sources(
        _resolved(catalog_game_root) if catalog_game_root else None,
        base_mods,
        base_mod_sources,
    )
    skeleton_mode = bool(configured_packs) and not palette
    skipped_direct_dlc_heroes: list[str] = []
    if skeleton_mode:
        packs = selected_packs(catalog, configured_packs)
        for hero in list(packs):
            if str(hero).casefold() in DIRECT_DLC_HEROES:
                skipped_direct_dlc_heroes.append(str(hero))
                del packs[hero]
        grouped: dict[str, list[dict[str, Any]]] = {}
        unsafe_warnings: list[dict[str, Any]] = []
    else:
        if configured_packs and palette:
            # A user explicitly requested palette mode; validate the profile so
            # a typo cannot silently persist in an otherwise valid build.
            validate_active_packs(catalog, configured_packs)
        if include_all and configured_packs and not palette:
            raise SkinManagerError("活动骨骼包模式不能使用 --all；如需旧模式请加 --palette")
        packs = {}
        grouped = selected_skins(catalog, selections, include_all=include_all)
        if not include_mod_heroes:
            skipped_mod_heroes = sorted(set(skipped_mod_heroes) | {hero for hero in grouped if not is_official_hero(hero)}, key=str.casefold)
            grouped = {hero: skins for hero, skins in grouped.items() if is_official_hero(hero)}
        for hero in list(grouped):
            if str(hero).casefold() in DIRECT_DLC_HEROES:
                skipped_direct_dlc_heroes.append(str(hero))
                del grouped[hero]
        unsafe_warnings = _selected_shared_warnings(catalog, grouped)
        if unsafe_warnings and not allow_unsafe_shared:
            affected = sorted(
                {f"{warning.get('source_id')}:{warning.get('hero')}" for warning in unsafe_warnings}
            )
            raise SharedResourceError(
                "所选皮肤带有职业级共享 anim/fx/.art.darkest，不能只改槽位安全合并："
                + ", ".join(affected)
                + "。请改选纯贴图皮肤；--unsafe-shared 仅供排错，会跳过这些共享资源。"
            )
    target = _resolved(output)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = Path(tempfile.mkdtemp(prefix=f".{target.name}.tmp-", dir=target.parent))
    manifest_files: list[dict[str, Any]] = []
    skipped: list[dict[str, str]] = []
    mappings: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    external_resources: list[dict[str, Any]] = []
    deduplicated_resources: list[dict[str, Any]] = []
    content_info: dict[str, Any] = {
        "content_sources": [],
        "content_direct_dlc_sources": [],
        "content_files": [],
        "content_overrides": [],
        "content_deduplicated": [],
        "content_source_bytes": 0,
        "content_total_bytes": 0,
        "content_source_summary": [],
        "content_destinations": {},
    }
    base_info: dict[str, Any] = {
        "base_mods": list(base_resolution.get("ids", [])),
        "base_mod_sources": [],
        "base_mod_files": [],
        "base_mod_overrides": [],
        "base_mod_deduplicated": [],
        "base_mod_missing": list(base_resolution.get("missing", [])),
        "base_mod_skipped": [],
        "base_mod_total_bytes": 0,
        "base_mod_source_bytes": 0,
        "base_destinations": {},
    }
    try:
        base_info = _copy_base_mods(base_resolution, temporary, manifest_files, include_mod_heroes=include_mod_heroes)
        # Optional DLC content sits above the fixed baseline but below the
        # explicitly selected hero profile.  This keeps UI/monster/town packs
        # configurable without allowing a broad content bundle to replace the
        # user's active hero choice.
        content_info = _copy_content_sources(
            catalog,
            requested_content_selections,
            temporary,
            manifest_files,
            include_mod_heroes=include_mod_heroes,
        )
        (temporary / "heroes").mkdir(parents=True, exist_ok=True)
        if skeleton_mode:
            for hero in sorted(packs):
                pack = packs[hero]
                source_mod = _resolved(str(pack.get("source_mod", "")))
                source_hero = _resolved(str(pack.get("path", "")))
                if not source_hero.is_dir():
                    raise SkinManagerError(f"骨骼包英雄目录不存在: {source_hero}")
                try:
                    source_hero.relative_to(source_mod / "heroes")
                except ValueError as exc:
                    raise SkinManagerError(f"骨骼包英雄目录不在来源 heroes 下: {source_hero}") from exc
                hero_output = temporary / "heroes" / hero
                _copy_tree_filtered(
                    source_hero,
                    hero_output,
                    manifest_files,
                    skipped,
                    source_mod,
                    skip_shared_art=False,
                    skip_admin=True,
                    manifest_root=temporary,
                )
                mappings.append(
                    {
                        "hero": hero,
                        "pack_id": pack.get("id", configured_packs[hero]),
                        "source_id": pack.get("source_id", ""),
                        "source_mod": str(source_mod),
                        "source_hero": source_hero.relative_to(source_mod).as_posix(),
                        "original_slots": list(pack.get("original_slots", pack.get("slots", []))),
                        "target_hero": f"heroes/{hero}",
                    }
                )
            external_resources, deduplicated_resources = _copy_external_runtime(
                packs,
                temporary,
                manifest_files,
                skipped,
                base_destinations=content_info.get("content_destinations", base_info.get("base_destinations", {})),
                base_overrides=base_info.setdefault("base_mod_overrides", []),
                include_mod_heroes=include_mod_heroes,
            )
        else:
            for hero in sorted(grouped):
                remapped = remap_skin_letters(grouped[hero])
                hero_output = temporary / "heroes" / hero
                for skin in remapped:
                    source_skin = _resolved(str(skin["path"]))
                    source_mod = _resolved(str(skin["source_mod"]))
                    destination = hero_output / f"{hero}_{skin['target_letter']}"
                    _copy_tree_filtered(source_skin, destination, manifest_files, skipped, source_mod)
                    mappings.append(
                        {
                            "hero": hero,
                            "skin_id": skin["id"],
                            "source_id": skin.get("source_id", ""),
                            "source_mod": str(source_mod),
                            "source_skin": source_skin.relative_to(source_mod).as_posix(),
                            "source_letter": skin.get("letter", ""),
                            "target_letter": skin["target_letter"],
                            "target_skin": f"heroes/{hero}/{hero}_{skin['target_letter']}",
                        }
                    )
                    for warning in catalog.get("warnings", []):
                        if warning.get("source_id") == skin.get("source_id") and (
                            not warning.get("hero") or warning.get("hero") == hero
                        ):
                            warnings.append(dict(warning))
        manifest = {
            "schema_version": SCHEMA_VERSION,
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "selection_mode": "skeleton-profile" if skeleton_mode else ("all" if include_all else "config"),
            "include_mod_heroes": include_mod_heroes,
            "skipped_mod_heroes": skipped_mod_heroes,
            "active_packs": dict(configured_packs) if skeleton_mode else {},
            "skipped_direct_dlc_heroes": sorted(set(skipped_direct_dlc_heroes), key=str.casefold),
            "base_mods": list(base_info.get("base_mods", [])),
            "base_mod_sources": list(base_info.get("base_mod_sources", [])),
            "base_mod_files": list(base_info.get("base_mod_files", [])),
            "base_mod_overrides": list(base_info.get("base_mod_overrides", [])),
            "base_mod_deduplicated": list(base_info.get("base_mod_deduplicated", [])),
            "base_mod_missing": list(base_info.get("base_mod_missing", [])),
            "base_mod_skipped": list(base_info.get("base_mod_skipped", [])),
            "base_mod_total_bytes": int(base_info.get("base_mod_total_bytes", 0) or 0),
            "base_mod_source_bytes": int(base_info.get("base_mod_source_bytes", 0) or 0),
            "mappings": mappings,
            "files": manifest_files,
            "external_resources": external_resources,
            "deduplicated_external_resources": deduplicated_resources,
            "content_sources": list(content_info.get("content_sources", [])),
            "content_direct_dlc_sources": list(content_info.get("content_direct_dlc_sources", [])),
            "content_source_summary": list(content_info.get("content_source_summary", [])),
            "content_files": list(content_info.get("content_files", [])),
            "content_overrides": list(content_info.get("content_overrides", [])),
            "content_deduplicated": list(content_info.get("content_deduplicated", [])),
            "content_source_bytes": int(content_info.get("content_source_bytes", 0) or 0),
            "content_total_bytes": int(content_info.get("content_total_bytes", 0) or 0),
            "skipped_shared_resources": skipped,
            "warnings": sorted(warnings, key=lambda item: (item.get("path", ""), item.get("source_id", ""))),
            "notes": [
                "Disable the original skin mods in the in-game mod list after enabling this generated mod.",
                (
                    "A-D are reserved for vanilla skins; selected palette skins are remapped to E-Z."
                    if not skeleton_mode
                    else "Skeleton profile copies each selected heroes/<hero>/ tree verbatim; rebuild before launching to change it."
                ),
                (
                    "Hero-level anim/fx and .art.darkest shared resources are intentionally not copied."
                    if not skeleton_mode
                    else "Global runtime resources are deduplicated when equal. Differing files require a reviewed compatibility choice."
                ),
                "Selected generic DLC content is merged above baseline Mods and below active hero profiles; later content sources override differing files and equal files are deduplicated.",
                "Selections with shared resources are rejected unless --unsafe-shared is explicitly used."
                if not skeleton_mode
                else "A normal data Mod cannot switch different skeletons through colour_variation; activate one pack per hero and rebuild before launch.",
            ],
        }
        (temporary / "project.xml").write_text(_project_xml(), encoding="utf-8")
        _write_preview_icon(temporary / "preview_icon.png")
        write_json_atomic(temporary / "manifest.json", manifest)
        _replace_directory_atomically(temporary, target)
        temporary = Path()
        return manifest
    except Exception:
        if temporary and str(temporary) != "." and temporary.exists():
            shutil.rmtree(temporary, ignore_errors=True)
        raise


def _selection_assignments(catalog: Mapping[str, Any], pairs: Sequence[str], hero: str | None, skin_ids: Sequence[str]) -> tuple[str, list[str]]:
    if pairs:
        if hero is not None or skin_ids:
            raise SkinManagerError("select 不能同时使用 --set 与 --hero/--skin")
        parsed: list[tuple[str, list[str]]] = []
        for pair in pairs:
            if "=" not in pair:
                raise SkinManagerError(f"--set 格式应为 HERO=ID[,ID...]: {pair}")
            pair_hero, raw_ids = pair.split("=", 1)
            ids = [item for item in raw_ids.split(",") if item]
            if not pair_hero or not ids:
                raise SkinManagerError(f"--set 格式应为 HERO=ID[,ID...]: {pair}")
            parsed.append((pair_hero, ids))
        # The CLI currently writes one hero at a time; returning the first
        # keeps this helper simple while main() handles all pairs directly.
        return parsed[0]
    if hero is None:
        raise SkinManagerError("select 需要 HERO 和至少一个 skin ID")
    ids = list(skin_ids)
    if not ids:
        raise SkinManagerError("select 需要至少一个 skin ID（或使用 --clear）")
    return hero, ids


def _print_catalog(catalog: Mapping[str, Any], as_json: bool = False, hero: str | None = None) -> None:
    if as_json:
        print(json.dumps(catalog, ensure_ascii=False, indent=2, sort_keys=True))
        return
    print(f"来源 {len(catalog.get('sources', []))} 个，皮肤 {catalog.get('skin_count', 0)} 个")
    for source in catalog.get("sources", []):
        skins = [skin for skin in source.get("skins", []) if hero is None or skin.get("hero") == hero]
        if not skins:
            continue
        print(f"[{source.get('kind')}] {source.get('id')} — {source.get('name')}")
        for skin in skins:
            print(f"  {skin.get('hero')}: {skin.get('letter')}  {skin.get('id')}")
    for warning in catalog.get("warnings", []):
        if hero is not None and warning.get("hero") != hero:
            continue
        print(f"警告: {warning.get('path')} — {warning.get('reason')}", file=sys.stderr)


def _print_packs(catalog: Mapping[str, Any], as_json: bool = False, hero: str | None = None) -> None:
    packs = list(all_skeleton_packs(catalog).values())
    packs.sort(key=lambda pack: (str(pack.get("hero", "")).lower(), str(pack.get("id", ""))))
    if hero is not None:
        packs = [pack for pack in packs if pack.get("hero") == hero]
    if as_json:
        print(json.dumps({"packs": packs}, ensure_ascii=False, indent=2, sort_keys=True))
        return
    print(f"骨骼包 {len(packs)} 个")
    for pack in packs:
        slots = ",".join(str(slot) for slot in pack.get("original_slots", pack.get("slots", []))) or "-"
        warning_count = len(pack.get("warnings", pack.get("shared_resource_warnings", [])))
        print(
            f"[{pack.get('hero')}] {pack.get('id')} — 来源 {pack.get('source_id')} "
            f"槽位 {slots}，共享资源警告 {warning_count} 条"
        )
    for pack in packs:
        for warning in pack.get("warnings", pack.get("shared_resource_warnings", [])):
            print(f"警告: {warning.get('path')} — {warning.get('reason')}", file=sys.stderr)


def doctor(catalog: Mapping[str, Any] | None, config: Mapping[str, Any] | None, layout: Layout, output: Path | str | None = None) -> dict[str, Any]:
    errors: list[str] = []
    warnings: list[str] = []
    if not layout.workshop_root.exists():
        warnings.append(f"Workshop 目录不存在: {layout.workshop_root}")
    if not layout.mods_roots:
        warnings.append("未发现本地 mods 目录")
    if catalog is None:
        errors.append("catalog.json 不存在或无法读取；请先运行 scan")
    else:
        for source in catalog.get("sources", []):
            source_path = Path(str(source.get("path", "")))
            if not source_path.is_dir():
                warnings.append(f"catalog 来源目录不存在: {source_path}")
            for skin in source.get("skins", []):
                if not Path(str(skin.get("path", ""))).is_dir():
                    warnings.append(f"catalog 皮肤目录不存在: {skin.get('path')}")
    if config is not None and catalog is not None:
        try:
            validate_selections(catalog, config.get("selections", {}))
            validate_active_packs(catalog, config.get("active_packs", {}))
        except SkinManagerError as exc:
            errors.append(str(exc))
    if output is not None and _resolved(output).exists():
        generated = _resolved(output)
        if not (generated / "project.xml").is_file():
            warnings.append(f"输出目录缺少 project.xml: {generated}")
        if (generated / "modfiles.txt").exists():
            warnings.append(f"输出目录不应包含 modfiles.txt: {generated}")
    return {"ok": not errors, "errors": errors, "warnings": warnings}


def _add_common_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--game-root", type=Path, help="游戏根目录（默认当前目录）")
    parser.add_argument("--workshop-root", type=Path, help="覆盖 Workshop content/262060 路径")
    parser.add_argument("--mods-root", action="append", type=Path, help="覆盖本地 mods 路径；可重复")
    parser.add_argument("--catalog", type=Path, help="catalog.json 路径")
    parser.add_argument("--config", type=Path, help="config.json 路径")
    parser.add_argument("--output", type=Path, help="生成 Mod 目录")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Darkest Dungeon 1 皮肤选择与合并工具")
    _add_common_arguments(parser)
    subparsers = parser.add_subparsers(dest="command", required=True)

    scan = subparsers.add_parser("scan", help="扫描 Mod 并写 catalog.json")
    scan.add_argument("--json", action="store_true", help="同时以 JSON 输出")
    list_parser = subparsers.add_parser("list", help="列出 catalog 中的皮肤")
    list_parser.add_argument("--json", action="store_true")
    list_parser.add_argument("--hero", help="只列出指定英雄")

    packs_parser = subparsers.add_parser("packs", help="列出可用的完整英雄骨骼包")
    packs_parser.add_argument("--json", action="store_true")
    packs_parser.add_argument("--hero", help="只列出指定英雄")

    select = subparsers.add_parser("select", help="为一个英雄设置一个或多个皮肤 ID")
    select.add_argument("values", nargs="*", help="HERO SKIN_ID [SKIN_ID ...]")
    select.add_argument("--hero", help="英雄名（可代替第一个位置参数）")
    select.add_argument("--skin", action="append", default=[], help="皮肤 ID；可重复")
    select.add_argument("--set", action="append", default=[], metavar="HERO=ID[,ID...]", help="一次设置一个英雄")
    select.add_argument("--clear", action="store_true", help="清除该英雄的选择")

    activate = subparsers.add_parser("activate", help="为一个英雄设置活动骨骼包")
    activate.add_argument("hero", help="英雄名")
    activate.add_argument("pack_id", help="packs 命令列出的骨骼包 ID")

    deactivate = subparsers.add_parser("deactivate", help="停用一个英雄的活动骨骼包")
    deactivate.add_argument("hero", help="英雄名")

    build = subparsers.add_parser("build", help="按 config.json 构建本地 Mod")
    build.add_argument("--all", action="store_true", help="每个英雄选择 catalog 中全部皮肤")
    build.add_argument("--palette", action="store_true", help="明确使用旧的纯贴图 E-Z 调色板模式")
    build.add_argument(
        "--unsafe-shared",
        action="store_true",
        help="允许跳过职业共享 anim/fx 后构建（可能错位，仅供排错）",
    )

    doctor_parser = subparsers.add_parser("doctor", help="检查布局、catalog、config 和输出")
    doctor_parser.add_argument("--json", action="store_true")
    return parser


def _paths_from_args(args: argparse.Namespace) -> tuple[Layout, Path, Path, Path]:
    layout = detect_layout(args.game_root, args.workshop_root, args.mods_root[0] if args.mods_root and len(args.mods_root) == 1 else None)
    if args.mods_root and len(args.mods_root) > 1:
        layout = Layout(layout.game_root, layout.workshop_root, tuple(_resolved(path) for path in args.mods_root), _resolved(args.mods_root[0]))
    catalog_path = _resolved(args.catalog or default_catalog_path(layout.game_root))
    config_path = _resolved(args.config or default_config_path(layout.game_root))
    output_path = _resolved(args.output or default_output_path(layout))
    return layout, catalog_path, config_path, output_path


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        layout, catalog_path, config_path, output_path = _paths_from_args(args)
        if args.command == "scan":
            catalog = scan_and_write(layout, catalog_path)
            print(f"已扫描 {len(catalog['sources'])} 个 Mod、{catalog['skin_count']} 个皮肤")
            if args.json:
                print(json.dumps(catalog, ensure_ascii=False, indent=2, sort_keys=True))
            return 0
        if args.command == "list":
            catalog = load_catalog(catalog_path)
            _print_catalog(catalog, args.json, args.hero)
            return 0
        if args.command == "packs":
            catalog = load_catalog(catalog_path)
            _print_packs(catalog, args.json, args.hero)
            return 0
        if args.command == "select":
            catalog = load_catalog(catalog_path)
            config = load_config(config_path)
            selections = {str(hero): list(ids) for hero, ids in config.get("selections", {}).items()}
            active_packs = {str(hero): str(pack_id) for hero, pack_id in config.get("active_packs", {}).items()}
            if args.set:
                if args.hero or args.skin or args.values:
                    raise SkinManagerError("select 不能同时使用 --set 与位置参数/--hero/--skin")
                for pair in args.set:
                    if "=" not in pair:
                        raise SkinManagerError(f"--set 格式应为 HERO=ID[,ID...]: {pair}")
                    pair_hero, raw_ids = pair.split("=", 1)
                    ids = [item for item in raw_ids.split(",") if item]
                    if not pair_hero or not ids:
                        raise SkinManagerError(f"--set 格式应为 HERO=ID[,ID...]: {pair}")
                    selections[pair_hero] = ids
                validate_selections(catalog, selections)
                write_json_atomic(
                    config_path,
                    with_config_updates(config, selections=selections, active_packs=active_packs),
                )
                print(f"已保存 {len(args.set)} 个英雄的选择: {config_path}")
                return 0
            hero = args.hero
            ids = list(args.skin)
            if hero is None and args.values:
                hero, *positional_ids = args.values
                ids.extend(positional_ids)
            elif args.values:
                ids.extend(args.values)
            if hero is None:
                raise SkinManagerError("select 需要 HERO 和至少一个 skin ID")
            if args.clear:
                selections.pop(hero, None)
            else:
                if not ids:
                    raise SkinManagerError("select 需要至少一个 skin ID（或使用 --clear）")
                selections[hero] = ids
            validate_selections(catalog, selections)
            write_json_atomic(
                config_path,
                with_config_updates(config, selections=selections, active_packs=active_packs),
            )
            print(f"已保存 {hero} 的 {len(selections.get(hero, []))} 个皮肤选择: {config_path}")
            return 0
        if args.command == "activate":
            catalog = load_catalog(catalog_path)
            config = load_config(config_path)
            # Validate the one requested pair before mutating the existing
            # mapping, so a typo cannot damage a working configuration.
            validate_active_packs(catalog, {args.hero: args.pack_id})
            active_packs = {str(hero): str(pack_id) for hero, pack_id in config.get("active_packs", {}).items()}
            active_packs[args.hero] = args.pack_id
            validate_active_packs(catalog, active_packs)
            write_json_atomic(
                config_path,
                with_config_updates(config, active_packs=active_packs),
            )
            print(f"已激活 {args.hero} 的骨骼包 {args.pack_id}: {config_path}")
            return 0
        if args.command == "deactivate":
            config = load_config(config_path)
            active_packs = {str(hero): str(pack_id) for hero, pack_id in config.get("active_packs", {}).items()}
            removed = active_packs.pop(args.hero, None)
            write_json_atomic(
                config_path,
                with_config_updates(config, active_packs=active_packs),
            )
            if removed is None:
                print(f"{args.hero} 没有活动骨骼包，配置未改变: {config_path}")
            else:
                print(f"已停用 {args.hero} 的骨骼包 {removed}: {config_path}")
            return 0
        if args.command == "build":
            catalog = load_catalog(catalog_path)
            config = load_config(config_path)
            manifest = build_mod(
                catalog,
                config.get("selections", {}),
                output_path,
                include_all=args.all,
                allow_unsafe_shared=args.unsafe_shared,
                active_packs=config.get("active_packs", {}),
                palette=args.palette,
                base_mods=config.get("base_mods") if "base_mods" in config else None,
                content_selections=content_selection_map(config),
                include_mod_heroes=hero_presets.enabled(config),
            )
            if manifest.get("selection_mode") == "skeleton-profile":
                print(f"已构建骨骼包配置 {output_path}（{len(manifest['mappings'])} 个英雄）")
            else:
                print(f"已构建 {output_path}（{len(manifest['mappings'])} 个皮肤）")
            if manifest["warnings"] and manifest.get("selection_mode") != "skeleton-profile":
                print(f"警告 {len(manifest['warnings'])} 条：英雄级共享资源未复制，请查看 manifest.json", file=sys.stderr)
            return 0
        if args.command == "doctor":
            catalog = None
            config = None
            if catalog_path.exists():
                catalog = load_catalog(catalog_path)
            if config_path.exists():
                config = load_config(config_path)
            report = doctor(catalog, config, layout, output_path)
            if args.json:
                print(json.dumps(report, ensure_ascii=False, indent=2))
            else:
                for item in report["errors"]:
                    print(f"错误: {item}", file=sys.stderr)
                for item in report["warnings"]:
                    print(f"警告: {item}", file=sys.stderr)
                print("doctor: OK" if report["ok"] else "doctor: FAIL")
            return 0 if report["ok"] else 1
    except SkinManagerError as exc:
        print(f"错误: {exc}", file=sys.stderr)
        return 2
    except OSError as exc:
        print(f"文件操作错误: {exc}", file=sys.stderr)
        return 2
    return 1


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
