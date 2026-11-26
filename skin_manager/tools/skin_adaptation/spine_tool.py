#!/usr/bin/env python3
"""Offline Spine 2.1.27 inspection/conversion. Always write a new output file."""

import argparse
import contextlib
import copy
import hashlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile

ROOT = Path(__file__).resolve().parent
sys.dont_write_bytecode = True
sys.path.insert(0, str(ROOT / "vendor" / "SpineConverter2.1.27"))
from spBinaryReader import spBinaryReader
from spBinaryWriter import spBinaryWriter
from spJsonReader import spJsonReader
from spJsonWriter import spJsonWriter
from spUtils import SP_ATTACHMENT_MESH, SP_ATTACHMENT_SKINNED_MESH


class LosslessJsonWriter(spJsonWriter):
    """Preserve mesh auxiliary fields omitted by the upstream JSON exporter."""

    def writeAttachment(self, attachment):
        result = super().writeAttachment(attachment)
        if attachment["attachmentType"] in (SP_ATTACHMENT_MESH, SP_ATTACHMENT_SKINNED_MESH):
            item = result[attachment["placeholderName"]]
            for key in ("edges", "width", "height"):
                item[key] = copy.deepcopy(attachment[key])
        return result


@contextlib.contextmanager
def checked_converter():
    messages = io.StringIO()
    with contextlib.redirect_stdout(messages):
        yield
    if messages.getvalue().strip():
        raise ValueError("转换器报告了不支持的数据：" + messages.getvalue().strip())


def check_version(version):
    if version not in (None, "", "2.1.27"):
        raise ValueError(f"仅验证了 Spine 2.1.27 和无版本头的 DD 素材，当前版本为 {version!r}")


def read_binary(path):
    path = Path(path)
    reader = spBinaryReader()
    # Read the header first, before a different format can drive the full parser.
    reader.readFile(str(path))
    reader.readString()
    check_version(reader.readString())
    with checked_converter():
        data = reader.readSkeletonDataFile(str(path))
    if reader.m_index != path.stat().st_size:
        raise ValueError("骨骼包含未解析的尾部数据，停止转换")
    return data


def read_json(path):
    # Upstream preserves duplicate timeline keys; ordinary json.load would lose them.
    with checked_converter():
        data = spJsonReader().readSkeletonDataFile(str(path))
    check_version(data["version"])
    return data


def write_binary(data, path):
    with checked_converter():
        spBinaryWriter().writeSkeletonDataFile(copy.deepcopy(data), str(path))


def write_json(data, path):
    with checked_converter():
        LosslessJsonWriter().writeSkeletonDataFile(copy.deepcopy(data), str(path), pretty=True)


def publish_new(staged, destination):
    destination = Path(destination).absolute()
    if destination.exists() or destination.is_symlink():
        raise FileExistsError(f"输出已存在，请换一个新文件名：{destination}")
    destination.parent.mkdir(parents=True, exist_ok=True)
    # Stage on the destination volume, then link without replacing an existing file.
    with tempfile.TemporaryDirectory(prefix=".spine-output-", dir=destination.parent) as temp:
        candidate = Path(temp) / "output"
        candidate.write_bytes(Path(staged).read_bytes())
        os.link(candidate, destination)
    return str(destination)


def summary(path, data):
    return {
        "file": str(Path(path).resolve()),
        "version": data["version"],
        "version_note": "2.1.27" if data["version"] else "无版本头；按 DD 2.1.27 结构完整解析",
        "bones": len(data["bones"]),
        "slots": len(data["slots"]),
        "skins": len(data["skins"]),
        "animations": [item["name"] for item in data["animations"]],
    }


def verify(path):
    path = Path(path)
    data = read_binary(path)
    with tempfile.TemporaryDirectory(prefix="dd-spine-verify-") as temp:
        temp = Path(temp)
        direct = temp / "direct.skel"
        exported = temp / "export.json"
        returned = temp / "returned.skel"
        write_binary(data, direct)
        write_json(data, exported)
        write_binary(read_json(exported), returned)
        original = path.read_bytes()
        result = summary(path, data)
        result.update({
            "bytes": len(original),
            "sha256": hashlib.sha256(original).hexdigest(),
            "binary_roundtrip_equal": original == direct.read_bytes(),
            "json_roundtrip_equal": original == returned.read_bytes(),
        })
        result["passed"] = result["binary_roundtrip_equal"] and result["json_roundtrip_equal"]
        return result


def convert(command, source, destination, old=None, new=None):
    with tempfile.TemporaryDirectory(prefix="dd-spine-convert-") as temp:
        temp = Path(temp)
        result = temp / "result"
        if command in ("to-json", "rename-animation"):
            data = read_binary(source)
            baseline = temp / "baseline.skel"
            write_binary(data, baseline)
            if baseline.read_bytes() != Path(source).read_bytes():
                raise ValueError("源骨骼不能无损重写，停止操作")
            if command == "to-json":
                write_json(data, result)
                returned = temp / "returned.skel"
                write_binary(read_json(result), returned)
                if returned.read_bytes() != baseline.read_bytes():
                    raise ValueError("JSON 往返无法逐字节还原源骨骼，停止导出")
            else:
                if not new or not new.isascii() or any(c.isspace() for c in new):
                    raise ValueError("新动画名称须为非空、不含空白的 ASCII 名称")
                names = [item["name"] for item in data["animations"]]
                if names.count(old) != 1 or new in names:
                    raise ValueError("原动画名称不存在、重复，或新名称已被占用")
                for item in data["animations"]:
                    if item["name"] == old:
                        item["name"] = new
                write_binary(data, result)
        else:
            data = read_json(source)
            write_binary(data, result)
        if command != "to-json":
            rewritten = temp / "rewritten.skel"
            parsed = read_binary(result)
            write_binary(parsed, rewritten)
            if result.read_bytes() != rewritten.read_bytes():
                raise ValueError("生成骨骼无法稳定重读，停止发布")
        return {"output": publish_new(result, destination), "command": command}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("inspect", "verify"):
        item = commands.add_parser(name)
        item.add_argument("files", type=Path, nargs="+")
        if name == "verify":
            item.add_argument("--report", type=Path)
    for name in ("to-json", "to-skel", "rename-animation"):
        item = commands.add_parser(name)
        item.add_argument("source", type=Path)
        item.add_argument("output", type=Path)
        if name == "rename-animation":
            item.add_argument("--from-name", required=True)
            item.add_argument("--to-name", required=True)
    args = parser.parse_args()
    try:
        failed = False
        if args.command == "inspect":
            result = [summary(p, read_json(p) if p.suffix.lower() == ".json" else read_binary(p)) for p in args.files]
        elif args.command == "verify":
            result = []
            for path in args.files:
                try:
                    result.append(verify(path))
                except Exception as error:
                    result.append({"file": str(path.resolve()), "passed": False, "error": str(error)})
            failed = any(not item["passed"] for item in result)
            if args.report:
                with tempfile.TemporaryDirectory(prefix="dd-spine-report-") as temp:
                    report = Path(temp) / "report.json"
                    report.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
                    publish_new(report, args.report)
        else:
            result = convert(args.command, args.source, args.output,
                             getattr(args, "from_name", None), getattr(args, "to_name", None))
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 1 if failed else 0
    except Exception as error:
        print(f"失败：{error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
