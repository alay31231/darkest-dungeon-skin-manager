"""Prepare scoped differences, then publish a recoverable multi-target install."""

from __future__ import annotations

import hashlib
import errno
import os

if os.name == "nt":
    import msvcrt
    from . import windows
else:
    import fcntl
import shutil
import stat as stat_module
import time
import uuid
from datetime import datetime, timezone
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from . import skin_manager as core
from .file_ops import is_link, regular_build_copies


def _same_bytes(left: Path, right: Path) -> bool:
    if left.stat().st_size != right.stat().st_size:
        return False
    with left.open("rb") as first, right.open("rb") as second:
        while True:
            chunk = first.read(1024 * 1024)
            if chunk != second.read(1024 * 1024):
                return False
            if not chunk:
                return True


TREE_STAMP_VERSION = 2


def _tree_state(root: Path) -> dict[str, tuple[Path, os.stat_result]]:
    """Validate boundaries and collect file stats in one directory traversal."""
    try:
        root_stat = root.lstat()
    except FileNotFoundError:
        return {}
    if is_link(root):
        raise core.SkinManagerError(f"操作目录包含符号链接，请检查 {root}")
    if not stat_module.S_ISDIR(root_stat.st_mode):
        raise core.SkinManagerError(f"操作目标需要是文件夹，请检查 {root}")
    found = {}
    pending = [(root, "")]
    while pending:
        directory, prefix = pending.pop()
        with os.scandir(directory) as entries:
            for entry in entries:
                status = entry.stat(follow_symlinks=False)
                relative = prefix + entry.name
                path = directory / entry.name
                # Reject symlinks even when named like ignored Finder metadata.
                if stat_module.S_ISLNK(status.st_mode) or (os.name == "nt" and os.path.isjunction(path)):
                    raise core.SkinManagerError(f"操作目录包含符号链接，请检查 {path}")
                if stat_module.S_ISDIR(status.st_mode):
                    pending.append((path, relative + "/"))
                elif stat_module.S_ISREG(status.st_mode):
                    if entry.name == ".DS_Store" or entry.name.startswith("._"):
                        continue
                    found[relative] = (path, windows.file_stamp(path) if os.name == "nt" else status)
    return dict(sorted(found.items()))


def _tree_files(root: Path) -> dict[str, Path]:
    return {name: item[0] for name, item in _tree_state(root).items()}


def _compare_states(before, after) -> dict[str, Any]:
    added = sorted(after.keys() - before.keys())
    removed = sorted(before.keys() - after.keys())
    changed = sorted(name for name in before.keys() & after.keys()
                     if before[name][1].st_size != after[name][1].st_size
                     or not _same_bytes(before[name][0], after[name][0]))
    return {"added": added, "changed": changed, "removed": removed,
            "unchanged": len(before) - len(removed) - len(changed)}


def compare_trees(current: Path, desired: Path) -> dict[str, Any]:
    """Compare only the approved target, byte-for-byte without a hash pass."""
    return _compare_states(_tree_state(current), _tree_state(desired))


def _state_stamp(exists: bool, files) -> str:
    digest = hashlib.sha256()
    digest.update(str(exists).encode())
    for name, (_, status) in files.items():
        digest.update(repr((name, status.st_size, status.st_mtime_ns,
                            status.st_ctime_ns, status.st_ino)).encode())
    return digest.hexdigest()


def _tree_stamp(root: Path) -> str:
    """Detect changes since preview without hashing game assets."""
    return _state_stamp(root.exists(), _tree_state(root))


