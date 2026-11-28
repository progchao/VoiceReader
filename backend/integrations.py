"""Register reply sources and preserve existing user-level completion hooks."""

import hashlib
import hmac
import json
import os
import shlex
import secrets
import stat
import tempfile
import threading
import time

import tomlkit
from tomlkit.exceptions import TOMLKitError
from dataclasses import dataclass
from pathlib import Path

from backend.config import DATA_DIR, _read_json, _write_json, auto_read_for_source, load_config, set_source_auto_read

LOCAL_PORT = 18765
MANAGED_GROUP = "voicereader-reply"
GROUPED_PROVIDERS = {"claude-code", "codebuddy-cli", "codex", "gemini-cli", "qwen-code"}
LOCK = threading.RLock()


@dataclass(frozen=True)
class Provider:
    name: str
    path: str
    event: str


PROVIDERS = {
    "antigravity": Provider("Antigravity", ".gemini/config/hooks.json", "Stop"),
    "claude-code": Provider("Claude Code", ".claude/settings.json", "Stop"),
    "codebuddy-cli": Provider("CodeBuddy Code CLI", ".codebuddy/settings.json", "Stop"),
    "codex": Provider("Codex", ".codex/hooks.json", "Stop"),
    "deepseek-headless": Provider("DeepSeek Harness CLI", ".local/bin/voicereader-dsh", "headless"),
    "gemini-cli": Provider("Gemini CLI", ".gemini/settings.json", "AfterAgent"),
    "qwen-code": Provider("Qwen Code", ".qwen/settings.json", "Stop"),
    "cursor": Provider("Cursor", ".cursor/hooks.json", "afterAgentResponse"),
    "windsurf": Provider("Windsurf", ".codeium/windsurf/hooks.json", "post_cascade_response"),
    "copilot-cli": Provider("GitHub Copilot（CLI / VS Code）", ".copilot/hooks/voicereader-reply.json", "agentStop"),
    "kimi-code": Provider("Kimi Code CLI", ".kimi-code/config.toml", "Stop"),
    "opencode-v1": Provider("OpenCode 1.x", ".config/opencode/plugins/voicereader-v1.js", "session.idle"),
    "opencode": Provider("OpenCode 2.x", ".config/opencode/plugins/voicereader/index.mjs", "session.execution.succeeded"),
    "cline-cli": Provider("Cline CLI", ".cline/hooks/agent_end.sh", "agent_end"),
}

PROVIDER_PRODUCTS = {
    "claude-code": ("Claude", "Claude Code（CLI）"),
    "cline-cli": ("Cline", "Cline CLI"),
    "codebuddy-cli": ("CodeBuddy", "CodeBuddy Code（CLI）"),
    "codex": ("Codex", "Codex（客户端 / CLI）"),
    "deepseek-headless": ("DeepSeek", "Harness CLI（无头运行）"),
    "gemini-cli": ("Gemini", "Gemini CLI"),
    "kimi-code": ("Kimi", "Kimi Code（CLI）"),
    "copilot-cli": ("GitHub Copilot", "GitHub Copilot（CLI / VS Code）"),
    "opencode": ("OpenCode", "OpenCode 2.x"),
    "opencode-v1": ("OpenCode", "OpenCode 1.x"),
    "qwen-code": ("Qwen", "Qwen Code（CLI）"),
}

def config_path(provider_id):
    provider = PROVIDERS[provider_id]
    if provider_id == "codebuddy-cli" and os.environ.get("CODEBUDDY_CONFIG_DIR", "").strip():
        return Path(os.environ["CODEBUDDY_CONFIG_DIR"]).expanduser() / "settings.json"
    if provider_id == "codex" and os.environ.get("CODEX_HOME"):
        return Path(os.environ["CODEX_HOME"]).expanduser() / "hooks.json"
    if provider_id == "copilot-cli" and os.environ.get("COPILOT_HOME"):
        return Path(os.environ["COPILOT_HOME"]).expanduser() / "hooks" / Path(provider.path).name
    if provider_id == "kimi-code" and os.environ.get("KIMI_CODE_HOME"):
        return Path(os.environ["KIMI_CODE_HOME"]).expanduser() / "config.toml"
    if provider_id in ("opencode-v1", "opencode") and os.environ.get("XDG_CONFIG_HOME"):
        return Path(os.environ["XDG_CONFIG_HOME"]).expanduser() / Path(provider.path).relative_to(".config")
    return Path.home() / provider.path


