#!/bin/bash
set -e
APP_DIR="$(cd "$(dirname "$0")" && pwd)"

if [ -d "/Applications/史师傅厨房.app" ]; then
  TARGET_APP="/Applications/史师傅厨房.app"
  TARGET_DESC="「应用程序」文件夹（保持桌面整洁）"
else
  TARGET_APP="$HOME/Desktop/史师傅厨房.app"
  TARGET_DESC="桌面（可随时拖进「应用程序」和底部程序坞）"
fi

xattr -cr "$APP_DIR" >/dev/null 2>&1 || true

rm -rf "$TARGET_APP"
mkdir -p "$TARGET_APP/Contents/MacOS" "$TARGET_APP/Contents/Resources"

cp "$APP_DIR/assets/AppIcon.icns" "$TARGET_APP/Contents/Resources/AppIcon.icns"

cat > "$TARGET_APP/Contents/Info.plist" << 'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleName</key>
  <string>史师傅厨房</string>
  <key>CFBundleDisplayName</key>
  <string>史师傅厨房 · DocuLab</string>
  <key>CFBundleIdentifier</key>
  <string>com.doculab.launcher</string>
  <key>CFBundleVersion</key>
  <string>4.1.0</string>
  <key>CFBundleShortVersionString</key>
  <string>4.1.0</string>
  <key>CFBundleExecutable</key>
  <string>launch</string>
  <key>CFBundleIconFile</key>
  <string>AppIcon</string>
  <key>CFBundlePackageType</key>
  <string>APPL</string>
  <key>LSUIElement</key>
  <true/>
</dict>
</plist>
PLIST

cat > "$TARGET_APP/Contents/MacOS/launch" << LAUNCHER
#!/bin/bash
export PATH="/Library/Frameworks/Python.framework/Versions/Current/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin:\$PATH"
LOG="/tmp/doculab_app.log"
if [ ! -d "$APP_DIR" ] || [ ! -f "$APP_DIR/DocuLab.py" ]; then
  osascript -e 'display alert "史师傅厨房启动失败" message "未找到程序目录：$APP_DIR，请重新双击 DocuLab 文件夹内的 创建桌面启动器_macOS.command。"'
  exit 1
fi
cd "$APP_DIR"
PYTHON_BIN="\$(command -v python3 || echo /usr/bin/python3)"
if [ ! -x "\$PYTHON_BIN" ]; then
  osascript -e 'display alert "史师傅厨房启动失败" message "未检测到 Python 3，请安装 Python 3.8 或更高版本后再启动。"'
  exit 1
fi
PY_OK="\$("\$PYTHON_BIN" -c 'import sys; print(1 if sys.version_info >= (3, 8) else 0)' 2>/dev/null || echo 0)"
if [ "\$PY_OK" != "1" ]; then
  osascript -e 'display alert "史师傅厨房启动失败" message "当前 Python 版本低于 3.8，请前往 python.org 安装 Python 3.8 或更高版本后再启动。"'
  exit 1
fi
nohup "\$PYTHON_BIN" "$APP_DIR/DocuLab.py" >>"\$LOG" 2>&1 &
HEALTHY=0
for _ in 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15; do
  sleep 0.3
  for P in 8765 8766 8767 8768 8769; do
    if curl -sf --max-time 1 "http://127.0.0.1:\$P/api/health" >/dev/null 2>&1; then
      HEALTHY=1
      break 2
    fi
  done
done
if [ "\$HEALTHY" != "1" ]; then
  osascript -e "display alert \"史师傅厨房未能正常启动\" message \"本地服务在 5 秒内未响应。请双击文件夹内的「启动_macOS.command」查看终端报错，或检查日志文件：/tmp/doculab_app.log\""
fi
LAUNCHER

chmod +x "$TARGET_APP/Contents/MacOS/launch"
xattr -cr "$TARGET_APP" >/dev/null 2>&1 || true
touch "$TARGET_APP"
/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister -f "$TARGET_APP" >/dev/null 2>&1 || true

echo ""
echo "=================================================="
echo "  ✅ 已更新「史师傅厨房.app」至${TARGET_DESC}！"
echo "  · 首次启动直接打开新窗口；已运行时点击程序坞自动还原最小化/后台窗口，不再重复弹窗也不再无反应"
echo "=================================================="
echo ""
sleep 2
