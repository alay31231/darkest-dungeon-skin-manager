# 地牢工坊 · Windows 桌面测试版

适用于 Windows 10/11 x64 和 Steam 版《暗黑地牢 1》。

1. 完整解压 ZIP 到可写文件夹，双击 **地牢工坊.exe**。程序自带 Python。系统缺少 WebView2 时，按提示安装 [Microsoft WebView2 Evergreen Runtime](https://developer.microsoft.com/microsoft-edge/webview2/) 后重开。
2. 管理器会查找 Steam 游戏库。手动选择时，选中同时包含 `heroes` 和 `dlc` 的游戏目录。
3. 点击「添加 Mod」，选择已解压的 Mod 文件夹。也可选择包含多个独立英雄 Mod 的上一级文件夹，例如皮肤合集的 `Skins`。导入会复制文件到游戏目录下的资料库。
4. 普通皮肤导入和应用可直接使用。播放动画时打开「资料管理 → 环境检测」，点击「一键安装动画依赖」。程序校验下载内容，并将缺少的工具保存到 `_internal/skin_manager/tools/skin_adaptation/vendor`。
5. 先退出游戏，再「比对并应用」。普通皮肤会生成到 `mods/skin_manager_generated`。官方 DLC 直装需对应游戏版本的可信原版备份。
6. 启动游戏，在要玩的存档的「Mod」列表中勾选 **Skin Manager Generated**。macOS 版在该存档的「DLC」选项里勾选生成的皮肤包。
7. 要撤下普通英雄皮肤，退出游戏，在地牢工坊里取消选用并再次应用。

关闭桌面窗口或点击「资料管理 → 退出」会关闭本地服务。应用中的写入事务会先完成。需要用浏览器排错时，运行 `Start-Windows.cmd`。启动日志位于 `%LOCALAPPDATA%\DarkestDungeonSkinManager\desktop.log`。

## 构建和验证

在源码根目录安装 `scripts/windows-build-requirements.txt`，准备支持 `--release 8` 的 JDK 和官方 Skeleton Viewer 2.1.27 JAR。

```powershell
py -3 -m pip install -r scripts/windows-build-requirements.txt
py -3 -X utf8 -B -m unittest discover -s skin_manager/tests
py -3 -X utf8 -B scripts/package_windows.py 查看器JAR的路径
```

ZIP 生成在 `dist`。Windows CI 从完整解压的桌面 ZIP 启动 EXE，并验证本地服务、退出重启和实际动画帧。
