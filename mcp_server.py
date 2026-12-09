# -*- coding: utf-8 -*-
"""MCP 端点（Streamable HTTP），只读：让 AI 客户端按 token 读表情包清单。

协议：POST /mcp 走 JSON-RPC 2.0（initialize / tools/list / tools/call / ping），
响应直接用 application/json；GET /mcp 开一条 SSE 心跳流；DELETE /mcp 结束会话。
鉴权：Authorization: Bearer <SHELF_MCP_TOKEN>。

不依赖任何第三方包，只用标准库。
"""
from __future__ import annotations

import json
import secrets
import time

import auth
import stickers

SERVER_NAME = "sticker-shelf"
SERVER_VERSION = "1.1.0"
PROTOCOLS = ("2025-06-18", "2025-03-26", "2024-11-05")
MAX_BODY = 1 << 20
HEARTBEAT = 15

INSTRUCTIONS = (
    "这里是「表情包小抽屉」：使用者自己上传的表情包，只能读。"
    "先调 list_stickers 看有哪些，名字就是它表达的情绪；"
    "要发的时候把 [sticker:编号] 单独成段，前端会换成图。"
    "挑一张合适的，别每次都用同一张，也别解释这个标记。"
)

TOOLS = [
    {
        "name": "list_stickers",
        "title": "表情包清单",
        "description": "列出使用者允许 AI 使用的表情包：编号、名字、图片地址。发之前先看这里，不要编造编号。",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
        "annotations": {"readOnlyHint": True, "openWorldHint": False},
    },
    {
        "name": "get_sticker",
        "title": "取一个表情包",
        "description": "按编号取一张表情包的名字和图片地址；编号不存在时返回错误。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "id": {"type": "string", "description": "表情包编号，形如 u-0123456789"},
            },
            "required": ["id"],
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": True, "openWorldHint": False},
    },
]


class ToolError(Exception):
    """工具内部的、可以给 AI 看的错误。"""


# ── HTTP 小工具 ───────────────────────────────────────

def _cors(handler) -> None:
    handler.send_header("Access-Control-Allow-Origin", "*")
    handler.send_header("Access-Control-Allow-Methods", "POST, GET, DELETE, OPTIONS")
    handler.send_header(
        "Access-Control-Allow-Headers",
        "Authorization, Content-Type, Mcp-Session-Id, MCP-Protocol-Version",
    )
    handler.send_header("Access-Control-Expose-Headers", "Mcp-Session-Id")


def _write(handler, payload=None, code: int = 200, headers: dict | None = None) -> None:
    body = b"" if payload is None else json.dumps(payload, ensure_ascii=False).encode("utf-8")
    handler.send_response(code)
    if payload is not None:
        handler.send_header("Content-Type", "application/json; charset=utf-8")
    handler.send_header("Content-Length", str(len(body)))
    handler.send_header("Cache-Control", "no-store")
    for name, value in (headers or {}).items():
        handler.send_header(name, value)
    _cors(handler)
    handler.end_headers()
    if body:
        handler.wfile.write(body)


def _bearer(handler) -> str:
    raw = handler.headers.get("Authorization") or ""
    if raw.lower().startswith("bearer "):
        return raw[7:].strip()
    return ""


def _read_body(handler) -> bytes:
    try:
        length = int(handler.headers.get("Content-Length") or 0)
    except ValueError:
        length = 0
    if length <= 0:
        return b""
    if length > MAX_BODY:
        raise ValueError("too large")
    return handler.rfile.read(length)


def _unauthorized(handler) -> None:
    _write(
        handler,
        {"error": "invalid_token", "error_description": "缺少或错误的 MCP token"},
        401,
        {"WWW-Authenticate": 'Bearer error="invalid_token"'},
    )


# ── 工具 ─────────────────────────────────────────────

def _base() -> str:
    import os

    return (os.environ.get("SHELF_PUBLIC_BASE") or "").rstrip("/")


def image_url(sticker_id: str) -> str:
    return f"{_base()}/stickers/img/{sticker_id}"


def _run_tool(name: str, arguments: dict) -> tuple[str, dict]:
    if name == "list_stickers":
        items = [item for item in stickers.list_stickers() if item.get("ai_enabled")]
        if not items:
            return (
                "抽屉里还没有允许 AI 使用的表情包。这会儿先别发表情包。",
                {"count": 0, "items": []},
            )
        lines = ["表情包清单（编号｜名字｜图片地址）："]
        for item in items:
            lines.append(f"{item['id']}｜{item['label']}｜{image_url(item['id'])}")
        lines.append("发的时候把 [sticker:编号] 单独放一行；前端会换成图。不要编造编号，也不要解释这个标记。")
        payload = {
            "count": len(items),
            "items": [
                {
                    "id": item["id"],
                    "label": item["label"],
                    "image_url": image_url(item["id"]),
                    "media_type": item.get("media_type", ""),
                }
                for item in items
            ],
        }
        return "\n".join(lines), payload

    if name == "get_sticker":
        sticker_id = str((arguments or {}).get("id") or "").strip()
        item = stickers.find(sticker_id)
        if item is None:
            raise ToolError(f"没有编号为 {sticker_id} 的表情包。先调 list_stickers 看看有哪些。")
        text = f"{item['id']}｜{item['label']}｜{image_url(item['id'])}"
        return text, {
            "id": item["id"],
            "label": item["label"],
            "image_url": image_url(item["id"]),
            "media_type": item.get("media_type", ""),
            "ai_enabled": bool(item.get("ai_enabled", True)),
        }

    raise ToolError(f"没有叫 {name} 的工具。")


