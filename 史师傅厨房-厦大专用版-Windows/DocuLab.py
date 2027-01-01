#!/usr/bin/env python3
"""
DocuLab — 跨平台便携启动入口 (macOS & Windows)
Windows x64 版随附 Python，首次使用本机 OCR 时按需安装组件。
"""

import argparse
import json
import multiprocessing
import os
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser

from core import logging_utils, storage
from core.server import APP_VERSION, RUNTIME_FINGERPRINT, create_server

_SAFARI_FOCUS_SCRIPT = 'on run argv\n    set p1 to item 1 of argv\n    set p2 to item 2 of argv\n    if application "Safari" is running then\n        tell application "Safari"\n            repeat with w in windows\n                repeat with t in tabs of w\n                    set u to URL of t\n                    if u is not missing value and ((u starts with p1) or (u starts with p2)) then\n                        try\n                            set miniaturized of w to false\n                        end try\n                        try\n                            set visible of w to true\n                        end try\n                        set current tab of w to t\n                        set index of w to 1\n                        activate\n                        return "FOUND:Safari"\n                    end if\n                end repeat\n            end repeat\n        end tell\n    end if\n    return "NOT_FOUND"\nend run'
_CHROMIUM_FOCUS_TEMPLATE = 'on run argv\n    set p1 to item 1 of argv\n    set p2 to item 2 of argv\n    if application "__APP__" is running then\n        tell application "__APP__"\n            repeat with w in windows\n                set tIdx to 0\n                repeat with t in tabs of w\n                    set tIdx to tIdx + 1\n                    set u to URL of t\n                    if u is not missing value and ((u starts with p1) or (u starts with p2)) then\n                        try\n                            set visible of w to true\n                        end try\n                        set active tab index of w to tIdx\n                        set index of w to 1\n                        try\n                            reopen\n                        end try\n                        activate\n                        return "FOUND:__APP__"\n                    end if\n                end repeat\n            end repeat\n        end tell\n    end if\n    return "NOT_FOUND"\nend run'


def _check_existing(host: str, port: int):
    try:
        with urllib.request.urlopen(f"http://{host}:{port}/api/health", timeout=1.0) as r:
            if r.status == 200:
                return json.loads(r.read().decode("utf-8", errors="replace"))
    except Exception:
        return None
    return None


