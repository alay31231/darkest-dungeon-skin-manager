"""Install verified optional Windows playback tools beside the preview scripts."""

from hashlib import sha256
import os
from pathlib import Path, PurePosixPath
import shutil
import stat
import tempfile
from urllib.request import Request, urlopen
from zipfile import ZipFile

from .skin_manager import SkinManagerError

JAVA = (
    "https://cdn.azul.com/zulu/bin/zulu8.98.0.201-ca-jre8.0.514-win_x64.zip",
    "680069ab8e2f2a69f505314942d4e018f5a32161b96ba0281f473248512cf32d",
)
FFMPEG = (
    "https://files.pythonhosted.org/packages/d9/07/73b19acba7237928a8199c5526d9370b842bf51db457c4cbe835d7d2b9cd/"
    "imageio_ffmpeg-0.8.2-py3-none-win_amd64.whl",
    "c5d528e1daa9c17c71d7a600c31e1a0983ca739a20dd014159b2b7431b0b1ea7",
)
VIEWER = (
    "https://esotericsoftware.com/files/sv/skeletonViewer-2.1.27.jar",
    "f7404c55abe45433d65de2418691ce3ccb290ccd668dddbb87e8a061c488e628",
)
CONVERTER = (
    "https://codeload.github.com/brachna/SpineConverter2.1.27/zip/993eaf58c4426c304a428d3a59ece71c419ff0eb",
    "8e0145324fe8f68b009d16f4988e683bf349a4e98915cde08018dc820180b876",
)
MAX_DOWNLOAD = 64 * 1024 * 1024
CONVERTER_FILES = {
    "spAtlas.py", "spBinaryReader.py", "spBinaryWriter.py",
    "spJsonReader.py", "spJsonWriter.py", "spUtils.py",
}


def download(asset, destination):
    url, expected = asset
    request = Request(url, headers={"User-Agent": "DarkestDungeonSkinManager/1.0"})
    digest = sha256()
    total = 0
    with urlopen(request, timeout=35) as response, destination.open("xb") as output:
        if not response.geturl().startswith("https://"):
            raise ValueError("Expected HTTPS download")
        while block := response.read(256 * 1024):
            total += len(block)
            if total > MAX_DOWNLOAD:
                raise ValueError("Unexpected download size")
            digest.update(block)
            output.write(block)
    if digest.hexdigest() != expected:
        raise ValueError("SHA-256 checksum mismatch")


def extract_java(archive, destination):
    with ZipFile(archive) as package:
        for item in package.infolist():
            if item.is_dir():
                continue
            parts = PurePosixPath(item.filename).parts
            if (len(parts) < 2 or any(part in {"/", ".."} or any(c in part for c in "\\:")
                                      for part in parts)
                    or stat.S_ISLNK(item.external_attr >> 16)):
                raise ValueError("Unexpected path in Java archive")
            target = destination.joinpath(*parts[1:])
            target.parent.mkdir(parents=True, exist_ok=True)
            with package.open(item) as source, target.open("xb") as output:
                shutil.copyfileobj(source, output)
    if not (destination / "bin/java.exe").is_file():
        raise ValueError("Java executable is missing from the archive")


def extract_ffmpeg(archive, destination):
    with ZipFile(archive) as package:
        directory = "imageio_ffmpeg/binaries/"
        item, = (name for name in package.namelist()
                 if name.startswith(directory) and name.lower().endswith(".exe"))
        with package.open(item) as source, destination.open("xb") as output:
            shutil.copyfileobj(source, output)


def extract_converter(archive, destination):
    with ZipFile(archive) as package:
        for item in package.namelist():
            name = PurePosixPath(item).name
            if name in CONVERTER_FILES:
                (destination / name).write_bytes(package.read(item))
    if any(not (destination / name).is_file() for name in CONVERTER_FILES):
        raise ValueError("SpineConverter archive is incomplete")


def install(tool, checks):
    vendor = tool / "vendor"
    vendor.mkdir(exist_ok=True)
    ready = {row["label"] for row in checks if row["ok"]}
    converter = vendor / "SpineConverter2.1.27"
    stages = []
    if "Java" not in ready:
        stages.append(("Java", JAVA, vendor / "java8-windows", extract_java))
    if "FFmpeg 视频编码" not in ready:
        stages.append(("FFmpeg", FFMPEG, vendor / "ffmpeg.exe", extract_ffmpeg))
    if "骨骼播放器" not in ready:
        viewer = vendor / "skeletonViewer-2.1.27.jar"
        if not viewer.is_file() or sha256(viewer.read_bytes()).hexdigest() != VIEWER[1]:
            stages.append(("Skeleton Viewer", VIEWER, viewer, None))
        if any(not (converter / name).is_file() for name in CONVERTER_FILES):
            stages.append(("SpineConverter", CONVERTER, converter, extract_converter))

    for label, asset, target, extract in stages:
        try:
            with tempfile.TemporaryDirectory(prefix=".download-", dir=vendor) as temporary:
                archive = Path(temporary) / "download"
                download(asset, archive)
                if extract is None:
                    os.replace(archive, target)
                else:
                    staged = archive.with_name("unpacked")
                    if extract != extract_ffmpeg:
                        staged.mkdir()
                    extract(archive, staged)
                    if extract == extract_converter and target.is_dir():
                        for source in staged.iterdir():
                            os.replace(source, target / source.name)
                    else:
                        os.replace(staged, target)
        except (OSError, ValueError) as error:
            raise SkinManagerError(f"{label} 安装失败：{error}") from error