class _TreeChanged(core.SkinManagerError):
    """Keep bounded file evidence before failed staging is cleaned up."""

    def __init__(self, label, side, before, after):
        fields = ("st_size", "st_mtime_ns", "st_ctime_ns", "st_ino")
        changes = []
        for name in sorted(before.keys() | after.keys()):
            old, new = before.get(name), after.get(name)
            if old is None or new is None:
                changes.append({"file": name, "change": "added" if old is None else "removed"})
            else:
                attributes = {field: {"before": getattr(old[1], field), "after": getattr(new[1], field)}
                              for field in fields if getattr(old[1], field) != getattr(new[1], field)}
                if attributes:
                    changes.append({"file": name, "change": "stat", "attributes": attributes})
        self.side = side
        self.details = {"label": label, "side": side, "changed_file_count": len(changes),
                        "files": changes[:25]}
        names = "、".join(change["file"] for change in changes[:3]) or "目录状态"
        prefix = "比对期间待应用文件发生变化" if side == "prepared" else "比对期间游戏文件发生变化"
        action = "请重新比对" if side == "prepared" else "请退出游戏后重新比对"
        super().__init__(f"{prefix}（{label}：{names}），{action}")


def _input_stamp(root: Path) -> str:
    digest = hashlib.sha256()
    for path in (core.default_config_path(root), core.default_catalog_path(root)):
        if path == core.default_config_path(root) and not path.exists():
            digest.update(b"<no config>")
        else:
            digest.update(path.read_bytes())
    baseline = core._official_default_dlc_root(root)
    if baseline is not None:
        digest.update((baseline / "baseline.json").read_bytes())
    return digest.hexdigest()


def _operations_root(root: Path) -> Path:
    manager = root / "skin_manager"
    operations = manager / "operations"
    if is_link(manager) or is_link(operations):
        raise core.SkinManagerError("管理器或操作记录目录包含符号链接，请检查目录")
    operations.mkdir(parents=True, exist_ok=True)
    return operations


def _targets(layout: core.Layout) -> dict[str, Path]:
    targets = {hero: core._direct_hero_target(layout, hero) for hero in core.DIRECT_DLC_HERO_TARGETS}
    targets.update({relative: core._direct_content_target(layout, relative) for relative in sorted(core.DIRECT_DLC_TARGETS)})
    steam_dlc = layout.game_root / "_osx/Darkest.app/Contents/Resources/data/dlc"
    output_root = layout.dlc_root if steam_dlc.is_dir() else layout.mods_root
    targets["generated"] = output_root / "skin_manager_generated"
    for target in targets.values():
        if is_link(target):
            raise core.SkinManagerError(f"操作目标包含符号链接，请检查 {target}")
    return targets


def _journal_path(root: Path, operation_id: str) -> Path:
    try:
        valid = uuid.UUID(hex=operation_id).hex == operation_id
    except (ValueError, AttributeError):
        valid = False
    if not valid:
        raise core.SkinManagerError("操作记录编号无效，请重新比对")
    directory = _operations_root(root) / operation_id
    if is_link(directory):
        raise core.SkinManagerError("操作记录包含符号链接，请检查目录")
    for name in ("prepared", "previous", "failed"):
        if is_link(directory / name):
            raise core.SkinManagerError("操作临时目录包含符号链接，请检查目录")
    journal = directory / "journal.json"
    if is_link(journal):
        raise core.SkinManagerError("操作记录包含符号链接，请检查目录")
    return journal


@contextmanager
def _exclusive(root: Path):
    lock = _operations_root(root) / ".lock"
    if is_link(lock):
        raise core.SkinManagerError("操作锁文件包含符号链接")
    with lock.open("a") as handle:
        try:
            if os.name == "nt":
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            if error.errno not in (errno.EAGAIN, errno.EACCES, errno.EDEADLK):
                raise
            raise core.SkinManagerError("另一个管理器正在应用文件，请稍后再试") from error
        try:
            yield
        finally:
            if os.name == "nt":
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def pending_operations(root: Path) -> list[str]:
    operations = _operations_root(root)
    return [p.parent.name for p in sorted(operations.glob("*/journal.json"))
            if core.load_json(p).get("status") in {"applying", "recovery_required"}]


def prepare(root: Path) -> dict[str, Any]:
    with _exclusive(root):
        for path in _operations_root(root).glob("*/journal.json"):
            if core.load_json(path).get("status") == "prepared":
                _discard(root, path.parent.name)
        try:
            return _prepare(root)
        except _TreeChanged as error:
            if error.side != "prepared":
                raise
        # Rebuild from the sources with ordinary copies. On macOS this avoids
        # repeating ctime changes seen after an APFS-cloned build.
        with regular_build_copies():
            journal = _prepare(root)
        journal["prepare_rebuilt_once"] = True
        core.write_json_atomic(_journal_path(root, journal["id"]), journal)
        return journal


