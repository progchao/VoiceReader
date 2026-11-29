"""高可靠防断链 TTS 引擎：单线程顺序预取 + 4 次指数退避重试 + 断点续读状态机 + 分段点播"""

import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from collections import Counter, deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field, replace
from functools import lru_cache
from pathlib import Path

from .config import (
    CACHE_DIR,
    DEFAULT_CONFIG,
    VOICES,
    auto_read_for_source,
    append_history,
    ensure_dirs,
    load_checkpoint,
    load_config,
    load_history,
    history_entry,
    update_history,
    log_error,
    save_checkpoint,
    save_voice_preferences,
    set_piper_enabled,
)
from .speech_sources import confirmed_online_voices, imported_voices, model_dir, piper_args, piper_command
from .text_processor import split_text_smartly
from .web_voices import SITE_ID, site_catalog, site_sources, site_token

RETRY_DELAYS = (0.5, 1.5, 3.0, 5.0)
VOICE_CONFIRMATION = "使用成功，你可以在主页进行切换。"
MAX_CACHE_FILES = 300
MAX_CACHE_BYTES = 64 * 1024 * 1024
CACHE_NAME = re.compile(r"[0-9a-f]{24}\.(?:mp3|aiff|wav)")
CAPTURE_IDLE_SECONDS = 3 * 60
PAUSE_IDLE_SECONDS = 5 * 60


def find_edge_tts() -> str:
    bundled_cli = Path(sys.executable).with_name("edge-tts")
    if os.access(bundled_cli, os.X_OK):
        return str(bundled_cli)
    return shutil.which("edge-tts") or ""


def voice_command(provider, voice):
    if provider == "system":
        return voice, None
    if provider == "piper":
        return f"piper:{voice}", None
    if SITE_ID.fullmatch(provider):
        command = [sys.executable]
        if not getattr(sys, "frozen", False):
            command.append(str(Path(__file__).with_name("server.py")))
        return voice, [*command, "--web-tts", provider]
    if getattr(sys, "frozen", False):
        return voice, [sys.executable, "--edge-tts"]
    executable = find_edge_tts()
    return voice, [executable] if executable else []


def local_audio_command(voice, rate, output):
    if voice.startswith("piper:"):
        executable = piper_command()
        return piper_args(executable, model_dir(voice.split(":", 1)[1]), output, rate) if executable else []
    try:
        words_per_minute = min(500, max(80, round(180 * (1 + int(rate.rstrip("%")) / 100))))
    except ValueError:
        words_per_minute = 180
    args = ["/usr/bin/say", "-r", str(words_per_minute), "-o", str(output)]
    if voice:
        args.extend(["-v", voice])
    return args


def online_audio_command(command, voice, rate, output):
    return [*command, "--voice", voice, f"--rate={rate}", "--file", "/dev/stdin", "--write-media", str(output)]


def online_payload(command, text):
    if not command or not SITE_ID.fullmatch(command[-1]):
        return text.encode("utf-8")
    provider = command[-1]
    token = site_token(provider)
    if site_catalog(provider).get("authentication") == "bearer" and not token:
        return None
    return json.dumps({"token": token, "text": text}).encode()


@lru_cache(maxsize=1)
def system_voices() -> list[dict]:
    try:
        result = subprocess.run(
            ["/usr/bin/say", "-v", "?"], capture_output=True, text=True, check=True, timeout=3
        )
    except (OSError, subprocess.SubprocessError):
        return []
    voices = [{"id": "", "name": "系统默认"}]
    seen = {""}
    for line in result.stdout.splitlines():
        voice, separator, _ = line.partition("#")
        if separator and len(voice.split()) >= 2:
            name, language = voice.rsplit(maxsplit=1)
            name = name.strip()
            if name not in seen:
                seen.add(name)
                voices.append({"id": name, "name": f"{name} · {language.replace('_', '-')}"})
    return voices


def speech_catalog(config: dict) -> list[dict]:
    authorized = config["authorized_voices"]
    groups = [("system", system_voices()), ("piper", imported_voices()), ("edge", confirmed_online_voices())]
    for site in site_sources():
        voices = site_catalog(site["id"]).get("voices", [])
        groups.append((site["id"], [{**voice, "available": not site["needs_token"]} for voice in voices]))
    catalog = [
        {"available": True, **voice,
         "id": f'{provider}:{voice["id"]}', "provider": provider,
         "authorized": f'{provider}:{voice["id"]}' in authorized}
        for provider, voices in groups
        for voice in voices
    ]
    available_ids = {voice["id"] for voice in catalog}
    for voice_id in authorized:
        if isinstance(voice_id, str) and voice_id not in available_ids:
            provider, _, name = voice_id.partition(":")
            if provider not in ("system", "piper", "edge") and not SITE_ID.fullmatch(provider):
                continue
            catalog.append({"id": voice_id, "provider": provider, "name": name or "系统默认",
                            "authorized": True, "available": False, "listed": False})
    return catalog


def authorized_voices(config: dict) -> list[dict]:
    if not config["authorized_voices"]:
        return []
    return [voice for voice in speech_catalog(config) if voice["authorized"] and voice["available"]]


def selected_voice(config: dict, voices: list[dict]) -> str:
    return next((voice["id"] for voice in voices if voice["id"] == config["selected_voice"]),
                voices[0]["id"] if voices else "")


def remote_cache_name(chunk_text, voice, rate):
    digest = hashlib.sha256(f"{voice}|{rate}|{chunk_text}".encode()).hexdigest()[:24]
    return f"{digest}.mp3"


def cache_path_for(chunk_text: str, voice: str, rate: str) -> Path:
    ensure_dirs()
    return CACHE_DIR / remote_cache_name(chunk_text, voice, rate)


def local_cache_name(chunk_text, voice, rate):
    digest = hashlib.sha256(f"system|{voice}|{rate}|{chunk_text}".encode()).hexdigest()[:24]
    extension = "wav" if voice.startswith("piper:") else "aiff"
    return f"{digest}.{extension}"


def remote_cache_voice(provider, voice):
    catalog = confirmed_online_voices() if provider == "edge" else site_catalog(provider).get("voices", [])
    published = next((entry for entry in catalog if entry["id"] == voice), {})
    name = voice if provider == "edge" else f"{provider}:{voice}"
    return f'{name}:{published["revision"]}' if published.get("revision") else name


def history_audio(item):
    segments = item.get("audio_segments")
    chunks = item.get("chunks")
    if not isinstance(segments, list) or not isinstance(chunks, list) or len(segments) != len(chunks):
        return None
    return [name if isinstance(name, str) and CACHE_NAME.fullmatch(name) else None for name in segments]


def history_local(item):
    segments = item.get("local_segments")
    if not isinstance(segments, dict):
        return {}
    return {
        index: recipe for index, recipe in segments.items()
        if isinstance(index, str) and index.isdigit() and isinstance(recipe, (list, tuple)) and len(recipe) == 2
        and isinstance(recipe[0], str) and recipe[0].startswith(("system:", "piper:"))
        and isinstance(recipe[1], str)
    }


def audio_cache_entries():
    entries = []
    try:
        with os.scandir(CACHE_DIR) as files:
            for file in files:
                try:
                    if CACHE_NAME.fullmatch(file.name) and file.is_file(follow_symlinks=False):
                        entries.append((Path(file.path), file.stat(follow_symlinks=False)))
                except FileNotFoundError:
                    continue
    except FileNotFoundError:
        pass
    return sorted(entries, key=lambda entry: (-entry[1].st_mtime_ns, entry[0].name))


def prune_audio_cache(protected=()):
    entries = audio_cache_entries()
    remaining_files = len(entries)
    remaining_bytes = sum(info.st_size for _, info in entries)
    for path, info in reversed(entries):
        if remaining_files <= MAX_CACHE_FILES and remaining_bytes <= MAX_CACHE_BYTES:
            break
        if path in protected:
            continue
        try:
            path.unlink()
        except OSError:
            continue
        remaining_files -= 1
        remaining_bytes -= info.st_size


