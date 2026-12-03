"""Windows integration for the local manager. Imported on Windows only."""
import csv
import ctypes
from ctypes import wintypes
from dataclasses import dataclass
import json
import msvcrt
import os
from pathlib import Path
import subprocess
import sys
import winreg


def steam_root():
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as key:
            return Path(winreg.QueryValueEx(key, "SteamPath")[0])
    except OSError:
        return Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Steam"


def game_running():
    # Parse CSV even on localized systems. The image names are all ASCII.
    result = subprocess.run(
        [str(Path(os.environ["SystemRoot"]) / "System32/tasklist.exe"), "/FO", "CSV", "/NH"],
        capture_output=True, timeout=10, check=True, creationflags=subprocess.CREATE_NO_WINDOW,
    )
    names = {"darkest.exe", "darkest nosteam.exe", "darkest_nosteam.exe"}
    return any(row and row[0].casefold() in names for row in
               csv.reader(result.stdout.decode("oem", errors="replace").splitlines()))


def folders(prompt, multiple, *, english=False):
    if english:
        prompt = "Choose mod folders" if multiple else "Choose a folder"
    # Run Tk's event loop on the main thread of its own short-lived process.
    result = subprocess.run(
        [sys.executable, "-X", "utf8", "-B", __file__, prompt, "many" if multiple else "one", "en" if english else "zh"],
        capture_output=True, encoding="utf-8", check=True,
    )
    return [Path(item) for item in json.loads(result.stdout)]


@dataclass(frozen=True)
class FileStamp:
    st_size: int
    st_mtime_ns: int
    st_ctime_ns: int
    st_ino: int


class FileBasicInfo(ctypes.Structure):
    _fields_ = [("creation", ctypes.c_longlong), ("access", ctypes.c_longlong),
                ("write", ctypes.c_longlong), ("change", ctypes.c_longlong),
                ("attributes", wintypes.DWORD)]


_file_info = ctypes.WinDLL("kernel32", use_last_error=True).GetFileInformationByHandleEx
_file_info.argtypes = (wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD)
_file_info.restype = wintypes.BOOL


def file_stamp(path):
    # DirEntry can omit the file ID; Python's Windows ctime is creation time.
    with path.open("rb") as stream:
        info = FileBasicInfo()
        handle = msvcrt.get_osfhandle(stream.fileno())
        if not _file_info(handle, 0, ctypes.byref(info), ctypes.sizeof(info)):
            raise ctypes.WinError(ctypes.get_last_error())
        status = os.fstat(stream.fileno())
    return FileStamp(status.st_size, status.st_mtime_ns, info.change * 100, status.st_ino)


if __name__ == "__main__":
    import tkinter as tk
    from tkinter import filedialog, messagebox

    window = tk.Tk()
    window.withdraw()
    window.attributes("-topmost", True)
    selected = []
    while True:
        item = filedialog.askdirectory(parent=window, title=sys.argv[1], mustexist=True)
        if not item:
            break
        selected.append(item)
        if sys.argv[2] != "many" or len(selected) >= 100 or not messagebox.askyesno(
            "Add mods" if sys.argv[3] == "en" else "添加 Mod",
            "Add another folder?" if sys.argv[3] == "en" else "已选好这个文件夹。还要添加另一个吗？", parent=window
        ):
            break
    window.destroy()
    print(json.dumps(selected))