def _read(path):
    try:
        original = path.read_bytes()
    except FileNotFoundError:
        return None, {}
    result = json.loads(original.decode("utf-8-sig"))
    if not isinstance(result, dict):
        raise ValueError("配置顶层必须是 JSON 对象")
    return original, result


def _write(path, payload, previous):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        staged = Path(stream.name)
        try:
            stream.write(payload)
            stream.close()
            try:
                current = path.read_bytes()
            except FileNotFoundError:
                current = None
            if current != previous:
                raise ValueError("配置刚被其他应用修改，请重试")
            if current is not None:
                staged.chmod(stat.S_IMODE(path.stat().st_mode))
            staged.replace(path)
        finally:
            staged.unlink(missing_ok=True)


def _entries(document, provider_id):
    def object_at(parent, key, default):
        value = parent.get(key, default)
        if not isinstance(value, type(default)):
            raise ValueError(f"配置字段 {key} 格式不正确")
        return value

    group = MANAGED_GROUP if provider_id == "antigravity" else "hooks"
    return object_at(object_at(document, group, {}), PROVIDERS[provider_id].event, [])


def _is_managed(provider_id, entry):
    if not isinstance(entry, dict):
        return False
    field = "bash" if provider_id == "copilot-cli" else "command"
    hooks = entry.get("hooks") if provider_id in GROUPED_PROVIDERS else [entry]
    if not isinstance(hooks, list):
        return False
    return any(_managed_command(provider_id, hook.get(field)) for hook in hooks if isinstance(hook, dict))


def _managed_command(provider_id, command):
    if not isinstance(command, str):
        return False
    try:
        parts = shlex.split(command)
    except ValueError:
        return False
    return len(parts) == 3 and parts[1:] == [str(DATA_DIR / "hooks" / "forward_reply.py"), provider_id]


def _remove_managed(provider_id, entries):
    for index in reversed(range(len(entries))):
        entry = entries[index]
        if not _is_managed(provider_id, entry):
            continue
        if provider_id in GROUPED_PROVIDERS:
            entry["hooks"] = [
                hook for hook in entry["hooks"]
                if not isinstance(hook, dict) or not _managed_command(provider_id, hook.get("command"))
            ]
            if entry["hooks"]:
                continue
        del entries[index]


def _legacy_antigravity(document):
    scripts = config_path("antigravity").parent / "scripts"
    if not (scripts / "stop_tts.py").is_file():
        return False
    return any(
        isinstance(group, dict) and group.get("enabled", True)
        and isinstance(group.get("Stop"), list)
        and any(isinstance(hook, dict) and "stop_tts.py" in str(hook.get("command", "")) for hook in group["Stop"])
        for key, group in document.items() if key != MANAGED_GROUP
    )


def _state(provider_id, document):
    entries = _entries(document, provider_id)
    enabled = provider_id != "antigravity" or document.get(MANAGED_GROUP, {}).get("enabled", True)
    managed = any(_is_managed(provider_id, entry) for entry in entries)
    legacy = provider_id == "antigravity" and _legacy_antigravity(document)
    script = (DATA_DIR / "hooks" / "forward_reply.py").is_file()
    return managed, legacy, (managed and enabled and script) or legacy


RUNNER_MARKERS = {
    "cline-cli": b"#!/bin/sh\n# VoiceReader agent_end hook\n",
    "deepseek-headless": b"#!/bin/sh\n# VoiceReader DeepSeek headless launcher\n",
}


def _runner_state(provider_id, path):
    try:
        content = path.read_bytes()
    except FileNotFoundError:
        return None, False, False
    managed = content.startswith(RUNNER_MARKERS[provider_id])
    ready = managed and os.access(path, os.X_OK) and (DATA_DIR / "hooks" / "forward_reply.py").is_file()
    return content, managed, ready