def _post_json(url: str, timeout: float = 1.5) -> bool:
    try:
        req = urllib.request.Request(
            url,
            data=b"{}",
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status == 200
    except Exception:
        return False


def _run_focus_osascript(script: str, p1: str, p2: str) -> str:
    try:
        res = subprocess.run(
            ["osascript", "-", p1, p2],
            input=script,
            text=True,
            capture_output=True,
            timeout=2.5,
        )
        out = (res.stdout or "").strip()
        if res.returncode == 0 and out.startswith("FOUND:"):
            return out.split(":", 1)[1].strip()
    except Exception:
        pass
    return ""


def _bring_app_front_macos(app_name: str) -> None:
    """使用 open -a 强制把应用切到当前桌面空间并还原最小化窗口。"""
    try:
        subprocess.run(["open", "-a", app_name], capture_output=True, timeout=2.0)
    except Exception:
        pass


def _focus_existing_browser_tab_macos(url: str) -> bool:
    """macOS: 若浏览器里已打开工作台标签页，则强制还原最小化/隐藏窗口并切回置顶，避免重复弹窗。"""
    if sys.platform != "darwin":
        return False
    p1 = url.rstrip("/")
    p2 = p1.replace("127.0.0.1", "localhost") if "127.0.0.1" in p1 else p1

    # 1. Safari
    if os.path.exists("/Applications/Safari.app") or os.path.exists("/System/Volumes/Preboot/Cryptexes/App/System/Applications/Safari.app"):
        found = _run_focus_osascript(_SAFARI_FOCUS_SCRIPT, p1, p2)
        if found:
            _bring_app_front_macos(found)
            return True

    # 2. Chromium 系浏览器（仅检测本机已安装的浏览器）
    for app_name in ("Google Chrome", "Microsoft Edge", "Brave Browser", "Arc"):
        if os.path.exists(f"/Applications/{app_name}.app") or os.path.exists(os.path.expanduser(f"~/Applications/{app_name}.app")):
            found = _run_focus_osascript(_CHROMIUM_FOCUS_TEMPLATE.replace("__APP__", app_name), p1, p2)
            if found:
                _bring_app_front_macos(found)
                return True

    return False


def _open_or_focus(url: str) -> None:
    if _focus_existing_browser_tab_macos(url):
        return
    webbrowser.open(url)


def _create_server_with_fallback(host: str, preferred: int):
    last_err = None
    for p in range(preferred, preferred + 50):
        try:
            return create_server(host, p), p
        except OSError as e:
            last_err = e
            continue
    raise last_err if last_err else OSError(f"无法绑定端口 {preferred}..{preferred + 49}")


def _setup_frozen_logging() -> None:
    """Configure rotating file logging (2 MB x 3) and redirect stdio in windowed builds."""
    need_redirect = sys.stdout is None or sys.stderr is None
    try:
        logging_utils.setup_rotating_logging(storage.DATA_DIR, redirect_stdio=need_redirect)
    except Exception:
        if need_redirect:
            try:
                devnull = open(os.devnull, "w", encoding="utf-8")
                if sys.stdout is None:
                    sys.stdout = devnull
                if sys.stderr is None:
                    sys.stderr = devnull
            except Exception:
                pass


def main() -> None:
    multiprocessing.freeze_support()
    os.environ["OBJC_DISABLE_INITIALIZE_FORK_SAFETY"] = "YES"
    _setup_frozen_logging()

    parser = argparse.ArgumentParser(description="史师傅厨房 · 厦大专用版")
    parser.add_argument("--host", default="127.0.0.1", help="监听地址（默认 127.0.0.1）")
    parser.add_argument("--port", type=int, default=18765, help="监听端口（默认 18765）")
    parser.add_argument("--no-browser", action="store_true", help="启动时不自动打开浏览器")
    parser.add_argument("--server-daemon", action="store_true", help="内部参数：以常驻后台服务模式运行")
    args, _unknown = parser.parse_known_args()

    print(f"史师傅厨房 · 厦大专用版 Windows x64 v{APP_VERSION}", flush=True)
    existing = _check_existing(args.host, args.port)
    if existing and existing.get("app") == "DocuLab-XMU":
        base_url = f"http://{args.host}:{args.port}"
        same_version = existing.get("version") == APP_VERSION
        existing_fp = str(existing.get("build_fingerprint") or "").strip()
        same_fp = bool(existing_fp) and (existing_fp == RUNTIME_FINGERPRINT)
        if same_version and same_fp:
            if not existing.get("active", existing.get("service_active", True)):
                _post_json(f"{base_url}/api/service/start")
            print(f"[厦大专用版] 服务已在运行: {base_url}", flush=True)
            if not args.no_browser:
                if not storage.needs_model_setup():
                    _open_or_focus(base_url)
                else:
                    webbrowser.open(base_url, new=2)
            return
        if same_version:
            print(
                f"[厦大专用版] 检测到同版本 v{APP_VERSION} 的不同目录或旧构建（指纹 {existing_fp or '无'} → {RUNTIME_FINGERPRINT}），正在平滑重启...",
                flush=True,
            )
        else:
            print(f"[厦大专用版] 检测到旧版服务 v{existing.get('version')}，正在平滑切换至 v{APP_VERSION}...", flush=True)
        _post_json(f"{base_url}/api/shutdown")
        deadline = time.time() + 3.5
        while time.time() < deadline:
            time.sleep(0.15)
            if _check_existing(args.host, args.port) is None:
                break

    # macOS 原生 .app 封装版：前台外壳负责拉起独立后台服务并唤醒浏览器后立刻退出，
    # 彻底避免 macOS 无 Cocoa 事件循环导致再次点击 Dock 图标时一直跳动、无响应的问题。
    if sys.platform == "darwin" and getattr(sys, "frozen", False) and not args.server_daemon:
        cmd = [
            sys.executable,
            "--server-daemon",
            "--host",
            args.host,
            "--port",
            str(args.port),
            "--no-browser",
        ]
        subprocess.Popen(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
            close_fds=True,
        )
        launched_url = f"http://{args.host}:{args.port}"
        deadline = time.time() + 6.0
        while time.time() < deadline:
            found_port = None
            for p in range(args.port, args.port + 10):
                info = _check_existing(args.host, p)
                if info and info.get("app") == "DocuLab-XMU":
                    found_port = p
                    break
            if found_port is not None:
                launched_url = f"http://{args.host}:{found_port}"
                break
            time.sleep(0.15)
        if not args.no_browser:
            webbrowser.open(launched_url)
        return

    httpd, port = _create_server_with_fallback(args.host, args.port)
    try:
        storage.ensure_daily_cold_backup()
    except Exception:
        pass
    url = f"http://{args.host}:{port}"
    if not args.no_browser and storage.needs_model_setup():
        print("请在浏览器中选择 OCR 引擎和翻译与研读模型，可同时绑定厦门大学 API Key。", flush=True)

    print("=" * 60)
    print(f"  访问地址: {url}")
    print(f"  数据位置: {storage.DATA_DIR}（与程序分离，可在网页「系统设置」中一键切换或打开）")
    print("  退出程序请按 Ctrl+C，网页左下角的「停止服务」只会暂停 AI 任务。")
    print("=" * 60, flush=True)

    # 首次冷启动（含电脑重启后）：直接拉起浏览器打开全新工作台窗口，确保立即可见
    if not args.no_browser:
        def _open() -> None:
            time.sleep(0.45)
            webbrowser.open(url)
        threading.Thread(target=_open, daemon=True).start()

    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n正在关闭史师傅厨房 · 厦大专用版…")
    finally:
        httpd.server_close()


if __name__ == "__main__":
    try:
        main()
    except Exception:
        import traceback
        try:
            storage.DATA_DIR.mkdir(parents=True, exist_ok=True)
            with open(storage.DATA_DIR / "app.log", "a", encoding="utf-8") as _lf:
                _lf.write(f"\n[DocuLab Startup Error {time.strftime('%Y-%m-%d %H:%M:%S')}]\n")
                traceback.print_exc(file=_lf)
        except Exception:
            pass
        raise
