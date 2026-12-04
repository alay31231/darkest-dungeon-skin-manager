"""Run helpers with the installed interpreter or the packaged desktop executable."""

import os
from pathlib import Path
import runpy
import subprocess
import sys

PACKAGE = Path(__file__).resolve().parent.parent
TOOLS = PACKAGE / "tools" / "skin_adaptation"
HELPERS = {
    "folders": Path(__file__).with_name("windows.py"),
    "preview-check": TOOLS / "preview_runtime.py",
    "inline-clip": TOOLS / "inline_clip.py",
}


def command(helper, *arguments):
    if getattr(sys, "frozen", False):
        return [sys.executable, "--helper", helper, *arguments]
    return [sys.executable, "-X", "utf8", "-B", str(HELPERS[helper]), *arguments]


def run(helper, *arguments, **options):
    if os.name == "nt":
        options.setdefault("creationflags", subprocess.CREATE_NO_WINDOW)
    return subprocess.run(command(helper, *arguments), **options)


def dispatch(helper, arguments):
    """Attach redirected handles suppressed by the windowed Python bootloader."""
    import ctypes
    from ctypes import wintypes
    import io
    import msvcrt

    get_handle = ctypes.windll.kernel32.GetStdHandle
    get_handle.argtypes = [wintypes.DWORD]
    get_handle.restype = wintypes.HANDLE
    for name, number in (("stdout", -11), ("stderr", -12)):
        stream = getattr(sys, name)
        if stream is not None:
            stream.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)
            continue
        handle = get_handle(number)
        if handle not in (None, ctypes.c_void_p(-1).value):
            fd = msvcrt.open_osfhandle(handle, os.O_BINARY)
            setattr(sys, name, io.open(fd, "w", encoding="utf-8", errors="replace", buffering=1))

    path = HELPERS[helper]
    sys.path.insert(0, str(path.parent))
    sys.argv = [str(path), *arguments]
    runpy.run_path(str(path), run_name="__main__")
