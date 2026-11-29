import concurrent.futures
import json
import os
import signal
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, call, patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from backend import config, integrations, server, speech_sources, tts_engine, web_voices
from integrations.antigravity import stop_tts


class RuntimeTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.data = Path(temp.name)
        isolated = patch.multiple(
            config,
            DATA_DIR=self.data,
            CONFIG_PATH=self.data / "settings.json",
            CHECKPOINT_PATH=self.data / "checkpoint.json",
            HISTORY_PATH=self.data / "history.json",
            ERROR_LOG_PATH=self.data / "errors.log",
            CACHE_DIR=self.data / "audio",
        )
        isolated.start()
        self.addCleanup(isolated.stop)
        for isolation in (
            patch.object(Path, "home", return_value=self.data),
            patch.object(integrations, "DATA_DIR", self.data),
            patch.object(tts_engine, "CACHE_DIR", config.CACHE_DIR),
            patch.object(tts_engine, "system_voices", return_value=[{"id": "", "name": "系统默认"}]),
            patch.object(speech_sources, "DATA_DIR", self.data),
            patch.object(web_voices, "DATA_DIR", self.data),
            patch.object(web_voices, "_site_tokens", {}),
        ):
            isolation.start()
            self.addCleanup(isolation.stop)
        config.save_voice_preferences(["system:"], "system:")

    def test_legacy_settings_and_parallel_updates(self):
        config.CONFIG_PATH.write_text('{"enabled": true, "max_chars": 10}', encoding="utf-8")
        self.assertTrue(config.load_config()["auto_read"])
        with concurrent.futures.ThreadPoolExecutor() as pool:
            list(pool.map(config.update_config, [{"rate": "+15%"}, {"queue_reading": False}]))
        settings = config.load_config()
        self.assertEqual(settings["rate"], "+15%")
        self.assertFalse(settings["queue_reading"])
        self.assertTrue(settings["auto_read"])
        self.assertNotIn("max_chars", settings)

    def test_parallel_history_records(self):
        entries = [f"朗读样本 {idx}" for idx in range(12)]
        with concurrent.futures.ThreadPoolExecutor() as pool:
            list(pool.map(config.append_history, entries))
        self.assertCountEqual([item["text"] for item in config.load_history()], entries)

    def test_fresh_install_and_clipboard_expiry(self):
        manager = tts_engine.TTSManager()
        self.assertEqual(manager.status()["text"], "")
        self.assertFalse(manager.status()["config"]["auto_read"])
        with patch.object(tts_engine, "read_macos_clipboard", return_value="一段测试文字"):
            imported = manager.import_clipboard(auto_play=False)
        self.assertTrue(imported["imported"])
        self.assertGreater(imported["clipboard_imported_at_ms"], 0)
        expiry = config.load_checkpoint()["idle_deadline"]
        with patch.object(tts_engine.time, "time", return_value=expiry - 1):
            self.assertEqual(tts_engine.TTSManager().status()["text"], "一段测试文字")
        with patch.object(tts_engine.time, "time", return_value=expiry):
            restored = tts_engine.TTSManager()
            self.assertEqual(restored.status()["text"], "")
            restored.replay()
            self.assertEqual(restored.status()["text"], "")
        self.assertEqual(len(config.load_history()), 1)

    def test_audio_storage_lists_and_deletes_only_owned_cache(self):
        cache = config.CACHE_DIR
        one = cache / ("1" * 24 + ".mp3")
        two = cache / ("2" * 24 + ".aiff")
        one.write_bytes(b"1" * 10)
        two.write_bytes(b"2" * 20)
        unrelated = cache / "other.mp3"
        unrelated.write_bytes(b"example")
        (cache / ("3" * 24 + ".mp3")).symlink_to(unrelated)
        manager = tts_engine.TTSManager()
        manager.load_document("继续朗读这篇文稿", record_history=False)
        self.assertEqual(manager.audio_storage()["total_bytes"], 30)
        self.assertEqual(manager.delete_audio(one.name)["deleted_bytes"], 10)
        with patch.object(tts_engine.threading, "Thread"):
            manager.start_from_chunk(0)
        job = manager.job_id
        manager.protected_audio[two] = 1
        result = manager.delete_audio(None)
        self.assertEqual(result["deleted_count"], 1)
        self.assertEqual(result["total_bytes"], 0)
        self.assertEqual(manager.status()["state"], "interrupted")
        self.assertEqual(manager.status()["text"], "继续朗读这篇文稿")
        self.assertGreater(manager.job_id, job)
        self.assertTrue(unrelated.is_file())

    def test_history_and_storage_delete_in_both_directions(self):
        first, shared, third = [str(i) * 24 + ".mp3" for i in (1, 2, 3)]
        for name in (first, shared, third):
            (config.CACHE_DIR / name).write_bytes(b"sample")
        a = config.append_history("历史 A", chunks=["甲", "乙"], audio_segments=[first, shared])
        b = config.append_history("历史 B", chunks=["乙", "丙"], audio_segments=[shared, third])
        text_only = config.append_history("尚未朗读")
        manager = tts_engine.TTSManager()
        manager.delete_history(a["id"])
        self.assertFalse((config.CACHE_DIR / first).exists())
        self.assertTrue((config.CACHE_DIR / shared).exists())
        manager.delete_audio(shared)
        partial = next(item for item in manager.status()["history"] if item["id"] == b["id"])
        self.assertTrue(partial["has_missing_audio"])
        self.assertEqual(partial["audio_segments"], [None, third])
        manager.delete_audio(None)
        self.assertEqual([item["id"] for item in manager.status()["history"]], [text_only["id"]])

    def test_bulk_clear_views_remain_independent(self):
        manager = tts_engine.TTSManager()
        with patch.object(manager, "_worker"):
            manager.speak("正在朗读")
            for index in range(16):
                manager.speak(f"待朗读 {index}")
            manager.ingest_from_app("手动待朗读", "测试")
        current = manager.status()["document_id"]
        unrelated = config.CACHE_DIR / ("a" * 24 + ".mp3")
        unrelated.write_bytes(b"sample")
        manager.clear_queue()
        status = manager.status()
        self.assertEqual(status["document_id"], current)
        self.assertEqual(status["text"], "正在朗读")
        self.assertFalse(status["queue"] or status["manual_queue"])
        self.assertEqual(len(status["history"]), 17)
        self.assertTrue(all(item["outcome"] == "cancelled" for item in status["history"]))
        manager.clear_history()
        self.assertTrue(unrelated.exists())
        self.assertEqual(manager.status()["history"], [])
        self.assertEqual(manager.status()["text"], "正在朗读")
        manager.clear_document(current)
        status = manager.status()
        self.assertEqual(status["text"], "")
        self.assertEqual([item["text"] for item in status["history"]], ["正在朗读"])
        self.assertEqual(status["history"][0]["outcome"], "cancelled")
        self.assertTrue(unrelated.exists())

    def test_audio_removal_marks_then_removes_documents_in_all_views(self):
        files = [str(i) * 24 + ".mp3" for i in (1, 2)]
        for name in files:
            (config.CACHE_DIR / name).write_bytes(b"sample")
        history = config.append_history("历史在线朗读", chunks=["甲", "乙"], audio_segments=files)
        local = config.append_history("本机朗读", chunks=["本机朗读"], local_segments={"0": ("system:", "+0%")})
        manager = tts_engine.TTSManager()
        manager.load_document("当次朗读", record_history=False)
        manager.chunks = ["甲", "乙"]
        manager.current_audio = dict(enumerate(files))
        manager.state = "playing"
        self.assertTrue(manager.restore_history(history["id"]))
        manager.ingest_from_app("没有缓存的排队文稿", "测试")
        manager.delete_audio(files[0])
        status = manager.status()
        self.assertEqual(status["missing_chunks"], [0])
        self.assertTrue(status["queue"][0]["has_missing_audio"])
        self.assertTrue(next(item for item in status["history"] if item["id"] == history["id"])["has_missing_audio"])
        manager.delete_audio(None)
        status = manager.status()
        self.assertEqual(status["text"], "")
        self.assertEqual(status["queue"], [])
        self.assertEqual(len(status["manual_queue"]), 1)
        self.assertEqual([item["id"] for item in status["history"]], [local["id"]])

    def test_local_reading_uses_temporary_audio_and_survives_online_cache_deletion(self):
        manager = tts_engine.TTSManager()
        worker = manager._worker
        with patch.object(manager, "_worker"):
            manager.speak("本机朗读", source="测试")
        online_file = config.CACHE_DIR / ("a" * 24 + ".mp3")
        online_file.write_bytes(b"sample")
        config.append_history("在线朗读", chunks=["在线朗读"], audio_segments=[online_file.name])
        manager.state = "playing"
        self.assertEqual(manager.active_voice, "system:")
        manager.delete_audio(None)
        self.assertEqual(manager.status()["state"], "playing")
        self.assertFalse(online_file.exists())
        self.assertEqual(manager.status()["history"], [])

        paths = []
        def local_audio(job, text, voice, rate, output):
            output.write_bytes(b"sample")
            paths.append(output)
            return output, ""

        player = Mock()
        player.wait.return_value = 0
        with patch.object(manager, "_synthesize_system_chunk", side_effect=local_audio), patch.object(
            tts_engine, "audio_duration", return_value=1
        ), patch.object(tts_engine.subprocess, "Popen", return_value=player):
            worker(manager.job_id, manager.chunks, 0, "+0%", "system", "")
            with manager.lock:
                manager._archive_current_locked()
            item = manager.status()["history"][0]
            self.assertTrue(item["can_restore"])
            self.assertNotIn("audio_segments", item)
            self.assertEqual(item["local_segments"], {"0": ["system:", "+0%"]})
            manager.delete_audio(None)
            self.assertEqual(manager.status()["history"][0]["id"], item["id"])
            with patch.object(manager, "_worker"):
                self.assertFalse(manager.restore_history(item["id"]))
            worker(manager.job_id, manager.chunks, 0, "+0%", "system", "",
                   retained_audio=manager.retained_audio, retained_local=manager.retained_local)
        self.assertEqual(len(paths), 2)
        self.assertTrue(all(not path.exists() and not path.parent.exists() for path in paths))
        self.assertEqual(manager.audio_storage()["files"], [])

    def test_record_and_restore_only_available_segments_even_when_queue_setting_is_off(self):
        names = [str(i) * 24 + ".aiff" for i in (4, 5, 6)]
        manager = tts_engine.TTSManager()
        with patch.object(manager, "_worker"):
            manager.speak("待归档文稿", source="测试")
        manager.chunks = ["甲", "乙", "丙"]
        for index, name in enumerate(names):
            path = config.CACHE_DIR / name
            path.write_bytes(b"sample")
            manager._remember_audio(manager.job_id, index, path)
        with manager.lock:
            manager._archive_current_locked()
        card = manager.status()["history"][0]
        self.assertEqual(card["audio_segments"], names)
        manager.delete_audio(names[1])
        config.update_config({"queue_reading": False})
        manager.state = "playing"
        self.assertTrue(manager.restore_history(card["id"]))
        self.assertEqual(manager.status()["queue"][0]["preview"], "待归档文稿")
        worker = manager._worker
        with manager.lock, patch.object(manager, "_worker"):
            self.assertTrue(manager._start_next_locked())
        self.assertEqual(manager.status()["missing_chunks"], [1])
        player = Mock()
        player.wait.return_value = 0
        with patch.object(manager, "_synthesize_chunk") as synth, patch.object(tts_engine, "audio_duration", return_value=1), patch.object(
            tts_engine.subprocess, "Popen", return_value=player
        ) as play:
            worker(manager.job_id, manager.chunks, 0, "+0%", "system", "", retained_audio=manager.retained_audio)
        synth.assert_not_called()
        self.assertEqual([Path(args.args[0][-1]).name for args in play.call_args_list], [names[0], names[2]])
        self.assertTrue(manager.status()["completed"])

    def test_audio_cache_limits_use_last_access_and_protect_prefetch(self):
        cache = config.CACHE_DIR
        paths = [cache / (str(i) * 24 + ".mp3") for i in (1, 2, 3)]
        for index, path in enumerate(paths, start=1):
            path.write_bytes(b"1234")
            os.utime(path, (index, index))
        with patch.multiple(tts_engine, MAX_CACHE_FILES=3, MAX_CACHE_BYTES=8):
            tts_engine.prune_audio_cache({paths[0]})
        self.assertTrue(paths[0].exists())
        self.assertFalse(paths[1].exists())
        self.assertTrue(paths[2].exists())

    def test_new_profile_has_no_unverified_online_voices(self):
        cfg = config.load_config()
        self.assertEqual({item["provider"] for item in tts_engine.speech_catalog(cfg)}, {"system"})
        with patch.object(speech_sources, "discover_edge", return_value=[{"id": "zh-CN-XiaoxiaoNeural", "name": "晓晓"}]):
            speech_sources.discover_online()
        self.assertEqual({item["provider"] for item in tts_engine.speech_catalog(cfg)}, {"system", "edge"})
        self.assertEqual([item["id"] for item in tts_engine.authorized_voices(cfg)], ["system:"])

    def test_complete_online_catalog_and_metadata_update(self):
        initial = [
            {"ShortName": "zh-CN-XiaoxiaoNeural", "Locale": "zh-CN", "ModelVersion": "1"},
            {"ShortName": "en-US-AvaMultilingualNeural", "Locale": "en-US"},
            {"ShortName": "sw-KE-ZuriNeural", "Locale": "sw-KE"},
        ]
        first = speech_sources.online_voice_catalog(initial)
        self.assertEqual({voice["id"] for voice in first}, {item["ShortName"] for item in initial})
        with patch.object(speech_sources, "discover_edge", return_value=first):
            self.assertEqual(speech_sources.discover_online()[1], [])
        initial[0]["ModelVersion"] = "2"
        initial.pop()
        changed = speech_sources.online_voice_catalog(initial)
        with patch.object(speech_sources, "discover_edge", return_value=changed):
            voices, updated = speech_sources.discover_online()
        self.assertEqual(voices, changed)
        self.assertEqual(updated, ["zh-CN-XiaoxiaoNeural"])
        config.save_voice_preferences(["edge:sw-KE-ZuriNeural"], "")
        catalog = tts_engine.speech_catalog(config.load_config())
        stale = next(voice for voice in catalog if voice["id"] == "edge:sw-KE-ZuriNeural")
        self.assertFalse(stale["available"])
        self.assertFalse(stale["listed"])

    def test_custom_site_discovers_only_manifest_and_keeps_token_in_memory(self):
        definition = {"version": 1, "name": "网站音色", "synthesis_url": "/say",
                      "authorization_url": "/account", "authentication": "bearer",
                      "voices": [{"id": "voice", "name": "示例音色", "locale": "zh-CN"}]}
        with patch.object(web_voices, "request_public", return_value=json.dumps(definition).encode()) as request:
            provider, voices, _ = web_voices.discover_site("https://voices.example.org")
        request.assert_called_once_with("https://voices.example.org/.well-known/voicereader-voices.json",
                                        "application/json", 1024 * 1024)
        self.assertEqual(voices[0]["id"], "voice")
        self.assertEqual(web_voices.site_sources()[0]["name"], "网站音色")
        self.assertTrue(web_voices.site_sources()[0]["needs_token"])
        manager = tts_engine.TTSManager()
        with self.assertRaises(ValueError):
            manager.authorize_voice(f"{provider}:voice", True, True)
        web_voices.set_site_token(provider, "temporary-token")
        manager.authorize_voice(f"{provider}:voice", True, True)
        self.assertFalse(web_voices.site_sources()[0]["needs_token"])
        self.assertNotIn("temporary-token", web_voices.site_file(provider).read_text())
        mock_input = '{"token":"temporary-token","text":"你好"}'
        output = self.data / "sample.mp3"
        with patch.object(web_voices.sys, "argv", ["test", "--voice", "voice", "--rate=+0%", "--write-media", str(output)]), patch.object(
            web_voices.sys.stdin, "read", return_value=mock_input
        ), patch.object(web_voices, "request_public", return_value=b"ID3sample") as synth:
            web_voices.web_voice_cli(provider)
        args = synth.call_args.args
        self.assertEqual(args[0], "https://voices.example.org/say")
        self.assertEqual(json.loads(args[3])["text"], "你好")
        self.assertEqual(args[4], "temporary-token")
        self.assertEqual(output.read_bytes(), b"ID3sample")

    def test_custom_site_rejects_private_hosts_and_cross_origin_synthesis(self):
        address = [(None, None, None, None, ("127.0.0.1", 443))]
        with patch.object(web_voices.socket, "getaddrinfo", return_value=address), patch.object(
            web_voices, "PublicHTTPSConnection"
        ) as connection:
            with self.assertRaisesRegex(ValueError, "非公网"):
                web_voices.discover_site("https://voices.example.org")
            connection.assert_not_called()
        manifest = {"version": 1, "synthesis_url": "https://different.example.org/say", "voices": []}
        with patch.object(web_voices, "request_public", return_value=json.dumps(manifest).encode()):
            with self.assertRaisesRegex(ValueError, "同一域名"):
                web_voices.discover_site("https://voices.example.org/manifest.json")

    def test_disabling_piper_preserves_authorization_and_imported_models(self):
        model_id = "a" * 32
        folder = speech_sources.model_dir(model_id)
        folder.mkdir(parents=True)
        (folder / "info.json").write_text('{"name": "本地音色"}', encoding="utf-8")
        (folder / "voice.onnx").touch()
        (folder / "voice.onnx.json").touch()
        voice_id = f"piper:{model_id}"
        manager = tts_engine.TTSManager()
        with patch.object(speech_sources, "installed_piper_command", return_value="/mock/piper"):
            manager.authorize_voice(voice_id, True, False)
            manager.active_voice = voice_id
            manager.state = "playing"
            self.assertEqual(manager.status()["selected_voice"], "system:")
            manager.choose_voice(voice_id)
            manager.change_piper_enabled(False)
            disabled = manager.status()
            self.assertEqual(disabled["selected_voice"], "system:")
            self.assertEqual(disabled["state"], "interrupted")
            self.assertIn(voice_id, disabled["config"]["authorized_voices"])
            self.assertTrue((folder / "voice.onnx").exists())
            self.assertEqual(speech_sources.piper_state(), {"installed": True, "enabled": False})
            self.assertFalse(next(voice for voice in tts_engine.speech_catalog(config.load_config())
                                  if voice["id"] == voice_id)["available"])
            manager.change_piper_enabled(True)
            self.assertEqual(manager.status()["selected_voice"], voice_id)

    def test_import_rejects_missing_or_invalid_piper_settings(self):
        path = self.data / "voice.onnx"
        path.write_bytes(b"model")
        with self.assertRaisesRegex(ValueError, r"找不到配套"):
            speech_sources.import_voice(str(path))
        path.with_suffix(".onnx.json").write_text("{}", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, r"不是可识别"):
            speech_sources.import_voice(str(path))
        self.assertFalse((self.data / "voice_models").exists())

    def test_speech_permissions_and_multi_provider_selection(self):
        config.save_voice_preferences([], "")
        manager = tts_engine.TTSManager()
        with server.VoiceReaderServer(("127.0.0.1", 0), server.Handler) as httpd:
            host = f"127.0.0.1:{httpd.server_port}"
            thread = threading.Thread(target=httpd.serve_forever)
            with patch.multiple(server, MANAGER=manager, LOCAL_ADDRESSES={host}):
                thread.start()
                try:
                    def post(route, payload):
                        request = Request(
                            f"http://{host}{route}", json.dumps(payload).encode(),
                            headers={"Content-Type": "application/json"},
                        )
                        with urlopen(request, timeout=2) as response:
                            return json.load(response)

                    online = "edge:zh-CN-XiaoxiaoNeural"
                    config._write_json(self.data / "voices-edge.json", {
                        "voices": [{"id": "zh-CN-XiaoxiaoNeural", "name": "晓晓"}],
                    })
                    route = "/api/speech/authorization"
                    self.assertEqual(post("/api/config", {"authorized_voices": [online]})["voices"], [])
                    with self.assertRaises(HTTPError) as denied:
                        post(route, {"id": online, "allowed": True})
                    self.assertEqual(denied.exception.code, 400)
                    denied.exception.close()
                    post(route, {"id": "system:", "allowed": True})
                    with patch.object(manager, "preview_voice") as preview:
                        approved = post(route, {"id": online, "allowed": True, "consent": True, "preview": True})
                        preview.assert_called_once_with(online)
                    self.assertEqual({item["id"] for item in approved["voices"]}, {"system:", online})
                    post("/api/speech/select", {"id": online})
                    manager.load_document("正在等待合成", record_history=False)
                    with patch.object(tts_engine.threading, "Thread"):
                        manager.start_from_chunk(0)
                    job = manager.job_id
                    revoked = post(route, {"id": online, "allowed": False})
                    self.assertGreater(manager.job_id, job)
                    self.assertEqual(revoked["state"], "interrupted")
                    self.assertEqual(revoked["text"], "正在等待合成")
                    self.assertEqual(revoked["selected_voice"], "system:")
                    final = post(route, {"id": "system:", "allowed": False})
                    self.assertEqual(final["voices"], [])
                    self.assertEqual(final["selected_voice"], "")
                finally:
                    httpd.shutdown()
                    thread.join()

    def test_voice_preview_inserts_before_resuming_same_player(self):
        manager = tts_engine.TTSManager()
        manager.load_document("正在朗读的原文", record_history=False)
        player = Mock(pid=1234)
        player.poll.return_value = None
        manager.play_proc = player
        manager.state = "playing"
        manager.playback_duration = 30
        manager.playback_started = tts_engine.time.monotonic()
        manager.speak("等待朗读", record_history=False)
        before = manager.status()

        voice_id = "system:Test Voice"
        token = manager.voice_preview_token = object()
        synth, preview = Mock(), Mock()
        synth.returncode = preview.returncode = 0
        preview.wait.return_value = 0

        def spawn(args, **kwargs):
            if args[0] == "/usr/bin/say":
                self.assertEqual(args[args.index("-v") + 1], "Test Voice")
                Path(args[args.index("-o") + 1]).write_bytes(b"sample")
                return synth
            self.assertEqual(args[0], "/usr/bin/afplay")
            self.assertIs(manager.voice_preview_suspended, player)
            return preview

        with patch.object(tts_engine.subprocess, "Popen", side_effect=spawn), patch.object(
            tts_engine.os, "kill"
        ) as send_signal:
            manager._run_voice_preview(token, voice_id, "+0%")
        synth.communicate.assert_called_once_with(
            input=(tts_engine.VOICE_CONFIRMATION + "\n").encode(), timeout=30,
        )
        self.assertEqual(send_signal.call_args_list, [call(1234, signal.SIGSTOP), call(1234, signal.SIGCONT)])
        self.assertIs(manager.play_proc, player)
        after = manager.status()
        for key in ("document_id", "text", "queue", "history", "current_idx"):
            self.assertEqual(after[key], before[key])
        self.assertNotIn("voice_test", after)
        self.assertIsNone(manager.voice_preview_token)

    def test_no_authorized_voice_blocks_playback_even_with_override(self):
        config.save_voice_preferences([], "")
        manager = tts_engine.TTSManager()
        manager.load_document("保留但不能朗读", record_history=False)
        with patch.object(tts_engine.threading, "Thread") as thread:
            manager.start_from_chunk(0, voice_override="edge:zh-CN-XiaoxiaoNeural")
            thread.assert_not_called()
        self.assertEqual(manager.status()["text"], "保留但不能朗读")
        self.assertEqual(manager.status()["voices"], [])

    def test_http_and_source_integration(self):
        httpd = server.VoiceReaderServer(("127.0.0.1", 0), server.Handler)
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        with httpd, patch.multiple(
            server,
            MANAGER=tts_engine.TTSManager(),
            LOCAL_ADDRESSES={f"127.0.0.1:{httpd.server_port}"},
        ):
            origin = f"http://127.0.0.1:{httpd.server_port}"
            thread.start()
            try:
                with urlopen(origin + "/", timeout=2) as response:
                    self.assertIn(b"VoiceReader", response.read())
                    self.assertEqual(response.headers["X-Frame-Options"], "DENY")
                with urlopen(origin + "/api/health", timeout=2) as response:
                    self.assertEqual(json.load(response)["app"], "VoiceReader")
                headers = {"Content-Type": "application/json"}
                bad = Request(origin + "/api/config", data=b"[]", headers=headers)
                with self.assertRaises(HTTPError) as failure:
                    urlopen(bad, timeout=2)
                self.assertEqual(failure.exception.code, 400)
                self.addCleanup(failure.exception.close)
                with patch.object(stop_tts, "SERVER_URL", origin + "/api/latest"):
                    stop_tts.push_to_voicereader("钩子测试内容")
                with urlopen(origin + "/api/status", timeout=2) as response:
                    self.assertEqual(json.load(response)["text"], "钩子测试内容")
                with urlopen(origin + "/api/floating-reading", timeout=2) as response:
                    floating = json.load(response)
                    self.assertEqual(floating["total"], 1)
                    self.assertEqual(floating["chunk"], "")
                with patch.object(tts_engine, "read_macos_clipboard", return_value="剪贴板测试"):
                    for route in ("/api/import_clipboard", "/api/hotkey/clipboard"):
                        request = Request(origin + route, data=b'{"auto_play": false}', headers=headers)
                        with urlopen(request, timeout=2) as response:
                            imported = json.load(response)
                            self.assertTrue(imported["imported"])
                            self.assertEqual(imported["text"], "剪贴板测试")
                            self.assertGreater(imported["clipboard_imported_at_ms"], 0)
            finally:
                httpd.shutdown()
                thread.join()

    def test_connection_notice_precedes_reply_without_becoming_a_document(self):
        manager = tts_engine.TTSManager()
        audio = self.data / "example.mp3"
        audio.touch()
        manager.load_document("真实回复", source="Codex")
        manager.job_id = 10
        notice = "已连接成功。"
        with patch.object(manager, "_synthesize_chunk", return_value=(audio, "")), patch.object(
            tts_engine, "audio_duration", return_value=1
        ), patch.object(tts_engine.subprocess, "Popen") as play:
            play.return_value.wait.return_value = 0
            manager._worker(10, ["真实回复"], 0, "+0%", "system", "Tingting", notice)
        self.assertEqual([entry.args[0] for entry in play.call_args_list], [
            ["/usr/bin/afplay", str(audio)],
            ["/usr/bin/afplay", str(audio)],
        ])
        self.assertEqual(manager.status()["text"], "真实回复")
        self.assertEqual([item["text"] for item in config.load_history()], ["真实回复"])

    def test_reading_queue_plays_fifo_through_completion(self):
        manager = tts_engine.TTSManager()
        worker = manager._worker
        audio = self.data / "reply.mp3"
        audio.touch()
        with patch.object(manager, "_worker") as start, patch.object(
            manager, "_synthesize_chunk", return_value=(audio, "")
        ), patch.object(tts_engine, "audio_duration", return_value=1), patch.object(
            tts_engine.subprocess, "Popen"
        ) as play:
            play.return_value.wait.return_value = 0
            manager.speak("测试回复", source="Codex", connection_notice="已连接成功")
            first = manager.job_id
            manager.speak("后续回复一", source="Codex")
            with patch.object(tts_engine, "read_macos_clipboard", return_value="剪贴板内容"):
                self.assertTrue(manager.import_clipboard()["imported"])
            self.assertEqual(manager.job_id, first)
            self.assertEqual(manager.status()["text"], "测试回复")
            self.assertEqual([item["preview"] for item in manager.status()["queue"]], ["后续回复一", "剪贴板内容"])

            worker(first, ["测试回复"], 0, "+0%", "system", "Tingting", "已连接成功")
            self.assertEqual([entry.args[0][0] for entry in play.call_args_list], ["/usr/bin/afplay", "/usr/bin/afplay"])
            self.assertEqual(manager.status()["text"], "后续回复一")
            worker(manager.job_id, ["后续回复一"], 0, "+0%", "system", "Tingting")
            self.assertEqual(manager.status()["text"], "剪贴板内容")
            self.assertEqual(manager.status()["queue"], [])

    def test_automatic_replies_preempt_manual_preview_and_archive_after_three_minutes(self):
        config.set_source_auto_read("静音工具", False)
        config.set_source_auto_read("朗读工具", True)
        manager = tts_engine.TTSManager()
        worker = manager._worker
        audio = self.data / "sample.mp3"
        audio.touch()
        with patch.object(manager, "_worker"), patch.object(
            manager, "_synthesize_chunk", return_value=(audio, "")
        ), patch.object(tts_engine, "audio_duration", return_value=1), patch.object(
            tts_engine.subprocess, "Popen"
        ) as play:
            play.return_value.wait.return_value = 0

            def finish_current():
                worker(manager.job_id, list(manager.chunks), 0, "+0%", "system", "Tingting")

            manager.ingest_from_app("手动回复第一条", source="静音工具")
            manager.ingest_from_app("手动回复第二条", source="静音工具")
            self.assertEqual(manager.status()["text"], "手动回复第一条")
            self.assertEqual(manager.status()["state"], "idle")
            self.assertEqual(config.load_history(), [])
            manager.ingest_from_app("自动回复第一条", source="朗读工具")
            manager.ingest_from_app("自动回复第二条", source="朗读工具")
            self.assertEqual(manager.status()["text"], "自动回复第一条")
            self.assertEqual(len(manager.status()["manual_queue"]), 2)
            self.assertEqual(config.load_history(), [])
            finish_current()
            self.assertEqual(manager.status()["text"], "自动回复第二条")
            self.assertEqual(config.load_history(), [])
            self.assertEqual(len(manager.pending_archives), 1)
            finish_current()
            self.assertEqual(manager.status()["text"], "手动回复第一条")
            self.assertEqual(manager.status()["state"], "idle")
            self.assertEqual(play.call_count, 2)
            expiry = config.load_checkpoint()["idle_deadline"]
            with patch.object(tts_engine.time, "time", return_value=expiry - 1):
                self.assertEqual(manager.status()["text"], "手动回复第一条")
                self.assertEqual(config.load_history(), [])
            with patch.object(tts_engine.time, "time", return_value=expiry):
                restored = tts_engine.TTSManager()
                self.assertEqual(restored.status()["text"], "手动回复第二条")
                self.assertEqual(config.load_history()[0]["text"], "手动回复第一条")
            manager = restored
            worker = manager._worker
            with patch.object(manager, "_worker"), patch.object(
                manager, "_synthesize_chunk", return_value=(audio, "")
            ):
                manager.play_or_resume()
                self.assertFalse(manager.status()["manual_queue"])
                finish_current()
            self.assertEqual(manager.status()["text"], "手动回复第二条")
            deadline = config.load_checkpoint()["idle_deadline"]
            with patch.object(tts_engine.time, "time", return_value=deadline):
                self.assertEqual(manager.status()["text"], "")
                self.assertEqual([item["text"] for item in config.load_history()], [
                    "手动回复第二条", "手动回复第一条", "自动回复第二条", "自动回复第一条",
                ])

    def test_manual_pause_archives_after_five_minutes(self):
        manager = tts_engine.TTSManager()
        with patch.object(manager, "_worker"), patch.object(tts_engine.time, "time", return_value=1000):
            manager.speak("需要手动停止")
            manager.toggle_pause()
        self.assertEqual(config.load_checkpoint()["idle_deadline"], 1300)
        with patch.object(tts_engine.time, "time", return_value=1299):
            self.assertEqual(manager.status()["text"], "需要手动停止")
            self.assertEqual(config.load_history(), [])
        with patch.object(tts_engine.time, "time", return_value=1300):
            self.assertEqual(manager.status()["text"], "")
            self.assertEqual(config.load_history()[0]["text"], "需要手动停止")

    def test_segment_navigation_restarts_boundaries_and_reads_remaining_chunks(self):
        manager = tts_engine.TTSManager()
        worker = manager._worker
        audio = self.data / "sample.mp3"
        audio.touch()
        chunks = ["第一段。", "第二段。", "第三段。"]
        with patch.object(manager, "_worker") as start, patch.object(
            manager, "_synthesize_chunk", return_value=(audio, "")
        ) as synth, patch.object(tts_engine, "audio_duration", return_value=1), patch.object(
            tts_engine.subprocess, "Popen"
        ) as play:
            play.return_value.wait.return_value = 0
            manager.load_document("".join(chunks), record_history=False)
            with manager.lock:
                manager.chunks = chunks
            manager.jump_to(3)
            self.assertEqual(manager.current_idx, 2)
            manager.jump_to(1)
            self.assertEqual(manager.current_idx, 1)
            activity_before = manager.status()["playback_activity"]
            audible_job = manager.job_id
            loading = manager.floating_reading_status()
            self.assertTrue(loading["starting"])
            self.assertEqual(loading["startup_average"], 1.0)
            audible_segments = []
            def read_current_segment():
                audible_segments.append(manager.floating_reading_status())
                return 0
            play.return_value.wait.side_effect = read_current_segment
            worker(manager.job_id, chunks, 1, "+0%", "system", "Tingting")
            self.assertEqual([segment["chunk"] for segment in audible_segments], chunks[1:])
            self.assertTrue(all(segment["duration"] == 1 for segment in audible_segments))
            self.assertFalse(audible_segments[0]["starting"])
            self.assertEqual(len(manager.reading_start_delays), 1)
            self.assertEqual([call.args[1] for call in synth.call_args_list], chunks[1:])
            self.assertEqual(manager.current_idx, 2)
            self.assertTrue(manager.status()["completed"])
            self.assertEqual(manager.status()["playback_activity"], activity_before + 1)
            self.assertEqual(manager.playback_activity_status(), {
                "playback_activity": activity_before + 1, "last_audible_job": audible_job,
            })
            manager.jump_to(-1)
            self.assertEqual(manager.current_idx, 0)

    def test_reading_retry_restarts_only_the_current_failed_segment(self):
        manager = tts_engine.TTSManager()
        manager.load_document("测试重试", record_history=False)
        with manager.lock:
            manager.chunks = ["第一段", "失败的第二段", "第三段"]
            manager.current_idx = 1
            manager._mark_reading_error_locked("合成测试失败")
        failed = manager.status()
        ident = (failed["document_id"], failed["current_idx"], failed["reading_job_id"])
        with patch.object(tts_engine.threading, "Thread") as worker:
            manager.play_or_resume()
            manager.replay()
            self.assertIsNone(manager.retry_reading("old-document", ident[1], ident[2]))
            self.assertIsNone(manager.retry_reading(ident[0], 0, ident[2]))
            self.assertIsNone(manager.retry_reading(ident[0], ident[1], ident[2] - 1))
            worker.assert_not_called()
            job = manager.retry_reading(*ident)
            self.assertGreater(job, ident[2])
            self.assertIsNone(manager.retry_reading(*ident))
            worker.assert_called_once()
            self.assertEqual(worker.call_args.kwargs["args"][:3],
                             (job, ["第一段", "失败的第二段", "第三段"], 1))
        self.assertEqual((manager.status()["state"], manager.status()["current_idx"]), ("generating", 1))
        self.assertFalse(manager.status()["reading_error"])

    def test_unexpected_synthesis_failure_becomes_retryable(self):
        manager = tts_engine.TTSManager()
        manager.load_document("测试合成异常", record_history=False)
        with patch.object(manager, "_synthesize_chunk", side_effect=RuntimeError("test failure")):
            manager._worker(manager.job_id, manager.chunks, 0, "+0%", "system", "")
        status = manager.status()
        self.assertEqual(status["state"], "interrupted")
        self.assertTrue(status["reading_error"])
        self.assertEqual(status["current_idx"], 0)

    def test_clear_current_archives_only_visible_document_and_preserves_waiting_queue(self):
        manager = tts_engine.TTSManager()
        with patch.object(manager, "_worker"):
            manager.ingest_from_app("手动等待文稿", source="静音工具")
            stale = manager.status()["document_id"]
            manager.speak("完整当前文章", source="朗读工具")
            manager.speak("排队自动文稿", source="朗读工具")
            manager.toggle_pause()
            active = manager.status()["document_id"]
            manager.clear_document(stale)
            self.assertEqual(manager.status()["text"], "完整当前文章")
            manager.clear_document(active)
            manager.clear_document(active)
            status = manager.status()
            self.assertEqual((status["state"], status["text"], status["chunks"]), ("idle", "", []))
            self.assertEqual([item["preview"] for item in status["queue"]], ["排队自动文稿"])
            self.assertEqual([item["preview"] for item in status["manual_queue"]], ["手动等待文稿"])
            self.assertEqual(config.load_history()[0]["text"], "完整当前文章")
            self.assertEqual(len(config.load_history()), 1)
            self.assertEqual(tts_engine.TTSManager().status()["text"], "")
            manager.play_or_resume()
            self.assertEqual(manager.status()["text"], "排队自动文稿")

    def test_clear_manual_preview_leaves_next_item_available_for_explicit_play(self):
        manager = tts_engine.TTSManager()
        manager.ingest_from_app("显示中的手动稿", source="静音工具")
        manager.ingest_from_app("留在队列的手动稿", source="静音工具")
        manager.clear_document(manager.status()["document_id"])
        self.assertEqual(manager.status()["text"], "")
        self.assertEqual(len(manager.status()["manual_queue"]), 1)
        with patch.object(manager, "_worker"):
            manager.play_or_resume()
        self.assertEqual(manager.status()["text"], "留在队列的手动稿")

    def test_clear_and_advance_skips_one_document_and_preserves_manual_playback(self):
        manager = tts_engine.TTSManager()
        with patch.object(manager, "_worker"):
            manager.speak("当前文稿", source="测试")
            manager.speak("下一条自动朗读", source="测试")
            manager.ingest_from_app("仅等待手动朗读", source="静音工具")
            first_id = manager.status()["document_id"]
            manager.clear_document(first_id, advance_queue=True)
            manager.clear_document(first_id, advance_queue=True)
            status = manager.status()
            self.assertEqual((status["text"], status["state"]), ("下一条自动朗读", "generating"))
            manager.clear_document(status["document_id"], advance_queue=True)
            status = manager.status()
            self.assertEqual((status["text"], status["state"]), ("仅等待手动朗读", "idle"))
            manager.clear_document(status["document_id"], advance_queue=True)
            self.assertEqual(manager.status()["text"], "")
            self.assertEqual([item["text"] for item in config.load_history()],
                             ["仅等待手动朗读", "下一条自动朗读", "当前文稿"])

    def test_cancel_queue_archives_selected_item_and_preserves_active_playback(self):
        manager = tts_engine.TTSManager()
        with patch.object(manager, "_worker"):
            manager.ingest_from_app("手动待朗读一", source="来源一")
            manager.ingest_from_app("手动待朗读二", source="来源二")
            first = manager.status()["manual_queue"][0]["id"]
            manager.cancel_queued(first)
            self.assertEqual(manager.status()["text"], "手动待朗读二")
            self.assertEqual(config.load_history()[0]["outcome"], "cancelled")
            manager.speak("正在朗读", source="来源一")
            manager.speak("自动待朗读", source="来源二")
            job = manager.job_id
            automatic = manager.status()["queue"][0]["id"]
            restored = tts_engine.TTSManager()
            self.assertEqual(restored.status()["queue"][0]["id"], automatic)
            manager.cancel_queued(automatic)
            manager.cancel_queued(automatic)
            self.assertEqual(manager.job_id, job)
            self.assertEqual(manager.status()["text"], "正在朗读")
            self.assertEqual(manager.status()["queue"], [])
            self.assertEqual([item["text"] for item in config.load_history()], ["自动待朗读", "手动待朗读一"])

    def test_reading_queue_restores_waiting_items_and_preserves_paused_reply(self):
        manager = tts_engine.TTSManager()
        with patch.object(manager, "_worker"):
            manager.speak("当前回复", source="Codex")
            with manager.lock:
                manager.state = "paused"
            manager.speak("待朗读回复", source="Codex", connection_notice="连接成功")
            self.assertEqual(manager.status()["state"], "paused")
            self.assertEqual(manager.status()["text"], "当前回复")

        restored = tts_engine.TTSManager()
        self.assertEqual(restored.status()["text"], "当前回复")
        self.assertEqual(restored.status()["queue"][0]["preview"], "待朗读回复")
        self.assertEqual(restored.reading_queue[0].connection_notice, "连接成功")
        with patch.object(restored, "_worker"):
            config.update_config({"queue_reading": False})
            restored.speak("即时朗读", source="Codex")
            self.assertEqual(restored.status()["text"], "即时朗读")
            self.assertEqual(restored.status()["queue"][0]["preview"], "待朗读回复")

    def test_remove_history_keeps_current_document_and_other_entries(self):
        first = config.append_history("自动回复", source="Antigravity")
        second = config.append_history("本机粘贴", source="粘贴导入（Antigravity）")
        manager = tts_engine.TTSManager()
        manager.load_document(first["text"], source=first["source"], record_history=False)
        with server.VoiceReaderServer(("127.0.0.1", 0), server.Handler) as httpd:
            host = f"127.0.0.1:{httpd.server_port}"
            with patch.multiple(server, MANAGER=manager, LOCAL_ADDRESSES={host}):
                thread = threading.Thread(target=httpd.serve_forever, daemon=True)
                thread.start()
                try:
                    for _ in range(2):
                        request = Request(
                            f"http://{host}/api/remove_history",
                            data=json.dumps({"id": first["id"]}).encode(),
                            headers={"Content-Type": "application/json"},
                        )
                        with urlopen(request, timeout=2) as response:
                            status = json.load(response)
                        self.assertEqual(status["text"], first["text"])
                        self.assertEqual([item["id"] for item in status["history"]], [second["id"]])
                finally:
                    httpd.shutdown()
                    thread.join()
        self.assertEqual(config.load_history(), [second])

    def test_hook_restores_full_message(self):
        transcript = self.data / "transcript.jsonl"
        transcript.write_text(
            '{"type":"PLANNER_RESPONSE","content":"片段","step_index":7,"truncated_fields":["content"]}\n',
            encoding="utf-8",
        )
        transcript.with_name("transcript_full.jsonl").write_text(
            '{"content":"完整回复","step_index":7}\n', encoding="utf-8",
        )
        self.assertEqual(stop_tts.extract_latest_reply(str(transcript)), "完整回复")


if __name__ == "__main__":
    unittest.main()