# ── JSON-RPC ─────────────────────────────────────────

def _rpc_result(msg_id, result):
    return {"jsonrpc": "2.0", "id": msg_id, "result": result}


def _rpc_error(msg_id, code: int, message: str):
    return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": code, "message": message}}


def _dispatch(handler, message):
    """返回响应 dict；通知（没有 id）返回 None。"""
    if not isinstance(message, dict):
        return _rpc_error(None, -32600, "请求格式不对。")
    method = message.get("method")
    msg_id = message.get("id")
    is_notification = "id" not in message or msg_id is None
    params = message.get("params") if isinstance(message.get("params"), dict) else {}

    if method == "initialize":
        requested = str(params.get("protocolVersion") or "")
        version = requested if requested in PROTOCOLS else PROTOCOLS[0]
        handler._mcp_session = secrets.token_hex(16)  # noqa: SLF001 - 给响应头用
        return _rpc_result(
            msg_id,
            {
                "protocolVersion": version,
                "capabilities": {
                    "tools": {"listChanged": False},
                    "resources": {"listChanged": False},
                },
                "serverInfo": {"name": SERVER_NAME, "title": "表情包小抽屉", "version": SERVER_VERSION},
                "instructions": INSTRUCTIONS,
            },
        )

    if is_notification:
        return None

    if method == "ping":
        return _rpc_result(msg_id, {})

    if method == "tools/list":
        return _rpc_result(msg_id, {"tools": TOOLS})

    if method == "tools/call":
        name = str(params.get("name") or "")
        arguments = params.get("arguments") if isinstance(params.get("arguments"), dict) else {}
        known = {tool["name"] for tool in TOOLS}
        if name not in known:
            return _rpc_error(msg_id, -32602, f"没有叫 {name} 的工具。")
        try:
            text, payload = _run_tool(name, arguments)
        except ToolError as error:
            return _rpc_result(
                msg_id,
                {"content": [{"type": "text", "text": str(error)}], "isError": True},
            )
        return _rpc_result(
            msg_id,
            {
                "content": [{"type": "text", "text": text}],
                "structuredContent": payload,
                "isError": False,
            },
        )

    if method in ("resources/list",):
        return _rpc_result(msg_id, {"resources": []})

    if method in ("prompts/list",):
        return _rpc_result(msg_id, {"prompts": []})

    return _rpc_error(msg_id, -32601, f"不支持的方法：{method}")


def handle_post(handler) -> None:
    if not auth.mcp_token_ok(_bearer(handler)):
        return _unauthorized(handler)
    try:
        raw = _read_body(handler)
    except ValueError:
        return _write(handler, _rpc_error(None, -32600, "内容太大。"), 413)

    try:
        payload = json.loads(raw or b"null")
    except ValueError:
        return _write(handler, _rpc_error(None, -32700, "不是有效的 JSON。"), 400)

    headers = {}
    if isinstance(payload, list):
        replies = [reply for reply in (_dispatch(handler, item) for item in payload) if reply]
        if not replies:
            return _write(handler, None, 202)
        response = replies
    else:
        reply = _dispatch(handler, payload)
        if reply is None:
            return _write(handler, None, 202)
        response = reply

    session = getattr(handler, "_mcp_session", "")
    if session:
        headers["Mcp-Session-Id"] = session
    _write(handler, response, 200, headers)


def handle_get(handler) -> None:
    if not auth.mcp_token_ok(_bearer(handler)):
        return _unauthorized(handler)
    handler.close_connection = True
    handler.send_response(200)
    handler.send_header("Content-Type", "text/event-stream; charset=utf-8")
    handler.send_header("Cache-Control", "no-cache")
    handler.send_header("Connection", "keep-alive")
    handler.send_header("X-Accel-Buffering", "no")
    _cors(handler)
    handler.end_headers()
    try:
        handler.wfile.write(b": connected\n\n")
        handler.wfile.flush()
        while True:
            time.sleep(HEARTBEAT)
            handler.wfile.write(b": ping\n\n")
            handler.wfile.flush()
    except (BrokenPipeError, ConnectionResetError, OSError):
        return


def handle_delete(handler) -> None:
    if not auth.mcp_token_ok(_bearer(handler)):
        return _unauthorized(handler)
    _write(handler, None, 204)


def handle_options(handler) -> None:
    _write(handler, None, 204)
