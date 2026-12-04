#!/usr/bin/env python3
"""Install the official 2.1.27 JAR locally and launch it with an existing Java."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import urllib.request
import zipfile

ROOT = Path(__file__).resolve().parent
JAR = ROOT / "vendor" / "skeletonViewer-2.1.27.jar"
URL = "https://esotericsoftware.com/files/sv/skeletonViewer-2.1.27.jar"
QUIET_PROCESS = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}


def validate_jar(path):
    with zipfile.ZipFile(path) as archive:
        names = set(archive.namelist())
        if "META-INF/MANIFEST.MF" not in names or "com/esotericsoftware/spine/SkeletonViewer.class" not in names:
            raise ValueError("下载文件不是预期的 Skeleton Viewer JAR")
        bad = archive.testzip()
        if bad:
            raise ValueError(f"JAR 校验失败：{bad}")
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def install():
    if JAR.is_symlink():
        raise ValueError("查看器路径不能是符号链接")
    if JAR.exists():
        return validate_jar(JAR)
    JAR.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".viewer-download-", dir=JAR.parent) as temp:
        staged = Path(temp) / "viewer.jar"
        request = urllib.request.Request(URL, headers={"User-Agent": "DD-Skin-Adaptation-Setup/1.0"})
        with urllib.request.urlopen(request, timeout=30) as response, staged.open("xb") as output:
            if not response.geturl().startswith("https://"):
                raise ValueError("拒绝非 HTTPS 下载")
            total = 0
            while True:
                block = response.read(1024 * 1024)
                if not block:
                    break
                total += len(block)
                if total > 64 * 1024 * 1024:
                    raise ValueError("下载体积超过预期，已停止")
                output.write(block)
        digest = validate_jar(staged)
        os.link(staged, JAR)
    metadata = {"url": URL, "sha256": digest, "version": "2.1.27"}
    (JAR.parent / "skeletonViewer-2.1.27.source.json").write_text(
        json.dumps(metadata, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return digest


def find_java():
    candidate = os.environ.get("DD_SKIN_JAVA")
    bundled = ROOT / "vendor" / ("java8-windows/bin/java.exe" if os.name == "nt"
                                 else "java8/Contents/Home/bin/java")
    if not candidate and bundled.is_file():
        candidate = str(bundled)
    if not candidate and sys.platform == "darwin":
        home = subprocess.run(["/usr/libexec/java_home"], capture_output=True, text=True)
        if home.returncode == 0:
            candidate = str(Path(home.stdout.strip()) / "bin" / "java")
        else:
            candidate = shutil.which("java")
    if not candidate:
        java_home = Path(os.environ.get("JAVA_HOME", "")) / "bin/java.exe"
        candidate = str(java_home) if os.name == "nt" and java_home.is_file() else shutil.which("java")
    if not candidate:
        raise ValueError("未找到 Java；可用 DD_SKIN_JAVA 指定已有 Java 可执行文件")
    check = subprocess.run([candidate, "-version"], capture_output=True, text=True, errors="replace", **QUIET_PROCESS)
    if check.returncode:
        raise ValueError("Java 无法运行：" + check.stderr.strip())
    return candidate, (check.stderr or check.stdout).strip()


def viewer_java_compatible(java):
    if sys.platform != "darwin":
        return True
    check = subprocess.run([java, "-XshowSettings:properties", "-version"],
                           capture_output=True, text=True)
    properties = check.stderr + check.stdout
    return check.returncode == 0 and any(
        line.strip() in ("os.arch = x86_64", "os.arch = amd64")
        for line in properties.splitlines())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("skeleton", type=Path, nargs="?")
    parser.add_argument("--title", default="Skeleton Viewer", help="查看器窗口标题")
    parser.add_argument("--install-only", action="store_true")
    parser.add_argument("--check", action="store_true", help="仅检查本地状态，不下载或打开窗口")
    parser.add_argument("--session-settings", action="store_true", help="将查看器设置放入本次临时预览目录")
    args = parser.parse_args()
    try:
        java, version = find_java()
        if args.check:
            print(json.dumps({"java": java, "java_version": version,
                              "jar_present": JAR.is_file(),
                              "jar_sha256": validate_jar(JAR) if JAR.is_file() else None,
                              "viewer_java_compatible": viewer_java_compatible(java),
                              "download_url": URL}, ensure_ascii=False, indent=2))
            return 0 if JAR.is_file() and viewer_java_compatible(java) else 2
        if args.skeleton and (not args.skeleton.is_file() or args.skeleton.suffix.lower() not in (".skel", ".json")):
            raise ValueError("请选择存在的 .skel 或 .json 骨骼文件")
        digest = install()
        if args.install_only:
            print(json.dumps({"jar": str(JAR), "sha256": digest}, ensure_ascii=False, indent=2))
            return 0
        if not args.skeleton:
            raise ValueError("请指定 .skel 骨骼文件，或双击“预览当前逃离者.command”")
        if not viewer_java_compatible(java):
            raise ValueError("此版查看器的 macOS 图形库仅支持 Intel x64，当前 Java 架构不匹配。"
                             "请准备 macOS x64 的 Java 8 JRE；可放在 vendor/java8，"
                             "或用 DD_SKIN_JAVA 指定兼容的 Java。")
        command = [java, "-jar", str(JAR)]
        if args.skeleton:
            classes = ROOT / "java" / "classes"
            if not (classes / "ViewerLauncher.class").is_file():
                raise ValueError("预览启动桥接文件缺失，请重新准备本工具的 Java 启动器")
            command = [java, "-Ddd.skin.viewer.title=" + args.title,
                       "-cp", os.pathsep.join([str(classes), str(JAR)]), "ViewerLauncher"]
            command.append(str(args.skeleton.resolve()))
            previews = ROOT / "previews"
            if previews.is_symlink():
                raise ValueError("预览设置目录不能是符号链接")
            previews.mkdir(exist_ok=True)
            key = hashlib.sha256(str(args.skeleton.resolve().parent).encode()).hexdigest()[:16]
            settings = previews / (".viewer-settings-" + key)
            if args.session_settings:
                session = args.skeleton.resolve().parent.parent
                if session.parent != previews.resolve() or not session.name.startswith("player-"):
                    raise ValueError("临时预览路径无效")
                settings = session / "viewer-settings"
            if settings.is_symlink():
                raise ValueError("查看器设置不能是符号链接")
            command.append(str(settings))
        result = subprocess.run(command, cwd=ROOT)
        if result.returncode < 0:
            print(f"查看器被系统中止（信号 {-result.returncode}）。如果通过受限自动化会话启动，"
                  "请在 Finder 中双击“预览当前逃离者.command”测试桌面窗口。", file=sys.stderr)
            return 1
        return result.returncode
    except Exception as error:
        print(f"查看器准备失败：{error}\n官方下载：{URL}\n"
              f"也可以将下载的 skeletonViewer-2.1.27.jar 放入：\n{JAR.parent}\n"
              "窗口预览需要兼容的 Java 和原生图形库。", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