def clean_abandoned_audio():
    for path in CACHE_DIR.iterdir():
        try:
            if path.is_symlink():
                continue
            if re.fullmatch(r"speech-[a-z0-9_]+\.mp3", path.name) and path.is_file():
                path.unlink(missing_ok=True)
            elif re.fullmatch(r"system-voice-[a-z0-9_]+", path.name) and path.is_dir():
                shutil.rmtree(path)
        except OSError:
            continue


def audio_duration(path: Path, estimate: float) -> float:
    try:
        result = subprocess.run(
            ["/usr/bin/afinfo", str(path)], capture_output=True, text=True, timeout=1, check=True,
        )
        match = re.search(r"estimated duration:\s+([0-9.]+) sec", result.stdout)
        if match and float(match[1]) > 0:
            return float(match[1])
    except (OSError, subprocess.SubprocessError):
        pass
    return estimate


def read_macos_clipboard() -> str:
    try:
        res = subprocess.run(["/usr/bin/pbpaste"], capture_output=True, text=True, timeout=2.0, check=False)
        if res.returncode == 0:
            return (res.stdout or "").strip()
    except Exception as e:
        log_error(f"pbpaste failed: {e}")
    return ""


@dataclass(frozen=True)
class ReadingItem:
    text: str
    source: str
    updated_at: str
    chunks: list[str]
    start_idx: int
    voice_override: str | None
    rate_override: str | None
    auto_clear: bool
    connection_notice: str
    archive_capture: bool = False
    id: str = field(default_factory=lambda: uuid.uuid4().hex)
    retained_audio: list[str | None] | None = None
    history_id: str | None = None
    local_segments: dict = field(default_factory=dict)


@dataclass(frozen=True)
class PendingArchive:
    deadline: float
    text: str
    source: str
    chunks: list[str] | None = None
    audio_segments: list[str | None] | None = None
    local_segments: dict = field(default_factory=dict)


