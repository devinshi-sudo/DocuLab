#!/usr/bin/env python3
"""
DocuLab v2.7 — 跨平台便携启动入口 (macOS & Windows)
无需安装第三方依赖，只需系统自带 Python 3.8+。
"""

import argparse
import json
import os
import socket
import sys
import threading
import time
import urllib.request
import webbrowser

from core.server import APP_VERSION, create_server


def _check_existing(host: str, port: int):
    try:
        with urllib.request.urlopen(f"http://{host}:{port}/api/health", timeout=1.0) as r:
            if r.status == 200:
                return json.loads(r.read().decode("utf-8", errors="replace"))
    except Exception:
        return None
    return None


def _pick_port(host: str, preferred: int) -> int:
    for p in range(preferred, preferred + 20):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind((host, p))
                return p
            except OSError:
                continue
    return preferred


def main() -> None:
    os.environ["OBJC_DISABLE_INITIALIZE_FORK_SAFETY"] = "YES"

    parser = argparse.ArgumentParser(description="DocuLab v2.7 本地 AI 历史文献研读平台")
    parser.add_argument("--host", default="127.0.0.1", help="监听地址（默认 127.0.0.1）")
    parser.add_argument("--port", type=int, default=8765, help="监听端口（默认 8765）")
    parser.add_argument("--no-browser", action="store_true", help="启动时不自动打开浏览器")
    args = parser.parse_args()

    existing = _check_existing(args.host, args.port)
    if existing and existing.get("app") == "DocuLab" and existing.get("version") == APP_VERSION:
        url = f"http://{args.host}:{args.port}"
        print(f"[DocuLab] 服务已在运行: {url}")
        if not args.no_browser:
            webbrowser.open(url)
        return

    port = _pick_port(args.host, args.port)
    httpd = create_server(args.host, port)
    url = f"http://{args.host}:{port}"

    print("=" * 60)
    print(f"  史师傅厨房 v{APP_VERSION} · AI 史料研读与对照翻译平台")
    print(f"  访问地址: {url}")
    print("  数据位置: 当前目录下的 data/ 文件夹（可直接整夹迁移到 Mac/Windows）")
    print("  关闭方式: 按 Ctrl+C 或在网页左下角点击「停止服务」")
    print("=" * 60, flush=True)

    if not args.no_browser:
        def _open() -> None:
            time.sleep(0.6)
            webbrowser.open(url)
        threading.Thread(target=_open, daemon=True).start()

    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n正在关闭 DocuLab...")
    finally:
        httpd.server_close()


if __name__ == "__main__":
    main()
