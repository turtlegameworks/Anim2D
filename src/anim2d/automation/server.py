"""The local automation endpoint: MCP over Streamable HTTP, on 127.0.0.1 only.

    POST /mcp      MCP JSON-RPC (both protocol eras; see mcp.py), answered as application/json
    GET  /         status: app, version, project, where the docs are (JSON)
    GET  /llms.txt the documentation in one page, for assistants that fetch rather than connect

Requests are checked against DNS rebinding: the Host must be a loopback name and any Origin header a
loopback origin, or the request is refused with 403. Each request is answered on its own thread; the
work itself runs where the document lives, through the executor given to the server.

A discovery file (<app data>/automation/<kind>.json: port, pid, version) tells anim2d-cli where to
connect; it is removed when the server stops.
"""

from __future__ import annotations

import base64
import json
import logging
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlsplit

from .. import __version__
from .mcp import (HEADER_MISMATCH, MODERN_VERSIONS, PARSE_ERROR, SUPPORTED_VERSIONS, UNSUPPORTED_VERSION, McpServer,
                  _error)

log = logging.getLogger(__name__)

HOST = "127.0.0.1"
LOOPBACK_NAMES = {"127.0.0.1", "localhost", "[::1]", "::1"}
MAX_BODY = 32 * 1024 * 1024


def discovery_dir() -> Path:
    from .. import paths
    return paths.app_data() / "automation"


def _host_name(value: str) -> str:
    value = value.strip().lower()
    if value.startswith("["):
        return value[: value.find("]") + 1] if "]" in value else value
    return value.rsplit(":", 1)[0] if value.count(":") == 1 else value


def loopback_host(host: str | None) -> bool:
    return bool(host) and _host_name(host) in LOOPBACK_NAMES


def loopback_origin(origin: str | None) -> bool:
    if origin is None:
        return True  # not a browser: native clients send no Origin
    parts = urlsplit(origin.strip())
    return parts.scheme in ("http", "https") and (parts.hostname or "") in {"127.0.0.1", "localhost", "::1"}


def _decode_header(value: str) -> str:
    if value.startswith("=?base64?") and value.endswith("?="):
        try:
            return base64.b64decode(value[9:-2]).decode("utf-8")
        except (ValueError, UnicodeDecodeError):
            return "\0invalid"
    return value


class AutomationServer:
    """Serves one McpServer over HTTP on a background thread."""

    def __init__(self, mcp: McpServer, port: int, kind: str = "app", docs: Callable[[], str] | None = None,
                 status: Callable[[], dict[str, Any]] | None = None,
                 on_request: Callable[[str], None] | None = None):
        self.mcp = mcp
        self.requested_port = port
        self.kind = kind
        self.docs = docs or (lambda: "")
        self.status = status or (lambda: {})
        self.on_request = on_request
        self.httpd: ThreadingHTTPServer | None = None
        self.thread: threading.Thread | None = None
        self.last_activity = time.monotonic()

    @property
    def port(self) -> int:
        return self.httpd.server_address[1] if self.httpd else self.requested_port

    @property
    def url(self) -> str:
        return f"http://{HOST}:{self.port}/mcp"

    @property
    def running(self) -> bool:
        return self.httpd is not None

    def start(self) -> None:
        """Bind and serve; raises OSError when the port is taken."""
        handler = type("Handler", (_Handler,), {"server_ref": self})
        httpd = _HTTPServer((HOST, self.requested_port), handler)
        httpd.daemon_threads = True
        self.httpd = httpd
        self.thread = threading.Thread(target=httpd.serve_forever, name="anim2d-automation", daemon=True)
        self.thread.start()
        self._write_discovery()
        log.info("automation server on %s", self.url)

    def stop(self) -> None:
        httpd, self.httpd = self.httpd, None
        if httpd is not None:
            httpd.shutdown()
            httpd.server_close()
            log.info("automation server stopped")
        self._remove_discovery()

    # discovery file

    def discovery_file(self) -> Path:
        return discovery_dir() / (f"{self.kind}.json" if self.kind == "app" else f"{self.kind}-{os.getpid()}.json")

    def _write_discovery(self) -> None:
        try:
            path = self.discovery_file()
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps({"port": self.port, "url": self.url, "pid": os.getpid(), "kind": self.kind,
                                       "version": __version__, "started": time.time()}), encoding="utf-8")
            os.replace(tmp, path)
        except OSError as exc:
            log.warning("could not write the automation discovery file: %s", exc)

    def _remove_discovery(self) -> None:
        try:
            path = self.discovery_file()
            if path.is_file() and json.loads(path.read_text(encoding="utf-8")).get("pid") == os.getpid():
                path.unlink()
        except (OSError, ValueError):
            pass


class _HTTPServer(ThreadingHTTPServer):
    allow_reuse_address = sys.platform != "win32"  # Windows would let a second program bind the same port

    def handle_error(self, request, client_address) -> None:
        log.debug("automation request from %s failed", client_address, exc_info=True)