def _read_kimi(path):
    try:
        previous = path.read_bytes()
    except FileNotFoundError:
        previous = None
    try:
        document = tomlkit.parse((previous or b"").decode("utf-8"))
    except TOMLKitError as error:
        raise ValueError("Kimi Code 配置的 TOML 格式无效") from error
    hooks = document.get("hooks", [])
    if not isinstance(hooks, list) or any(not isinstance(rule, dict) for rule in hooks):
        raise ValueError("Kimi Code 的 hooks 必须是配置条目数组")
    return previous, document, hooks


def _is_kimi_hook(rule):
    return rule.get("event") == "Stop" and _managed_command("kimi-code", rule.get("command"))


def _remove_kimi_hook(path):
    previous, document, hooks = _read_kimi(path)
    managed = [index for index, rule in enumerate(hooks) if _is_kimi_hook(rule)]
    if managed:
        for index in reversed(managed):
            del hooks[index]
        _write(path, tomlkit.dumps(document).encode("utf-8"), previous)


def _provider_state(provider_id):
    path = config_path(provider_id)
    if provider_id == "kimi-code":
        _, _, hooks = _read_kimi(path)
        managed = any(_is_kimi_hook(rule) for rule in hooks)
        return managed, False, managed and (DATA_DIR / "hooks" / "forward_reply.py").is_file()
    if provider_id in RUNNER_MARKERS:
        _, managed, ready = _runner_state(provider_id, path)
        return managed, False, ready
    if provider_id in ("opencode-v1", "opencode"):
        managed = _opencode_managed(path)
        ready = managed and (provider_id == "opencode-v1" or path.with_name("package.json").is_file())
        return managed, False, ready
    return _state(provider_id, _read(path)[1])


def is_configured(provider_id):
    try:
        return not is_revoked(provider_id) and _provider_state(provider_id)[2]
    except (OSError, ValueError):
        return False


def _opencode_managed(path):
    try:
        return path.read_bytes().startswith(b"// VoiceReader OpenCode integration\n")
    except FileNotFoundError:
        return False


def disconnect_legacy_source(provider_id):
    with LOCK:
        path = _receipt_path()
        receipts = _read_json(path, {})
        receipts[provider_id] = {"removed": True}
        _write_json(path, receipts)
        try:
            _remove_legacy_hook(provider_id)
        except (OSError, ValueError):
            # Revocation still takes effect when external files are missing or unreadable.
            pass


def _remove_legacy_hook(provider_id):
    path = config_path(provider_id)
    if provider_id == "kimi-code":
        _remove_kimi_hook(path.resolve())
        return
    if provider_id in RUNNER_MARKERS:
        previous, managed, _ = _runner_state(provider_id, path)
        if managed and path.read_bytes() == previous:
            path.unlink()
        return
    if provider_id in ("opencode-v1", "opencode"):
        if _opencode_managed(path):
            path.unlink()
            if provider_id == "opencode":
                path.with_name("package.json").unlink(missing_ok=True)
                if not any(path.parent.iterdir()):
                    path.parent.rmdir()
        return
    path = path.resolve()
    previous, document = _read(path)
    entries = _entries(document, provider_id)
    if not any(_is_managed(provider_id, entry) for entry in entries):
        return
    _remove_managed(provider_id, entries)
    if provider_id == "antigravity" and document[MANAGED_GROUP] == {
        "enabled": True, PROVIDERS[provider_id].event: [],
    }:
        del document[MANAGED_GROUP]
    _write(path, (json.dumps(document, ensure_ascii=False, indent=2) + "\n").encode("utf-8"), previous)


def _verification_key(provider_id, legacy):
    sources = [config_path(provider_id)]
    if legacy:
        sources.append(sources[0].parent / "scripts" / "stop_tts.py")
    elif provider_id == "opencode":
        sources.append(sources[0].with_name("package.json"))
    elif provider_id != "opencode-v1":
        sources.append(DATA_DIR / "hooks" / "forward_reply.py")

    fingerprint = []
    for source in sources:
        info = source.stat()
        fingerprint.append([info.st_ino, info.st_size, info.st_mtime_ns])
    return fingerprint


def _receipt_path():
    return DATA_DIR / "integration_receipts.json"


def is_revoked(provider_id):
    receipt = _read_json(_receipt_path(), {}).get(provider_id)
    return isinstance(receipt, dict) and receipt.get("removed") is True


