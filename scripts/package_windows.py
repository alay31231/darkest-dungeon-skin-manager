"""Compile the playback classes and package the Windows desktop application."""

import argparse
import hashlib
from io import BytesIO
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from zipfile import ZIP_DEFLATED, ZipFile

from PIL import Image
from resvg_py import svg_to_bytes

ROOT = Path(__file__).resolve().parents[1]
TOOL = Path("skin_manager/tools/skin_adaptation")
APP = Path("skin_manager/app")
EXE = "地牢工坊"
PREFIX = "DarkestDungeonSkinManager-Windows"
JAR_SHA256 = "f7404c55abe45433d65de2418691ce3ccb290ccd668dddbb87e8a061c488e628"


def build(jar, output):
    if hashlib.sha256(jar.read_bytes()).hexdigest() != JAR_SHA256:
        raise ValueError("需要指定 Skeleton Viewer 2.1.27 原版 JAR")
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="dd-build-", dir=output.parent) as temp:
        base = Path(temp)
        source_tool = ROOT / TOOL
        tool = base / "playback"
        classes = tool / "java/classes"
        classes.mkdir(parents=True)
        for script in source_tool.glob("*.py"):
            shutil.copy2(script, tool / script.name)
        shutil.copy2(source_tool / "README.md", tool / "README.md")
        subprocess.run(["javac", "--release", "8", "-encoding", "UTF-8",
                        "-cp", str(jar.resolve()), "-d", str(classes),
                        *map(str, sorted((source_tool / "java").glob("*.java")))], check=True)

        icon = base / "app_icon.ico"
        svg = (ROOT / APP / "app_icon.svg").read_text(encoding="utf-8")
        with Image.open(BytesIO(bytes(svg_to_bytes(svg_string=svg, width=256, height=256)))) as image:
            image.save(icon, sizes=[(n, n) for n in (16, 24, 32, 48, 64, 128, 256)])
        dist = base / "dist"
        app_sources = base / "app"
        app_sources.mkdir()
        for script in (ROOT / APP).glob("*.py"):
            shutil.copy2(script, app_sources / script.name)
        subprocess.run([
            sys.executable, "-m", "PyInstaller", "--noconfirm", "--windowed", "--onedir",
            "--noupx", "--name", EXE, "--icon", str(icon), "--paths", str(ROOT),
            "--distpath", str(dist), "--workpath", str(base / "build"), "--specpath", str(base),
            "--collect-data", "webview", "--copy-metadata", "pywebview", "--copy-metadata", "pythonnet",
            "--hidden-import", "tkinter.filedialog", "--hidden-import", "tkinter.messagebox",
            "--hidden-import", "skin_manager.app.web_gui",
            "--add-data", f"{tool}:{TOOL.as_posix()}",
            "--add-data", f"{ROOT / APP / 'web'}:{(APP / 'web').as_posix()}",
            "--add-data", f"{app_sources}:{APP.as_posix()}",
            "--add-data", f"{icon}:{APP.as_posix()}",
            str(ROOT / "scripts/windows_desktop.py"),
        ], cwd=ROOT, check=True)
        package = dist / EXE
        for name in ("Start-Windows.cmd", "WINDOWS.md", "LICENSE"):
            shutil.copy2(ROOT / name, package)
        shutil.copy2(ROOT / "docs/THIRD_PARTY.md", package / "THIRD_PARTY.md")
        shutil.copy2(Path(sys.base_prefix) / "LICENSE.txt", package / "PYTHON-LICENSE.txt")
        staged = base / "desktop.zip"
        with ZipFile(staged, "w", compression=ZIP_DEFLATED) as archive:
            for item in sorted(package.rglob("*")):
                if item.is_file():
                    archive.write(item, f"{PREFIX}/{item.relative_to(package).as_posix()}")
        staged.replace(output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("jar", type=Path)
    parser.add_argument("--output", type=Path, default=ROOT / "dist" / f"{PREFIX}.zip")
    args = parser.parse_args()
    build(args.jar.resolve(), args.output.resolve())
