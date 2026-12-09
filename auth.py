# -*- coding: utf-8 -*-
"""登录与凭据：密码只存 sha256、会话是签名 cookie、登录失败按 IP 计数。

云端部署时从环境变量读：
    SHELF_PASSWORD_SHA256  登录密码的 sha256（十六进制）；不设就不要求登录（本地开发）
    SHELF_SESSION_SECRET   签到 cookie 的签名密钥；不设就每次启动随机生成
    SHELF_MCP_TOKEN        MCP 端点的 Bearer token
    SHELF_COOKIE_DAYS      登录保持天数，默认 30
"""
from __future__ import annotations

import hashlib
import hmac
import os
import secrets
import threading
import time
from http.cookies import SimpleCookie

COOKIE_NAME = "shelf_session"
COOKIE_DAYS = max(1, int(os.environ.get("SHELF_COOKIE_DAYS") or 30))

MAX_FAILS = 8
WINDOW = 15 * 60

_LOCK = threading.Lock()
_FAILS: dict[str, list] = {}
_FALLBACK_SECRET: bytes | None = None


def sha256_hex(text: str) -> str:
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()


def password_hash() -> str:
    return (os.environ.get("SHELF_PASSWORD_SHA256") or "").strip().lower()


def password_ok(value: str) -> bool:
    stored = password_hash()
    if not stored:
        return False
    return hmac.compare_digest(sha256_hex(value), stored)


def mcp_token_ok(value: str) -> bool:
    token = (os.environ.get("SHELF_MCP_TOKEN") or "").strip()
    if not token or not value:
        return False
    return hmac.compare_digest((value or "").strip(), token)


def _secret() -> bytes:
    global _FALLBACK_SECRET
    configured = os.environ.get("SHELF_SESSION_SECRET") or ""
    if configured:
        return configured.encode("utf-8")
    if _FALLBACK_SECRET is None:
        _FALLBACK_SECRET = secrets.token_bytes(32)
    return _FALLBACK_SECRET


def issue_session() -> str:
    expires = int(time.time()) + COOKIE_DAYS * 86400
    nonce = secrets.token_urlsafe(12)
    payload = f"v1.{expires}.{nonce}"
    signature = hmac.new(_secret(), payload.encode("utf-8"), hashlib.sha256).hexdigest()[:32]
    return f"{payload}.{signature}"


def session_valid(token: str) -> bool:
    parts = (token or "").split(".")
    if len(parts) != 4 or parts[0] != "v1":
        return False
    try:
        expires = int(parts[1])
    except ValueError:
        return False
    if expires < time.time():
        return False
    payload = ".".join(parts[:3])
    signature = hmac.new(_secret(), payload.encode("utf-8"), hashlib.sha256).hexdigest()[:32]
    return hmac.compare_digest(signature, parts[3])


def cookie_values(headers) -> dict:
    try:
        jar = SimpleCookie(headers.get("Cookie") or "")
    except Exception:  # noqa: BLE001 - 坏 cookie 当没登录
        return {}
    return {name: morsel.value for name, morsel in jar.items()}


def too_many(ip: str) -> bool:
    now = time.time()
    with _LOCK:
        attempts = [stamp for stamp in _FAILS.get(ip, []) if now - stamp < WINDOW]
        _FAILS[ip] = attempts
        return len(attempts) >= MAX_FAILS


def record_fail(ip: str) -> None:
    with _LOCK:
        _FAILS.setdefault(ip, []).append(time.time())


def clear_fail(ip: str) -> None:
    with _LOCK:
        _FAILS.pop(ip, None)