def _prepare(root: Path) -> dict[str, Any]:
    """Build desired trees beside journals while leaving all live targets intact."""
    started = time.perf_counter()
    root = root.resolve()
    if pending_operations(root):
        raise core.SkinManagerError("上次应用中断，请先点击“恢复中断操作”")
    layout = core.detect_layout(root)
    targets = _targets(layout)
    config = core.load_config(core.default_config_path(root))
    catalog = core.load_catalog(core.default_catalog_path(root))
    inputs = _input_stamp(root)
    active = config.get("active_packs", {})
    core.validate_active_packs(catalog, active)
    packs = core.all_skeleton_packs(catalog)
    content = core.selected_content_sources(catalog, core.content_selection_map(config))
    selected_direct: dict[str, dict[str, Any]] = {}
    for source in content:
        relative = str(source.get("direct_dlc_target", ""))
        if relative:
            if relative in selected_direct:
                raise core.SkinManagerError("同一官方怪物目录选中了多个版本，请重新选择")
            selected_direct[relative] = source

    operation_id = uuid.uuid4().hex
    journal_path = _journal_path(root, operation_id)
    journal_path.parent.mkdir()
    stage = journal_path.parent / "prepared"
    stage.mkdir()
    entries: list[dict[str, Any]] = []
    try:
        for key, target in targets.items():
            entry_started = time.perf_counter()
            destination = stage / str(len(entries))
            source_path = None
            baseline = None
            source_id = ""
            if key == "generated":
                core.build_mod(catalog, config.get("selections", {}), destination,
                               active_packs=active,
                               base_mods=config.get("base_mods") if "base_mods" in config else None,
                               content_selections=core.content_selection_map(config),
                               include_mod_heroes=core.hero_presets.enabled(config))
                label = "生成 Mod"
            elif key in core.DIRECT_DLC_HERO_TARGETS:
                pack_id = active.get(key)
                baseline = core._direct_hero_original_backup(root, key)
                if pack_id:
                    source_path = core._validate_direct_hero_pack_source(packs[pack_id], layout, key)
                    source_id = str(pack_id)
                label = key
            else:
                baseline = core._direct_content_original_backup(root, key)
                selected = selected_direct.get(key)
                if selected:
                    _, _, _, _, candidate = core._validate_content_source(selected["id"], root)
                    metadata = core._content_variant_metadata(candidate, strict=True)
                    if metadata.get("direct_dlc_target") != key:
                        raise core.SkinManagerError("内容包目标已变化，请重新扫描")
                    source_path = candidate / "monsters"
                    source_id = selected["id"]
                label = "庭院怪物" if key.startswith("580100") else "农庄怪物"
            if baseline is not None:
                if not baseline.is_dir():
                    if source_path is not None:
                        raise core.SkinManagerError(f"缺少 {label} 的原版备份，请先准备可信原版备份")
                    continue
                if not target.is_dir():
                    if source_path is not None:
                        raise core.SkinManagerError(f"缺少 {label} 官方 DLC 安装资源，请检查游戏安装")
                    continue
                core._copy_directory_snapshot(baseline, destination)
                if source_path is not None:
                    core._copy_direct_dlc_tree(source_path, destination)
            build_seconds = time.perf_counter() - entry_started
            before = _tree_state(target)
            desired = _tree_state(destination)
            before_stamp = _state_stamp(target.exists(), before)
            prepared_stamp = _state_stamp(True, desired)
            differences = _compare_states(before, desired)
            current = _tree_state(target)
            if _state_stamp(target.exists(), current) != before_stamp:
                raise _TreeChanged(label, "target", before, current)
            current = _tree_state(destination)
            if _state_stamp(destination.exists(), current) != prepared_stamp:
                raise _TreeChanged(label, "prepared", desired, current)
            entries.append({"key": key, "label": label, "source_id": source_id,
                            "target": str(target), "prepared": destination.name,
                            "target_existed": target.exists(), "before_stamp": before_stamp,
                            "prepared_stamp": prepared_stamp, "differences": differences,
                            "timings": {"build_seconds": round(build_seconds, 3),
                                        "compare_seconds": round(time.perf_counter() - entry_started - build_seconds, 3)},
                            "action": "应用所选 Mod" if key == "generated" or source_path else "恢复原版"})
        if _input_stamp(root) != inputs:
            raise core.SkinManagerError("选择或来源在比对期间发生变化，请重新比对")
        journal = {"id": operation_id, "created_at": datetime.now(timezone.utc).isoformat(),
                   "status": "prepared", "inputs": inputs, "entries": entries,
                   "tree_stamp_version": TREE_STAMP_VERSION,
                   "prepare_seconds": round(time.perf_counter() - started, 3),
                   "official_dlc_baseline": str(core._official_default_dlc_root(root) or "")}
        core.write_json_atomic(journal_path, journal)
        return journal
    except Exception as error:
        # Preserve the real preparation failure. Finder can recreate metadata
        # during rmtree, so deleting the whole operation must not mask it.
        failed = {"id": operation_id, "created_at": datetime.now(timezone.utc).isoformat(),
                  "status": "prepare_failed", "entries": entries, "error": str(error)}
        if isinstance(error, _TreeChanged):
            failed["failure_details"] = error.details
        try:
            core.write_json_atomic(journal_path, failed)
        except OSError:
            # Retain staging if its failure record cannot be persisted.
            # Preparation has not renamed or changed a live target.
            pass
        else:
            _record_cleanup(journal_path, failed)
        raise


