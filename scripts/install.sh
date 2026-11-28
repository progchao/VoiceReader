#!/bin/bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
DATA_DIR="${VOICEREADER_DATA_DIR:-$HOME/Library/Application Support/VoiceReader}"
APP_DIR="/Applications"
MIGRATE_LEGACY=false
INSTALL_HOOK=false
LAUNCH=true

usage() {
    printf '用法：%s [--app-dir 目录] [--no-launch] [--migrate-legacy] [--antigravity]\n' "$0"
}

while (($#)); do
    case "$1" in
        --app-dir)
            if (($# < 2)) || [[ -z "$2" ]]; then usage >&2; exit 2; fi
            APP_DIR="$2"
            shift
            ;;
        --no-launch) LAUNCH=false ;;
        --migrate-legacy) MIGRATE_LEGACY=true ;;
        --antigravity) INSTALL_HOOK=true ;;
        -h|--help) usage; exit 0 ;;
        *) usage >&2; exit 2 ;;
    esac
    shift
done

if [[ "$(uname -s)" != Darwin ]]; then
    echo "VoiceReader 的安装脚本需要 macOS。" >&2
    exit 1
fi
if ! xcode-select -p >/dev/null 2>&1 || ! xcrun --find clang >/dev/null 2>&1; then
    echo "需要 Xcode Command Line Tools。请运行 xcode-select --install，完成后重试。" >&2
    exit 1
fi

PYTHON_BIN="${VOICEREADER_PYTHON:-$(command -v python3 || true)}"
if [[ -z "$PYTHON_BIN" ]] || ! "$PYTHON_BIN" -c 'import sys, venv; sys.exit(sys.version_info < (3, 10))' 2>/dev/null; then
    echo "需要可用的 Python 3.10 或更新版本及 venv。可用 VOICEREADER_PYTHON 指定解释器。" >&2
    exit 1
fi
if [[ "$APP_DIR" == /Applications && ! -w "$APP_DIR" ]]; then
    APP_DIR="$HOME/Applications"
fi
mkdir -p "$APP_DIR"
APP_DIR="$(cd "$APP_DIR" && pwd -P)"
APP_PATH="$APP_DIR/VoiceReader.app"
if [[ ! -w "$APP_DIR" ]]; then
    printf '无法写入 %s，请用 --app-dir 指定可写目录。\n' "$APP_DIR" >&2
    exit 1
fi
if [[ "$DATA_DIR" != /* ]]; then
    echo "VOICEREADER_DATA_DIR 请使用绝对路径。" >&2
    exit 1
fi

mkdir -p -m 700 "$DATA_DIR"
VENV_PYTHON="$DATA_DIR/venv/bin/python3"
if ! "$VENV_PYTHON" -c 'import sys, pip; sys.exit(sys.version_info < (3, 10))' >/dev/null 2>&1; then
    if ! "$PYTHON_BIN" -m venv --clear "$DATA_DIR/venv"; then
        echo "无法创建专用 Python 环境，请检查 venv 是否可用。" >&2
        exit 1
    fi
fi
# A standalone Python may not have its own CA file yet. Keep certificate verification
# enabled and respect any bundle the caller configured for their network.
if [[ -r /etc/ssl/cert.pem && -z "${PIP_CERT:-}${REQUESTS_CA_BUNDLE:-}${CURL_CA_BUNDLE:-}${SSL_CERT_FILE:-}" ]]; then
    export PIP_CERT=/etc/ssl/cert.pem
fi
if ! "$VENV_PYTHON" -m pip --disable-pip-version-check install -r "$ROOT_DIR/requirements.txt"; then
    echo "无法安装朗读依赖，请检查 PyPI 网络访问和 Python 证书配置后重试。" >&2
    exit 1
fi

bash "$ROOT_DIR/macos/build_app.sh"

# Only stop the copy being replaced, so test installations can coexist on disk.
running_app_pids() {
    ps -axo pid=,comm= | awk -v target="$APP_PATH/Contents/MacOS/VoiceReader" '
      { pid = $1; sub(/^[[:space:]]*[0-9]+[[:space:]]+/, ""); if ($0 == target) print pid }'
}
while IFS= read -r pid; do
    if [[ -n "$pid" ]]; then kill -TERM "$pid" 2>/dev/null || true; fi
done <<< "$(running_app_pids)"
for ((attempt = 0; attempt < 35; attempt++)); do
    if [[ -z "$(running_app_pids)" ]]; then break; fi
    sleep 0.1
done
if [[ -n "$(running_app_pids)" ]]; then
    echo "目标目录中的 VoiceReader 仍在运行。退出后请重试。" >&2
    exit 1
fi

if $MIGRATE_LEGACY; then
    "$PYTHON_BIN" "$ROOT_DIR/scripts/migrate_legacy.py" "$DATA_DIR"
fi

STAGING="$(mktemp -d "$APP_DIR/.VoiceReader-install.XXXXXX")"
cleanup_staging() {
    if [[ ! -e "$APP_PATH" && -d "$STAGING/old.app" ]]; then
        mv "$STAGING/old.app" "$APP_PATH" || return
    fi
    rm -rf "$STAGING"
}
trap cleanup_staging EXIT
ditto "$ROOT_DIR/build/VoiceReader.app" "$STAGING/new.app"
codesign --verify "$STAGING/new.app"
if [[ -e "$APP_PATH" ]]; then
    mv "$APP_PATH" "$STAGING/old.app"
fi
mv "$STAGING/new.app" "$APP_PATH"

if $INSTALL_HOOK; then
    HOOK_DIR="$HOME/.gemini/config/scripts"
    mkdir -p "$HOOK_DIR"
    if [[ -f "$HOOK_DIR/stop_tts.py" ]]; then
        backup="$(mktemp "$DATA_DIR/stop_tts.py.XXXXXX")"
        cp "$HOOK_DIR/stop_tts.py" "$backup"
    fi
    install -m 755 "$ROOT_DIR/integrations/antigravity/stop_tts.py" "$HOOK_DIR/stop_tts.py"
    echo "已复制旧版 Antigravity 钩子脚本。新的接入配置请使用完整窗口底栏的「连接提示词」。"
fi

printf '安装完成：%s\n' "$APP_PATH"
if $LAUNCH; then
    open "$APP_PATH"
fi
