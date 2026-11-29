"""DataView Windows app. The web UI and Python collector run on this computer."""
from __future__ import annotations

import argparse
import ctypes
import hashlib
import logging
import multiprocessing
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def user_data_directory():
    base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    return base / "DataView"


def bundled_ui():
    if getattr(sys, "frozen", False):
        return Path(sys._MEIPASS) / "desktop-ui" / "index.html"
    return Path(__file__).resolve().parent / "ui-dist" / "index.html"


def acquire_instance(data):
    if os.name != "nt":
        return None
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p]
    kernel.CreateMutexW.restype = ctypes.c_void_p
    identity = hashlib.sha256(str(data).lower().encode()).hexdigest()[:20]
    handle = kernel.CreateMutexW(None, False, "Local\\DataView-" + identity)
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    if ctypes.get_last_error() == 183:
        kernel.CloseHandle(ctypes.c_void_p(handle))
        ctypes.windll.user32.MessageBoxW(None, "DataView เปิดอยู่แล้ว กรุณาใช้งานหน้าต่างเดิม", "DataView", 0x40)
        return None
    return handle


def main():
    multiprocessing.freeze_support()
    parser = argparse.ArgumentParser()
    parser.add_argument("--debug-port", type=int, help=argparse.SUPPRESS)
    args = parser.parse_args()
    data = user_data_directory()
    data.mkdir(parents=True, exist_ok=True)
    log_stream = (data / "DataView.log").open("a", encoding="utf-8", buffering=1)
    if sys.stdout is None:
        sys.stdout = log_stream
    if sys.stderr is None:
        sys.stderr = log_stream
    logging.basicConfig(filename=data / "DataView.log", level=logging.WARNING, encoding="utf-8")
    instance = acquire_instance(data)
    if os.name == "nt" and instance is None:
        return
    import webview
    from desktop.bridge import DesktopAPI
    from worker import server

    server.STATE = data
    entry = bundled_ui()
    if not entry.is_file():
        raise RuntimeError("ไม่พบหน้าจอโปรแกรม กรุณาดาวน์โหลด DataView.exe ใหม่")
    api = DesktopAPI(withholding_data=data)
    webview.settings["OPEN_EXTERNAL_LINKS_IN_BROWSER"] = True
    if args.debug_port:
        if not 1024 <= args.debug_port <= 65535:
            raise ValueError("Invalid debug port")
        webview.settings["REMOTE_DEBUGGING_PORT"] = args.debug_port
    window = webview.create_window("DataView by Cheese Ponrakit", str(entry), js_api=api,
                                   width=1380, height=920, min_size=(900, 650),
                                   background_color="#f6f8fa", text_select=True)
    api._window = window
    window.events.closing += api._stop
    try:
        webview.start(gui="edgechromium", http_server=True, private_mode=False,
                      storage_path=str(data / "interface"))
    finally:
        api._stop()
        api._join()
        if instance:
            ctypes.windll.kernel32.CloseHandle(ctypes.c_void_p(instance))


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        logging.exception("DataView could not start")
        if os.name == "nt":
            ctypes.windll.user32.MessageBoxW(None,
                f"เปิด DataView ไม่สำเร็จ\n\n{error}\n\nโปรแกรมต้องใช้ Microsoft Edge WebView2 Runtime และ Google Chrome\nรายละเอียด: {user_data_directory() / 'DataView.log'}",
                "DataView", 0x10)
        raise SystemExit(1)