def _was_verified(receipt):
    return isinstance(receipt, list) or (
        isinstance(receipt, dict) and receipt.get("was_verified") is True
    )


def record_reply(provider_id) -> bool:
    """Return true on the first reply after an explicit connection attempt."""
    try:
        with LOCK:
            _, legacy, installed = _provider_state(provider_id)
            if not installed:
                return False
            stamp = _verification_key(provider_id, legacy)
            path = _receipt_path()
            receipts = _read_json(path, {})
            previous = receipts.get(provider_id)
            if previous == stamp or (isinstance(previous, dict) and previous.get("removed")):
                return False
            receipts[provider_id] = stamp
            _write_json(path, receipts)
            return isinstance(previous, dict) and (previous.get("pending") is True or "started_at" in previous)
    except (OSError, ValueError):
        # A storage failure must not interrupt ingestion.
        return False


CUSTOM_MECHANISMS = ("Hook", "插件事件", "CLI 任务输出", "API 事件", "浏览器扩展", "系统辅助功能")


def _registry_path():
    return DATA_DIR / "registered_integrations.json"


def register_source(body):
    identity = []
    for key, limit in (("product", 80), ("surface", 80), ("version", 60)):
        value = body.get(key)
        if not isinstance(value, str) or not 0 < len(value.strip()) <= limit or not value.isprintable() or "·" in value:
            raise ValueError(f"请提供真实的 {key}")
        identity.append(value.strip())
    mechanism = body.get("mechanism")
    if mechanism not in CUSTOM_MECHANISMS:
        raise ValueError("请选择实际的回复完成事件来源")
    key = "external-" + hashlib.sha256(json.dumps(identity, ensure_ascii=False).encode()).hexdigest()[:32]
    with LOCK:
        path = _registry_path()
        entries = _read_json(path, {})
        entry = entries.get(key)
        if entry is None:
            product, surface, version = identity
            entry = {
                "product": product, "label": f"{surface} · {version}", "surface": surface, "version": version,
                "name": " · ".join(identity), "mechanism": mechanism,
                "token": secrets.token_urlsafe(32), "configured": False,
            }
            entries[key] = entry
            _write_json(path, entries)
        elif entry["mechanism"] != mechanism:
            raise ValueError("此入口已用另一种方式登记，请先断开原连接")
        return {"provider": key, "token": entry["token"], "name": entry["name"]}


def _matches_token(entry, token):
    return (
        entry is not None and isinstance(token, str) and token.isascii() and len(token) == 43
        and hmac.compare_digest(token, entry["token"])
    )


def _registered_online(entry):
    deadline = entry.get("heartbeat_deadline")
    return entry.get("online", True) and (deadline is None or deadline > time.time())


def accept_registered_reply(key, token):
    with LOCK:
        path = _registry_path()
        entries = _read_json(path, {})
        entry = entries.get(key)
        if not _matches_token(entry, token):
            return None
        first = not entry["configured"]
        if first:
            set_source_auto_read(entry["name"], True, only_if_missing=True)
        interval = entry.get("heartbeat_seconds")
        if first or not _registered_online(entry) or interval is not None:
            entry.update(configured=True, online=True)
            if interval is not None:
                entry["heartbeat_deadline"] = time.time() + 3 * interval
            _write_json(path, entries)
        return entry["name"], first


def report_registered_state(key, token, online, heartbeat_seconds=None):
    if (not isinstance(key, str) or type(online) is not bool or
            (heartbeat_seconds is not None and
             (not online or type(heartbeat_seconds) is not int or not 15 <= heartbeat_seconds <= 300))):
        raise ValueError("无效的连接状态")
    with LOCK:
        path = _registry_path()
        entries = _read_json(path, {})
        entry = entries.get(key)
        if not _matches_token(entry, token) or not entry["configured"]:
            return False
        entry["online"] = online
        interval = heartbeat_seconds if heartbeat_seconds is not None else entry.get("heartbeat_seconds")
        if interval is not None:
            entry["heartbeat_seconds"] = interval
            entry["heartbeat_deadline"] = time.time() + 3 * interval
        _write_json(path, entries)
        return True


