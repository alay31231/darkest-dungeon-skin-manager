# 地牢工坊 · Darkest Dungeon Skin Manager

给 Steam 版《暗黑地牢 1》玩家做的本地 Mod 管理器。选中英雄皮肤就能切换外观、播放待机和技能动作。挑好后，再查看文件变化并应用到游戏。

[下载 Windows 桌面测试版（ZIP）](https://github.com/alay31231/darkest-dungeon-skin-manager/releases/download/v0.1.3-beta-windows/DarkestDungeonSkinManager-Windows.zip) · [下载 macOS 测试版](https://github.com/alay31231/darkest-dungeon-skin-manager/releases/download/v0.1.1-beta/darkest-dungeon-skin-manager-0.1.1-beta-macos.zip) · [首次使用](#首次使用) · [反馈问题](https://github.com/alay31231/darkest-dungeon-skin-manager/issues)

![英雄外观页选中了 ZIMIK 的变形者皮肤，播放器正在展示 A 槽兽形的战斗待机](docs/media/skin-browser.png)

同一套皮肤可以有多种形态。上图是 A 槽的兽形待机，下图是在放大预览中切换到 B 槽后的人形待机。动作列表随皮肤提供的骨骼变化。

![变形者 B 槽的人形战斗待机，下方可切换外观槽位和动作](docs/media/abomination-motion.png)

演示皮肤为 ZIMIK 的《Abomination Skin》。你可以在管理器里预览自己安装的皮肤，下载包只提供管理器及配套文档。

界面支持简体中文和英文。点窗口右下角的 **EN / 中文** 可以切换语言；右上方的 **GitHub** 会打开项目主页。

Windows 桌面测试版的安装和游戏内启用方法见 [Windows 说明](WINDOWS.md)。

## 首次使用

**Windows 10/11 x64** 用户完整解压 Windows ZIP，双击 **地牢工坊.exe**。程序自带 Python。系统缺少 WebView2 时按启动提示安装。需要动画预览时，在「资料管理 → 环境检测」点击「一键安装动画依赖」。

**macOS** 用户从步骤 1 开始，Windows 用户启动后从步骤 3 开始。

1. 解压下载的 macOS ZIP，保留整个文件夹。在 macOS 13 或更高版本上，安装 Python 3.9 或更新版本，推荐 Python 3.12。
2. 双击 `skin_manager/Darkest Dungeon Skin Manager.app`。若系统限制运行本地签名的测试版，可使用同目录的 `启动皮肤管理器.command` 打开浏览器界面，或按下文从源码构建窗口。
3. 首次进入「资料管理 → 环境检测」。管理器会查找本机 Steam 游戏库；手动选择时，选中 `steamapps/common/DarkestDungeon`。按检测结果配置动画依赖后，点击「预览第一套皮肤」。空资料库可用游戏自带的十字军试播。
4. 点击「添加 Mod」，选择已解压的 Mod 文件夹。在「英雄外观」点击皮肤名称看动画，点击缩略图看大图。「选用此包」会保存选择。
5. 退出游戏，点击「比对并应用」，核对变化后确认。需要直接替换官方 DLC 的条目另有备份要求。[部署与恢复说明](skin_manager/README.md)
6. 启动游戏，在要玩的存档中启用地牢工坊生成的皮肤包。
   - 在 **macOS** 上，在该存档的「DLC」选项中勾选生成的皮肤包。
   - 在 **Windows** 上，在该存档的「Mod」列表中勾选 **Skin Manager Generated**。
7. 要撤下普通英雄皮肤，退出游戏，在英雄页点「取消选用」并再次比对、应用。

如果这个工具帮你挑到了喜欢的皮肤，欢迎点一下页面右上角的 **Star**。遇到无法预览的皮肤，也欢迎在 Issues 留下 macOS 版本、皮肤名称和出问题的动作。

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

项目代码、火炬图标和文档文字采用 [MIT 许可证](LICENSE)。截图中展示的皮肤美术和动画归原权利人所有。游戏、Mod 及外部预览工具遵循各自的条款。[第三方依赖与素材说明](docs/THIRD_PARTY.md)
