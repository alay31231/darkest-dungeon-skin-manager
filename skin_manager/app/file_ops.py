"""Copy build assets with independent storage and portable copy2 semantics."""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import sys
from contextlib import contextmanager
from contextvars import ContextVar


def is_link(path):
    return path.is_symlink() or (os.name == "nt" and os.path.isjunction(path))


def _native_clone():
    if sys.platform != "darwin":
        return None
    try:
        import ctypes
        clone = ctypes.CDLL(None, use_errno=True).clonefile
        clone.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_int]
        clone.restype = ctypes.c_int
        return clone
    except (AttributeError, OSError):
        return None


_clonefile = _native_clone()
_cloning_allowed = ContextVar("cloning_allowed", default=True)


@contextmanager
def regular_build_copies():
    """Use ordinary copies for this build, without changing other threads."""
    saved = _cloning_allowed.set(False)
    try:
        yield
    finally:
        _cloning_allowed.reset(saved)


def copy_build_file(source, destination, *, follow_symlinks=True):
    """Clone new files on APFS; overwrite/fallback paths keep shutil.copy2.

    clonefile uses copy-on-write with a separate inode, never a hard link.
    Editing or rolling back either tree therefore cannot change its source.
    This helper is only for disposable build outputs, not stable backups.
    """
    source_path, destination_path = Path(source), Path(destination)
    if (_clonefile is not None and _cloning_allowed.get() and not source_path.is_symlink()
            and not destination_path.is_symlink() and not destination_path.exists()):
        if _clonefile(os.fsencode(source_path), os.fsencode(destination_path), 0) == 0:
            shutil.copystat(source_path, destination_path, follow_symlinks=follow_symlinks)
            return str(destination_path)
    return shutil.copy2(source, destination, follow_symlinks=follow_symlinks)