def disconnect_registered_source(key):
    with LOCK:
        path = _registry_path()
        entries = _read_json(path, {})
        entry = entries.pop(key, None)
        if entry is None:
            return None
        _write_json(path, entries)
        return entry["name"]


def connection_prompt():
    base = f"http://127.0.0.1:{LOCAL_PORT}"
    return (
        "请将当前会话的最终回复接入 VoiceReader 自动朗读。确认产品、实际会话入口（桌面、网页、IDE 或 CLI）和准确版本。"
        "能调用终端不代表当前会话是 CLI。入口不确定时，请先向我确认。\n\n"
        f"本机服务地址为 {base}。它指向运行 VoiceReader 的这台电脑，与下载目录、安装位置和用户名无关。"
        '保持 VoiceReader 打开，从同一台电脑请求 GET /api/health，确认返回 {"app":"VoiceReader"}。'
        "将下文的接口路径拼接到这个地址，本机请求须直连，可用 curl --noproxy '*'。"
        "如果运行在云端或远程环境，请明确提示我在安装 VoiceReader 的电脑继续操作。"
        "本机检查失败时，请先让我检查应用是否启动、端口是否被占用。不要尝试猜测安装路径、改用公网地址或自行更换端口。\n\n"
        "1. 核实当前入口是否能通过 Hook、插件事件、CLI 任务输出、API 事件、浏览器扩展或系统辅助功能，"
        "在回复完成后取得正文。缺少可靠信号时请说明情况，不要改配同品牌的其他入口。"
        "如确实需要访问目标软件的文件，请按目标软件的官方机制在当前电脑定位。\n\n"
        "2. 获得授权后，向 /api/integrations/register 发送 JSON。"
        '字段为 {"product":"实际产品名","surface":"实际入口名称","version":"准确版本号","mechanism":"上列一种方式"}。'
        "下列写入接口均使用 POST 和 Content-Type: application/json。"
        "将登记返回的 provider 和 token 仅保存在用户私有的本机配置中，勿输出到对话。\n\n"
        "3. 从当前入口的真实回复完成事件向 /api/integrations/reply 回传。"
        '字段为 {"provider":"返回的标识","token":"返回的令牌","text":"最终回复","message_id":"可选的稳定回复标识"}。'
        "保留用户既有配置，重复配置同一入口时更新已有回传项。需要授权、重启或安装时，请只给必要步骤。"
        "若接入机制支持状态上报，可向 /api/integrations/state 发送 provider、token 和 connected。"
        "长驻适配器可定期上报 connected=true 和 heartbeat_seconds（15–300 秒）。\n\n"
        "4. 在同一入口发一条真实测试消息。VoiceReader 收到首条回传后，才会显示连接卡片、加入朗读来源并播报连接成功。"
        "不要用手工调用回传接口冒充来自目标入口的回复。"
    )


def _mechanism(key):
    if key == "deepseek-headless":
        return "CLI 任务输出"
    if key in ("opencode", "opencode-v1"):
        return "插件事件"
    return "Hook"


def registered_integrations():
    registered = []
    receipts = _read_json(_receipt_path(), {})
    for key, provider in PROVIDERS.items():
        receipt = receipts.get(key)
        if not _was_verified(receipt):
            continue
        verified = False
        try:
            _, legacy, installed = _provider_state(key)
            verified = installed and receipt == _verification_key(key, legacy)
        except (OSError, ValueError):
            pass
        product, label = PROVIDER_PRODUCTS.get(key, (provider.name, provider.name))
        registered.append({
            "id": key, "name": provider.name, "product": product, "label": label,
            "configured": verified, "version": {"opencode-v1": "1.x", "opencode": "2.x"}.get(key),
            "mechanism": _mechanism(key),
        })
    for key, entry in _read_json(_registry_path(), {}).items():
        if entry["configured"]:
            surface, _, version = entry["label"].partition(" · ")
            registered.append({
                "id": key, "product": entry["product"], "label": entry.get("surface", surface),
                "name": entry["name"], "version": entry.get("version", version),
                "configured": _registered_online(entry), "mechanism": entry["mechanism"],
            })
    config = load_config()
    for item in registered:
        item["auto_read"] = auto_read_for_source(item["name"], config)
    return sorted(registered, key=lambda item: item["name"].casefold())
