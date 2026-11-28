#!/usr/bin/env python3
"""Forward the final assistant text from a local CLI or editor hook."""

import json
import re
import subprocess
import sys
import urllib.request
from pathlib import Path

SERVER_URL = "http://127.0.0.1:18765/api/integrations/reply"
MAX_INPUT_BYTES = 10 * 1024 * 1024


def _copilot_reply(payload):
    path = payload.get("transcriptPath")
    if not isinstance(path, str) or not path or payload.get("stopReason") != "end_turn":
        return ""
    final = ""
    with Path(path).open(encoding="utf-8") as transcript:
        for line in transcript:
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if not isinstance(event, dict):
                continue
            kind = event.get("type")
            if kind == "user.message":
                final = ""
            elif kind == "assistant.message":
                data = event.get("data")
                if isinstance(data, dict):
                    final = "" if data.get("toolRequests") else data.get("content", "")
    return final


def _reply(provider, payload):
    if not isinstance(payload, dict):
        return ""
    if payload.get("stop_hook_active"):
        return ""
    if provider == "antigravity":
        if payload.get("terminationReason", "") not in ("", "NO_TOOL_CALL", "model_stop"):
            return ""
        if __package__:
            from .antigravity.stop_tts import extract_latest_reply
        else:
            from stop_tts import extract_latest_reply
        return extract_latest_reply(payload.get("transcriptPath", ""))
    if provider == "codebuddy-cli":
        if (payload.get("hook_event_name") != "Stop" or payload.get("is_truncation_recovery")
                or payload.get("stop_reason") != "completed"):
            return ""
        return payload.get("last_assistant_message", "")
    if provider in ("claude-code", "codex", "qwen-code"):
        return payload.get("last_assistant_message", "")
    if provider == "gemini-cli":
        return payload.get("prompt_response", "")
    if provider == "kimi-code":
        return payload.get("response_text", "")
    if provider == "cursor":
        return payload.get("text", "")
    if provider == "windsurf":
        info = payload.get("tool_info")
        response = info.get("response") if isinstance(info, dict) else None
        if isinstance(response, str):
            sections = re.split(r"(?m)^### Planner Response\s*$", response)
            return sections[-1].strip() if len(sections) > 1 else ""
        return ""
    if provider == "copilot-cli":
        return _copilot_reply(payload)
    if provider == "cline-cli":
        turn = payload.get("turn")
        return turn.get("outputText", "") if isinstance(turn, dict) else ""
    return ""


def _send_reply(reply):
    body = json.dumps(reply, ensure_ascii=False).encode()
    request = urllib.request.Request(SERVER_URL, data=body, headers={"Content-Type": "application/json"})
    direct = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with direct.open(request, timeout=1.2):
        pass


def _run_deepseek(task):
    task = " ".join(task)
    if not task.strip():
        print('用法：voicereader-dsh "你的任务"', file=sys.stderr)
        return 2
    try:
        run = subprocess.run(["dsh", "--profile", "headless", "--", task], stdout=subprocess.PIPE)
    except FileNotFoundError:
        print("当前终端找不到 dsh。请先安装 DeepSeek Harness CLI。", file=sys.stderr)
        return 127
    sys.stdout.buffer.write(run.stdout)
    sys.stdout.buffer.flush()
    if not run.returncode and run.stdout.strip():
        try:
            _send_reply({"provider": "deepseek-headless", "text": run.stdout.decode("utf-8")})
        except (OSError, ValueError):
            print("VoiceReader 未收到朗读内容，请确认应用已启动并完成配置。", file=sys.stderr)
    return run.returncode if run.returncode >= 0 else 128 - run.returncode


def main(provider):
    try:
        raw = sys.stdin.buffer.read(MAX_INPUT_BYTES + 1)
        if len(raw) > MAX_INPUT_BYTES:
            return
        payload = json.loads(raw)
        text = _reply(provider, payload)
        if isinstance(text, str) and text.strip():
            reply = {"provider": provider, "text": text}
            if provider == "kimi-code":
                session_id, turn_id = payload.get("session_id"), payload.get("turn_id")
                if isinstance(session_id, str) and session_id and type(turn_id) in (str, int):
                    message_id = f"{session_id}:{turn_id}"
                    if len(message_id) <= 256:
                        reply["message_id"] = message_id
            _send_reply(reply)
    except (OSError, ValueError, TypeError):
        pass
    finally:
        if provider != "kimi-code":
            print("{}")


if __name__ == "__main__":
    if sys.argv[1] == "deepseek-headless":
        sys.exit(_run_deepseek(sys.argv[2:]))
    main(sys.argv[1])
