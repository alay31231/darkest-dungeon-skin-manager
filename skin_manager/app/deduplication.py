"""Recognize complete equal runtime trees while retaining every source ID."""

from __future__ import annotations

from collections import defaultdict
from pathlib import Path
from typing import Any, Mapping

from . import skin_manager as core
from .deployment import _same_bytes


def duplicate_groups(catalog: Mapping[str, Any]) -> list[list[str]]:
    candidates: dict[tuple[Any, ...], list[tuple[str, dict[str, Path]]]] = defaultdict(list)
    for source in [*catalog.get("sources", []), *catalog.get("content_sources", [])]:
        root = Path(source["path"])
        if not root.is_dir() or root.is_symlink():
            continue
        try:
            core._assert_no_symlinks(root)
        except core.SkinManagerError:
            continue
        is_content = source.get("kind") == "content"
        if is_content:
            files = {relative.as_posix(): path for path, relative in core._content_runtime_files(root)}
        else:
            # Include all hero trees and all external roots copied by profiles.
            files = {relative: path for path, relative in core._runtime_files(root)}
            heroes = root / "heroes"
            if heroes.is_dir():
                files.update({path.relative_to(root).as_posix(): path for path in heroes.rglob("*")
                              if path.is_file() and core._skip_reason(path.relative_to(root),
                                  skip_shared_art=False, skip_admin=False) is None})
        if not files:
            continue
        try:
            metadata = core._content_variant_metadata(root, strict=True) if is_content else {}
        except core.SkinManagerError:
            continue
        semantics = (is_content, tuple(sorted(metadata.items())))
        inventory = tuple(sorted((name, path.stat().st_size) for name, path in files.items()))
        candidates[(semantics, inventory)].append((source["id"], files))
    groups: list[list[str]] = []
    for items in candidates.values():
        partitions: list[list[tuple[str, dict[str, Path]]]] = []
        for source_id, files in items:
            for partition in partitions:
                reference = partition[0][1]
                if all(_same_bytes(path, reference[name]) for name, path in files.items()):
                    partition.append((source_id, files))
                    break
            else:
                partitions.append([(source_id, files)])
        groups.extend([[source_id for source_id, _ in part] for part in partitions if len(part) > 1])
    return groups


def duplicate_aliases(groups: list[list[str]], config: Mapping[str, Any]) -> dict[str, str]:
    referenced = {str(value).rsplit(":", 1)[0] for value in config.get("active_packs", {}).values()}
    referenced.update(str(value).rsplit(":", 2)[0] for values in config.get("selections", {}).values() for value in values)
    referenced.update(key for key, selected in core.content_selection_map(config).items() if selected)
    aliases: dict[str, str] = {}
    for group in groups:
        canonical = min(group, key=lambda value: (value not in referenced, not value.startswith(("library:", "content:")), value))
        aliases.update({value: canonical for value in group if value != canonical and value not in referenced})
    return aliases
