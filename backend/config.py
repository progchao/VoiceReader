"""配置、断点记忆（Checkpoint）与历史记录持久化管理"""

import json
import os
import tempfile
import threading
import time
import uuid
from pathlib import Path

DATA_DIR = Path(os.environ.get("VOICEREADER_DATA_DIR") or Path.home() / "Library/Application Support/VoiceReader")
CONFIG_PATH = DATA_DIR / "tts_config.json"
CACHE_DIR = DATA_DIR / "audio_cache"
CHECKPOINT_PATH = DATA_DIR / "checkpoint.json"
HISTORY_PATH = DATA_DIR / "history.json"
ERROR_LOG_PATH = DATA_DIR / "tts_errors.log"

_config_lock = threading.Lock()
_history_lock = threading.Lock()

DEFAULT_CONFIG = {
    "auto_read": False,
    "source_auto_read": {},
    "queue_reading": True,
    "primary_app": "Antigravity",
    "rate": "+30%",
    "chunk_chars": 260,
    "authorized_voices": [],
    "selected_voice": "",
    "piper_enabled": True,
}

VOICES = [
    {"id": "zh-CN-XiaoxiaoNeural", "name": "晓晓（温暖自然女声 · 推荐）"},
    {"id": "zh-CN-XiaoyiNeural", "name": "晓伊（活泼清脆女声）"},
    {"id": "zh-CN-YunxiNeural", "name": "云希（阳光青年男声 · 推荐）"},
    {"id": "zh-CN-YunjianNeural", "name": "云健（沉稳播音男声）"},
    {"id": "zh-CN-YunxiaNeural", "name": "云夏（少年感男声）"},
    {"id": "zh-CN-YunyangNeural", "name": "云扬（新闻专业男声）"},
    {"id": "zh-CN-liaoning-XiaobeiNeural", "name": "晓北（东北方言女声）"},
    {"id": "zh-CN-shaanxi-XiaoniNeural", "name": "晓妮（陕西方言女声）"},
]


def ensure_dirs():
    DATA_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
    CACHE_DIR.mkdir(mode=0o700, exist_ok=True)


def _read_json(path: Path, default):
    try:
        with path.open(encoding="utf-8") as stream:
            data = json.load(stream)
        return data if isinstance(data, type(default)) else default
    except (OSError, ValueError):
        return default


def _write_json(path: Path, data):
    ensure_dirs()
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as stream:
        staged = Path(stream.name)
        try:
            json.dump(data, stream, ensure_ascii=False, indent=2)
            stream.close()
            staged.replace(path)
        finally:
            staged.unlink(missing_ok=True)


def load_config() -> dict:
    data = _read_json(CONFIG_PATH, {})
    if "auto_read" not in data and "enabled" in data:
        data["auto_read"] = bool(data["enabled"])
    if "authorized_voices" not in data:
        mode = data.get("speech_mode")
        if mode in ("system", "edge"):
            key = "system_voice" if mode == "system" else "voice"
            name = data.get(key, "" if mode == "system" else VOICES[0]["id"])
            if isinstance(name, str):
                data["authorized_voices"] = [f"{mode}:{name}"]
                data["selected_voice"] = f"{mode}:{name}"
    if isinstance(data.get("authorized_voices"), list):
        data["authorized_voices"] = [
            voice for voice in data["authorized_voices"] if isinstance(voice, str) and not voice.startswith("azure:")
        ]
    if isinstance(data.get("selected_voice"), str) and data["selected_voice"].startswith("azure:"):
        data["selected_voice"] = ""
    return {
        key: data[key] if type(data.get(key)) is type(value) else value
        for key, value in DEFAULT_CONFIG.items()
    }


def update_config(changes: dict) -> dict:
    # Keep parallel requests from replacing one another's settings.
    with _config_lock:
        config = load_config()
        config.update({
            key: value for key, value in changes.items()
            if key in DEFAULT_CONFIG and key not in ("authorized_voices", "selected_voice", "piper_enabled") and type(value) is type(DEFAULT_CONFIG[key])
        })
        _write_json(CONFIG_PATH, config)
        return config


def save_voice_preferences(authorized: list[str], selected: str) -> None:
    with _config_lock:
        config = load_config()
        config["authorized_voices"] = authorized
        config["selected_voice"] = selected
        _write_json(CONFIG_PATH, config)


def set_piper_enabled(enabled: bool):
    with _config_lock:
        config = load_config()
        config["piper_enabled"] = enabled
        _write_json(CONFIG_PATH, config)


def auto_read_for_source(source: str, config: dict | None = None) -> bool:
    config = load_config() if config is None else config
    value = config["source_auto_read"].get(source)
    if type(value) is bool:
        return value
    # Preserve the setting that applied to previously connected sources.
    primary = config["primary_app"].casefold()
    return config["auto_read"] and primary in ("所有已连接的 ai", source.casefold())


def set_source_auto_read(source: str, enabled: bool, *, only_if_missing: bool = False):
    with _config_lock:
        config = load_config()
        settings = config["source_auto_read"]
        if not only_if_missing or source not in settings:
            settings[source] = enabled
            _write_json(CONFIG_PATH, config)


def load_checkpoint() -> dict:
    return _read_json(CHECKPOINT_PATH, {})


def save_checkpoint(data: dict):
    try:
        _write_json(CHECKPOINT_PATH, data)
    except OSError as error:
        log_error(f"could not save checkpoint: {error}")


def load_history() -> list:
    return [item for item in _read_json(HISTORY_PATH, []) if isinstance(item, dict)]


def history_entry(
    text: str, source: str = "手动粘贴", *, outcome: str | None = None,
    chunks: list[str] | None = None, audio_segments: list[str | None] | None = None,
    local_segments: dict | None = None,
) -> dict:
    now = time.strftime("%Y-%m-%d %H:%M:%S")
    item = {
        "id": uuid.uuid4().hex[:10],
        "source": source,
        "text": text,
        "preview": text[:64].replace("\n", " "),
        "chars": len(text),
        "updated_at": now,
    }
    if outcome:
        item["outcome"] = outcome
    if chunks and audio_segments and any(audio_segments):
        item.update(chunks=chunks, audio_segments=audio_segments)
    if chunks and local_segments:
        item.update(chunks=chunks, local_segments=local_segments)
    return item


def append_history(text: str, source: str = "手动粘贴", **details) -> dict:
    item = history_entry(text, source, **details)
    outcome = item.get("outcome")
    now = item["updated_at"]
    with _history_lock:
        history = load_history()
        if (not outcome and "audio_segments" not in item and "local_segments" not in item and history and not history[0].get("outcome")
                and history[0].get("text") == text and history[0].get("source") == source):
            history[0]["updated_at"] = now
            item = history[0]
        else:
            history.insert(0, item)
        _write_json(HISTORY_PATH, history)
    return item


def update_history(transform):
    with _history_lock:
        history = load_history()
        updated = transform(history)
        if updated != history:
            _write_json(HISTORY_PATH, updated)
        return updated


def log_error(msg: str):
    try:
        ensure_dirs()
        ts = time.strftime("%Y-%m-%d %H:%M:%S")
        with open(ERROR_LOG_PATH, "a", encoding="utf-8") as f:
            f.write(f"[{ts}] {msg}\n")
    except OSError:
        pass
