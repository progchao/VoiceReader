"""Explicitly configured HTTPS voice catalogs and synthesis endpoints."""

import argparse
import hashlib
import http.client
import ipaddress
import json
import re
import socket
import ssl
import sys
from pathlib import Path
from urllib.parse import urljoin, urlsplit, urlunsplit

import certifi

from backend.config import DATA_DIR, _read_json, _write_json

SITE_ID = re.compile(r"web-[a-f0-9]{24}")
VOICE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}")
CATALOG_PATH = "/.well-known/voicereader-voices.json"
_site_tokens: dict[str, str] = {}


def normalize_url(value):
    if not isinstance(value, str) or len(value) > 2048 or any(ch.isspace() or ord(ch) < 32 for ch in value):
        raise ValueError("请输入有效的 HTTPS 地址。")
    try:
        parts = urlsplit(value)
        port = parts.port
    except ValueError:
        raise ValueError("请输入有效的 HTTPS 地址。") from None
    if parts.scheme != "https" or not parts.hostname or port not in (None, 443) or parts.username is not None or parts.fragment:
        raise ValueError("请输入公网 HTTPS 地址，网址不能带登录信息或片段。")
    host = parts.hostname.encode("idna").decode("ascii")
    if not re.fullmatch(r"[a-z0-9.-]+", host) or "." not in host:
        raise ValueError("请输入有效的公网域名。")
    return urlunsplit(("https", host, parts.path or "/", parts.query, ""))


class PublicHTTPSConnection(http.client.HTTPSConnection):
    def __init__(self, host, address):
        self.address = address
        super().__init__(host, port=443, timeout=10, context=ssl.create_default_context(cafile=certifi.where()))

    def connect(self):
        raw = socket.create_connection((self.address, self.port), self.timeout)
        try:
            self.sock = self._context.wrap_socket(raw, server_hostname=self.host)
        except Exception:
            raw.close()
            raise


def request_public(url, accept, max_bytes, payload=None, token=None):
    url = urlsplit(normalize_url(url))
    addresses = list(dict.fromkeys(entry[4][0] for entry in socket.getaddrinfo(url.hostname, 443, type=socket.SOCK_STREAM)))
    ips = [ipaddress.ip_address(address) for address in addresses]
    if not ips or any(not ip.is_global or ip.is_multicast for ip in ips):
        raise ValueError("该网址指向本机或非公网地址。")
    path = urlunsplit(("", "", url.path, url.query, ""))
    headers = {"Accept": accept}
    if payload is not None:
        headers["Content-Type"] = "application/json"
    if token:
        headers["Authorization"] = f"Bearer {token}"
    for address in addresses[:4]:
        connection = PublicHTTPSConnection(url.hostname, address)
        try:
            connection.connect()
        except OSError:
            connection.close()
            continue
        try:
            connection.request("GET" if payload is None else "POST", path, body=payload, headers=headers)
            with connection.getresponse() as response:
                if response.status in (401, 403):
                    raise ValueError("网站拒绝了请求，请检查授权。")
                if response.status != 200:
                    raise ValueError(f"网站返回 HTTP {response.status}，请确认目录或合成接口地址。")
                content_type = response.headers.get_content_type()
                valid = (content_type == "application/json" or content_type.endswith("+json")) if accept == "application/json" else content_type in ("audio/mpeg", "audio/mp3")
                if not valid:
                    raise ValueError("该网址未返回所需的 JSON 目录或 MP3 音频。")
                data = response.read(max_bytes + 1)
                if len(data) > max_bytes:
                    raise ValueError("服务响应超过大小限制。")
                return data
        finally:
            connection.close()
    raise OSError("无法连接语音网站")


def site_file(provider):
    if not SITE_ID.fullmatch(provider):
        raise ValueError("语音网站编号无效。")
    return DATA_DIR / f"voices-{provider}.json"


def site_catalog(provider):
    return _read_json(site_file(provider), {})


def site_sources():
    sites = []
    for path in sorted(DATA_DIR.glob("voices-web-*.json")):
        provider = path.stem.removeprefix("voices-")
        if not SITE_ID.fullmatch(provider):
            continue
        site = site_catalog(provider)
        if isinstance(site.get("name"), str):
            sites.append({
                "id": provider, "name": site["name"], "authorization_url": site.get("authorization_url", ""),
                "requires_token": site.get("authentication") == "bearer",
                "needs_token": site.get("authentication") == "bearer" and provider not in _site_tokens,
            })
    return sites


def site_token(provider):
    return _site_tokens.get(provider)


