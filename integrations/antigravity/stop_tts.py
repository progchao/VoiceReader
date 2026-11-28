#!/usr/bin/env python3
"""Antigravity Stop Hook: 将最新一轮 AI 回复实时推送到 VoiceReader"""

import json
import os
import sys
import urllib.request

SERVER_URL = "http://127.0.0.1:18765/api/latest"


def extract_latest_reply(transcript_path: str) -> str:
    if not transcript_path or not os.path.exists(transcript_path):
        return ""

    latest_step_idx = None
    latest_content = ""
    is_truncated = False

    try:
        with open(transcript_path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if obj.get("type") == "PLANNER_RESPONSE":
                    content = (obj.get("content") or "").strip()
                    if content:
                        latest_content = content
                        latest_step_idx = obj.get("step_index")
                        trunc = obj.get("truncated_fields") or []
                        is_truncated = "content" in trunc
    except Exception:
        return ""

    if is_truncated and latest_step_idx is not None:
        full_path = os.path.join(os.path.dirname(transcript_path), "transcript_full.jsonl")
        if os.path.exists(full_path):
            try:
                with open(full_path, "r", encoding="utf-8") as f:
                    for line in f:
                        line = line.strip()
                        if not line:
                            continue
                        try:
                            obj = json.loads(line)
                        except json.JSONDecodeError:
                            continue
                        if obj.get("step_index") == latest_step_idx:
                            full_content = (obj.get("content") or "").strip()
                            if full_content:
                                latest_content = full_content
                            break
            except Exception:
                pass

    return latest_content


def push_to_voicereader(text: str):
    data = json.dumps({"text": text, "source": "Antigravity"}, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        SERVER_URL,
        data=data,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        # This request stays on the loopback interface even when a proxy is configured.
        direct = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with direct.open(req, timeout=1.5):
            return
    except OSError:
        # VoiceReader 未运行时，Antigravity 正常完成回复。
        pass


def main():
    try:
        raw = sys.stdin.read()
        payload = json.loads(raw) if raw.strip() else {}
    except Exception:
        payload = {}

    reason = payload.get("terminationReason", "")
    if reason in ("", "NO_TOOL_CALL"):
        reply = extract_latest_reply(payload.get("transcriptPath", ""))
        if reply:
            push_to_voicereader(reply)

    sys.stdout.write("{}\n")
    sys.stdout.flush()


if __name__ == "__main__":
    main()
