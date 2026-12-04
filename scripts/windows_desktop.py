"""Windows WebView2 host for the existing local manager."""

import argparse
import ctypes
import logging
import os
from pathlib import Path
import sys
import threading
import webbrowser
import winreg

TITLE = "地牢工坊 · Darkest Dungeon Skin Manager"
WEBVIEW2_DOWNLOAD = "https://developer.microsoft.com/microsoft-edge/webview2/"
WEBVIEW2_KEY = r"SOFTWARE\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"


def webview2_installed():
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        for view in (winreg.KEY_WOW64_32KEY, winreg.KEY_WOW64_64KEY):
            try:
                with winreg.OpenKey(hive, WEBVIEW2_KEY, 0, winreg.KEY_READ | view) as key:
                    version, _ = winreg.QueryValueEx(key, "pv")
                    if version and version != "0.0.0.0":
                        return True
            except OSError:
                continue
    return False


def show_error(message):
    ctypes.windll.user32.MessageBoxW(None, message, TITLE, 0x10)


def run_window(server, url, profile, stopped, icon):
    import webview

    webview.settings["OPEN_EXTERNAL_LINKS_IN_BROWSER"] = True
    window = webview.create_window(TITLE, url, width=1320, height=900, min_size=(860, 600))

    def select_folders(multiple):
        return window.create_file_dialog(webview.FileDialog.FOLDER, allow_multiple=multiple)

    server.folder_dialog = select_folders

    def close_on_quit():
        stopped.wait()
        if not window.events.closed.is_set():
            window.destroy()

    webview.start(close_on_quit, gui="edgechromium", private_mode=False,
                  storage_path=str(profile / "WebView2"), icon=str(icon))


def main():
    if sys.argv[1:2] == ["--helper"]:
        from skin_manager import python_worker
        python_worker.dispatch(sys.argv[2], sys.argv[3:])
        return 0

    parser = argparse.ArgumentParser(description=TITLE)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--browser", action="store_true", help="Open the default browser for troubleshooting.")
    mode.add_argument("--no-window", action="store_true", help="Start only the local service.")
    game = parser.add_mutually_exclusive_group()
    game.add_argument("--game-root", type=Path)
    game.add_argument("--choose-game", action="store_true")
    parser.add_argument("--endpoint-file", type=Path)
    args = parser.parse_args()
    if args.no_window and not args.endpoint_file:
        parser.error("--no-window requires --endpoint-file")
    if not (args.browser or args.no_window or webview2_installed()):
        answer = ctypes.windll.user32.MessageBoxW(
            None, "请安装 Microsoft Edge WebView2 Runtime（Evergreen），然后重开地牢工坊。\n"
            "Download the Evergreen Runtime from Microsoft and reopen the app.\n\n"
            "现在打开下载页面？ Open the download page?", TITLE, 0x34)
        if answer == 6:
            webbrowser.open(WEBVIEW2_DOWNLOAD)
        return 2

    profile = Path(os.environ.get("DD_SKIN_PROFILE") or
                   Path(os.environ["LOCALAPPDATA"]) / "DarkestDungeonSkinManager")
    profile.mkdir(parents=True, exist_ok=True)
    if sys.stderr is None:
        sys.stderr = open(profile / "desktop.log", "a", encoding="utf-8", buffering=1)
    if sys.stdout is None:
        sys.stdout = sys.stderr
    logging.basicConfig(stream=sys.stderr, level=logging.INFO)
    try:
        return run(args, profile)
    except Exception as error:
        logging.exception("Desktop manager failed")
        if not args.no_window:
            show_error(f"启动地牢工坊失败 / Unable to start the manager.\n\n{error}\n\n{profile / 'desktop.log'}")
        return 1


def run(args, profile):
    from skin_manager import web_gui

    portable = Path(sys.executable).parent if getattr(sys, "frozen", False) else web_gui.derive_game_root()
    detected = args.game_root
    if detected and not web_gui.environment.game_present(detected):
        raise ValueError(f"Invalid DarkestDungeon game folder: {detected}")
    if not detected and not args.choose_game:
        detected = web_gui.environment.find_game(portable)
    service = web_gui.SkinManagerService(detected or portable)
    service.requires_location = detected is None
    server, url = web_gui.create_local_server(service)
    stopped = threading.Event()

    def serve():
        try:
            server.serve_forever(poll_interval=0.1)
        finally:
            stopped.set()

    server_thread = threading.Thread(target=serve, name="local HTTP server")
    server_thread.start()
    try:
        if args.endpoint_file:
            args.endpoint_file.write_text(url, encoding="utf-8")
        if args.browser:
            webbrowser.open(url)
        if args.browser or args.no_window:
            stopped.wait()
        else:
            icon = web_gui.WEB_DIR.parent / "app_icon.ico"
            run_window(server, url, profile, stopped, icon)
    finally:
        server.shutdown()
        server_thread.join()
        web_gui.close_local_server(server)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
