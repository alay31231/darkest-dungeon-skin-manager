"""Use the same Java and FFmpeg lookup for playback and first-launch diagnostics."""
from functools import lru_cache
import base64
import json
import os
import shutil
import subprocess
import zipfile

from viewer import ROOT, JAR, QUIET_PROCESS, find_java, validate_jar


@lru_cache(maxsize=1)
def _renderer_prefix():
    java, _ = find_java()
    return [java, "-Xmx256m", "-Djava.awt.headless=true", "-cp",
            os.pathsep.join(["java/classes", str(JAR.relative_to(ROOT))]), "InlineClip"]


def renderer_command(*arguments):
    # Legacy Windows Java launchers convert command-line arguments to the
    # system code page. Keep paths relative on the classpath and transport
    # non-ASCII file/action arguments losslessly.
    if os.name == "nt" and any(not arg.isascii() for arg in arguments):
        encoded = [base64.b64encode(arg.encode("utf-8")).decode("ascii") for arg in arguments]
        return [*_renderer_prefix(), "--utf8-args", *encoded]
    return [*_renderer_prefix(), *arguments]


def find_ffmpeg():
    bundled = ROOT / "vendor/ffmpeg.exe"
    if os.name == "nt" and bundled.is_file():
        return str(bundled)
    binary = shutil.which("ffmpeg") or next((p for p in ("/opt/homebrew/bin/ffmpeg", "/usr/local/bin/ffmpeg")
                                             if os.access(p, os.X_OK)), None)
    if not binary:
        raise ValueError("请安装 FFmpeg 并把其 bin 目录加入 PATH。")
    return binary


def inspect():
    rows = []
    def check(label, probe, repair):
        try:
            rows.append({"label": label, "ok": True, "detail": probe()})
        except (ValueError, OSError, subprocess.SubprocessError, ImportError, RuntimeError, zipfile.BadZipFile) as error:
            rows.append({"label": label, "ok": False, "detail": repair + " " + str(error).splitlines()[0][:180]})

    check("Java", lambda: find_java()[1].splitlines()[0], "请安装可运行的 Java，或通过 DD_SKIN_JAVA 指定 Java。")

    def renderer():
        import spine_tool  # Confirm the optional Spine reader can actually load.
        from spAtlas import readAtlasFile
        if not (ROOT / "inline_clip.py").is_file():
            raise ValueError("缺少 inline_clip.py")
        validate_jar(JAR)
        if not (ROOT / "java/classes/InlineClip$Page.class").is_file():
            raise ValueError("缺少 InlineClip$Page.class")
        # A Java launch exercises class loading when a working JVM is available.
        if rows[0]["ok"]:
            subprocess.run(renderer_command("--check-alpha"), cwd=ROOT, capture_output=True,
                           check=True, timeout=10, **QUIET_PROCESS)
        elif not (ROOT / "java/classes/InlineClip.class").is_file():
            raise ValueError("缺少 InlineClip.class")
        return "Spine 2.1.27 组件已就绪" if rows[0]["ok"] else "组件已找到，安装 Java 后可试播"
    check("骨骼播放器", renderer, "请按预览工具 README 安装 SpineConverter 2.1.27 与 Skeleton Viewer 2.1.27。")

    def encode_frame():
        ffmpeg = find_ffmpeg()
        subprocess.run([ffmpeg, "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", "16x16",
                        "-i", "pipe:0", "-frames:v", "1", "-c:v", "libx264", "-f", "mp4",
                        "-movflags", "frag_keyframe+empty_moov", "pipe:1"], input=bytes(16*16*3),
                        capture_output=True, check=True, timeout=5, **QUIET_PROCESS)
        return "已成功编码 H.264 测试帧"
    check("FFmpeg 视频编码", encode_frame, "请安装带 libx264 的 FFmpeg。")
    return rows


if __name__ == "__main__":
    print(json.dumps(inspect(), ensure_ascii=False))