def discard(root: Path, operation_id: str) -> None:
    with _exclusive(root):
        _discard(root, operation_id)


def _discard(root: Path, operation_id: str) -> None:
    path = _journal_path(root, operation_id)
    if not path.exists():
        return
    journal = core.load_json(path)
    if journal["status"] in {"prepared", "discarded"}:
        # Persist cancellation before cleanup, retaining the audit record.
        # A partially removed staging tree must never stay marked prepared.
        journal["status"] = "discarded"
        journal.setdefault("discarded_at", datetime.now(timezone.utc).isoformat())
        core.write_json_atomic(path, journal)
        _record_cleanup(path, journal)


def _validated_entries(root: Path, journal: dict[str, Any]) -> list[tuple[dict[str, Any], Path]]:
    targets = _targets(core.detect_layout(root))
    result = []
    seen: set[str] = set()
    for entry in journal["entries"]:
        key = entry["key"]
        if key in seen or key not in targets or str(targets[key]) != entry["target"]:
            raise core.SkinManagerError("操作记录中的目标无效，请检查操作记录")
        seen.add(key)
        if entry["prepared"] != str(len(result)):
            raise core.SkinManagerError("操作记录中的临时目录无效")
        result.append((entry, targets[key]))
    return result


def recover(root: Path, operation_id: str) -> dict[str, Any]:
    with _exclusive(root):
        return _recover(root, operation_id)


def _recover(root: Path, operation_id: str) -> dict[str, Any]:
    """Restore renamed live trees, including after interruption between renames."""
    path = _journal_path(root, operation_id)
    journal = core.load_json(path)
    if journal["status"] not in {"applying", "recovery_required"}:
        raise core.SkinManagerError("此操作无需恢复")
    entries = _validated_entries(root, journal)
    try:
        for entry, target in reversed(entries):
            old = path.parent / "previous" / entry["prepared"]
            ready = path.parent / "prepared" / entry["prepared"]
            if is_link(old) or is_link(ready):
                raise core.SkinManagerError("临时回滚目录包含符号链接")
            if old.exists():
                if target.exists():
                    # Move the failed replacement aside until recovery finishes.
                    failed = path.parent / "failed" / entry["prepared"]
                    failed.parent.mkdir(exist_ok=True)
                    os.replace(target, failed)
                os.replace(old, target)
            elif not entry["target_existed"] and not ready.exists() and target.exists():
                ready.parent.mkdir(exist_ok=True)
                os.replace(target, ready)
        journal["status"] = "rolled_back"
        core.write_json_atomic(path, journal)
    except Exception:
        journal["status"] = "recovery_required"
        core.write_json_atomic(path, journal)
        raise
    _record_cleanup(path, journal)
    return journal


