"""Build the Windows playtest ZIP from tracked runtime files at HEAD."""
import argparse
import hashlib
import io
import subprocess
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOOL = "skin_manager/tools/skin_adaptation/"
PREFIX = "DarkestDungeonSkinManager-Windows/"
JAR_SHA256 = "f7404c55abe45433d65de2418691ce3ccb290ccd668dddbb87e8a061c488e628"


def included(name):
    return (name in {"Start-Windows.cmd", "WINDOWS.md", "LICENSE", "docs/THIRD_PARTY.md",
                     "skin_manager/__init__.py"} or name.startswith("skin_manager/app/")
            or name.startswith(TOOL) and name.endswith((".py", ".java", "README.md")))


def build(jar, output):
    if hashlib.sha256(jar.read_bytes()).hexdigest() != JAR_SHA256:
        raise ValueError("需要指定 Skeleton Viewer 2.1.27 原版 JAR")
    data = subprocess.check_output(["git", "archive", "--format=zip", "HEAD"], cwd=ROOT)
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as temp, zipfile.ZipFile(io.BytesIO(data)) as source:
        base = Path(temp)
        java = base / TOOL / "java"
        classes = java / "classes"
        classes.mkdir(parents=True)
        for name in source.namelist():
            if included(name) and not name.endswith("/"):
                source.extract(name, base)
        subprocess.run(["javac", "--release", "8", "-encoding", "UTF-8", "-cp", str(jar.resolve()),
                        "-d", str(classes), *map(str, sorted(java.glob("*.java")))], check=True)
        staged = base / "download.zip"
        with zipfile.ZipFile(staged, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for item in sorted(base.rglob("*")):
                if item.is_file() and item != staged:
                    archive.write(item, PREFIX + item.relative_to(base).as_posix())
        staged.replace(output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("jar", type=Path)
    parser.add_argument("--output", type=Path, default=ROOT / "dist" / "DarkestDungeonSkinManager-Windows-test.zip")
    args = parser.parse_args()
    build(args.jar, args.output)
