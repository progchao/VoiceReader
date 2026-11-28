import json
import shlex
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest

import tomlkit
from pathlib import Path
from unittest.mock import ANY, patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from backend import config, integrations, server, tts_engine
from integrations import forward_reply


class IntegrationTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="VoiceReader hook test ")
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.data = self.home / "VoiceReader Data"
        self.addCleanup(patch.stopall)
        patch.object(Path, "home", return_value=self.home).start()
        patch.dict("os.environ", {"CODEBUDDY_CONFIG_DIR": "", "CODEX_HOME": "", "COPILOT_HOME": "", "KIMI_CODE_HOME": "", "XDG_CONFIG_HOME": ""}).start()
        patch.object(integrations, "DATA_DIR", self.data).start()
        patch.multiple(config, DATA_DIR=self.data, CACHE_DIR=self.data / "cache",
                       CONFIG_PATH=self.data / "config.json", CHECKPOINT_PATH=self.data / "checkpoint.json",
                       HISTORY_PATH=self.data / "history.json").start()

    def seed_legacy_hook(self, provider, *, pending=False):
        path = integrations.config_path(provider)
        path.parent.mkdir(parents=True, exist_ok=True)
        script = self.data / "hooks" / "forward_reply.py"
        script.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(Path(forward_reply.__file__), script)
        command = shlex.join([sys.executable, str(script), provider])
        if provider == "deepseek-headless":
            path.write_bytes(integrations.RUNNER_MARKERS[provider] + f'exec {command} "$@"\n'.encode())
            path.chmod(0o700)
        elif provider == "kimi-code":
            with path.open("a", encoding="utf-8") as file:
                file.write(f'\n[[hooks]]\nevent = "Stop"\ncommand = {json.dumps(command)}\n')
        elif provider.startswith("opencode"):
            for name in [path.name, "package.json"] if provider == "opencode" else [path.name]:
                shutil.copyfile(Path(forward_reply.__file__).parent / "opencode" / name, path.with_name(name))
        else:
            settings = json.loads(path.read_text()) if path.exists() else {}
            entry = {"type": "command", "command": command}
            if provider in integrations.GROUPED_PROVIDERS:
                entry = {"hooks": [entry]}
            event = integrations.PROVIDERS[provider].event
            settings.setdefault("hooks", {}).setdefault(event, []).append(entry)
            path.write_text(json.dumps(settings), encoding="utf-8")
        if pending:
            config._write_json(self.data / "integration_receipts.json", {provider: {"pending": True}})

    def test_unconnected_software_is_not_published(self):
        self.assertEqual(integrations.registered_integrations(), [])
        self.seed_legacy_hook("cursor")
        self.assertEqual(integrations.registered_integrations(), [])
        integrations.record_reply("cursor")
        self.assertEqual([entry["id"] for entry in integrations.registered_integrations()], ["cursor"])

    def test_verified_legacy_card_survives_missing_hook_until_removed(self):
        key = "antigravity"
        path = integrations.config_path(key)
        scripts = path.parent / "scripts"
        scripts.mkdir(parents=True)
        (scripts / "stop_tts.py").touch()
        user_config = '{"custom":{"Stop":[{"command":"python3 /tmp/stop_tts.py"}]}}'
        path.write_text(user_config)
        integrations.record_reply(key)
        path.unlink()
        (card,) = integrations.registered_integrations()
        self.assertFalse(card["configured"])
        self.assertIsNone(card["version"])
        path.write_text(user_config)
        integrations.disconnect_legacy_source(key)
        self.assertEqual(path.read_text(), user_config)
        self.assertFalse(integrations.is_configured(key))
        self.assertFalse(integrations.record_reply(key))
        self.assertEqual(integrations.registered_integrations(), [])


    def test_kimi_config_preserves_existing_toml_and_hooks(self):
        path = integrations.config_path("kimi-code")
        path.parent.mkdir()
        original = "# 用户设置\ndefault_model = \"example\"\n\n[[hooks]]\nevent = \"Stop\"\ncommand = \"existing-hook\"\n"
        path.write_text(original, encoding="utf-8")
        self.seed_legacy_hook("kimi-code")
        result = path.read_text(encoding="utf-8")
        self.assertIn("# 用户设置", result)
        settings = tomlkit.parse(result)
        self.assertEqual(settings["default_model"], "example")
        self.assertEqual(settings["hooks"][0]["command"], "existing-hook")
        self.assertIn("forward_reply.py", settings["hooks"][1]["command"])
        self.assertEqual(settings["hooks"][1]["event"], "Stop")
        integrations.disconnect_legacy_source("kimi-code")
        self.assertEqual(len(tomlkit.parse(path.read_text())["hooks"]), 1)
        self.assertFalse(integrations.is_configured("kimi-code"))

        path.write_text("[broken", encoding="utf-8")
        integrations.disconnect_legacy_source("kimi-code")
        self.assertEqual(path.read_text(), "[broken")

    def test_codebuddy_uses_custom_config_dir_and_accepts_completed_replies_only(self):
        with patch.dict("os.environ", {"CODEBUDDY_CONFIG_DIR": str(self.home / "Custom CodeBuddy")}):
            self.seed_legacy_hook("codebuddy-cli")
            path = self.home / "Custom CodeBuddy" / "settings.json"
            hook = json.loads(path.read_text())["hooks"]["Stop"][0]["hooks"][0]
            self.assertEqual(hook["type"], "command")
            self.assertEqual(shlex.split(hook["command"])[-1], "codebuddy-cli")
        reply = {"hook_event_name": "Stop", "stop_reason": "completed", "last_assistant_message": "回复"}
        for state in ({"stop_reason": "failed"}, {"stop_reason": "interrupted"},
                      {"is_truncation_recovery": True}, {"hook_event_name": "SubagentStop"}):
            self.assertEqual(forward_reply._reply("codebuddy-cli", {**reply, **state}), "")

    def test_disconnect_opencode_preserves_other_plugins(self):
        self.seed_legacy_hook("opencode-v1")
        self.seed_legacy_hook("opencode")
        path = integrations.config_path("opencode-v1")
        unrelated = path.with_name("other.js")
        unrelated.touch()
        integrations.disconnect_legacy_source("opencode-v1")
        self.assertFalse(path.exists())
        self.assertTrue(unrelated.exists())
        self.assertTrue(integrations.is_configured("opencode"))

    def test_rejects_invalid_settings_and_preserves_unrelated_hooks(self):
        path = integrations.config_path("claude-code")
        path.parent.mkdir()
        path.write_text("invalid JSON", encoding="utf-8")
        self.assertFalse(integrations.is_configured("claude-code"))
        self.assertFalse(config.load_config()["auto_read"])
        self.assertEqual(path.read_text(), "invalid JSON")

        other = {"hooks": [{"type": "command", "command": "existing-hook"}]}
        path.write_text(json.dumps({"hooks": {"Stop": [other]}}), encoding="utf-8")
        self.seed_legacy_hook("claude-code")
        integrations.disconnect_legacy_source("claude-code")
        self.assertEqual(json.loads(path.read_text())["hooks"]["Stop"], [other])

    def test_reuses_legacy_antigravity_without_adding_duplicate_hook(self):
        path = integrations.config_path("antigravity")
        scripts = path.parent / "scripts"
        scripts.mkdir(parents=True)
        (scripts / "stop_tts.py").touch()
        original = '{"custom":{"Stop":[{"command":"python3 /tmp/stop_tts.py"}]}}'
        path.write_text(original, encoding="utf-8")
        self.assertTrue(integrations.is_configured("antigravity"))
        self.assertEqual(path.read_text(), original)

    def test_extracts_only_reply_from_supported_payloads(self):
        transcript = self.home / "transcript.jsonl"
        transcript.write_text('{"type":"PLANNER_RESPONSE","content":"最终回复"}\n', encoding="utf-8")
        copilot = self.home / "events.jsonl"
        copilot.write_text("\n".join(json.dumps(event) for event in [
            {"type": "assistant.message", "data": {"content": "旧回复"}},
            {"type": "user.message", "data": {"content": "用户提示词"}},
            {"type": "assistant.message", "data": {"content": "工具调用", "toolRequests": [{}]}},
            {"type": "assistant.message", "data": {"content": "最终回复"}},
        ]), encoding="utf-8")
        fixtures = {
            "antigravity": {"terminationReason": "model_stop", "transcriptPath": str(transcript)},
            "claude-code": {"last_assistant_message": "最终回复"},
            "codebuddy-cli": {"hook_event_name": "Stop", "stop_reason": "completed",
                              "last_assistant_message": "最终回复"},
            "codex": {"last_assistant_message": "最终回复"},
            "gemini-cli": {"prompt_response": "最终回复"},
            "kimi-code": {"response_text": "最终回复"},
            "qwen-code": {"last_assistant_message": "最终回复"},
            "cursor": {"text": "最终回复"},
            "windsurf": {"tool_info": {"response": "### Planner Response\n过程\n### Planner Response\n\n最终回复"}},
            "copilot-cli": {"stopReason": "end_turn", "transcriptPath": str(copilot)},
            "cline-cli": {"turn": {"outputText": "最终回复"}},
        }
        self.assertEqual(fixtures.keys(), integrations.PROVIDERS.keys() - {"deepseek-headless", "opencode", "opencode-v1"})
        for key, data in fixtures.items():
            with self.subTest(provider=key):
                self.assertEqual(forward_reply._reply(key, data), "最终回复")
                self.assertEqual(forward_reply._reply(key, {**data, "stop_hook_active": True}), "")

    def test_open_prompt_and_legacy_verification(self):
        httpd = server.VoiceReaderServer(("127.0.0.1", 0), server.Handler)
        host = f"127.0.0.1:{httpd.server_port}"
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)

        def cursor():
            return next(item for item in integrations.registered_integrations() if item["id"] == "cursor")

        with httpd, patch.object(server, "LOCAL_ADDRESSES", {host}), patch.object(
            integrations, "LOCAL_PORT", httpd.server_port
        ):
            thread.start()
            try:
                with urlopen(f"http://{host}/api/integrations", timeout=5) as response:
                    catalog = json.load(response)
                prompt = catalog["prompt"]
                self.assertEqual(prompt, integrations.connection_prompt())
                self.assertIn("/api/integrations/register", prompt)
                self.assertEqual(prompt.count(f"http://{host}"), 1)
                self.assertIn("GET /api/health", prompt)
                self.assertIn("与下载目录、安装位置和用户名无关", prompt)
                with urlopen(f"http://{host}/api/health", timeout=5) as response:
                    self.assertEqual(json.load(response), {"app": "VoiceReader"})
                for fragment in ("/Users/", "/Applications/", "~/.local"):
                    self.assertNotIn(fragment, prompt)
                self.assertNotIn(str(self.home), prompt)
                self.assertNotIn("cursor", prompt)
                self.assertEqual(catalog["integrations"], [])
                obsolete = Request(f"http://{host}/api/integrations",
                                   data=b'{"provider":"cursor","connect":true}',
                                   headers={"Content-Type": "application/json"})
                with self.assertRaises(HTTPError) as error:
                    urlopen(obsolete, timeout=5)
                self.assertEqual(error.exception.code, 400)
                error.exception.close()
                self.assertFalse(integrations.config_path("cursor").exists())
                self.seed_legacy_hook("cursor", pending=True)
                self.assertTrue(integrations.is_configured("cursor"))
                self.assertEqual(integrations.registered_integrations(), [])

                self.assertTrue(integrations.record_reply("cursor"))
                self.assertFalse(integrations.record_reply("cursor"))
                self.assertTrue(cursor()["configured"])
                path = integrations.config_path("cursor")
                path.write_text('{"hooks": {}}', encoding="utf-8")
                self.assertFalse(cursor()["configured"])
            finally:
                httpd.shutdown()
                thread.join()

    def test_kimi_forwards_each_turn_once(self):
        httpd = server.VoiceReaderServer(("127.0.0.1", 0), server.Handler)
        host = f"127.0.0.1:{httpd.server_port}"
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        with httpd, patch.multiple(
            server, LOCAL_ADDRESSES={host}, RECEIVED_MESSAGES=type(server.RECEIVED_MESSAGES)(),
        ), patch.object(integrations, "LOCAL_PORT", httpd.server_port), patch.object(
            server.MANAGER, "ingest_from_app"
        ) as ingest:
            thread.start()
            try:
                self.seed_legacy_hook("kimi-code", pending=True)
                script = self.data / "hooks" / "forward_reply.py"
                script.write_text(script.read_text().replace("127.0.0.1:18765", host), encoding="utf-8")
                payload = {"response_text": "Kimi 测试回复", "session_id": "session-a", "turn_id": 1}
                for data in (payload, payload, {**payload, "stop_hook_active": True}, {**payload, "turn_id": 2}):
                    hook = subprocess.run(
                        [sys.executable, str(script), "kimi-code"], input=json.dumps(data), text=True,
                        capture_output=True, check=True, timeout=3,
                    )
                    self.assertEqual(hook.stdout, "")
                self.assertEqual(ingest.call_count, 2)
                self.assertIn("已连接成功", ingest.call_args_list[0].kwargs["connection_notice"])
                ingest.assert_called_with("Kimi 测试回复", source="Kimi Code CLI")
                item = next(item for item in integrations.registered_integrations() if item["id"] == "kimi-code")
                self.assertTrue(item["configured"])
            finally:
                httpd.shutdown()
                thread.join()

    def test_deepseek_launcher_forwards_completed_headless_task(self):
        httpd = server.VoiceReaderServer(("127.0.0.1", 0), server.Handler)
        host = f"127.0.0.1:{httpd.server_port}"
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        with httpd, patch.multiple(
            server, LOCAL_ADDRESSES={host}, RECEIVED_MESSAGES=type(server.RECEIVED_MESSAGES)(),
        ), patch.object(integrations, "LOCAL_PORT", httpd.server_port), patch.object(
            server.MANAGER, "ingest_from_app"
        ) as ingest:
            thread.start()
            try:
                self.seed_legacy_hook("deepseek-headless", pending=True)
                script = self.data / "hooks" / "forward_reply.py"
                script.write_text(script.read_text().replace("127.0.0.1:18765", host), encoding="utf-8")
                binary = self.home / "dsh"
                binary.write_text(
                    '#!/bin/sh\n'
                    '[ "$1 $2 $3" = "--profile headless --" ] || exit 2\n'
                    'printf "%s" "$4"\n'
                    '[ "$4" != "失败" ]\n', encoding="utf-8",
                )
                binary.chmod(0o700)
                with patch.dict("os.environ", {"PATH": str(self.home)}):
                    launcher = str(integrations.config_path("deepseek-headless"))
                    run = subprocess.run([launcher, "测试任务"], capture_output=True, text=True, timeout=5)
                    self.assertEqual(run.returncode, 0)
                    self.assertEqual(run.stdout, "测试任务")
                    failed = subprocess.run([launcher, "失败"], capture_output=True, text=True, timeout=5)
                    self.assertEqual(failed.returncode, 1)
                ingest.assert_called_once_with(
                    "测试任务", source="DeepSeek Harness CLI", connection_notice=ANY,
                )
                item = next(item for item in integrations.registered_integrations() if item["id"] == "deepseek-headless")
                self.assertTrue(item["configured"])
            finally:
                httpd.shutdown()
                thread.join()

    def test_open_registration_appears_only_after_authenticated_reply(self):
        httpd = server.VoiceReaderServer(("127.0.0.1", 0), server.Handler)
        host = f"127.0.0.1:{httpd.server_port}"
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)

        def request(route, body=None):
            data = None if body is None else json.dumps(body).encode()
            headers = {} if data is None else {"Content-Type": "application/json"}
            with urlopen(Request(f"http://{host}/api/{route}", data=data, headers=headers), timeout=5) as response:
                return json.load(response)

        with httpd, patch.multiple(server, LOCAL_ADDRESSES={host}, MANAGER=tts_engine.TTSManager(),
                                   RECEIVED_MESSAGES=type(server.RECEIVED_MESSAGES)()), patch.object(
            server.MANAGER, "speak"
        ) as speak:
            thread.start()
            try:
                registration = request("integrations/register", {
                    "product": "示例 AI", "surface": "桌面客户端", "version": "2.3.4", "mechanism": "插件事件",
                })
                self.assertEqual(request("integrations")["integrations"], [])
                reply = {"provider": registration["provider"], "text": "最终回复", "message_id": "turn-1"}
                with self.assertRaises(HTTPError) as unauthorized:
                    request("integrations/reply", {**reply, "token": "x" * 43})
                self.assertEqual(unauthorized.exception.code, 403)
                self.assertEqual(request("integrations")["integrations"], [])
                reply["token"] = registration["token"]
                self.assertEqual(request("integrations/reply", reply), {"received": True})
                self.assertEqual(request("integrations/reply", reply), {"received": True})
                speak.assert_called_once_with(
                    "最终回复", source="示例 AI · 桌面客户端 · 2.3.4", record_history=False,
                    auto_clear=True, connection_notice=ANY, archive_capture=True,
                )
                listing = request("integrations")["integrations"]
                self.assertEqual([entry["name"] for entry in listing], ["示例 AI · 桌面客户端 · 2.3.4"])
                self.assertNotIn("token", listing[0])
                response = request("integrations/auto-read", {"provider": registration["provider"], "enabled": False})
                self.assertFalse(response["integrations"][0]["auto_read"])
                request("integrations/reply", {**reply, "message_id": "manual-1"})
                speak.assert_called_once()
                self.assertEqual(server.MANAGER.status()["manual_queue"][-1]["preview"], "最终回复")
                request("integrations/auto-read", {"provider": registration["provider"], "enabled": True})
                state = {"provider": registration["provider"], "token": registration["token"]}
                request("integrations/state", {**state, "connected": False})
                (offline,) = request("integrations")["integrations"]
                self.assertFalse(offline["configured"])
                self.assertEqual(offline["version"], "2.3.4")
                with patch.object(integrations.time, "time", return_value=1000):
                    request("integrations/state", {**state, "connected": True, "heartbeat_seconds": 15})
                    self.assertTrue(request("integrations")["integrations"][0]["configured"])
                with patch.object(integrations.time, "time", return_value=1046):
                    self.assertFalse(request("integrations")["integrations"][0]["configured"])
                    request("integrations/reply", {**reply, "message_id": "turn-2"})
                    self.assertTrue(request("integrations")["integrations"][0]["configured"])
                request("integrations", {"provider": registration["provider"], "connect": False})
                self.assertEqual(request("integrations")["integrations"], [])
                with self.assertRaises(HTTPError) as revoked:
                    request("integrations/reply", {**reply, "message_id": "turn-2"})
                self.assertEqual(revoked.exception.code, 403)
                renewed = request("integrations/register", {
                    "product": "示例 AI", "surface": "桌面客户端", "version": "2.3.4", "mechanism": "插件事件",
                })
                self.assertNotEqual(renewed["token"], registration["token"])
                self.assertEqual(request("integrations")["integrations"], [])
            finally:
                httpd.shutdown()
                thread.join()

    def test_http_connection_receives_and_rejects_reply_after_disconnect(self):
        httpd = server.VoiceReaderServer(("127.0.0.1", 0), server.Handler)
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        origin = f"http://127.0.0.1:{httpd.server_port}"
        headers = {"Content-Type": "application/json"}

        def post(route, payload):
            request = Request(origin + route, data=json.dumps(payload).encode(), headers=headers)
            with urlopen(request, timeout=2) as response:
                return json.load(response)

        with httpd, patch.multiple(server, LOCAL_ADDRESSES={origin.removeprefix("http://")},
                                   RECEIVED_MESSAGES=type(server.RECEIVED_MESSAGES)()), patch.object(server.MANAGER, "ingest_from_app") as ingest:
            thread.start()
            try:
                self.seed_legacy_hook("codex", pending=True)
                script = self.data / "hooks" / "forward_reply.py"
                # Run the installed hook against this test server's isolated port.
                script.write_text(script.read_text().replace("http://127.0.0.1:18765", origin), encoding="utf-8")
                run = subprocess.run([sys.executable, str(script), "codex"], check=True,
                                     input='{"last_assistant_message":"转发成功"}', text=True,
                                     capture_output=True, timeout=3)
                self.assertEqual(run.stdout.strip(), "{}")
                ingest.assert_called_once_with("转发成功", source="Codex", connection_notice=ANY)
                self.assertIn("已连接成功", ingest.call_args.kwargs["connection_notice"])
                self.assertIn("Codex", ingest.call_args.kwargs["connection_notice"])
                post("/api/integrations/reply", {"provider": "codex", "text": "第二条回复"})
                ingest.assert_called_with("第二条回复", source="Codex")
                with urlopen(origin + "/api/integrations", timeout=2) as response:
                    self.assertEqual([item["id"] for item in json.load(response)["integrations"]], ["codex"])
                post("/api/integrations", {"provider": "codex", "connect": False})
                with self.assertRaises(HTTPError) as error:
                    post("/api/integrations/reply", {"provider": "codex", "text": "应该被拒绝"})
                self.assertEqual(error.exception.code, 409)
                self.addCleanup(error.exception.close)
                self.assertEqual(ingest.call_count, 2)
                self.seed_legacy_hook("opencode", pending=True)
                for _ in range(2):
                    post("/api/integrations/reply", {
                        "provider": "opencode", "text": "只读一次", "message_id": "message-1",
                    })
                self.assertEqual(ingest.call_count, 3)
                ingest.assert_called_with("只读一次", source="OpenCode 2.x", connection_notice=ANY)
                post("/api/integrations", {"provider": "opencode", "connect": False})
            finally:
                httpd.shutdown()
                thread.join()
