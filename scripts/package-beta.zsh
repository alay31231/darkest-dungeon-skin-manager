#!/bin/zsh
# Build from committed source so the archive cannot pick up a player's library.
set -eu
set -o pipefail
repo="${0:A:h:h}"
version=0.1.1-beta
name="darkest-dungeon-skin-manager-$version"
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
jar="${DD_VIEWER_JAR:-$repo/skin_manager/tools/skin_adaptation/vendor/skeletonViewer-2.1.27.jar}"
[[ -f "$jar" ]] || { print -u2 "请设置 DD_VIEWER_JAR，指向 Skeleton Viewer 2.1.27 JAR"; exit 1; }
mkdir -p "$repo/dist" "$tmp/$name"
git -C "$repo" archive HEAD | tar -x -C "$tmp/$name"
"$tmp/$name/skin_manager/scripts/build_desktop_window.zsh"
"$tmp/$name/skin_manager/scripts/build_preview.zsh" "${jar:A}"
codesign --verify --strict "$tmp/$name/skin_manager/Darkest Dungeon Skin Manager.app"
# zipfile marks Chinese entry names as UTF-8 and preserves executable modes.
python3 - "$tmp/$name" "$tmp/$name-macos.zip" <<'PYZIP'
from pathlib import Path
import sys
from zipfile import ZIP_DEFLATED, ZipFile

root = Path(sys.argv[1])
with ZipFile(sys.argv[2], "w", compression=ZIP_DEFLATED) as archive:
    for item in sorted(root.rglob("*")):
        if item.is_file():
            archive.write(item, item.relative_to(root.parent))
PYZIP
git -C "$repo" archive --format=zip --prefix="$name/" -o "$tmp/$name-source.zip" HEAD
for kind in macos source; do
  mv -f "$tmp/$name-$kind.zip" "$repo/dist/$name-$kind.zip"
done
(cd "$repo/dist" && shasum -a 256 "$name-macos.zip" "$name-source.zip" > SHA256SUMS)