def _cleanup_working_trees(directory: Path) -> list[str]:
    """Best-effort cleanup of named transaction trees; never remove journals.

    Finder may write .DS_Store between directory listing and final rmdir.
    Retry that race a bounded number of times, then retain the leftovers.
    Cleanup failure cannot turn a committed/rolled-back operation into an
    apparent application failure or make a discarded preview reusable.
    """
    pending = []
    for name in ("prepared", "previous", "failed"):
        candidate = directory / name
        for attempt in range(3):
            if is_link(candidate):
                pending.append(name)
                break
            if not candidate.exists():
                break
            if not candidate.is_dir():
                pending.append(name)
                break
            try:
                shutil.rmtree(candidate)
            except FileNotFoundError:
                # A descendant may have disappeared, rather than the root.
                continue
            except OSError as error:
                if error.errno in {errno.ENOTEMPTY, errno.EEXIST} and attempt < 2:
                    time.sleep(0.01 * (attempt + 1))
                    continue
                pending.append(name)
                break
        else:
            if candidate.exists() or is_link(candidate):
                pending.append(name)
    return pending


def _record_cleanup(path: Path, journal: dict[str, Any]) -> None:
    try:
        journal["cleanup_pending"] = _cleanup_working_trees(path.parent)
    except OSError:
        journal["cleanup_pending"] = ["prepared", "previous", "failed"]
    try:
        core.write_json_atomic(path, journal)
    except OSError:
        # The terminal state was already committed before entering cleanup.
        # Keep the in-memory result truthful if recording housekeeping fails.
        pass


def apply(root: Path, operation_id: str) -> dict[str, Any]:
    with _exclusive(root):
        return _apply(root, operation_id)


def _apply(root: Path, operation_id: str) -> dict[str, Any]:
    """Publish reviewed trees with rename-based rollback and a durable journal."""
    path = _journal_path(root, operation_id)
    journal = core.load_json(path)
    if journal["status"] != "prepared":
        raise core.SkinManagerError("此比对已处理，请重新比对")
    if journal.get("tree_stamp_version") != TREE_STAMP_VERSION:
        raise core.SkinManagerError("比对方式已更新，请重新比对后再应用")
    if pending_operations(root):
        raise core.SkinManagerError("有中断的应用操作，请先恢复")
    if _input_stamp(root) != journal["inputs"]:
        raise core.SkinManagerError("当前选择或恢复文件已变化，请重新比对")
    entries = _validated_entries(root, journal)
    for entry, target in entries:
        ready = path.parent / "prepared" / entry["prepared"]
        if not ready.is_dir() or _tree_stamp(ready) != entry["prepared_stamp"]:
            raise core.SkinManagerError(f"待应用文件已变化（{entry['label']}），请重新比对")
        if _tree_stamp(target) != entry["before_stamp"]:
            raise core.SkinManagerError("游戏文件已变化，请重新比对")
        if entry["key"] == "generated" and not target.parent.exists():
            target.parent.mkdir()
        if target.parent.stat().st_dev != path.parent.stat().st_dev:
            raise core.SkinManagerError("操作记录与游戏资源需要位于同一磁盘")
    previous = path.parent / "previous"
    previous.mkdir()
    journal["status"] = "applying"
    core.write_json_atomic(path, journal)
    try:
        for entry, target in entries:
            changes = entry["differences"]
            if not any(changes[key] for key in ("added", "changed", "removed")):
                continue
            ready = path.parent / "prepared" / entry["prepared"]
            if target.exists():
                os.replace(target, previous / entry["prepared"])
            os.replace(ready, target)
        journal["status"] = "applied"
        journal["completed_at"] = datetime.now(timezone.utc).isoformat()
        core.write_json_atomic(path, journal)
    except Exception:
        _recover(root, operation_id)
        raise
    _record_cleanup(path, journal)
    return journal
