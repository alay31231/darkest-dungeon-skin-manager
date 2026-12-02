# 地牢工坊 · Windows 测试版

适用于 Windows 10/11 的 Steam 版《暗黑地牢 1》。游戏内加载效果、DLC 覆盖优先级及恢复仍待实机验收。

1. 安装 [Windows 版 Python](https://www.python.org/downloads/windows/) 3.12 或更新版本，保留 Python 启动器和 Tcl/Tk。
2. 解压整个压缩包到普通文件夹。双击根目录的 **Start-Windows.cmd**，保留命令窗口，管理器会在默认浏览器中打开。「资料管理 → 退出」可以关闭本地服务。
3. 管理器会读取 Steam 及外部游戏库。需要手动指定时，请选中包含 `heroes`、`dlc` 的游戏安装根目录。用「添加 Mod」导入已经解压的文件夹。
4. 如需播放动画，先安装 Java 和带 libx264 的 FFmpeg，确保命令行能运行 `java -version` 和 `ffmpeg -version`。在 `skin_manager/tools/skin_adaptation` 文件夹打开终端，运行 `py -3 -X utf8 -B viewer.py --install-only` 下载查看器，然后按配套文档安装 SpineConverter。测试 ZIP 已编译 Java 播放组件。回到「资料管理」点「重新检测」。[预览工具说明](skin_manager/tools/skin_adaptation/README.md)
5. 实机验收时先用普通英雄皮肤。退出游戏，点「比对并应用」，查看文件列表再确认。Windows 版普通输出为游戏目录的 `mods/skin_manager_generated`。在游戏的 Mod 列表中启用整合包，检查皮肤；取消选用、再次应用后检查恢复。官方 DLC 直装需要与本机对应的可信原版备份，单独验收。

## 开发验证

在仓库根目录运行 `py -3 -X utf8 -B -m unittest discover -s skin_manager/tests`。构建测试 ZIP 需要 Git、支持 `--release 8` 的 JDK 和官方 Skeleton Viewer 2.1.27 JAR。运行 `py -3 scripts/package_windows.py 查看器JAR的路径`，产物位于 `dist`。
