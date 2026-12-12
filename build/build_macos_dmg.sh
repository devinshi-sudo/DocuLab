#!/usr/bin/env bash
set -euo pipefail

ARCH_LABEL="${1:-$(uname -m)}"
if [ "$ARCH_LABEL" = "arm64" ]; then
  ARCH_LABEL="AppleSilicon"
elif [ "$ARCH_LABEL" = "x86_64" ]; then
  ARCH_LABEL="Intel"
fi

ROOT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT_DIR"

APP_VER="$(python3 - <<'PY'
import re, pathlib
t = pathlib.Path("core/server.py").read_text(encoding="utf-8")
m = re.search(r'APP_VERSION\s*=\s*["\x27]([^"\x27]+)["\x27]', t)
print(m.group(1) if m else "3.7.0")
PY
)"
echo "=== Building DocuLab v${APP_VER} macOS (${ARCH_LABEL}) ==="

python3 -m PyInstaller --clean --noconfirm build/doculab.spec

APP_BUNDLE="dist/史师傅厨房.app"
if [ ! -d "$APP_BUNDLE" ]; then
  echo "ERROR: $APP_BUNDLE not found!"
  exit 1
fi

# Ad-hoc sign so Apple Silicon & Gatekeeper accept the bundle cleanly
codesign --force --deep --sign - "$APP_BUNDLE"

STAGE_DIR="dist/_dmg_stage"
rm -rf "$STAGE_DIR"
mkdir -p "$STAGE_DIR"
cp -R "$APP_BUNDLE" "$STAGE_DIR/"
ln -s /Applications "$STAGE_DIR/Applications"

cat > "$STAGE_DIR/首次打开说明.txt" <<'TXT'
史师傅厨房（DocuLab）macOS 安装与首次打开说明
=============================================

1. 将左侧「史师傅厨房.app」拖入右侧「Applications（应用程序）」文件夹即可完成安装。
   （若今后升级新版，直接拖入并点击「替换」即可，您的个人文献数据存放在「文稿/DocuLab_Data」中，绝不受影响。）

2. 首次打开若 macOS 提示“无法验证开发者”或“来自身份不明的开发者”：
   - 方法 A：在「应用程序」中找到「史师傅厨房」，按住 Control 键点击（或右键点击）→ 选择「打开」→ 在弹窗中点击「打开」；
   - 方法 B：打开「系统设置 → 隐私与安全性」，拉到底部点击「仍要打开」。
   只需首次确认一次，之后即可直接双击或点击程序坞图标秒开！

3. 如果您是从 v3.6.0 等旧版升级而来：
   首次启动新版本后，在弹出的欢迎向导中点击「我是旧版用户，导入旧版数据」，选中您原来的旧版 DocuLab 文件夹即可无损迁入全部文献。
TXT

OUT_DMG="dist/DocuLab-v${APP_VER}-macOS-${ARCH_LABEL}.dmg"
rm -f "$OUT_DMG"
for attempt in 1 2 3; do
  if hdiutil create -volname "史师傅厨房 DocuLab v${APP_VER}" -srcfolder "$STAGE_DIR" -ov -format UDZO "$OUT_DMG"; then
    break
  fi
  echo "hdiutil attempt ${attempt} failed, retrying in 5s..."
  sleep 5
done
test -f "$OUT_DMG"

rm -rf "$STAGE_DIR"
echo "=== Built DMG: $OUT_DMG ==="