class TTSManager:
    def __init__(self):
        self.lock = threading.RLock()
        self.state = "idle"  # idle | generating | playing | paused | interrupted
        self.last_error = ""
        self.current_text = ""
        self.current_document_id = uuid.uuid4().hex
        self.current_source = "Antigravity"
        self.current_updated_at = ""
        self.clipboard_imported_at_ms = 0
        self.chunks: list[str] = []
        self.current_audio: dict[int, str] = {}
        self.deleted_chunks: set[int] = set()
        self.current_local: dict = {}
        self.retained_local: dict = {}
        self.current_history_id: str | None = None
        self.retained_audio: list[str | None] | None = None
        self.retained_history_id: str | None = None
        self.current_idx = 0       # 0-based 当前/断点索引
        self.interrupted = False
        self.reading_error = False
        self.auto_clear = False
        self.idle_deadline = None
        self.play_proc = None
        self.voice_preview_ready = threading.Condition(self.lock)
        self.voice_preview_token = None
        self.voice_preview_proc = None
        self.voice_preview_playing = False
        self.voice_preview_suspended = None
        self.voice_preview_id: str | None = None
        self.playback_duration = 0.0
        self.playback_started = None
        self.playback_elapsed = 0.0
        self.playback_activity = 0
        self.last_audible_job: int | None = None
        self.reading_started_at = 0.0
        self.reading_start_delays: deque[float] = deque(maxlen=12)
        self.active_voice = ""
        self.protected_audio: Counter[Path] = Counter()
        self.active_gen_procs: set = set()
        self.job_id = 0
        self.reading_queue: deque[ReadingItem] = deque()
        self.manual_queue: deque[ReadingItem] = deque()
        self.manual_preview = False
        self.archive_capture = False
        self.completed = False
        self.pending_archives: list[PendingArchive] = []
        self._restore_checkpoint()

    def _restore_checkpoint(self):
        cp = load_checkpoint()
        if not cp:
            hist = load_history()
            if hist:
                item = hist[0]
                self.current_text = item.get("text", "")
                self.current_source = item.get("source", "Antigravity")
                self.current_updated_at = item.get("updated_at", "")
                cfg = load_config()
                self.chunks = split_text_smartly(self.current_text, int(cfg.get("chunk_chars", 260)))
                self.current_idx = 0
                self.auto_clear = self._is_capture_source(self.current_source)
                self._arm_idle_expiry_locked()
            return
        for key, queue in (("reading_queue", self.reading_queue), ("manual_queue", self.manual_queue)):
            entries = cp.get(key, [])
            for entry in entries if isinstance(entries, list) else []:
                try:
                    item = ReadingItem(**entry)
                except TypeError:
                    continue
                if (isinstance(item.text, str) and isinstance(item.source, str)
                        and isinstance(item.chunks, list) and item.chunks
                        and all(isinstance(chunk, str) for chunk in item.chunks)
                        and isinstance(item.start_idx, int)
                        and (item.retained_audio is None or
                             isinstance(item.retained_audio, list) and len(item.retained_audio) == len(item.chunks))):
                    queue.append(item)
        archives = cp.get("pending_archives", [])
        for entry in archives if isinstance(archives, list) else []:
            try:
                item = PendingArchive(**entry)
            except TypeError:
                continue
            if isinstance(item.deadline, (int, float)) and isinstance(item.text, str) and isinstance(item.source, str):
                self.pending_archives.append(item)
        self.completed = bool(cp.get("completed"))
        self.manual_preview = bool(cp.get("manual_preview")) and bool(self.manual_queue)
        self.archive_capture = bool(cp.get("archive_capture"))
        self.current_text = cp.get("text", "")
        self.current_source = cp.get("source", "Antigravity")
        self.current_updated_at = cp.get("updated_at", "")
        self.chunks = cp.get("chunks") or []
        retained = cp.get("retained_audio")
        self.retained_audio = retained if isinstance(retained, list) and len(retained) == len(self.chunks) else None
        self.current_history_id = cp.get("current_history_id")
        self.retained_history_id = cp.get("retained_history_id")
        self.current_local = history_local({"local_segments": cp.get("current_local")})
        self.retained_local = history_local({"local_segments": cp.get("retained_local")})
        recorded_audio = cp.get("current_audio")
        self.current_audio = {
            int(index): name for index, name in (recorded_audio.items() if isinstance(recorded_audio, dict) else ())
            if str(index).isdigit() and isinstance(name, str) and CACHE_NAME.fullmatch(name)
        }
        deleted = cp.get("deleted_chunks")
        self.deleted_chunks = {i for i in deleted if type(i) is int and 0 <= i < len(self.chunks)} if isinstance(deleted, list) else set()
        self.current_idx = max(0, int(cp.get("current_idx", 0)))
        self.interrupted = bool(cp.get("interrupted", False))
        self.auto_clear = cp.get(
            "auto_clear", bool(self.current_text) and self._is_capture_source(self.current_source),
        )
        self._arm_idle_expiry_locked()
        if self.idle_deadline is not None and cp.get("idle_deadline") is not None:
            self.idle_deadline = cp["idle_deadline"]
        if self.interrupted and self.chunks and self.current_idx < len(self.chunks):
            self.state = "interrupted"
            self.last_error = cp.get("last_error", "上次朗读异常中断")
            self.reading_error = cp.get("reading_error", not self.last_error.startswith("已暂停在"))
            if self.reading_error:
                self.last_error = self.last_error.split("，按 ⌥A", 1)[0]

    @staticmethod
    def _is_capture_source(source: str) -> bool:
        return source.casefold() == "antigravity" or source.startswith("粘贴导入")

    def _arm_idle_expiry_locked(self, seconds=CAPTURE_IDLE_SECONDS):
        self.idle_deadline = time.time() + seconds if self.auto_clear and self.current_text else None

    def _arm_pause_expiry_locked(self):
        self.auto_clear = True
        self._arm_idle_expiry_locked(PAUSE_IDLE_SECONDS)

    def expire_idle_document(self):
        with self.lock:
            self._expire_document_locked()

    def _expire_document_locked(self):
        now = time.time()
        pending = []
        for item in self.pending_archives:
            if item.deadline <= now:
                append_history(item.text, source=item.source, chunks=item.chunks, audio_segments=item.audio_segments,
                               local_segments=item.local_segments)
            else:
                pending.append(item)
        changed = len(pending) != len(self.pending_archives)
        self.pending_archives = pending
        if self.idle_deadline is None or now < self.idle_deadline:
            if changed:
                self._persist_checkpoint_locked()
            return
        if self.manual_preview:
            item = self.manual_queue.popleft()
            append_history(item.text, source=item.source)
        else:
            self._archive_current_locked()
        self._clear_current_locked()
        if not self._start_next_locked():
            self._show_manual_locked()
            self._persist_checkpoint_locked()

    def _clear_current_locked(self):
        self.job_id += 1
        self._kill_procs_locked()
        self.manual_preview = False
        self.completed = False
        self.current_text = self.current_updated_at = ""
        self.current_document_id = uuid.uuid4().hex
        self.chunks = []
        self.current_audio.clear()
        self.deleted_chunks.clear()
        self.current_local.clear()
        self.retained_local = {}
        self.current_history_id = self.retained_audio = self.retained_history_id = None
        self.current_idx = 0
        self.last_error = ""
        self.reading_error = False
        self.interrupted = False
        self.auto_clear = True
        self.state = "idle"
        self.idle_deadline = None

    def _persist_checkpoint_locked(self):
        save_checkpoint({
            "text": self.current_text,
            "source": self.current_source,
            "updated_at": self.current_updated_at,
            "chunks": self.chunks,
            "current_audio": self.current_audio,
            "deleted_chunks": sorted(self.deleted_chunks),
            "current_local": self.current_local,
            "retained_local": self.retained_local,
            "current_history_id": self.current_history_id,
            "retained_audio": self.retained_audio,
            "retained_history_id": self.retained_history_id,
            "current_idx": self.current_idx,
            "interrupted": self.interrupted,
            "last_error": self.last_error,
            "reading_error": self.reading_error,
            "auto_clear": self.auto_clear,
            "idle_deadline": self.idle_deadline,
            "reading_queue": [asdict(item) for item in self.reading_queue],
            "manual_queue": [asdict(item) for item in self.manual_queue],
            "manual_preview": self.manual_preview,
            "archive_capture": self.archive_capture,
            "completed": self.completed,
            "pending_archives": [asdict(item) for item in self.pending_archives],
        })

    def _playback_position_locked(self):
        running = time.monotonic() - self.playback_started if self.playback_started is not None else 0
        return min(self.playback_duration, self.playback_elapsed + running)

    def audio_storage(self) -> dict:
        with self.lock:
            entries = audio_cache_entries()
            return {
                "files": [
                    {"name": path.name, "bytes": info.st_size, "last_used_ms": info.st_mtime_ns // 1_000_000}
                    for path, info in entries
                ],
                "total_bytes": sum(info.st_size for _, info in entries),
                "max_files": MAX_CACHE_FILES,
                "max_bytes": MAX_CACHE_BYTES,
            }

    def _current_audio_segments(self):
        return [self.current_audio.get(index) for index in range(len(self.chunks))]

    def _remember_audio(self, job_id, index, audio, local_recipe=None):
        if audio is None or (local_recipe is None and (audio.parent != CACHE_DIR or not CACHE_NAME.fullmatch(audio.name))):
            return
        with self.lock:
            if job_id != self.job_id or index in self.deleted_chunks:
                return
            if local_recipe is None:
                self.current_audio[index] = audio.name
                self.current_local.pop(str(index), None)
            else:
                self.current_local[str(index)] = local_recipe
                self.current_audio.pop(index, None)
            if self.current_history_id:
                current_id = self.current_history_id
                segments = self._current_audio_segments()
                update_history(lambda items: [
                    {**item, "chunks": self.chunks, "audio_segments": segments, "local_segments": self.current_local}
                    if item.get("id") == current_id else item for item in items
                ])
            self._persist_checkpoint_locked()

    def link_legacy_history(self):
        # Older entries can be linked when the text and a known voice/rate produce one matching cache key.
        with self.lock:
            files = {path.name for path, _ in audio_cache_entries()}
            if not files:
                return
            config = load_config()
            voices = {voice["id"] for voice in authorized_voices(config)}
            voices.add("system:")
            voices.update(f'edge:{voice["id"]}' for voice in VOICES)
            rates = {config["rate"], *(f"{rate:+d}%" for rate in range(-30, 51, 5))}
            keys = []
            for voice_id in voices:
                provider, voice = voice_id.split(":", 1)
                if provider in ("system", "piper"):
                    if provider == "piper":
                        voice = voice_id
                    keys.append((True, voice))
                else:
                    keys.append((False, remote_cache_voice(provider, voice)))
                    if provider == "edge":
                        keys.append((False, voice))

            def link(items):
                updated = []
                for item in items:
                    if history_audio(item) is not None or history_local(item) or not isinstance(item.get("text"), str):
                        updated.append(item)
                        continue
                    chunks = split_text_smartly(item["text"], config["chunk_chars"])
                    audio = []
                    for chunk in chunks:
                        candidates = set()
                        for local, voice in keys:
                            for rate in rates:
                                if local:
                                    name = local_cache_name(chunk, voice, rate)
                                else:
                                    name = remote_cache_name(chunk, voice, rate)
                                if name in files:
                                    candidates.add(name)
                        audio.append(candidates.pop() if len(candidates) == 1 else None)
                    updated.append({**item, "chunks": chunks, "audio_segments": audio} if any(audio) else item)
                return updated

            update_history(link)

    def _history_view_locked(self, files, voices):
        result = []
        for item in load_history():
            audio = history_audio(item)
            local = history_local(item)
            present = any(name in files for name in (audio or []))
            local_available = any(recipe[0] in voices for recipe in local.values())
            missing_audio = any(name not in files and str(index) not in local for index, name in enumerate(audio or []))
            result.append({**item, "has_missing_audio": missing_audio, "can_restore": present or local_available})
        return result

    def _unlink_audio_locked(self, entries):
        deleted = set()
        deleted_bytes = failed = 0
        for path, info in entries:
            try:
                path.unlink()
            except FileNotFoundError:
                deleted.add(path.name)
                continue
            except OSError:
                failed += 1
                continue
            deleted.add(path.name)
            deleted_bytes += info.st_size
        return deleted, deleted_bytes, failed

    def _forget_deleted_audio_locked(self, deleted, clear_all=False):
        if not deleted and not clear_all:
            return
        remaining_files = {path.name for path, _ in audio_cache_entries()}

        def without_deleted(names):
            return [None if name in deleted else name for name in names]

        def remove_or_mark(items):
            remaining = []
            for item in items:
                audio = history_audio(item)
                if audio is None or (not clear_all and not deleted.intersection(audio)):
                    remaining.append(item)
                    continue
                legacy_local = item.get("legacy_local_history") or any(
                    isinstance(name, str) and name.endswith((".aiff", ".wav")) for name in audio
                )
                audio = without_deleted(audio)
                if history_local(item) or any(name in remaining_files for name in audio):
                    updated = {**item, "audio_segments": audio}
                    if legacy_local:
                        updated["legacy_local_history"] = True
                    remaining.append(updated)
                elif legacy_local:
                    remaining.append({key: value for key, value in item.items() if key != "audio_segments"})
            return remaining

        update_history(remove_or_mark)
        if self.retained_audio is not None:
            if clear_all or deleted.intersection(self.retained_audio):
                self.retained_audio[:] = without_deleted(self.retained_audio)
                if not self.retained_local and not any(name in remaining_files for name in self.retained_audio):
                    self._clear_current_locked()
        else:
            affected = {
                idx for idx, name in self.current_audio.items()
                if name in deleted or (clear_all and name not in remaining_files)
            }
            self.deleted_chunks.update(affected)
            self.current_audio = {idx: name for idx, name in self.current_audio.items() if idx not in affected}
            if affected and self.chunks and len(self.deleted_chunks) == len(self.chunks):
                self._clear_current_locked()

        def keep_queue(queue):
            for item in queue:
                audio = item.retained_audio
                if audio is None or (not clear_all and not deleted.intersection(audio)):
                    yield item
                    continue
                audio = without_deleted(audio)
                if item.local_segments or any(name in remaining_files for name in audio):
                    yield replace(item, retained_audio=audio)

        self.reading_queue = deque(keep_queue(self.reading_queue))
        self.manual_queue = deque(keep_queue(self.manual_queue))
        archives = []
        for archive in self.pending_archives:
            if archive.audio_segments is None or (not clear_all and not deleted.intersection(archive.audio_segments)):
                archives.append(archive)
                continue
            audio = without_deleted(archive.audio_segments)
            if archive.local_segments or any(name in remaining_files for name in audio):
                archives.append(replace(archive, audio_segments=audio))
            elif any(isinstance(name, str) and name.endswith((".aiff", ".wav")) for name in archive.audio_segments):
                archives.append(replace(archive, audio_segments=None))
        self.pending_archives = archives
        self._persist_checkpoint_locked()

    def delete_history(self, item_id):
        with self.lock:
            history = load_history()
            item = next((item for item in history if item.get("id") == item_id), None)
            if item is None:
                return
            owned = set(history_audio(item) or ()) - {None}
            shared = {name for other in history if other.get("id") != item_id for name in history_audio(other) or ()}
            same_document = item_id in (self.current_history_id, self.retained_history_id)
            if not same_document:
                shared.update(self.current_audio.values())
                shared.update(path.name for path in self.protected_audio)
                shared.update(self.retained_audio or ())
            for queued in self.reading_queue:
                if queued.history_id != item_id:
                    shared.update(queued.retained_audio or ())
            for archive in self.pending_archives:
                shared.update(archive.audio_segments or ())
            entries = [(path, info) for path, info in audio_cache_entries() if path.name in owned - shared]
            if same_document and any(
                path in self.protected_audio or path.name in self.current_audio.values() for path, _ in entries
            ):
                self._interrupt_active_locked()
            deleted, _, failed = self._unlink_audio_locked(entries)
            if failed:
                self._forget_deleted_audio_locked(deleted)
                raise OSError("could not remove associated audio")
            update_history(lambda items: [entry for entry in items if entry.get("id") != item_id])
            self.reading_queue = deque(queued for queued in self.reading_queue if queued.history_id != item_id)
            if self.current_history_id == item_id:
                self.current_history_id = None
            self._forget_deleted_audio_locked(deleted)
            self._persist_checkpoint_locked()

    def restore_history(self, item_id):
        with self.lock:
            item = next((item for item in load_history() if item.get("id") == item_id), None)
            audio = history_audio(item) if item else None
            available = {voice["id"] for voice in authorized_voices(load_config())}
            local = {index: recipe for index, recipe in history_local(item or {}).items() if recipe[0] in available}
            files = {path.name for path, _ in audio_cache_entries()}
            if not local and not any(name in files for name in (audio or [])):
                raise ValueError("这条历史朗读没有可恢复的音频或可用本机音色。")
            audio = audio or [None] * len(item["chunks"])
            restored = ReadingItem(
                item["text"], item.get("source", "历史记录"), item["updated_at"], item["chunks"],
                0, None, None, True, "", retained_audio=[name if name in files else None for name in audio],
                history_id=item_id, local_segments=local,
            )
            queued = self.state in ("playing", "generating", "paused")
            if queued:
                self.reading_queue.append(restored)
                self._persist_checkpoint_locked()
            else:
                self._start_item_locked(restored)
            return queued

    def delete_audio(self, name: str | None) -> dict:
        with self.lock:
            entries = [(path, info) for path, info in audio_cache_entries() if name is None or path.name == name]
            clearing_online_job = name is None and self.retained_audio is None and (
                self.active_voice.startswith(("edge:", "web-"))
            )
            names = {path.name for path, _ in entries}
            if (clearing_online_job or names.intersection(self.current_audio.values())
                    or any(path in self.protected_audio for path, _ in entries)):
                if self.state in ("playing", "generating", "paused"):
                    self._interrupt_active_locked()
                else:
                    self.job_id += 1
                    self._kill_procs_locked()
            deleted, deleted_bytes, failed_count = self._unlink_audio_locked(entries)
            self._forget_deleted_audio_locked(deleted, clear_all=name is None)
            return {**self.audio_storage(), "deleted_count": len(deleted),
                    "deleted_bytes": deleted_bytes, "failed_count": failed_count}

    def _interrupt_active_locked(self):
        if self.state not in ("playing", "generating", "paused"):
            return
        self.job_id += 1
        self._kill_procs_locked()
        self.state = "interrupted"
        self.interrupted = True
        self.reading_error = False
        self.last_error = ""
        self._arm_pause_expiry_locked()
        self._persist_checkpoint_locked()

    def _cached_audio(self, my_job: int, path: Path, min_size: int = 1) -> Path | None:
        with self.lock:
            if my_job != self.job_id:
                return None
            try:
                if path.is_symlink() or not path.is_file() or path.stat().st_size < min_size:
                    return None
                path.touch()
            except OSError:
                return None
            self.protected_audio[path] += 1
            return path

    def _publish_audio_locked(self, temporary: Path, target: Path):
        temporary.replace(target)
        self.protected_audio[target] += 1
        prune_audio_cache(self.protected_audio)

    def _release_audio(self, my_job: int, path: Path):
        with self.lock:
            if my_job == self.job_id and path in self.protected_audio:
                self.protected_audio[path] -= 1
                if not self.protected_audio[path]:
                    del self.protected_audio[path]

    def _kill_procs_locked(self):
        self.protected_audio.clear()
        self.playback_started = None
        self.playback_elapsed = 0.0
        self.playback_duration = 0.0
        if self.play_proc is not None:
            try:
                os.kill(self.play_proc.pid, signal.SIGCONT)
            except Exception:
                pass
            try:
                self.play_proc.terminate()
                self.play_proc.wait(timeout=1.5)
            except Exception:
                try:
                    self.play_proc.kill()
                except Exception:
                    pass
            self.play_proc = None

        for proc in list(self.active_gen_procs):
            try:
                proc.terminate()
            except Exception:
                pass
        self.active_gen_procs.clear()

    def _finish_voice_preview_locked(self):
        process = self.voice_preview_proc
        if process is not None and process.poll() is None:
            try:
                process.terminate()
                process.wait(timeout=0.5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
            except ProcessLookupError:
                pass
        suspended = self.voice_preview_suspended
        if suspended is self.play_proc and suspended is not None and self.state in ("playing", "generating"):
            try:
                os.kill(suspended.pid, signal.SIGCONT)
                if self.state == "playing":
                    self.playback_started = time.monotonic()
            except ProcessLookupError:
                pass
        self.voice_preview_token = self.voice_preview_proc = self.voice_preview_suspended = None
        self.voice_preview_id = None
        self.voice_preview_playing = False
        self.voice_preview_ready.notify_all()

    def _wait_for_voice_preview_locked(self, job_id):
        while self.voice_preview_playing and job_id == self.job_id:
            self.voice_preview_ready.wait()

    def preview_voice(self, voice_id: str):
        with self.lock:
            config = load_config()
            if not any(voice["id"] == voice_id for voice in authorized_voices(config)):
                return
            self._finish_voice_preview_locked()
            token = self.voice_preview_token = object()
            self.voice_preview_id = voice_id
            threading.Thread(target=self._run_voice_preview, args=(token, voice_id, config["rate"]), daemon=True).start()

    def _run_voice_preview(self, token, voice_id, rate):
        provider, name = voice_id.split(":", 1)
        voice, command = voice_command(provider, name)
        try:
            with tempfile.TemporaryDirectory(prefix="VoiceReader-preview-") as scratch:
                extension = "wav" if provider == "piper" else "aiff" if provider == "system" else "mp3"
                output = Path(scratch) / f"preview.{extension}"
                if command is None:
                    args = local_audio_command(voice, rate, output)
                    payload = (VOICE_CONFIRMATION + "\n").encode()
                else:
                    args = online_audio_command(command, voice, rate, output) if command else []
                    payload = online_payload(command, VOICE_CONFIRMATION)
                if not args or payload is None:
                    return
                with self.lock:
                    if token is not self.voice_preview_token:
                        return
                    process = self.voice_preview_proc = subprocess.Popen(
                        args, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    )
                process.communicate(input=payload, timeout=30)
                with self.lock:
                    if token is not self.voice_preview_token or process.returncode != 0:
                        return
                    if not output.is_file() or not output.stat().st_size:
                        return
                    if self.play_proc is not None and self.state != "paused" and self.play_proc.poll() is None:
                        try:
                            os.kill(self.play_proc.pid, signal.SIGSTOP)
                            self.voice_preview_suspended = self.play_proc
                            self.playback_elapsed = self._playback_position_locked()
                            self.playback_started = None
                        except ProcessLookupError:
                            pass
                    process = self.voice_preview_proc = subprocess.Popen(["/usr/bin/afplay", str(output)])
                    self.voice_preview_playing = True
                process.wait(timeout=15)
        except (OSError, subprocess.SubprocessError):
            pass
        finally:
            with self.lock:
                if token is self.voice_preview_token:
                    self._finish_voice_preview_locked()

    def authorize_voice(self, voice_id: str, allowed: bool, consent: bool):
        with self.lock:
            cfg = load_config()
            grants = cfg["authorized_voices"]
            if allowed:
                if voice_id.startswith(("edge:", "web-")) and consent is not True:
                    raise ValueError("请确认在线合成时可以向此服务发送文本。")
                if not any(voice["id"] == voice_id and voice["available"] for voice in speech_catalog(cfg)):
                    raise ValueError("该音色当前不可用。")
                if voice_id not in grants:
                    grants = [*grants, voice_id]
            else:
                grants = [grant for grant in grants if grant != voice_id]
            cfg["authorized_voices"] = grants
            save_voice_preferences(grants, selected_voice(cfg, authorized_voices(cfg)))
            if not allowed:
                if self.voice_preview_id == voice_id:
                    self._finish_voice_preview_locked()
                if self.active_voice == voice_id:
                    self._interrupt_active_locked()

    def change_piper_enabled(self, enabled: bool):
        with self.lock:
            set_piper_enabled(enabled)
            if not enabled:
                if self.voice_preview_id and self.voice_preview_id.startswith("piper:"):
                    self._finish_voice_preview_locked()
                if self.active_voice.startswith("piper:"):
                    self._interrupt_active_locked()

    def choose_voice(self, voice_id: str):
        with self.lock:
            cfg = load_config()
            if not any(voice["id"] == voice_id for voice in authorized_voices(cfg)):
                raise ValueError("只能选择已授权且可用的音色。")
            save_voice_preferences(cfg["authorized_voices"], voice_id)

    def shutdown(self):
        with self.lock:
            self.job_id += 1
            self._kill_procs_locked()
            self._finish_voice_preview_locked()

    def pause(self) -> bool:
        with self.lock:
            if self.state == "playing" and self.play_proc and self.play_proc.poll() is None:
                try:
                    os.kill(self.play_proc.pid, signal.SIGSTOP)
                    self.playback_elapsed = self._playback_position_locked()
                    self.playback_started = None
                    self.state = "paused"
                    self._arm_pause_expiry_locked()
                    self._persist_checkpoint_locked()
                    return True
                except Exception as e:
                    self.last_error = f"暂停失败: {e}"
            return False

    def resume(self) -> bool:
        with self.lock:
            self._expire_document_locked()
            if self.state == "paused" and self.play_proc and self.play_proc.poll() is None:
                try:
                    if self.voice_preview_playing:
                        self._finish_voice_preview_locked()
                    os.kill(self.play_proc.pid, signal.SIGCONT)
                    self.playback_started = time.monotonic()
                    self.state = "playing"
                    self.playback_activity += 1
                    self.idle_deadline = None
                    self._persist_checkpoint_locked()
                    return True
                except Exception as e:
                    self.last_error = f"继续失败: {e}"
            return False

    def toggle_pause(self):
        with self.lock:
            self._expire_document_locked()
            st = self.state
        if st == "playing":
            self.pause()
        elif st == "paused":
            self.resume()
        elif st == "generating":
            # 合成中按暂停，记录断点并进入中断态，方便随时续读
            with self.lock:
                self.job_id += 1
                self._kill_procs_locked()
                self.state = "interrupted"
                self.interrupted = True
                self.last_error = f"已暂停在第 {self.current_idx + 1}/{len(self.chunks)} 段，按 ⌥A 接续朗读"
                self._arm_pause_expiry_locked()
                self._persist_checkpoint_locked()

    def play_or_resume(self):
        """开始朗读，或继续由用户暂停的文稿。"""
        with self.lock:
            self._expire_document_locked()
            if self.reading_error:
                return
            st = self.state
            has_chunks = bool(self.chunks)
            resume_idx = 0 if self.completed else self.current_idx
            is_interrupted = self.interrupted
            text = self.current_text
            source = self.current_source
            auto_clear = self.auto_clear
            if st not in ("paused", "playing", "generating"):
                if has_chunks:
                    self._start_from_chunk_locked(resume_idx if is_interrupted or resume_idx > 0 else 0)
                    return
                if self._start_next_locked():
                    return
                if self.manual_queue:
                    self._show_manual_locked()
                    self._start_from_chunk_locked(0)
                    return

        if st == "paused":
            self.resume()
            return
        if st in ("playing", "generating"):
            return

        if text:
            self.speak(text, source=source, start_idx=0, record_history=False,
                       auto_clear=auto_clear, queue_if_busy=False)
            return
        if auto_clear:
            return

        hist = load_history()
        if hist:
            item = hist[0]
            self.speak(item["text"], source=item.get("source", "历史记录"), start_idx=0,
                       record_history=False, queue_if_busy=False)

    def replay(self):
        """强制从第 1 段重新朗读（⌥D）"""
        with self.lock:
            self._expire_document_locked()
            if self.reading_error:
                return
            has_chunks = bool(self.chunks)
            text = self.current_text
            source = self.current_source
            auto_clear = self.auto_clear
            if has_chunks:
                self._start_from_chunk_locked(0)
                return
        if text:
            self.speak(text, source=source, start_idx=0, record_history=False,
                       auto_clear=auto_clear, queue_if_busy=False)
            return
        if auto_clear:
            return
        hist = load_history()
        if hist:
            item = hist[0]
            self.speak(item["text"], source=item.get("source", "历史记录"), start_idx=0,
                       record_history=False, queue_if_busy=False)

    def jump_to(self, chunk_idx: int):
        """点击任意分段直接从该段开始朗读"""
        self.start_from_chunk(chunk_idx)

    def retry_reading(self, document_id: str, chunk_index: int, failed_job_id: int) -> int | None:
        with self.lock:
            self._expire_document_locked()
            if (not self.reading_error or self.current_document_id != document_id
                    or self.current_idx != chunk_index or self.job_id != failed_job_id
                    or not 0 <= chunk_index < len(self.chunks)):
                return None
            if self.retained_audio is None and not authorized_voices(load_config()):
                return None
            self._start_from_chunk_locked(chunk_index)
            return self.job_id if self.state == "generating" else None

    def _cancelled_entry(self, item):
        return history_entry(item.text, item.source, outcome="cancelled", chunks=item.chunks,
                             audio_segments=item.retained_audio, local_segments=item.local_segments)

    def clear_document(self, document_id: str, *, advance_queue: bool = False):
        with self.lock:
            if not self.current_text or self.current_document_id != document_id:
                return
            append_history(
                self.current_text, source=self.current_source, outcome="cancelled",
                chunks=self.chunks,
                audio_segments=self._current_audio_segments() if self.retained_audio is None else self.retained_audio,
                local_segments=self.current_local if self.retained_audio is None else self.retained_local,
            )
            if self.manual_preview:
                self.manual_queue.popleft()
            self.archive_capture = False
            self._clear_current_locked()
            if advance_queue and not self._start_next_locked():
                self._show_manual_locked()
            self._persist_checkpoint_locked()

    def cancel_queued(self, item_id: str):
        with self.lock:
            self._expire_document_locked()
            for queue in (self.reading_queue, self.manual_queue):
                for index, item in enumerate(queue):
                    if item.id != item_id:
                        continue
                    update_history(lambda items: [self._cancelled_entry(item), *items])
                    del queue[index]
                    if queue is self.manual_queue and index == 0 and self.manual_preview:
                        self._clear_current_locked()
                        self._show_manual_locked()
                    self._persist_checkpoint_locked()
                    return

    def clear_queue(self):
        with self.lock:
            cancelled = [self._cancelled_entry(item) for item in (*self.reading_queue, *self.manual_queue)]
            if cancelled:
                update_history(lambda items: [*reversed(cancelled), *items])
            self.reading_queue.clear()
            self.manual_queue.clear()
            if self.manual_preview:
                self._clear_current_locked()
            self._persist_checkpoint_locked()

    def clear_history(self):
        with self.lock:
            update_history(lambda items: [])
            self.pending_archives.clear()
            self.current_history_id = None
            if self.completed:
                self.archive_capture = False
            self._persist_checkpoint_locked()

    def _start_next_locked(self) -> bool:
        if not self.reading_queue or (self.reading_queue[0].retained_audio is None and not authorized_voices(load_config())):
            return False
        self._start_item_locked(self.reading_queue.popleft())
        return True

    def _archive_current_locked(self):
        if self.archive_capture and self.current_text:
            append_history(self.current_text, source=self.current_source, chunks=self.chunks,
                           audio_segments=self._current_audio_segments(), local_segments=self.current_local)
        self.archive_capture = False

    def _retire_current_locked(self):
        if self.archive_capture and self.current_text:
            self.pending_archives.append(PendingArchive(
                self.idle_deadline or time.time() + CAPTURE_IDLE_SECONDS,
                self.current_text, self.current_source, self.chunks, self._current_audio_segments(), dict(self.current_local),
            ))
        self.archive_capture = False

    def _set_document_locked(self, item: ReadingItem):
        self.completed = False
        self.current_text = item.text
        self.current_document_id = item.id
        self.current_source = item.source
        self.current_updated_at = item.updated_at
        self.chunks = item.chunks
        self.current_audio.clear()
        self.deleted_chunks.clear()
        self.current_local.clear()
        self.current_history_id = None
        self.retained_audio = item.retained_audio
        self.retained_local = history_local({"local_segments": item.local_segments})
        self.retained_history_id = item.history_id
        self.auto_clear = item.auto_clear

    def _show_manual_locked(self):
        if not self.manual_queue:
            return
        self.manual_preview = True
        self._set_document_locked(self.manual_queue[0])
        self.current_idx = 0
        self._arm_idle_expiry_locked()

    def _start_item_locked(self, item: ReadingItem):
        self._retire_current_locked()
        self.manual_preview = False
        self._set_document_locked(item)
        self.archive_capture = item.archive_capture
        self._start_from_chunk_locked(
            item.start_idx, item.voice_override, item.rate_override, item.connection_notice,
        )

    def start_from_chunk(self, start_idx: int, voice_override: str = None, rate_override: str = None):
        with self.lock:
            self._expire_document_locked()
            self._start_from_chunk_locked(start_idx, voice_override, rate_override)

    def _start_from_chunk_locked(
        self, start_idx: int, voice_override: str = None, rate_override: str = None,
        connection_notice: str = "",
    ):
        if not self.chunks:
            return
        cfg = load_config()
        voices = authorized_voices(cfg)
        if not voices and self.retained_audio is None:
            self.job_id += 1
            self._kill_procs_locked()
            self.state = "interrupted"
            self.interrupted = True
            self.last_error = ""
            self.reading_error = False
            self.current_idx = max(0, min(int(start_idx), len(self.chunks) - 1))
            self._arm_idle_expiry_locked()
            self._persist_checkpoint_locked()
            return
        voice_id = voice_override if any(voice["id"] == voice_override for voice in voices) else selected_voice(cfg, voices)
        provider, voice = voice_id.split(":", 1) if voice_id and self.retained_audio is None else ("system", "")
        if self.manual_preview:
            item = self.manual_queue.popleft()
            self.manual_preview = False
            self.archive_capture = True
            connection_notice = item.connection_notice
        clamped = max(0, min(int(start_idx), len(self.chunks) - 1))
        rate = rate_override or cfg.get("rate", DEFAULT_CONFIG["rate"])

        self.job_id += 1
        self._kill_procs_locked()
        self.current_idx = clamped
        self.completed = False
        self.interrupted = False
        self.last_error = ""
        self.reading_error = False
        self.idle_deadline = None
        self.state = "generating"
        self.reading_started_at = time.monotonic()
        self.active_voice = voice_id if self.retained_audio is None else ""
        self._persist_checkpoint_locked()

        threading.Thread(
            target=self._worker,
            args=(
                self.job_id,
                list(self.chunks),
                clamped,
                rate,
                provider,
                voice,
                connection_notice,
            ),
            kwargs={"retained_audio": self.retained_audio, "retained_local": self.retained_local} if self.retained_audio is not None else {},
            daemon=True,
        ).start()

    def load_document(
        self, text: str, source: str = "手动粘贴", record_history: bool = True, auto_clear: bool = False,
    ) -> dict:
        text = (text or "").strip()
        if not text:
            return self.status()
        cfg = load_config()
        chunks = split_text_smartly(text, int(cfg.get("chunk_chars", 260)))
        now = time.strftime("%Y-%m-%d %H:%M:%S")
        if record_history:
            item = append_history(text, source=source)
            now = item["updated_at"]

        with self.lock:
            self.job_id += 1
            self._kill_procs_locked()
            self._retire_current_locked()
            self.manual_preview = False
            self.completed = False
            self.current_text = text
            self.current_document_id = uuid.uuid4().hex
            self.current_source = source
            self.current_updated_at = now
            self.chunks = chunks
            self.current_audio.clear()
            self.deleted_chunks.clear()
            self.current_local.clear()
            self.retained_local = {}
            self.retained_audio = self.retained_history_id = None
            self.current_history_id = item["id"] if record_history else None
            self.current_idx = 0
            self.interrupted = False
            self.last_error = ""
            self.state = "idle"
            self.reading_error = False
            self.auto_clear = auto_clear
            self._arm_idle_expiry_locked()
            self._persist_checkpoint_locked()
        return self.status()

    def speak(
        self,
        text: str,
        source: str = "手动粘贴",
        voice_override: str = None,
        rate_override: str = None,
        start_idx: int = 0,
        record_history: bool = True,
        auto_clear: bool = False,
        connection_notice: str = "",
        queue_if_busy: bool = True,
        archive_capture: bool = False,
    ) -> bool:
        text = (text or "").strip()
        if not text:
            return False
        cfg = load_config()
        chunks = split_text_smartly(text, int(cfg.get("chunk_chars", 260)))
        if not chunks:
            with self.lock:
                self.last_error = "当前文本无可朗读的有效文字内容"
            return False

        with self.lock:
            self._expire_document_locked()
            now = time.strftime("%Y-%m-%d %H:%M:%S")
            item = ReadingItem(
                text, source, now, chunks, start_idx, voice_override, rate_override,
                auto_clear, connection_notice, archive_capture or record_history,
            )
            busy = self.state in ("generating", "playing", "paused", "interrupted") or bool(self.reading_queue)
            if queue_if_busy and cfg["queue_reading"] and busy:
                self.reading_queue.append(item)
                if self.state == "idle":
                    self._start_next_locked()
                else:
                    self._persist_checkpoint_locked()
            else:
                self._start_item_locked(item)
        return True

    def ingest_from_app(self, text: str, source: str = "Antigravity", connection_notice: str = ""):
        """由外部软件钩子（如 Antigravity Stop Hook）推送新输出"""
        text = (text or "").strip()
        if not text:
            return
        cfg = load_config()
        if auto_read_for_source(source, cfg):
            self.speak(text, source=source, record_history=False, auto_clear=True,
                       connection_notice=connection_notice, archive_capture=True)
            return

        chunks = split_text_smartly(text, int(cfg.get("chunk_chars", 260)))
        if not chunks:
            return
        item = ReadingItem(text, source, time.strftime("%Y-%m-%d %H:%M:%S"), chunks, 0,
                           None, None, True, connection_notice, True)
        with self.lock:
            self._expire_document_locked()
            self.manual_queue.append(item)
            if self.state == "idle" and not self.reading_queue and not self.manual_preview:
                self._retire_current_locked()
                self._show_manual_locked()
            self._persist_checkpoint_locked()

    def import_clipboard(self, auto_play: bool = True) -> dict:
        """读取系统剪贴板文本并导入朗读（导入粘贴按钮 / ⌥F）"""
        clip = read_macos_clipboard()
        if not clip:
            with self.lock:
                self.last_error = "剪贴板为空，请先在其他软件中复制（⌘C）要朗读的文字"
            return {**self.status(), "imported": False}
        source_label = "粘贴导入"
        if auto_play:
            imported = self.speak(clip, source=source_label, start_idx=0, record_history=True, auto_clear=True)
        else:
            self.load_document(clip, source=source_label, record_history=True, auto_clear=True)
            imported = True
        if imported:
            with self.lock:
                self.clipboard_imported_at_ms = time.time_ns() // 1_000_000
        return {**self.status(), "imported": imported}

    def _synthesize_system_chunk(self, my_job: int, text: str, voice: str, rate: str, output: Path):
        args = local_audio_command(voice, rate, output)
        if not args:
            return None, "Piper 本机引擎不可用"
        with self.lock:
            if my_job != self.job_id:
                return None, ""
            try:
                process = subprocess.Popen(
                    args, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
                )
            except OSError:
                return None, "无法启动本机语音"
            self.active_gen_procs.add(process)
        try:
            process.communicate(input=(text + "\n").encode("utf-8"), timeout=60)
        except subprocess.TimeoutExpired:
            process.kill()
            process.communicate()
            return None, "本机语音合成超时"
        finally:
            with self.lock:
                self.active_gen_procs.discard(process)
        with self.lock:
            if my_job != self.job_id:
                return None, ""
            if process.returncode == 0 and output.is_file() and output.stat().st_size > 54:
                return output, ""
        return None, "本机音色不可用，请在「语音包」选择系统默认或已安装的音色"

    def _synthesize_chunk(
        self, my_job: int, chunk_text: str, voice: str, rate: str, online_command: list[str] | None,
        *, local_output: Path | None = None,
    ) -> tuple[Path | None, str]:
        if online_command is None:
            if local_output is None:
                return None, "没有可用的临时音频文件"
            return self._synthesize_system_chunk(my_job, chunk_text, voice, rate, local_output)
        provider = online_command[-1] if online_command and SITE_ID.fullmatch(online_command[-1]) else "edge"
        payload = online_payload(online_command, chunk_text)
        if payload is None:
            return None, "请先在「语音包」填写此网站的访问令牌"
        target_mp3 = cache_path_for(chunk_text, remote_cache_voice(provider, voice), rate)
        if cached := self._cached_audio(my_job, target_mp3):
            return cached, ""

        if not online_command:
            return None, "未找到 edge-tts 可执行文件"

        last_err = ""
        # 最多 4 次重试（含首次共 5 次尝试），指数退避防止瞬时限流或网络抖动
        total_attempts = 1 + len(RETRY_DELAYS)
        for attempt in range(total_attempts):
            with self.lock:
                if my_job != self.job_id:
                    return None, ""
            tmp_mp3 = None
            proc = None
            try:
                ensure_dirs()
                fd, tmp_mp3 = tempfile.mkstemp(prefix="speech-", suffix=".mp3", dir=str(CACHE_DIR))
                os.close(fd)
                with self.lock:
                    if my_job != self.job_id:
                        os.remove(tmp_mp3)
                        return None, ""
                    proc = subprocess.Popen(
                        online_audio_command(online_command, voice, rate, tmp_mp3),
                        stdin=subprocess.PIPE,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.PIPE,
                    )
                    self.active_gen_procs.add(proc)

                _, stderr_data = proc.communicate(input=payload, timeout=28)
                with self.lock:
                    self.active_gen_procs.discard(proc)
                    if my_job != self.job_id:
                        try:
                            os.remove(tmp_mp3)
                        except Exception:
                            pass
                        return None, ""

                    if proc.returncode == 0 and os.path.exists(tmp_mp3) and os.path.getsize(tmp_mp3) > 0:
                        self._publish_audio_locked(Path(tmp_mp3), target_mp3)
                        return target_mp3, ""

                try:
                    os.remove(tmp_mp3)
                except Exception:
                    pass
                lines = (stderr_data or b"").decode(errors="ignore").strip().splitlines()
                last_err = lines[-1] if lines else "edge-tts 合成失败"
            except subprocess.TimeoutExpired:
                if proc is not None:
                    try:
                        proc.kill()
                        proc.communicate()
                    except OSError:
                        pass
                    with self.lock:
                        self.active_gen_procs.discard(proc)
                if tmp_mp3 and os.path.exists(tmp_mp3):
                    try:
                        os.remove(tmp_mp3)
                    except Exception:
                        pass
                last_err = "网络请求超时"
            except Exception as e:
                if tmp_mp3 and os.path.exists(tmp_mp3):
                    try:
                        os.remove(tmp_mp3)
                    except Exception:
                        pass
                last_err = f"合成异常: {e}"

            log_error(f"chunk synthesis attempt {attempt + 1}/{total_attempts} failed: {last_err}")
            if attempt < len(RETRY_DELAYS):
                # 睡眠期间每秒检查是否被用户打断
                delay = RETRY_DELAYS[attempt]
                end_t = time.monotonic() + delay
                while time.monotonic() < end_t:
                    with self.lock:
                        if my_job != self.job_id:
                            return None, ""
                    time.sleep(0.15)

        return None, last_err

    def _play_connection_notice(self, my_job: int, text: str, voice: str, rate: str, online_command, local_output=None):
        audio, error = self._synthesize_chunk(my_job, text, voice, rate, online_command, local_output=local_output)
        with self.lock:
            self._wait_for_voice_preview_locked(my_job)
            if my_job != self.job_id:
                return
            if audio is None:
                log_error(f"connection notice synthesis failed: {error}")
                return
            try:
                process = subprocess.Popen(["/usr/bin/afplay", str(audio)])
            except OSError as error:
                log_error(f"connection notice could not start: {error}")
                return
            self.play_proc = process
        result = process.wait()
        self._release_audio(my_job, audio)
        if result != 0:
            log_error("connection notice did not finish")

    def _worker(
        self,
        my_job: int,
        chunks: list[str],
        start_idx: int,
        rate: str,
        provider: str,
        selected_name: str,
        connection_notice: str = "",
        retained_audio: list[str | None] | None = None,
        retained_local: dict | None = None,
    ):
        with self.lock:
            if my_job != self.job_id:
                return
            skipped = frozenset(self.deleted_chunks)
        voice, online_command = voice_command(provider, selected_name)
        total = len(chunks)
        local = retained_local or {}
        scratch = None
        if (retained_audio is None and online_command is None) or local:
            try:
                ensure_dirs()
                scratch = tempfile.TemporaryDirectory(prefix="system-voice-", dir=CACHE_DIR)
            except OSError:
                with self.lock:
                    if my_job == self.job_id:
                        self._mark_reading_error_locked("无法创建本机朗读的临时音频。")
                return

        def local_path(slot, voice_name):
            if scratch is None:
                return None
            extension = "wav" if voice_name.startswith("piper:") else "aiff"
            return Path(scratch.name) / f"{slot}.{extension}"

        # 单线程顺序预取：彻底杜绝并发打爆微软接口导致的 403/断连
        executor = ThreadPoolExecutor(max_workers=1)
        futures = {}

        def prepare_chunk(index):
            output = local_path(index, voice)
            path, error = self._synthesize_chunk(my_job, chunks[index], voice, rate, online_command, local_output=output)
            recipe = (f"{provider}:{selected_name}", rate) if online_command is None else None
            self._remember_audio(my_job, index, path, recipe)
            return path, error

        def schedule_prefetch(from_idx: int):
            if retained_audio is not None:
                return
            for k in range(from_idx, min(total, from_idx + 3)):
                if k not in futures and k not in skipped:
                    futures[k] = executor.submit(prepare_chunk, k)

        try:
            if connection_notice:
                self._play_connection_notice(my_job, connection_notice, voice, rate, online_command, local_path("notice", voice))
            schedule_prefetch(start_idx)

            for idx in range(start_idx, total):
                with self.lock:
                    if my_job != self.job_id:
                        return
                    self.current_idx = idx
                    self._persist_checkpoint_locked()
                    self.state = "generating"
                    self.play_proc = None
                    self.playback_started = None
                    self.playback_elapsed = 0.0
                    self.playback_duration = 0.0
                    if retained_audio is not None:
                        self.active_voice = ""

                if retained_audio is None:
                    schedule_prefetch(idx + 1)
                    if idx in skipped:
                        continue
                    mp3_path, err_msg = futures.pop(idx).result()
                else:
                    name = retained_audio[idx]
                    mp3_path = self._cached_audio(my_job, CACHE_DIR / name) if isinstance(name, str) and CACHE_NAME.fullmatch(name) else None
                    recipe = local.get(str(idx))
                    if mp3_path is None and recipe:
                        local_id, local_rate = recipe
                        with self.lock:
                            if my_job != self.job_id:
                                return
                            if not any(entry["id"] == local_id for entry in authorized_voices(load_config())):
                                continue
                            self.active_voice = local_id
                        local_provider, local_name = local_id.split(":", 1)
                        local_voice, _ = voice_command(local_provider, local_name)
                        mp3_path, _ = self._synthesize_system_chunk(
                            my_job, chunks[idx], local_voice, local_rate, local_path(idx, local_voice),
                        )
                    if mp3_path is None:
                        continue
                    err_msg = ""

                estimate = max(0.4, len(chunks[idx]) / 5)
                if mp3_path is not None and mp3_path.exists():
                    args = ["/usr/bin/afplay", str(mp3_path)]
                    duration = audio_duration(mp3_path, estimate)
                    playback_notice = ""
                else:
                    # 发生断链：记录当前分段的断点。
                    with self.lock:
                        if my_job == self.job_id:
                            self._mark_reading_error_locked(
                                f"第 {idx + 1}/{total} 段合成中断（{err_msg}）"
                            )
                    return

                with self.lock:
                    self._wait_for_voice_preview_locked(my_job)
                    if my_job != self.job_id:
                        return
                    try:
                        play_proc = subprocess.Popen(args)
                    except OSError as error:
                        self._mark_reading_error_locked(f"第 {idx + 1}/{total} 段无法播放（{error}）")
                        return
                    self.play_proc = play_proc
                    self.playback_duration = duration
                    self.playback_started = time.monotonic()
                    self.state = "playing"
                    if self.last_audible_job != my_job:
                        self.reading_start_delays.append(self.playback_started - self.reading_started_at)
                        self.last_audible_job = my_job
                        self.playback_activity += 1
                    self.last_error = playback_notice
                result = play_proc.wait()
                self._release_audio(my_job, mp3_path)
                if scratch is not None and mp3_path.parent == Path(scratch.name):
                    mp3_path.unlink(missing_ok=True)
                if result != 0:
                    with self.lock:
                        if my_job == self.job_id:
                            self._mark_reading_error_locked(f"第 {idx + 1}/{total} 段播放中断")
                    return

            # 全部段落顺利读完
            with self.lock:
                if my_job == self.job_id:
                    self.play_proc = None
                    self.state = "idle"
                    self.completed = True
                    self.interrupted = False
                    self.last_error = ""
                    self.auto_clear = True
                    self._arm_idle_expiry_locked()
                    if not self._start_next_locked():
                        if self.manual_queue:
                            self._retire_current_locked()
                            self._show_manual_locked()
                        self._persist_checkpoint_locked()
        except Exception as error:
            log_error(f"reading job {my_job} failed: {error}")
            with self.lock:
                if my_job == self.job_id:
                    self._kill_procs_locked()
                    self._mark_reading_error_locked(f"第 {self.current_idx + 1}/{total} 段朗读中断")
        finally:
            executor.shutdown(wait=scratch is not None, cancel_futures=True)
            if scratch is not None:
                scratch.cleanup()
            with self.lock:
                if my_job == self.job_id:
                    self.protected_audio.clear()
                    prune_audio_cache()

    def _mark_reading_error_locked(self, message: str):
        self.interrupted = True
        self.reading_error = True
        self.state = "interrupted"
        self.last_error = message
        self._arm_idle_expiry_locked()
        self._persist_checkpoint_locked()

    def _queue_view_locked(self, queue, files):
        return [
            {"id": item.id, "source": item.source, "preview": " ".join(item.text[:96].split()),
             "has_missing_audio": any(
                 name not in files and str(index) not in item.local_segments
                 for index, name in enumerate(item.retained_audio or [])
             )}
            for item in queue
        ]

    def playback_activity_status(self) -> dict:
        with self.lock:
            return {
                "playback_activity": self.playback_activity,
                "last_audible_job": self.last_audible_job,
            }

    def floating_reading_status(self) -> dict:
        with self.lock:
            active = self.state in ("playing", "paused")
            starting = self.state == "generating" and self.last_audible_job != self.job_id
            return {
                "state": self.state,
                "document_id": self.current_document_id,
                "job": self.job_id,
                "completed": self.completed,
                "starting": starting,
                "waited": time.monotonic() - self.reading_started_at if starting else 0,
                "startup_average": (sum(self.reading_start_delays) / len(self.reading_start_delays)
                                    if self.reading_start_delays else 1.0),
                "playback_activity": self.playback_activity,
                "last_audible_job": self.last_audible_job,
                "index": self.current_idx,
                "total": len(self.chunks),
                "duration": self.playback_duration if active else 0,
                "elapsed": self._playback_position_locked() if active else 0,
                "chunk": self.chunks[self.current_idx] if self.state == "playing"
                         and 0 <= self.current_idx < len(self.chunks) else "",
            }

    def status(self) -> dict:
        cfg = load_config()
        with self.lock:
            self._expire_document_locked()
            total = len(self.chunks)
            voices = authorized_voices(cfg)
            files = {path.name for path, _ in audio_cache_entries()}
            voice_ids = {voice["id"] for voice in voices}
            return {
                "state": self.state,
                "document_id": self.current_document_id,
                "reading_error": self.reading_error,
                "reading_job_id": self.job_id,
                # Remains visible to status polling even after a brief reading has ended.
                "playback_activity": self.playback_activity,
                "last_audible_job": self.last_audible_job,
                "playback": {
                    "id": f"{self.job_id}:{self.current_idx}",
                    "duration": self.playback_duration,
                    "elapsed": self._playback_position_locked(),
                } if self.state in ("playing", "paused") else None,
                "interrupted": self.interrupted,
                "completed": self.completed,
                "chunk_index": (self.current_idx + 1) if total > 0 else 0,
                "chunk_total": total,
                "current_idx": self.current_idx,
                "chunks": self.chunks,
                "missing_chunks": sorted(self.deleted_chunks) if self.retained_audio is None else [
                    index for index, name in enumerate(self.retained_audio)
                    if name not in files and self.retained_local.get(str(index), ("",))[0] not in voice_ids
                ],
                "text": self.current_text,
                "source": self.current_source,
                "updated_at": self.current_updated_at,
                "clipboard_imported_at_ms": self.clipboard_imported_at_ms,
                "last_error": self.last_error,
                "config": cfg,
                "history": self._history_view_locked(files, voice_ids),
                "queue": self._queue_view_locked(self.reading_queue, files),
                "manual_queue": self._queue_view_locked(self.manual_queue, files),
                "manual_preview": self.manual_preview,
                "voices": voices,
                "selected_voice": selected_voice(cfg, voices),
            }
