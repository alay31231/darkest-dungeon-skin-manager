"""Locate a Steam installation and check the tools used for inline playback."""
import os
import json
import re
import subprocess
from pathlib import Path

from . import python_worker
from .skin_manager import detect_layout, write_json_atomic

LOCATION = Path.home() / "Library/Application Support/DarkestDungeonSkinManager/location.json"
STEAM = Path.home() / "Library/Application Support/Steam"
if os.name == "nt":
    from . import windows
    STEAM = windows.steam_root()
    LOCATION = Path(os.environ.get("DD_SKIN_PROFILE") or
                    Path(os.environ["LOCALAPPDATA"]) / "DarkestDungeonSkinManager") / "location.json"


def game_present(root):
    data = detect_layout(root).dlc_root.parent
    return (data / "dlc").is_dir() and (data / "heroes").is_dir()


def find_game(parent, steam=STEAM, location=LOCATION):
    candidates = [parent]
    try:
        saved = json.loads(location.read_text(encoding="utf-8")).get("game_root")
        if isinstance(saved, str) and saved:
            candidates.append(Path(saved))
    except (OSError, ValueError, AttributeError):
        pass
    libraries = [steam]
    try:
        manifest = (steam / "steamapps/libraryfolders.vdf").read_text(encoding="utf-8-sig")
        libraries.extend(Path(p.replace("\\\\", "\\")) for p in re.findall(r'"path"\s+"([^"]+)"', manifest))
    except (OSError, ValueError):
        pass
    candidates.extend(p / "steamapps/common/DarkestDungeon" for p in libraries)
    return next((p.resolve() for p in candidates if game_present(p)), None)


def remember_game(root):
    write_json_atomic(LOCATION, {"game_root": str(root)})


def preview_checks(tool):
    probe = tool.parent / "preview_runtime.py"
    if probe.is_file():
        try:
            run = python_worker.run("preview-check", capture_output=True, timeout=25, check=True)
            return json.loads(run.stdout)
        except (OSError, ValueError, subprocess.SubprocessError):
            pass
    return [{"label": "动画预览检测组件", "ok": False,
             "detail": "请补齐管理器目录中的 tools/skin_adaptation 预览工具，再检测 Java、骨骼播放器和 FFmpeg。"}]
