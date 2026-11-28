#!/bin/bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
ROOT_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
APP="$ROOT_DIR/build/VoiceReader.app"
RESOURCES="$APP/Contents/Resources"

if [[ $# != 1 || ! -x "$RESOURCES/runtime/VoiceReaderBackend" || ! -d "$RESOURCES/THIRD-PARTY" ]]; then
  echo "先运行 macos/build_app.sh --standalone，再运行 macos/package_test_build.sh 输出目录。" >&2
  exit 1
fi
mkdir -p "$1"
OUTPUT="$(cd "$1" && pwd)"
MAC_ARCH="$(lipo -archs "$APP/Contents/MacOS/VoiceReader")"
if [[ "$MAC_ARCH" != "$(lipo -archs "$RESOURCES/runtime/VoiceReaderBackend")" ]]; then
  echo "应用与内置后端的架构不一致。" >&2
  exit 1
fi
codesign --verify --deep --strict "$APP"
VERSION="$(/usr/libexec/PlistBuddy -c 'Print :CFBundleShortVersionString' "$APP/Contents/Info.plist")"
case "$MAC_ARCH" in
  arm64) ARCH_LABEL="apple-silicon" ;;
  x86_64) ARCH_LABEL="intel" ;;
  *) echo "不支持的架构：$MAC_ARCH" >&2; exit 1 ;;
esac
PACKAGE="VoiceReader-$VERSION-mac-$ARCH_LABEL"
STAGING="$(mktemp -d)"
trap 'rm -rf "$STAGING"' EXIT
mkdir "$STAGING/$PACKAGE"
ditto "$APP" "$STAGING/$PACKAGE/VoiceReader.app"
cp "$SCRIPT_DIR/INSTALL.md" "$STAGING/$PACKAGE/安装说明.md"
ditto "$RESOURCES/THIRD-PARTY" "$STAGING/$PACKAGE/THIRD-PARTY"
if [[ -n "${VOICEREADER_RUNTIME_NOTICES_DIR:-}" ]]; then
  ditto "$VOICEREADER_RUNTIME_NOTICES_DIR" "$STAGING/$PACKAGE/THIRD-PARTY/Python-Runtime"
fi
ditto -c -k --keepParent "$STAGING/$PACKAGE" "$STAGING/$PACKAGE.zip"
mv "$STAGING/$PACKAGE.zip" "$OUTPUT/$PACKAGE.zip"
echo "$OUTPUT/$PACKAGE.zip"
