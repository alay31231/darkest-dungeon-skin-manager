"""Smoke-test the unpacked Windows launcher with a synthetic, moving Spine region."""
import argparse
import hashlib
import json
from pathlib import Path
import struct
import subprocess
import sys
import urllib.parse
import urllib.request
import zlib


def make_sample(root):
    sys.path.insert(0, str(root / "skin_manager/tools/skin_adaptation"))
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


def smoke(root):
    make_sample(root)
    # The launcher is exercised from a path with spaces and non-ASCII text.
    with subprocess.Popen(["cmd.exe", "/d", "/c", "Start-Windows.cmd", "--no-browser"], cwd=root,
                          stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, encoding="utf-8") as server:
        line = server.stdout.readline()
        if "http://127.0.0.1:" not in line:
            raise RuntimeError("Windows launcher did not start the local server")
        location = urllib.parse.urlsplit("http://" + line.strip().split("http://", 1)[1])
        token = urllib.parse.parse_qs(location.query)["token"][0]

        def request(path, data=None):
            url = "http://" + location.netloc + path
            req = urllib.request.Request(url, data=data, headers={
                "X-Skin-Manager-Token": token, "Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=90) as response:
                return response.read()
        try:
            assert b"contentBrowserGrid" in request("/")
            env = json.loads(request("/api/environment"))
            assert env["game_ready"] and env["preview_ready"], env["checks"]
            assert "heroes" in json.loads(request("/api/state"))
            path = "/api/inline-motion?pack_id=original%3Acrusader&slot=A"
            action = json.loads(request(path))[0]
            video = root / "sample.mp4"
            video.write_bytes(request(path + "&" + urllib.parse.urlencode({"action": action})))
            raw = subprocess.check_output(["ffmpeg", "-v", "error", "-i", str(video), "-vf", "scale=96:64",
                                           "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1"])
            frame = 96 * 64 * 3
            frames = {hashlib.sha256(raw[i:i + frame]).digest() for i in range(0, len(raw), frame)}
            assert len(frames) > 1, "Encoded preview did not move"
            print(f"Windows ZIP: launcher, HTTP, dependency detection and {len(raw)//frame} video frames OK")
        finally:
            request("/api/quit", b"{}")
            server.wait(timeout=15)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("unpacked_root", type=Path)
    smoke(parser.parse_args().unpacked_root.resolve())
