#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""表情包小抽屉 · 单文件小服务（只用 Python 标准库）。

    python3 server.py            # 然后浏览器打开 http://127.0.0.1:8767

它做四件事：
1. 端出 web/ 里的管理页：上传、改名、开关「小机能不能用」、删除（要登录）；
2. 端出图片：GET /stickers/img/<编号>（不加登录，聊天客户端直接取）；
3. 给你自己的前端三条接口（见 README）：context / expand / normalize；
4. 给 AI 客户端一个只读 MCP 端点：/mcp（要 Bearer token）。

云端部署时从环境变量读配置，不设也能在本地跑：
    SHELF_PASSWORD_SHA256  登录密码的 sha256（十六进制）；设了才要求登录
    SHELF_SESSION_SECRET   登录 cookie 的签名密钥
    SHELF_MCP_TOKEN        /mcp 的 Bearer token
    SHELF_PUBLIC_BASE      对外网址（拼 MCP 里的图片地址），如 https://example.com
    STICKER_DATA_DIR       数据目录，默认 ./data
    SHELF_PORT             端口，默认 8767
"""
from __future__ import annotations

import json
import os
import sys
from html import escape
from http import HTTPStatus
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlsplit

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
import auth  # noqa: E402
import labeler  # noqa: E402
import mcp_server  # noqa: E402
import stickers  # noqa: E402

HOST = os.environ.get("SHELF_HOST") or "0.0.0.0"
PORT = int(os.environ.get("SHELF_PORT") or os.environ.get("PORT") or 8767)
PORT_TRIES = 12
MAX_JSON = 64 * 1024
COOKIE_MAX_AGE = auth.COOKIE_DAYS * 86400


class Handler(SimpleHTTPRequestHandler):
    server_version = "StickerShelf/1.1"

    def __init__(self, *a, **kw):
        super().__init__(*a, directory=str(ROOT / "web"), **kw)

    def log_message(self, fmt, *args):  # 图片不刷屏
        line = args[0] if args else ""
        if "/stickers/img/" in line:
            return
        super().log_message(fmt, *args)

    # ── 小工具 ──
    def _send(self, body: bytes, content_type: str, code: int = 200, cors: bool = False, cache: str = "no-store"):
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", cache)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        if cors:  # 读接口允许你自己别的端口上的前端来调
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj, code: int = 200, cors: bool = False):
        self._send(json.dumps(obj, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8", code, cors)

    def _error(self, message: str, code: int = 400):
        self._json({"error": message}, code)

    def _redirect(self, location: str, cookie: str | None = None):
        self.send_response(HTTPStatus.SEE_OTHER)
        self.send_header("Location", location)
        if cookie:
            self.send_header("Set-Cookie", cookie)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _cookie(self, value: str, max_age: int) -> str:
        parts = [f"{auth.COOKIE_NAME}={value}", "Path=/", "HttpOnly", "SameSite=Lax", f"Max-Age={max_age}"]
        if self._https():
            parts.append("Secure")
        return "; ".join(parts)

    def _https(self) -> bool:
        proto = (self.headers.get("X-Forwarded-Proto") or "").split(",")[0].strip().lower()
        return proto == "https"

    def _client_ip(self) -> str:
        forwarded = (self.headers.get("X-Forwarded-For") or "").split(",")[0].strip()
        return forwarded or self.client_address[0]

    def _logged_in(self) -> bool:
        if not auth.password_hash():  # 没设密码 = 本地开发，不拦
            return True
        token = auth.cookie_values(self.headers).get(auth.COOKIE_NAME, "")
        return auth.session_valid(token)

    def _deny(self):
        path = urlsplit(self.path).path
        if path.startswith("/stickers/"):
            return self._error("请先登录。", 401)
        target = "/login"
        if path not in ("", "/"):
            target += "?next=" + quote(self.path)
        return self._redirect(target)

    def _same_origin(self) -> bool:
        """改数据的接口只给本页面用：别的网站不能偷偷替你上传或删除。"""
        origin = self.headers.get("Origin")
        if not origin:
            return True
        host = self.headers.get("Host", "")
        return urlsplit(origin).netloc == host

    def _body(self, limit: int) -> bytes:
        length = int(self.headers.get("Content-Length") or 0)
        if length > limit:
            raise stickers.StickerError("内容太大了。", 413)
        return self.rfile.read(length) if length else b""

    def _json_body(self) -> dict:
        try:
            data = json.loads(self._body(MAX_JSON) or b"{}")
        except ValueError as error:
            raise stickers.StickerError("请求不是有效的 JSON。") from error
        if not isinstance(data, dict):
            raise stickers.StickerError("请求不是有效的 JSON。")
        return data

    # ── 登录 ──
    def _login_page(self, error: str = "", next_url: str = "/"):
        template = (ROOT / "web" / "login.html").read_text(encoding="utf-8")
        page = template.replace("{{ERROR}}", escape(error)).replace("{{NEXT}}", escape(next_url, quote=True))
        self._send(page.encode("utf-8"), "text/html; charset=utf-8", 200)

    def _do_login(self):
        raw = self._body(4096).decode("utf-8", "replace")
        form = parse_qs(raw)
        password = (form.get("password") or [""])[0]
        next_url = (form.get("next") or ["/"])[0]
        if not next_url.startswith("/") or next_url.startswith("//") or next_url.startswith("/login"):
            next_url = "/"
        ip = self._client_ip()
        if auth.too_many(ip):
            return self._login_page("试错次数太多了，等 15 分钟再试。", next_url)
        if auth.password_ok(password):
            auth.clear_fail(ip)
            return self._redirect(next_url, self._cookie(auth.issue_session(), COOKIE_MAX_AGE))
        auth.record_fail(ip)
        return self._login_page("密码不对，再试一次。", next_url)

    def _do_logout(self):
        return self._redirect("/login", self._cookie("", 0))

    # ── 路由 ──
    def do_OPTIONS(self):
        if urlsplit(self.path).path == "/mcp":
            return mcp_server.handle_options(self)
        self._send(b"", "text/plain", 204, cors=True)

    def do_GET(self):
        path = urlsplit(self.path).path
        if path == "/health":
            return self._json({"ok": True})
        if path == "/login":
            return self._login_page()
        if path == "/logout":
            return self._do_logout()
        if path == "/mcp":
            return mcp_server.handle_get(self)
        if path == "/favicon.ico":
            return self._send(b"", "image/x-icon", 204)
        if path.startswith("/stickers/img/"):
            found = stickers.image_path(path.rsplit("/", 1)[-1])
            if found is None:
                return self._error("表情包不存在。", 404)
            file_path, media_type = found
            return self._send(file_path.read_bytes(), media_type, cors=True, cache="public, max-age=604800")
        if path == "/render.js":
            return super().do_GET()
        if not self._logged_in():
            return self._deny()
        if path == "/stickers/api/list":
            return self._json({"items": stickers.list_stickers(), "auto_label": labeler.available()})
        if path == "/stickers/context":
            return self._send(stickers.prompt_context().encode("utf-8"), "text/plain; charset=utf-8", cors=True)
        return super().do_GET()

    def do_POST(self):
        path = urlsplit(self.path).path
        if path == "/login":
            return self._do_login()
        if path == "/logout":
            return self._do_logout()
        if path == "/mcp":
            return mcp_server.handle_post(self)
        if not self._logged_in():
            return self._error("请先登录。", 401)
        try:
            if path == "/stickers/expand":
                data = self._json_body()
                role = "assistant" if data.get("role") == "assistant" else "user"
                return self._json({"text": stickers.expand_for_ai(str(data.get("text") or ""), role)}, cors=True)
            if path == "/stickers/normalize":
                return self._json({"text": stickers.normalise_reply(str(self._json_body().get("text") or ""))}, cors=True)
            if not self._same_origin():
                return self._error("只能在表情包小抽屉自己的页面里修改。", 403)
            if path == "/stickers/api/upload":
                raw = self._body(stickers.MAX_BYTES + 1)
                label = unquote(self.headers.get("X-Label") or "")
                auto = False
                if not stickers.clean_label(label):
                    kind = stickers.sniff_image(raw)
                    label = labeler.suggest_label(raw, kind[1]) if kind and len(raw) <= stickers.MAX_BYTES else ""
                    auto = bool(label)
                return self._json({**stickers.add_sticker(raw, label), "auto_labelled": auto}, 201)
            if path == "/stickers/api/update":
                data = self._json_body()
                enabled = data.get("ai_enabled")
                return self._json(stickers.update_sticker(
                    str(data.get("id") or ""),
                    label=data["label"] if isinstance(data.get("label"), str) else None,
                    ai_enabled=enabled if isinstance(enabled, bool) else None,
                ))
            if path == "/stickers/api/delete":
                stickers.delete_sticker(str(self._json_body().get("id") or ""))
                return self._json({"ok": True})
        except stickers.StickerError as error:
            return self._error(str(error), error.status)
        return self._error("没有这个接口。", 404)

    def do_DELETE(self):
        if urlsplit(self.path).path == "/mcp":
            return mcp_server.handle_delete(self)
        return self._error("没有这个接口。", 404)


def serve():
    # 端口被占就往后挪，免得撞上别的程序。
    for port in range(PORT, PORT + PORT_TRIES):
        try:
            server = ThreadingHTTPServer((HOST, port), Handler)
        except OSError:
            continue
        print(f"表情包小抽屉开在 http://{HOST}:{port}  （关掉这个窗口就停了）")
        if auth.password_hash():
            print("登录已开启：打开网页要先输密码。")
        else:
            print("没有设置 SHELF_PASSWORD_SHA256，本地不需要登录。")
        if not labeler.available():
            print("没有配置 Claude，自动起名关闭：上传时自己填名字就好（见 README）。")
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        return
    print(f"{PORT}–{PORT + PORT_TRIES - 1} 端口都被占用了，关掉一些程序再试。")
    sys.exit(1)


if __name__ == "__main__":
    serve()
