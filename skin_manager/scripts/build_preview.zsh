#!/bin/zsh
set -eu
tool="${0:A:h:h}/tools/skin_adaptation"
jar="${1:-$tool/vendor/skeletonViewer-2.1.27.jar}"
if [[ ! -f "$jar" ]]; then
  print -u2 "请先安装 Skeleton Viewer 2.1.27，或传入已有 JAR 的路径。"
  exit 1
fi
mkdir -p "$tool/java/classes"
javac --release 8 -encoding UTF-8 -cp "$jar" -d "$tool/java/classes" "$tool/java/InlineClip.java" "$tool/java/ViewerLauncher.java"