def set_site_token(provider, token):
    site = site_catalog(provider)
    if site.get("authentication") != "bearer" or not re.fullmatch(r"[A-Za-z0-9._~+/=-]{1,4096}", token):
        raise ValueError("请输入网站提供的有效访问令牌。")
    _site_tokens[provider] = token


def discover_site(value):
    manifest_url = normalize_url(value)
    parts = urlsplit(manifest_url)
    if parts.path == "/" and not parts.query:
        manifest_url = urljoin(manifest_url, CATALOG_PATH)
    catalog = json.loads(request_public(manifest_url, "application/json", 1024 * 1024))
    if not isinstance(catalog, dict) or type(catalog.get("version")) is not int or catalog["version"] != 1:
        raise ValueError("该网址没有提供 VoiceReader JSON v1 音色目录。")

    def endpoint(key):
        value = catalog.get(key)
        if not isinstance(value, str) or not value:
            return ""
        address = normalize_url(urljoin(manifest_url, value))
        if urlsplit(address).netloc != parts.netloc:
            raise ValueError("合成与授权地址须与音色目录使用同一域名。")
        return address

    synthesis_url = endpoint("synthesis_url")
    authorization_url = endpoint("authorization_url")
    rows = catalog.get("voices")
    authentication = catalog.get("authentication", "none")
    if not synthesis_url or not isinstance(rows, list) or authentication not in ("none", "bearer"):
        raise ValueError("目录需包含声音列表、兼容的合成地址和授权类型。")
    voices = {}
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("id"), str) or not VOICE_ID.fullmatch(row["id"]):
            raise ValueError("音色列表包含无效的音色编号。")
        label = row.get("name")
        locale = row.get("locale", "")
        if row["id"] in voices or not isinstance(label, str) or not label.strip() or not isinstance(locale, str):
            raise ValueError("每个音色需有名称及唯一编号。")
        revision = hashlib.sha256(json.dumps([synthesis_url, row], sort_keys=True).encode()).hexdigest()[:16]
        voices[row["id"]] = {"id": row["id"], "name": label.strip()[:120], "locale": locale[:32], "revision": revision}

    name = catalog.get("name")
    provider = "web-" + hashlib.sha256(manifest_url.encode()).hexdigest()[:24]
    previous = site_catalog(provider)
    previous_voices = {voice["id"]: voice["revision"] for voice in previous.get("voices", [])}
    updated = [key for key, voice in voices.items() if key in previous_voices and previous_voices[key] != voice["revision"]]
    if previous.get("synthesis_url") != synthesis_url or authentication != "bearer":
        _site_tokens.pop(provider, None)
    _write_json(site_file(provider), {
        "name": name.strip()[:120] if isinstance(name, str) and name.strip() else parts.hostname,
        "catalog_url": manifest_url, "synthesis_url": synthesis_url, "authorization_url": authorization_url,
        "authentication": authentication, "voices": list(voices.values()),
    })
    return provider, list(voices.values()), updated


def refresh_site(provider):
    url = site_catalog(provider).get("catalog_url")
    if not isinstance(url, str):
        raise ValueError("找不到这个语音网站的目录。")
    return discover_site(url)


def web_voice_cli(provider):
    parser = argparse.ArgumentParser()
    parser.add_argument("--voice", required=True)
    parser.add_argument("--rate", required=True)
    parser.add_argument("--file")
    parser.add_argument("--write-media", required=True)
    args = parser.parse_args()
    try:
        params = json.load(sys.stdin)
        site = site_catalog(provider)
        if not any(voice["id"] == args.voice for voice in site.get("voices", [])):
            raise ValueError("音色不在网站当前目录中。")
        needs_token = site.get("authentication") == "bearer"
        token = params.get("token") if needs_token else None
        if needs_token and not token:
            raise ValueError("请先输入网站提供的访问令牌。")
        payload = json.dumps({"voice": args.voice, "rate": args.rate, "text": params["text"]}).encode()
        audio = request_public(site["synthesis_url"], "audio/mpeg", 16 * 1024 * 1024, payload, token)
        if not (audio.startswith(b"ID3") or len(audio) >= 2 and audio[0] == 0xFF and audio[1] & 0xE0 == 0xE0):
            raise ValueError("网站未返回有效 MP3 音频。")
        Path(args.write_media).write_bytes(audio)
    except (OSError, ValueError, KeyError, http.client.HTTPException):
        parser.exit(1, "网站语音合成失败，请检查地址、授权以及返回的音频格式。\n")
