"""Voice model import and opt-in discovery of remote speech services."""

import asyncio
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import wave
from pathlib import Path

import edge_tts

from backend.config import DATA_DIR, VOICES, _read_json, _write_json, load_config

VOICE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}")
SAMPLE = "这是一段语音可用性测试。"
MAX_MODEL_BYTES = 256 * 1024 * 1024


def installed_piper_command():
    configured = os.environ.get("VOICEREADER_PIPER")
    candidates = (configured, shutil.which("piper"), Path.home() / ".local/bin/piper",
                  "/opt/homebrew/bin/piper", "/usr/local/bin/piper",
                  *sorted((Path.home() / "Library/Python").glob("*/bin/piper"), reverse=True))
    return next((str(path) for path in candidates if path and os.access(path, os.X_OK)), None)


def piper_state():
    return {"installed": installed_piper_command() is not None, "enabled": load_config()["piper_enabled"]}


def piper_command():
    return installed_piper_command() if load_config()["piper_enabled"] else None


def model_dir(model_id):
    if not re.fullmatch(r"[0-9a-f]{32}", model_id):
        raise ValueError("语音包编号无效。")
    return DATA_DIR / "voice_models" / model_id


def imported_voices():
    root = DATA_DIR / "voice_models"
    result = []
    available = piper_command() is not None
    for folder in sorted(root.glob("*")):
        if not re.fullmatch(r"[0-9a-f]{32}", folder.name):
            continue
        info = _read_json(folder / "info.json", {})
        if isinstance(info.get("name"), str):
            result.append({"id": folder.name, "name": info["name"],
                           "available": available and (folder / "voice.onnx").is_file()
                           and (folder / "voice.onnx.json").is_file()})
    return result


def piper_args(executable, folder, output, rate="+0%"):
    try:
        speed = max(0.25, 1 + int(rate.rstrip("%")) / 100)
    except ValueError:
        speed = 1
    return [executable, "--model", str(folder / "voice.onnx"), "--data-dir", str(folder),
            "--length-scale", str(1 / speed), "--output-file", str(output)]


def import_voice(filename):
    model = Path(filename).expanduser()
    settings = model.with_suffix(".onnx.json")
    if model.suffix.lower() != ".onnx" or not model.is_file():
        raise ValueError("请选择 Piper 的 .onnx 模型文件。")
    if not settings.is_file():
        raise ValueError("找不到配套的 .onnx.json，请把两个文件放在同一目录。")
    if not 0 < model.stat().st_size <= MAX_MODEL_BYTES or settings.stat().st_size > 2 * 1024 * 1024:
        raise ValueError("模型或配置超过导入大小限制。")
    config = _read_json(settings, {})
    rate = config.get("audio", {}).get("sample_rate") if isinstance(config.get("audio"), dict) else None
    if type(rate) is not int or not 8000 <= rate <= 96000 or not isinstance(config.get("phoneme_id_map"), dict):
        raise ValueError("配套配置不是可识别的 Piper 音色格式。")
    executable = piper_command()
    if not executable:
        raise ValueError("请先在 VoiceReader 安装或启用 Piper，再重新导入。")
    root = DATA_DIR / "voice_models"
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="import-", dir=root) as scratch:
        stage = Path(scratch) / "model"
        stage.mkdir(mode=0o700)
        digest = hashlib.sha256()
        for source, target in ((model, "voice.onnx"), (settings, "voice.onnx.json")):
            with source.open("rb") as stream, (stage / target).open("wb") as copied:
                while block := stream.read(1024 * 1024):
                    digest.update(block)
                    copied.write(block)
        model_id = digest.hexdigest()[:32]
        destination = model_dir(model_id)
        if destination.is_dir():
            return model_id
        sample = Path(scratch) / "probe.wav"
        try:
            language = config.get("language")
            code = language.get("code", "") if isinstance(language, dict) else ""
            text = SAMPLE if isinstance(code, str) and code.startswith("zh") else "This is a voice test."
            subprocess.run(piper_args(executable, stage, sample), input=(text + "\n").encode(),
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True, timeout=45)
            with wave.open(str(sample)) as audio:
                if not audio.getnframes():
                    raise ValueError("模型未能生成有效音频。")
        except (OSError, subprocess.SubprocessError, EOFError, wave.Error) as error:
            raise ValueError("模型试读失败，请确认模型及配置兼容当前 Piper 引擎。") from error
        _write_json(stage / "info.json", {"name": model.stem})
        try:
            stage.rename(destination)
        except OSError:
            if not destination.is_dir():
                raise
    return model_id


def confirmed_online_voices():
    records = _read_json(DATA_DIR / "voices-edge.json", {}).get("voices", [])
    return records if isinstance(records, list) else []


def online_voice_catalog(records):
    if not isinstance(records, list):
        raise ValueError("语音服务返回的目录格式无效。")
    aliases = {voice["id"]: voice["name"] for voice in VOICES}
    voices = {}
    for record in records:
        if not isinstance(record, dict):
            continue
        name = record.get("ShortName")
        if not isinstance(name, str) or not VOICE_NAME.fullmatch(name):
            continue
        label = record.get("LocalName") or record.get("FriendlyName") or record.get("DisplayName")
        locale = record.get("Locale")
        metadata = json.dumps(record, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
        voices[name] = {
            "id": name,
            "name": aliases.get(name, label if isinstance(label, str) else name),
            "locale": locale if isinstance(locale, str) else "",
            "revision": hashlib.sha256(metadata.encode()).hexdigest()[:16],
        }
    if records and not voices:
        raise ValueError("语音服务返回的目录格式无效。")
    return sorted(voices.values(), key=lambda voice: (not voice["locale"].startswith("zh-"), voice["locale"], voice["id"]))


async def discover_edge():
    return online_voice_catalog(await asyncio.wait_for(edge_tts.list_voices(), timeout=12))


def discover_online():
    previous = {voice["id"]: voice for voice in confirmed_online_voices()}
    voices = asyncio.run(discover_edge())
    updated = []
    for voice in voices:
        old = previous.get(voice["id"])
        if old and (old["name"] != voice["name"] or (old.get("revision") and old["revision"] != voice.get("revision"))):
            updated.append(voice["id"])
    _write_json(DATA_DIR / "voices-edge.json", {"voices": voices})
    return voices, updated
