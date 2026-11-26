#!/bin/zsh
set -eu
manager_dir="${0:A:h:h}"
bundle="$manager_dir/Darkest Dungeon Skin Manager.app"
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
iconset="$tmp/AppIcon.iconset"
mkdir -p "$iconset" "$bundle/Contents/MacOS" "$bundle/Contents/Resources"
sips -s format png "$manager_dir/app/app_icon.svg" --out "$tmp/icon.png" >/dev/null
for size in 16 32 128 256 512; do
  for scale in 1 2; do
    pixels=$((size * scale))
    suffix=""
    if [[ "$scale" = 2 ]]; then suffix="@2x"; fi
    sips -z "$pixels" "$pixels" "$tmp/icon.png" --out "$iconset/icon_${size}x${size}${suffix}.png" >/dev/null
  done
done
iconutil -c icns "$iconset" -o "$bundle/Contents/Resources/AppIcon.icns"
install -m 644 "$manager_dir/scripts/Info.plist" "$bundle/Contents/Info.plist"
xcrun clang -arch arm64 -arch x86_64 -mmacosx-version-min=13.0 -fobjc-arc \
  -framework Cocoa -framework WebKit "$manager_dir/scripts/DesktopWindow.m" -o "$tmp/skin-manager"
install -m 755 "$tmp/skin-manager" "$bundle/Contents/MacOS/skin-manager"
codesign --force --sign - "$bundle"
