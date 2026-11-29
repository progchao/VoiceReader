#!/bin/bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
ROOT_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
BUILD_DIR="$ROOT_DIR/build"
APP_BUNDLE="$BUILD_DIR/VoiceReader.app"

STANDALONE=false
NATIVE_ARCH="$(uname -m)"
if [[ "${1:-}" == --standalone && $# == 1 ]]; then
  STANDALONE=true
elif (( $# )); then
  echo "用法：$0 [--standalone]" >&2
  exit 2
fi

mkdir -p "$BUILD_DIR"

if $STANDALONE; then
  BUILD_PYTHON="${VOICEREADER_BUILD_PYTHON:-python3}"
  if ! NATIVE_ARCH="$("$BUILD_PYTHON" -c 'import platform, PyInstaller, edge_tts, tomlkit; print(platform.machine())')"; then
    echo "独立构建需要 PyInstaller、edge-tts 和 tomlkit。" >&2
    exit 1
  fi
fi

echo "[1/4] 生成纯矢量 AppIcon.icns..."
bash "$ROOT_DIR/assets/build_icon.sh"

echo "[2/4] 编译原生 macOS 应用壳 (Cocoa + WKWebView + Carbon Hotkeys)..."
rm -rf "$APP_BUNDLE"
mkdir -p "$APP_BUNDLE/Contents/MacOS" "$APP_BUNDLE/Contents/Resources"

clang -arch "$NATIVE_ARCH" -fobjc-arc -O2 -mmacosx-version-min=12.0 \
  -framework Cocoa \
  -framework WebKit \
  -framework UniformTypeIdentifiers \
  -framework QuartzCore \
  -framework Carbon \
  "$SCRIPT_DIR/VoiceReaderApp.m" \
  -o "$APP_BUNDLE/Contents/MacOS/VoiceReader"

echo "[3/4] 组装标准 .app 资源包..."
cp "$SCRIPT_DIR/Info.plist" "$APP_BUNDLE/Contents/Info.plist"
cp "$ROOT_DIR/LICENSE" "$APP_BUNDLE/Contents/Resources/LICENSE"
cp "$BUILD_DIR/AppIcon.icns" "$APP_BUNDLE/Contents/Resources/AppIcon.icns"
cp -R "$ROOT_DIR/frontend" "$APP_BUNDLE/Contents/Resources/frontend"
cp -R "$ROOT_DIR/integrations" "$APP_BUNDLE/Contents/Resources/integrations"
mkdir -p "$APP_BUNDLE/Contents/Resources/assets"
cp "$ROOT_DIR/assets/icon.svg" "$APP_BUNDLE/Contents/Resources/assets/"
find "$APP_BUNDLE/Contents/Resources" -type d -name __pycache__ -prune -exec rm -rf {} +
find "$APP_BUNDLE/Contents/Resources" -type f -name .DS_Store -delete

if $STANDALONE; then
  RUNTIME_BUILD="$(mktemp -d "$BUILD_DIR/runtime.XXXXXX")"
  trap 'rm -rf "$RUNTIME_BUILD"' EXIT
  "$BUILD_PYTHON" -m PyInstaller --onedir --noconfirm --name VoiceReaderBackend \
    --target-architecture "$NATIVE_ARCH" --additional-hooks-dir "$SCRIPT_DIR/pyinstaller-hooks" \
    --recursive-copy-metadata edge-tts --copy-metadata tomlkit --copy-metadata pyinstaller \
    --paths "$ROOT_DIR" --distpath "$RUNTIME_BUILD/dist" \
    --workpath "$RUNTIME_BUILD/work" --specpath "$RUNTIME_BUILD" \
    "$ROOT_DIR/backend/server.py"
  ditto "$RUNTIME_BUILD/dist/VoiceReaderBackend" "$APP_BUNDLE/Contents/Resources/runtime"
  "$BUILD_PYTHON" "$SCRIPT_DIR/collect_runtime_notices.py" "$APP_BUNDLE/Contents/Resources"
else
  mkdir -p "$APP_BUNDLE/Contents/Resources/backend"
  cp "$ROOT_DIR"/backend/*.py "$APP_BUNDLE/Contents/Resources/backend/"
  chmod +x "$APP_BUNDLE/Contents/Resources/backend/server.py"
fi

echo "[4/4] 执行 Ad-hoc 签名…"
codesign --force --sign - "$APP_BUNDLE"
echo "构建完成：$APP_BUNDLE"
