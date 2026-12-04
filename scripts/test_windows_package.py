"""Smoke-test the unpacked Windows launcher with a synthetic, moving Spine region."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib


def make_sample(tool, root):
    sys.path.insert(0, str(tool))
    import spine_tool
    hero = root / "heroes/crusader"
    anim = hero / "anim"
    slot = hero / "crusader_A/anim"
    slot.mkdir(parents=True)
    anim.mkdir()
    (root / "dlc").mkdir()
    sample = {"skeleton": {"hash": "sample", "spine": "2.1.27"}, "bones": [{"name": "root"}],
              "slots": [{"name": "tile", "bone": "root", "attachment": "tile"}],
              "skins": {"default": {"tile": {"tile": {"width": 16, "height": 16}}}},
              "animations": {"combat": {"bones": {"root": {"rotate": [
                  {"time": 0, "angle": 0}, {"time": 1, "angle": 70}]}}}}}
    source = root / "test-motion.json"
    source.write_text(json.dumps(sample), encoding="utf-8")
    spine_tool.write_binary(spine_tool.read_json(source), anim / "crusader.sprite.combat.skel")
    (anim / "crusader.sprite.combat.atlas").write_text(
        "\ntile.png\nsize: 16,16\nformat: RGBA8888\nfilter: Linear,Linear\nrepeat: none\n"
        "tile\n  rotate: false\n  xy: 0,0\n  size: 16,16\n  orig: 16,16\n  offset: 0,0\n  index: -1\n",
        encoding="ascii")
    def chunk(name, data):
        return struct.pack(">I", len(data)) + name + data + struct.pack(">I", zlib.crc32(name + data))
    pixels = (b"\0" + bytes((215, 124, 53, 255)) * 16) * 16
    image = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">2I5B", 16, 16, 8, 6, 0, 0, 0))
    (slot / "tile.png").write_bytes(image + chunk(b"IDAT", zlib.compress(pixels)) + chunk(b"IEND", b""))


def wait_for_endpoint(endpoint, process):
    start = time.monotonic()
    while time.monotonic() - start < 15:
        if endpoint.is_file() and (url := endpoint.read_text(encoding="utf-8")):
            return urllib.parse.urlsplit(url)
        if process.poll() is not None:
            raise RuntimeError(f"Desktop launcher exited with {process.returncode}")
        time.sleep(0.1)
    raise TimeoutError("Desktop launcher did not report an endpoint")


def smoke(root):
    tool = root / "_internal/skin_manager/tools/skin_adaptation"
    with tempfile.TemporaryDirectory(prefix="地牢 工坊 ") as temporary:
        work = Path(temporary)
        game = work / "独立 游戏"
        make_sample(tool, game)
        endpoint = work / "endpoint.txt"
        profile = work / "profile"
        from preview_runtime import find_ffmpeg
        ffmpeg = find_ffmpeg()
        command = [str(root / "地牢工坊.exe"), "--no-window", "--game-root", str(game),
                   "--endpoint-file", str(endpoint)]
        environment = dict(os.environ, DD_SKIN_PROFILE=str(profile))
        # The EXE must launch its own helpers even when Python is absent from PATH.
        environment["PATH"] = os.pathsep.join(filter(None, (
            str(Path(ffmpeg).parent), str(Path(os.environ["SystemRoot"]) / "System32"),
            str(Path(os.environ["JAVA_HOME"]) / "bin") if os.environ.get("JAVA_HOME") else "",
        )))
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        for iteration in range(2):
            endpoint.unlink(missing_ok=True)
            with subprocess.Popen(command, env=environment, cwd=root) as server:
                try:
                    location = wait_for_endpoint(endpoint, server)
                    token = urllib.parse.parse_qs(location.query)["token"][0]
                    base = "http://" + location.netloc

                    def request(path, data=None):
                        req = urllib.request.Request(base + path, data=data, headers={
                            "X-Skin-Manager-Token": token, "Content-Type": "application/json"})
                        with opener.open(req, timeout=90) as response:
                            return response.read()

                    assert location.hostname == "127.0.0.1"
                    assert b"contentBrowserGrid" in request("/")
                    try:
                        opener.open(base + "/api/environment", timeout=5)
                    except urllib.error.HTTPError as error:
                        assert error.code == 403
                    else:
                        raise AssertionError("API accepted a request without the token")

                    env = json.loads(request("/api/environment"))
                    assert env["game_ready"] and env["preview_ready"], env["checks"]
                    assert "heroes" in json.loads(request("/api/state"))
                    if iteration == 0:
                        path = "/api/inline-motion?pack_id=original%3Acrusader&slot=A"
                        action = json.loads(request(path))[0]
                        video = work / "sample.mp4"
                        video.write_bytes(request(path + "&" + urllib.parse.urlencode({"action": action})))
                        raw = subprocess.check_output([ffmpeg, "-v", "error", "-i", str(video), "-vf",
                                                       "scale=96:64", "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1"])
                        frame = 96 * 64 * 3
                        frames = {hashlib.sha256(raw[i:i + frame]).digest() for i in range(0, len(raw), frame)}
                        assert len(frames) > 1, "Encoded preview did not move"
                        print(f"Windows EXE: dependency checks and {len(raw)//frame} video frames OK")
                        first_token = token
                    else:
                        assert token != first_token
                    request("/api/quit", b"{}")
                    assert server.wait(timeout=15) == 0
                    try:
                        opener.open(base + "/", timeout=3)
                    except urllib.error.URLError:
                        pass
                    else:
                        raise AssertionError("Local service still answered after exit")
                finally:
                    if server.poll() is None:
                        server.terminate()
                        server.wait(timeout=10)
        print("Windows ZIP: launcher, token, teardown and restart OK")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("unpacked_root", type=Path)
    smoke(parser.parse_args().unpacked_root.resolve())
