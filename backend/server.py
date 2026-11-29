#!/usr/bin/env python3
"""VoiceReader 本地 HTTP API 与静态前端服务 (127.0.0.1:18765)"""

import json
import mimetypes
import signal
import sys
import threading
from collections import OrderedDict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

PROJECT_ROOT = (Path(sys.executable).resolve().parents[1] if getattr(sys, "frozen", False)
                else Path(__file__).resolve().parent.parent)
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.config import ensure_dirs, load_config, set_source_auto_read, update_config
from backend.integrations import (
    LOCAL_PORT,
    PROVIDERS,
    accept_registered_reply,
    connection_prompt,
    disconnect_legacy_source,
    disconnect_registered_source,
    is_configured,
    is_revoked,
    record_reply,
    register_source,
    registered_integrations,
    report_registered_state,
)
from backend.speech_sources import discover_online, import_voice, piper_state
from backend.web_voices import SITE_ID, discover_site, refresh_site, set_site_token, site_sources, web_voice_cli
from backend.tts_engine import (
    CACHE_NAME, TTSManager, clean_abandoned_audio, prune_audio_cache, speech_catalog, system_voices,
)

HOST = "127.0.0.1"
PORT = LOCAL_PORT
LOCAL_ADDRESSES = {f"{host}:{PORT}" for host in (HOST, "localhost")}
FRONTEND_DIR = PROJECT_ROOT / "frontend"

MANAGER = TTSManager()
RECEIVED_MESSAGES: OrderedDict[tuple[str, str], None] = OrderedDict()
REPLY_LOCK = threading.Lock()


