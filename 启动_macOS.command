#!/bin/bash
cd "$(dirname "$0")"
echo "=================================================="
echo "  正在启动 DocuLab（史师傅厨房）v3.7.0 (macOS)"
echo "  使用期间请将本终端最小化，勿直接关闭窗口。"
echo "=================================================="
if command -v python3 >/dev/null 2>&1; then
  PY_OK=$(python3 -c 'import sys; print(1 if sys.version_info >= (3, 8) else 0)' 2>/dev/null)
  if [ "$PY_OK" = "1" ]; then
    python3 DocuLab.py
  else
    echo "⚠️ 当前系统 Python 版本低于 3.8，请前往 python.org 安装 Python 3.8 或更高版本。"
    read -p "按回车键退出..."
  fi
else
  echo "⚠️ 未检测到 Python 3，请先前往 python.org 下载安装 Python 3.8+ 后再双击启动。"
  read -p "按回车键退出..."
fi
