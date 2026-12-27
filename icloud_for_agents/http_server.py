"""Streamable HTTP transport for MCP (protocol 2025-06-18), stdlib only.

One endpoint, ``POST /mcp``: the body is one JSON-RPC message. A request gets
a single ``application/json`` response (this server never streams, so no
SSE); a notification or response gets ``202 Accepted`` with an empty body.
``GET``/``DELETE /mcp`` return 405. ``GET /healthz`` returns ``ok`` without
auth, for tunnels and health checks.

Every /mcp request needs ``Authorization: Bearer <token>`` (compared in
constant time). The token comes from MCP_HTTP_TOKEN or the macOS Keychain
(service icloud-for-agents-http). An ``Origin`` header, when present, must
be in MCP_HTTP_ALLOWED_ORIGINS. Bodies are capped at 1 MB. The default bind
is 127.0.0.1; any other address needs --allow-remote-bind, and then HTTPS
must be put in front (a tunnel or a reverse proxy).

Tool calls are serialized with the Server's lock. Logs go to stderr and
never include bodies or headers.
"""

from __future__ import annotations

import hmac
import ipaddress
import json
import secrets
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Iterable, Optional, TextIO

from . import __version__, sanitize
from .server import PARSE_ERROR, SUPPORTED_VERSIONS, Server, _error

MAX_BODY = 1024 * 1024
ENDPOINT = "/mcp"
SESSION_HEADER = "Mcp-Session-Id"
MAX_SESSIONS = 1000


class HTTPConfigError(Exception):
    pass


def is_loopback(host: str) -> bool:
    if host in ("localhost",):
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


class MCPHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address, mcp: Server, token: str, allowed_origins: Iterable[str] = (),
                 log: Optional[TextIO] = None) -> None:
        if not token or len(token) < 16:
            raise HTTPConfigError("an HTTP bearer token of at least 16 characters is required")
        self.mcp = mcp
        self.token = token.encode("utf-8")
        self.allowed_origins = {o.strip().rstrip("/").lower() for o in allowed_origins if o.strip()}
        self.log_stream = log or sys.stderr
        self.sessions: dict = {}
        self.sessions_lock = threading.Lock()
        sanitize.register_secret(token)
        super().__init__(address, MCPRequestHandler)

    def new_session(self) -> str:
        sid = secrets.token_hex(16)
        with self.sessions_lock:
            if len(self.sessions) >= MAX_SESSIONS:
                oldest = min(self.sessions, key=self.sessions.get)
                self.sessions.pop(oldest, None)
            self.sessions[sid] = time.time()
        return sid

    def touch_session(self, sid: str) -> bool:
        with self.sessions_lock:
            if sid in self.sessions:
                self.sessions[sid] = time.time()
                return True
        return False

    def log_line(self, text: str) -> None:
        try:
            self.log_stream.write("[icloud-for-agents http] %s\n" % sanitize.scrub(text))
            self.log_stream.flush()
        except Exception:
            pass