def ingest_hook_reply(provider_id, text, registered=None):
    source, first = registered if registered else (PROVIDERS[provider_id].name, record_reply(provider_id))
    if first:
        trigger = (
            "通过 VoiceReader 启动的 DeepSeek Harness 任务完成后"
            if provider_id == "deepseek-headless"
            else f"{source}的主对话生成回复后"
        )
        notice = (
            f"已连接成功。以后，{trigger}，"
            "VoiceReader 会按软件卡片里的自动朗读设置处理回复。"
        )
        MANAGER.ingest_from_app(text, source=source, connection_notice=notice)
    else:
        MANAGER.ingest_from_app(text, source=source)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        pass

    def _send(self, raw: bytes, mime: str, code: int = 200):
        self.send_response(code)
        self.send_header("Content-Type", mime)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _send_json(self, obj: dict, code: int = 200):
        self._send(json.dumps(obj, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8", code)

    def _send_integrations(self):
        self._send_json({"integrations": registered_integrations(), "prompt": connection_prompt()})

    def _send_file(self, file_path: Path):
        if not file_path.exists() or not file_path.is_file():
            self._send_json({"error": "not found"}, 404)
            return
        mime, _ = mimetypes.guess_type(str(file_path))
        if not mime:
            mime = "application/octet-stream"
        if mime.startswith("text/") or mime in ("application/javascript", "image/svg+xml"):
            mime = f"{mime}; charset=utf-8"
        self._send(file_path.read_bytes(), mime)

    def _read_json(self) -> dict:
        length = int(self.headers.get("Content-Length", "0"))
        if length < 0:
            raise ValueError
        if length == 0:
            return {}
        body = json.loads(self.rfile.read(length))
        if not isinstance(body, dict):
            raise ValueError
        return body

    def _is_local_request(self):
        host = self.headers.get("Host")
        origin = self.headers.get("Origin")
        return host in LOCAL_ADDRESSES and (origin is None or origin == f"http://{host}")

    def do_GET(self):
        if not self._is_local_request():
            self._send_json({"error": "invalid local origin"}, 403)
            return
        path = urlparse(self.path).path
        if path in ("/", "/index.html"):
            self._send_file(FRONTEND_DIR / "index.html")
        elif path in ("/styles.css", "/floating-views.css", "/reading-controls.js", "/floating-views.js", "/app.js"):
            self._send_file(FRONTEND_DIR / path.lstrip("/"))
        elif path == "/icon.svg":
            self._send_file(PROJECT_ROOT / "assets" / "icon.svg")
        elif path == "/api/health":
            self._send_json({"app": "VoiceReader"})
        elif path == "/api/audio-storage":
            self._send_json(MANAGER.audio_storage())
        elif path == "/api/speech/voices":
            if urlparse(self.path).query == "refresh=1":
                system_voices.cache_clear()
            self._send_json({"voices": speech_catalog(load_config()), "sites": site_sources(), "piper": piper_state()})
        elif path == "/api/speech/piper":
            self._send_json(piper_state())
        elif path == "/api/status":
            self._send_json(MANAGER.status())
        elif path == "/api/playback-activity":
            self._send_json(MANAGER.playback_activity_status())
        elif path == "/api/floating-reading":
            self._send_json(MANAGER.floating_reading_status())
        elif path == "/api/integrations":
            self._send_integrations()
        else:
            self._send_json({"error": "not found"}, 404)

    def do_POST(self):
        if not self._is_local_request() or self.headers.get_content_type() != "application/json":
            self._send_json({"error": "expected a local JSON request"}, 403)
            return
        path = urlparse(self.path).path
        try:
            body = self._read_json()
        except (ValueError, OSError):
            self._send_json({"error": "expected a JSON object"}, 400)
            return

        if path == "/api/config":
            update_config(body)
            self._send_json(MANAGER.status())
        elif path == "/api/speech/discover":
            provider, url = body.get("provider"), body.get("url")
            if not isinstance(provider, str):
                self._send_json({"error": "请选择语音来源。"}, 400)
                return
            try:
                if provider == "edge":
                    voices, updated = discover_online()
                elif provider == "web" and isinstance(url, str):
                    provider, voices, updated = discover_site(url)
                elif SITE_ID.fullmatch(provider):
                    provider, voices, updated = refresh_site(provider)
                else:
                    raise ValueError("请选择语音来源或输入目录网址。")
            except ValueError as error:
                self._send_json({"error": str(error)}, 400)
            except Exception:
                self._send_json({"error": "暂时无法连接该语音服务，请检查网址和网络。"}, 502)
            else:
                config = load_config()
                granted = set(config["authorized_voices"])
                updated_ids = [f"{provider}:{name}" for name in updated if f"{provider}:{name}" in granted]
                self._send_json({"count": len(voices), "voices": speech_catalog(config),
                                 "updated": updated_ids, "sites": site_sources(), "provider": provider})
        elif path == "/api/speech/site-token":
            provider, token = body.get("provider"), body.get("token")
            if not isinstance(provider, str) or not isinstance(token, str):
                self._send_json({"error": "请填写网站提供的访问令牌。"}, 400)
                return
            try:
                set_site_token(provider, token)
            except ValueError as error:
                self._send_json({"error": str(error)}, 400)
                return
            self._send_json({"voices": speech_catalog(load_config()), "sites": site_sources()})
        elif path == "/api/speech/piper":
            enabled = body.get("enabled")
            if type(enabled) is not bool:
                self._send_json({"error": "请选择启用或卸载 Piper。"}, 400)
                return
            MANAGER.change_piper_enabled(enabled)
            self._send_json(piper_state())
        elif path == "/api/speech/import":
            filename = body.get("path")
            if not isinstance(filename, str) or not Path(filename).is_absolute():
                self._send_json({"error": "请选择本机 Piper 模型文件。"}, 400)
                return
            try:
                import_voice(filename)
            except ValueError as error:
                self._send_json({"error": str(error)}, 400)
            except OSError:
                self._send_json({"error": "无法读取或保存语音包。"}, 400)
            else:
                self._send_json({"voices": speech_catalog(load_config())})
        elif path == "/api/audio-storage/delete":
            name = body.get("name")
            if body.get("all") is True and name is None:
                self._send_json(MANAGER.delete_audio(None))
            elif isinstance(name, str) and CACHE_NAME.fullmatch(name):
                self._send_json(MANAGER.delete_audio(name))
            else:
                self._send_json({"error": "请选择要删除的音频。"}, 400)
        elif path in ("/api/speech/authorization", "/api/speech/select"):
            voice_id = body.get("id")
            if not isinstance(voice_id, str) or not voice_id:
                self._send_json({"error": "请选择语音包。"}, 400)
                return
            try:
                if path == "/api/speech/select":
                    MANAGER.choose_voice(voice_id)
                else:
                    allowed = body.get("allowed")
                    if type(allowed) is not bool:
                        raise ValueError("请选择授权或取消授权。")
                    MANAGER.authorize_voice(voice_id, allowed, body.get("consent"))
                    if allowed and body.get("preview") is True:
                        MANAGER.preview_voice(voice_id)
            except ValueError as error:
                self._send_json({"error": str(error)}, 400)
                return
            self._send_json(MANAGER.status())
        elif path == "/api/integrations/register":
            try:
                registration = register_source(body)
            except ValueError as error:
                self._send_json({"error": str(error)}, 400)
            except OSError:
                self._send_json({"error": "无法保存接入登记。"}, 409)
            else:
                self._send_json(registration)
        elif path == "/api/integrations/auto-read":
            key, enabled = body.get("provider"), body.get("enabled")
            if not isinstance(key, str) or type(enabled) is not bool:
                self._send_json({"error": "无效的自动朗读设置。"}, 400)
                return
            with REPLY_LOCK:
                item = next((item for item in registered_integrations() if item["id"] == key), None)
                if item is None:
                    self._send_json({"error": "没有这个连接。"}, 404)
                    return
                try:
                    set_source_auto_read(item["name"], enabled)
                except OSError:
                    self._send_json({"error": "无法保存自动朗读设置。"}, 409)
                    return
            self._send_integrations()
        elif path == "/api/integrations/state":
            try:
                accepted = report_registered_state(
                    body.get("provider"), body.get("token"), body.get("connected"), body.get("heartbeat_seconds"),
                )
            except ValueError:
                self._send_json({"error": "无效的连接状态。"}, 400)
            except OSError:
                self._send_json({"error": "无法保存连接状态。"}, 409)
            else:
                self._send_json({"received": True} if accepted else {"error": "未验证的入口或无效令牌。"},
                                200 if accepted else 403)
        elif path == "/api/integrations":
            key = body.get("provider")
            if not isinstance(key, str) or body.get("connect") is not False:
                self._send_json({"error": "请选择要断开的软件连接。"}, 400)
                return
            with REPLY_LOCK:
                try:
                    if key in PROVIDERS:
                        disconnect_legacy_source(key)
                    elif not disconnect_registered_source(key):
                        self._send_json({"error": "没有这个连接。"}, 404)
                        return
                    for entry in list(RECEIVED_MESSAGES):
                        if entry[0] == key:
                            del RECEIVED_MESSAGES[entry]
                except (OSError, ValueError):
                    self._send_json({"error": "无法更新配置，请检查文件格式和写入权限，或关闭对应工具后重试。"}, 409)
                    return
            self._send_integrations()
        elif path == "/api/integrations/reply":
            key, text = body.get("provider"), body.get("text")
            if not isinstance(key, str) or not isinstance(text, str) or not text.strip():
                self._send_json({"error": "invalid hook reply"}, 400)
                return
            message_id = body.get("message_id")
            if message_id is not None and (not isinstance(message_id, str) or not 0 < len(message_id) <= 256):
                self._send_json({"error": "invalid message ID"}, 400)
                return
            with REPLY_LOCK:
                registered = None
                if key in PROVIDERS:
                    configured = is_configured(key)
                else:
                    try:
                        registered = accept_registered_reply(key, body.get("token"))
                    except OSError:
                        self._send_json({"error": "无法保存连接状态。"}, 409)
                        return
                    if registered is None:
                        self._send_json({"error": "未登记的入口或无效令牌。"}, 403)
                        return
                    configured = True
                receipt = (key, message_id)
                if configured and (message_id is None or receipt not in RECEIVED_MESSAGES):
                    ingest_hook_reply(key, text, registered)
                    if message_id is not None:
                        RECEIVED_MESSAGES[receipt] = None
                        if len(RECEIVED_MESSAGES) > 256:
                            RECEIVED_MESSAGES.popitem(last=False)
            if configured:
                self._send_json({"received": True})
            else:
                self._send_json({"error": "hook not configured"}, 409)
        elif path == "/api/latest":
            text = body.get("text", "")
            source = body.get("source") or "Antigravity"
            if not isinstance(text, str) or not isinstance(source, str):
                self._send_json({"error": "text and source must be strings"}, 400)
                return
            if text.strip() and source == "Antigravity":
                with REPLY_LOCK:
                    if is_configured("antigravity"):
                        ingest_hook_reply("antigravity", text)
                    elif not is_revoked("antigravity"):
                        MANAGER.ingest_from_app(text, source=source)
            elif text:
                MANAGER.ingest_from_app(text, source=source)
            self._send_json(MANAGER.status())
        elif path == "/api/hotkey/play":
            MANAGER.play_or_resume()
            self._send_json(MANAGER.status())
        elif path == "/api/hotkey/toggle_pause":
            MANAGER.toggle_pause()
            self._send_json(MANAGER.status())
        elif path == "/api/hotkey/replay":
            MANAGER.replay()
            self._send_json(MANAGER.status())
        elif path in ("/api/import_clipboard", "/api/hotkey/clipboard"):
            auto_play = body.get("auto_play", True)
            self._send_json(MANAGER.import_clipboard(auto_play=bool(auto_play)))
        elif path == "/api/jump":
            idx = body.get("index", 0)
            if not isinstance(idx, int):
                self._send_json({"error": "index must be an integer"}, 400)
                return
            MANAGER.jump_to(idx)
            self._send_json(MANAGER.status())
        elif path == "/api/reading/retry":
            document_id = body.get("document_id")
            chunk_index = body.get("chunk_index")
            job_id = body.get("job_id")
            if not isinstance(document_id, str) or not document_id or type(chunk_index) is not int or type(job_id) is not int:
                self._send_json({"error": "expected a document ID, chunk index and job ID"}, 400)
                return
            retry_job = MANAGER.retry_reading(document_id, chunk_index, job_id)
            self._send_json({**MANAGER.status(), "retry_job_id": retry_job})
        elif path == "/api/document/clear":
            document_id = body.get("document_id")
            if not isinstance(document_id, str) or not document_id:
                self._send_json({"error": "expected a document ID"}, 400)
                return
            advance_queue = body.get("advance_queue", False)
            if not isinstance(advance_queue, bool):
                self._send_json({"error": "advance_queue must be a boolean"}, 400)
                return
            try:
                MANAGER.clear_document(document_id, advance_queue=advance_queue)
            except OSError:
                self._send_json({"error": "could not archive the current document"}, 500)
                return
            self._send_json(MANAGER.status())
        elif path in ("/api/queue/clear", "/api/history/clear"):
            try:
                if path == "/api/queue/clear":
                    MANAGER.clear_queue()
                else:
                    MANAGER.clear_history()
            except OSError:
                self._send_json({"error": "无法清空，请重试。"}, 500)
                return
            self._send_json(MANAGER.status())
        elif path == "/api/queue/cancel":
            item_id = body.get("id")
            if not isinstance(item_id, str) or not item_id:
                self._send_json({"error": "expected a queue item ID"}, 400)
                return
            try:
                MANAGER.cancel_queued(item_id)
            except OSError:
                self._send_json({"error": "could not archive the queued item"}, 500)
                return
            self._send_json(MANAGER.status())
        elif path == "/api/remove_history":
            item_id = body.get("id")
            if not isinstance(item_id, str) or not item_id:
                self._send_json({"error": "expected a history item ID"}, 400)
                return
            try:
                MANAGER.delete_history(item_id)
            except OSError:
                self._send_json({"error": "could not save history"}, 500)
                return
            self._send_json(MANAGER.status())
        elif path == "/api/select_history":
            item_id = body.get("id")
            if not isinstance(item_id, str) or not item_id:
                self._send_json({"error": "请选择历史朗读。"}, 400)
                return
            try:
                queued = MANAGER.restore_history(item_id)
            except ValueError as error:
                self._send_json({"error": str(error)}, 409)
                return
            self._send_json({**MANAGER.status(), "restored_queued": queued})
        elif path == "/api/speak":
            text = body.get("text", "")
            source = body.get("source") or "手动编辑"
            start = body.get("start_idx", 0)
            if not isinstance(text, str) or not isinstance(source, str) or not isinstance(start, int):
                self._send_json({"error": "text, source or start_idx has an invalid type"}, 400)
                return
            if text:
                MANAGER.speak(
                    text,
                    source=source,
                    voice_override=body.get("voice"),
                    rate_override=body.get("rate"),
                    start_idx=start,
                    record_history=bool(body.get("record_history", True)),
                )
            self._send_json(MANAGER.status())
        else:
            self._send_json({"error": "not found"}, 404)


class VoiceReaderServer(ThreadingHTTPServer):
    def service_actions(self):
        MANAGER.expire_idle_document()


def main():
    ensure_dirs()

    def terminate(signum, frame):
        raise SystemExit

    signal.signal(signal.SIGTERM, terminate)
    with VoiceReaderServer((HOST, PORT), Handler) as server:
        clean_abandoned_audio()
        prune_audio_cache()
        MANAGER.link_legacy_history()
        try:
            server.serve_forever()
        finally:
            MANAGER.shutdown()


if __name__ == "__main__":
    if sys.argv[1:2] == ["--edge-tts"]:
        from edge_tts.util import main as edge_tts_main
        del sys.argv[1]
        edge_tts_main()
    elif len(sys.argv) > 2 and sys.argv[1] == "--web-tts":
        provider = sys.argv[2]
        del sys.argv[1:3]
        web_voice_cli(provider)
    else:
        main()
