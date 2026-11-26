# 安装动画预览依赖

打开「资料管理 → 环境检测」。Java 负责计算人物动作，FFmpeg 将画面编码为窗口中播放的视频。下列路径均相对于本目录。

| 组件 | 安装与检查 |
| --- | --- |
| Java | 安装可用的 Java，或用环境变量 `DD_SKIN_JAVA` 指定可执行文件。也可将已有 Java 8 JRE 放到 `vendor/java8/`，使 `Contents/Home/bin/java` 可执行。单独打开旧版 Skeleton Viewer 窗口时需要兼容其原生库的 x86_64 Java 8。 |
| Skeleton Viewer 2.1.27 | 在本目录执行 `python3 -B viewer.py --install-only`，从官方地址取得 JAR，安装到 `vendor/skeletonViewer-2.1.27.jar`。[官方 JAR](https://esotericsoftware.com/files/sv/skeletonViewer-2.1.27.jar) |
| SpineConverter 2.1.27 | 从上游取得转换器，将根目录的 `sp*.py` 文件放入 `vendor/SpineConverter2.1.27/`，例如 `vendor/SpineConverter2.1.27/spBinaryReader.py`。[上游源文件](https://github.com/brachna/SpineConverter2.1.27) |
| FFmpeg | 安装带 libx264 的 FFmpeg。使用 Homebrew 时可运行 `brew install ffmpeg`。[Homebrew 安装说明](https://formulae.brew.sh/formula/ffmpeg) |

从源码运行时，在仓库根目录编译项目自己的播放组件。macOS 测试包已完成这一步。

```sh
skin_manager/scripts/build_preview.zsh skin_manager/tools/skin_adaptation/vendor/skeletonViewer-2.1.27.jar
```

返回管理器，点击「重新检测」和「预览第一套皮肤」。每个动作使用当前皮肤的骨骼、图集和贴图。只有调色贴图的皮肤可以借用原版或已安装职业的骨骼。