class MCPRequestHandler(BaseHTTPRequestHandler):
    server: MCPHTTPServer
    server_version = "icloud-for-agents/" + __version__
    sys_version = ""
    protocol_version = "HTTP/1.1"
    timeout = 60

    # ----------------------------------------------------------- helpers
    def version_string(self) -> str:
        return self.server_version

    def log_message(self, format, *args):  # noqa: A002 - base class signature
        pass  # replaced by _log below (no bodies, no headers)

    def _log(self, status: int, note: str = "") -> None:
        client = self.headers.get("CF-Connecting-IP") or self.client_address[0]
        self.server.log_line("%s %s %s %d%s" % (client, self.command, self.path.split("?")[0],
                                                status, (" " + note) if note else ""))

    def _send(self, status: int, body: bytes = b"", ctype: Optional[str] = None,
              extra: Optional[dict] = None, note: str = "") -> None:
        self.send_response(status)
        if self.command == "POST" and not getattr(self, "_consumed", False):
            # The body was not read: do not reuse this connection.
            self.close_connection = True
            self.send_header("Connection", "close")
        if ctype:
            self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if body and self.command != "HEAD":
            self.wfile.write(body)
        self._log(status, note)

    def _json(self, status: int, obj, extra: Optional[dict] = None, note: str = "") -> None:
        self._send(status, json.dumps(obj, ensure_ascii=False).encode("utf-8"),
                   "application/json", extra, note)

    def _text(self, status: int, text: str, extra: Optional[dict] = None) -> None:
        self._send(status, text.encode("utf-8"), "text/plain; charset=utf-8", extra)

    def _path(self) -> str:
        return self.path.split("?", 1)[0].rstrip("/") or "/"

    def _origin_ok(self) -> bool:
        origin = self.headers.get("Origin")
        if origin is None:
            return True
        return origin.strip().rstrip("/").lower() in self.server.allowed_origins

    def _authorized(self) -> bool:
        header = self.headers.get("Authorization") or ""
        scheme, _, value = header.partition(" ")
        if scheme.lower() != "bearer" or not value.strip():
            return False
        return hmac.compare_digest(value.strip().encode("utf-8"), self.server.token)

    def _guard(self) -> bool:
        """Origin and auth checks shared by every /mcp method. False if a reply was sent."""
        if not self._origin_ok():
            self._text(403, "Forbidden origin")
            return False
        if not self._authorized():
            self._json(401, {"error": "unauthorized"},
                       {"WWW-Authenticate": 'Bearer realm="icloud-for-agents"'})
            return False
        return True

    # ----------------------------------------------------------- methods
    def do_GET(self):
        path = self._path()
        if path == "/healthz":
            self._text(200, "ok")
        elif path == ENDPOINT:
            if self._guard():
                self._text(405, "Method Not Allowed: this server does not offer an SSE stream",
                           {"Allow": "POST"})
        else:
            self._text(404, "Not Found")

    def do_DELETE(self):
        if self._path() != ENDPOINT:
            self._text(404, "Not Found")
        elif self._guard():
            self._text(405, "Method Not Allowed", {"Allow": "POST"})

    def do_PUT(self):
        self._text(405, "Method Not Allowed", {"Allow": "POST"})

    do_PATCH = do_PUT

    def do_POST(self):
        self._consumed = False
        if self._path() != ENDPOINT:
            self._text(404, "Not Found")
            return
        if not self._guard():
            return
        version = self.headers.get("MCP-Protocol-Version")
        if version and version not in SUPPORTED_VERSIONS:
            self._text(400, "Unsupported MCP-Protocol-Version")
            return
        ctype = (self.headers.get("Content-Type") or "application/json").split(";")[0].strip().lower()
        if ctype != "application/json":
            self._text(415, "Content-Type must be application/json")
            return
        if self.headers.get("Transfer-Encoding", "").lower() == "chunked":
            self._text(411, "Content-Length required")
            return
        try:
            length = int(self.headers.get("Content-Length", ""))
        except ValueError:
            self._text(411, "Content-Length required")
            return
        if length < 0 or length > MAX_BODY:
            self.close_connection = True
            self._text(413, "Request body too large (max 1 MB)")
            return
        raw = self.rfile.read(length)
        self._consumed = True
        try:
            message = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            self._json(400, _error(None, PARSE_ERROR, "Parse error"))
            return

        sid = self.headers.get(SESSION_HEADER)
        if sid:
            # Accepted even when unknown (e.g. after a restart): sessions carry no state here.
            self.server.touch_session(sid)

        method = message.get("method") if isinstance(message, dict) else None
        response = self.server.mcp.handle_message(message)
        if response is None:
            self._send(202, note=str(method or "response"))
            return
        extra = {}
        if method == "initialize" and "result" in response:
            extra[SESSION_HEADER] = self.server.new_session()
        elif sid:
            extra[SESSION_HEADER] = sid
        if method == "tools/call":
            # Do not keep an IMAP connection open between calls: it would go stale.
            try:
                with self.server.mcp.lock:
                    self.server.mcp.ctx.close()
            except Exception:
                pass
        self._json(200, response, extra, note=str(method))


def make_server(mcp: Server, token: str, host: str = "127.0.0.1", port: int = 8765,
                allowed_origins: Iterable[str] = (), allow_remote_bind: bool = False,
                log: Optional[TextIO] = None) -> MCPHTTPServer:
    if not is_loopback(host) and not allow_remote_bind:
        raise HTTPConfigError(
            "refusing to bind to %s: only loopback is allowed by default. Pass --allow-remote-bind "
            "(or MCP_ALLOW_REMOTE_BIND=1) and put HTTPS in front (Cloudflare Tunnel, Caddy, nginx)."
            % host)
    return MCPHTTPServer((host, port), mcp, token, allowed_origins, log=log)


def serve_http(host: Optional[str] = None, port: Optional[int] = None,
               allow_remote_bind: Optional[bool] = None, log: Optional[TextIO] = None) -> int:
    from .config import ConfigError, get_http_token
    from .tools import Context

    log = log or sys.stderr
    ctx = Context()
    try:
        cfg = ctx.config
    except ConfigError as exc:
        log.write("error: %s\n" % exc)
        return 1
    host = host or cfg.http_host
    port = int(port or cfg.http_port)
    remote = cfg.allow_remote_bind if allow_remote_bind is None else (allow_remote_bind or cfg.allow_remote_bind)
    token = get_http_token(cfg)
    if not token:
        log.write("error: no HTTP token. Run `python3 -m icloud_for_agents token` first "
                  "(or set MCP_HTTP_TOKEN).\n")
        return 1
    mcp = Server(ctx, log=log)
    try:
        httpd = make_server(mcp, token, host, port, cfg.http_allowed_origins, remote, log=log)
    except (HTTPConfigError, OSError) as exc:
        log.write("error: %s\n" % exc)
        return 1
    if not is_loopback(host):
        log.write("[icloud-for-agents http] WARNING: listening on %s. This port speaks plain HTTP; "
                  "expose it only through HTTPS (a tunnel or reverse proxy), never directly.\n" % host)
    log.write("[icloud-for-agents http] MCP server %s on http://%s:%d%s (agent send: %s)\n"
              % (__version__, host, httpd.server_address[1], ENDPOINT,
                 "on" if cfg.allow_agent_send else "off"))
    log.flush()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
        ctx.close()
    return 0
