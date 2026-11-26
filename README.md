# 地牢工坊 · Darkest Dungeon Skin Manager

macOS Steam 版《Darkest Dungeon 1》的本地皮肤管理器。点选皮肤即可切换槽位、播放动作和放大预览；决定使用哪一套后，再查看文件差异并应用。

![管理器中的皮肤列表和动画播放器，使用项目自绘盾徽演示](docs/media/skin-browser.png)

[观看动画预览演示](docs/media/animation-preview.gif) · [首次使用](#首次使用) · [开发与构建](#开发与构建) · [预览依赖](skin_manager/tools/skin_adaptation/README.md)

## 首次使用

1. 解压 `darkest-dungeon-skin-manager-0.1.0-beta-macos.zip`，保留整个文件夹。在 macOS 13 或更高版本上，安装 Python 3.9 或更新版本，推荐 Python 3.12。
2. 双击 `skin_manager/Darkest Dungeon Skin Manager.app`。若系统限制运行本地签名的测试版，可使用同目录的 `启动皮肤管理器.command` 打开浏览器界面，或按下文从源码构建窗口。
3. 首次进入「资料管理 → 环境检测」。管理器会查找本机 Steam 游戏库；手动选择时，选中 `steamapps/common/DarkestDungeon`。按检测结果配置动画依赖后，点击「预览第一套皮肤」。空资料库可用游戏自带的十字军试播。
4. 点击「添加 Mod」，选择已解压的 Mod 文件夹。在「英雄外观」点击皮肤名称看动画，点击缩略图看大图。「选用此包」会保存选择。
5. 退出游戏，点击「比对并应用」核对变化。要撤下普通英雄皮肤，在英雄页点击「取消选用」并再次比对、应用。项目将普通皮肤写入生成的 Mod；需要直接替换官方 DLC 的条目另有备份要求。[部署与恢复说明](skin_manager/README.md)

## 开发与构建

以下命令在仓库根目录运行。核心管理器和测试使用 Python 标准库。

```sh
python3 -B -m unittest discover -s skin_manager/tests
skin_manager/启动皮肤管理器.command
```

macOS 桌面窗口使用 Cocoa 和 WebKit。安装 Xcode Command Line Tools 后可从源码构建。生成的可执行文件包含 Apple Silicon 和 Intel 两种架构，测试包采用本地签名。

```sh
skin_manager/scripts/build_desktop_window.zsh
open 'skin_manager/Darkest Dungeon Skin Manager.app'
```

从源码启用动画时，先配置预览依赖，然后编译 Java 组件。开发构建使用支持 `javac --release 8` 的 JDK，例如 JDK 17。测试版下载包已经带有本项目编译的 Java 组件。[动画依赖与编译步骤](skin_manager/tools/skin_adaptation/README.md)

制作相同结构的源码包和 macOS 测试包，运行以下命令。脚本读取当前 Git 提交，输出两个 ZIP 和 SHA-256 校验文件到 `dist/`。

```sh
DD_VIEWER_JAR=/path/to/skeletonViewer-2.1.27.jar scripts/package-beta.zsh
```

## 许可证

项目代码、自绘盾徽和文档采用 [MIT 许可证](LICENSE)。游戏、玩家安装的 Mod 及外部预览工具遵循各自的条款。界面演示使用项目盾徽制作的两套测试皮肤。[第三方依赖与素材说明](docs/THIRD_PARTY.md)