class _Handler(BaseHTTPRequestHandler):
    server_ref: AutomationServer
    protocol_version = "HTTP/1.1"
    server_version = f"Anim2D/{__version__}"

    def log_message(self, fmt: str, *args) -> None:
        log.debug("http %s", fmt % args)

    # --- helpers --------------------------------------------------------------------------------

    def _send(self, status: int, body: bytes = b"", content_type: str = "application/json",
              extra: dict[str, str] | None = None) -> None:
        self.send_response(status)
        if body or status not in (202, 204):
            self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if body:
            self.wfile.write(body)

    def _json(self, status: int, value: Any, extra: dict[str, str] | None = None) -> None:
        self._send(status, json.dumps(value, ensure_ascii=False).encode("utf-8"), extra=extra)

    def _drain(self) -> None:
        """Read the body of a request that is refused, so closing the connection doesn't reset it before the
        client has read the answer (Windows does that when unread data is left)."""
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            return
        if 0 < length <= MAX_BODY:
            self.connection.settimeout(5)
            try:
                self.rfile.read(length)
            except OSError:
                pass

    def _allowed(self, body_read: bool = False) -> bool:
        if not self.server_ref.running:  # turned off: a kept-alive connection gets nothing more
            if not body_read:
                self._drain()
            self.close_connection = True
            self._json(503, _error(None, -32000, "Anim2D's automation server is off"), {"Connection": "close"})
            return False
        if not loopback_host(self.headers.get("Host")) or not loopback_origin(self.headers.get("Origin")):
            self.close_connection = True  # its body (unread) must not be taken for the next request
            self._json(403, _error(None, -32000, "Forbidden: Anim2D's automation server only answers local clients"),
                       {"Connection": "close"})
            return False
        return True

    # --- methods ---------------------------------------------------------------------------------

    def do_GET(self) -> None:  # noqa: N802 - http.server's name
        if not self._allowed():
            return
        path = urlsplit(self.path).path
        ref = self.server_ref
        if path in ("/", "/status", "/health"):
            self._json(200, {"name": "Anim2D", "version": __version__, "kind": ref.kind, "mcp": ref.url,
                             "docs": f"http://{HOST}:{ref.port}/llms.txt", **ref.status()})
        elif path == "/llms.txt":
            self._send(200, ref.docs().encode("utf-8"), "text/markdown; charset=utf-8")
        elif path == "/mcp":
            self._send(405, b"", extra={"Allow": "POST"})
        else:
            self._json(404, {"error": "not found", "mcp": ref.url})

    def do_DELETE(self) -> None:  # noqa: N802
        if self._allowed():
            self._send(405, b"", extra={"Allow": "POST"})

    def do_OPTIONS(self) -> None:  # noqa: N802 - no CORS: browsers are not clients
        if self._allowed():
            self._send(405, b"", extra={"Allow": "GET, POST"})

    def do_POST(self) -> None:  # noqa: N802
        if not self._allowed():
            return
        if urlsplit(self.path).path != "/mcp":
            self._json(404, {"error": "not found", "mcp": self.server_ref.url})
            return
        content_type = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        if content_type != "application/json":
            # Browsers send text/plain or form posts without asking first; application/json needs a CORS
            # preflight, which this server never grants. So web pages can't drive Anim2D.
            self._drain()
            self.close_connection = True
            self._json(415, _error(None, -32600, "Content-Type must be application/json"), {"Connection": "close"})
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        if length < 0 or length > MAX_BODY:
            self.close_connection = True
            self._json(413 if length > 0 else 400, _error(None, -32600, "Bad or too large request body"),
                       {"Connection": "close"})
            return
        raw = self.rfile.read(length)
        if not self.server_ref.running:  # turned off while the body was arriving: run nothing
            self._allowed(body_read=True)
            return
        try:
            message = json.loads(raw.decode("utf-8") or "null")
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            self._json(400, _error(None, PARSE_ERROR, f"Parse error: {exc}"))
            return
        ref = self.server_ref
        ref.last_activity = time.monotonic()
        header_version = self.headers.get("MCP-Protocol-Version")
        if header_version is not None and header_version not in SUPPORTED_VERSIONS:
            msg_id = message.get("id") if isinstance(message, dict) else None
            self._json(400, _error(msg_id, UNSUPPORTED_VERSION, f"Unsupported protocol version {header_version}",
                                   {"supported": list(SUPPORTED_VERSIONS), "requested": header_version}))
            return
        if isinstance(message, list):  # JSON-RPC batch (2025-03-26 clients)
            replies = [ref.mcp.handle(m, header_version) for m in message]
            bodies = [r.body for r in replies if r.body is not None]
            if bodies:
                self._json(200, bodies)
            else:
                self._send(202)
            return
        if header_version in MODERN_VERSIONS and isinstance(message, dict) and "id" in message:
            problem = self._header_mismatch(message)
            if problem:
                self._json(400, _error(message.get("id"), HEADER_MISMATCH, problem))
                return
        if ref.on_request and isinstance(message, dict):
            try:
                ref.on_request(_describe(message))
            except Exception:  # the activity note is cosmetic
                pass
        reply = ref.mcp.handle(message, header_version)
        if reply.body is None:
            self._send(202)
        else:
            self._json(reply.status, reply.body)

    def _header_mismatch(self, message: dict[str, Any]) -> str:
        method = message.get("method")
        header = self.headers.get("Mcp-Method")
        if header is None:
            return "Missing Mcp-Method header"
        if header != method:
            return f"Mcp-Method header '{header}' does not match the body's method '{method}'"
        params = message.get("params") if isinstance(message.get("params"), dict) else {}
        if method in ("tools/call", "prompts/get", "resources/read"):
            expected = params.get("uri" if method == "resources/read" else "name")
            name = self.headers.get("Mcp-Name")
            if name is None:
                return "Missing Mcp-Name header"
            if _decode_header(name) != expected:
                return f"Mcp-Name header does not match the body's {'uri' if method == 'resources/read' else 'name'}"
        return ""


def _describe(message: dict[str, Any]) -> str:
    method = message.get("method", "")
    params = message.get("params") if isinstance(message.get("params"), dict) else {}
    if method == "tools/call":
        args = params.get("arguments") if isinstance(params.get("arguments"), dict) else {}
        return str(args.get("command") or params.get("name") or method)
    return str(method)
