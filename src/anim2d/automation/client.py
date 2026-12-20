"""A client for Anim2D's automation server, using only the standard library (no Qt), so the console
program that carries it stays small.

find_server() looks for a running Anim2D: the editor's discovery file, the default port, then any
headless server. start_headless() starts a hidden one (no window) when none is running.
"""

from __future__ import annotations

import base64
import itertools
import json
import os
import queue
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from . import DEFAULT_PORT, DEV_PORT

PROTOCOL = "2026-07-28"
CLIENT_INFO = {"name": "anim2d-cli", "version": ""}
_ids = itertools.count(1)


class ClientError(Exception):
    """Could not reach Anim2D, or it answered with a protocol error."""


class NotSent(ClientError):
    """Nothing reached Anim2D (the connection was refused), so the request is safe to send again."""


def own_port() -> int:
    """This build's default port: test (dev) builds use their own, so they never drive the installed app."""
    from ..resources import is_dev_build
    return DEV_PORT if is_dev_build() else DEFAULT_PORT


def _discovery_dir() -> Path:
    from .. import paths
    return paths.app_data() / "automation"


def _opener():
    # Local only: never send these requests through a proxy from the environment.
    return urllib.request.build_opener(urllib.request.ProxyHandler({}))


def probe(base: str, timeout: float = 1.5) -> dict[str, Any] | None:
    """GET / of a server: its status, or None when nothing (or not Anim2D) answers."""
    try:
        with _opener().open(base.rstrip("/") + "/", timeout=timeout) as r:
            data = json.loads(r.read().decode("utf-8"))
            return data if isinstance(data, dict) and data.get("name") == "Anim2D" else None
    except (OSError, ValueError, urllib.error.URLError):
        return None


def _base(url: str) -> str:
    url = url.rstrip("/")
    return url[:-4] if url.endswith("/mcp") else url


def discovered() -> list[dict[str, Any]]:
    """Servers that wrote a discovery file, the editor's first."""
    folder = _discovery_dir()
    found = []
    for path in folder.glob("*.json") if folder.is_dir() else []:
        try:  # a server that stops now removes its file: skip it
            mtime = path.stat().st_mtime
            info = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(info, dict) and isinstance(info.get("port"), int):
                found.append((path.name != "app.json", -mtime, info))
        except (OSError, ValueError):
            continue
    found.sort(key=lambda entry: entry[:2])
    return [info for _, _, info in found]


def find_server(url: str | None = None, port: int | None = None, headless: bool = True) -> str | None:
    """The base URL (http://127.0.0.1:N) of a running Anim2D, or None."""
    if url:
        return _base(url) if probe(_base(url)) else None
    if port:
        base = f"http://127.0.0.1:{port}"
        return base if probe(base) else None
    servers = discovered()
    candidates = [f"http://127.0.0.1:{i['port']}" for i in servers if i.get("kind") == "app"]
    candidates.append(f"http://127.0.0.1:{own_port()}")  # never the other channel's: --port for that
    if not headless:
        servers = [i for i in servers if i.get("kind") == "app"]
    for base in dict.fromkeys(candidates):
        if probe(base, timeout=0.8):
            return base
    for info in servers:
        if info.get("kind") == "app":
            continue
        base = f"http://127.0.0.1:{info['port']}"
        if probe(base, timeout=0.8):
            return base
        _forget(info)  # a headless server that was killed: its file stayed behind
    return None


def _forget(info: dict[str, Any]) -> None:
    try:
        (_discovery_dir() / f"{info.get('kind')}-{info.get('pid')}.json").unlink()
    except OSError:
        pass


def server_command() -> list[str]:
    """How to start a headless server: the program named by ANIM2D_PROGRAM, else the Anim2D program next to
    this one, or this Python."""
    chosen = os.environ.get("ANIM2D_PROGRAM", "").strip()
    if chosen:
        if not Path(chosen).is_file():
            raise ClientError(f"ANIM2D_PROGRAM names {chosen}, which isn't a file.")
        return [chosen, "--automation-server"]
    if getattr(sys, "frozen", False):
        exe = Path(sys.executable)
        names = ["Anim2D.exe", "Anim2D-Dev.exe"] if sys.platform == "win32" else ["Anim2D", "Anim2D-Dev"]
        for name in names:
            candidate = exe.with_name(name)
            if candidate.is_file() and candidate.resolve() != exe.resolve():
                return [str(candidate), "--automation-server"]
        if exe.stem.lower().startswith("anim2d-cli"):
            raise ClientError(f"Anim2D isn't running, and there is no Anim2D program next to {exe.name} to start "
                              "a hidden one. Open Anim2D (with Settings > AI & Automation on) and try again.")
        return [str(exe), "--automation-server"]  # the program itself (macOS app, Windows Anim2D.exe)
    return [sys.executable, "-m", "anim2d.automation", "serve"]


def start_headless(idle_timeout: int = 900, timeout: float = 60.0, extra: list[str] | None = None,
                   detach: bool = False) -> tuple[str, subprocess.Popen]:
    """Start a hidden Anim2D server on a free port; returns (base URL, process). It stops by itself after
    idle_timeout seconds without requests (0: never). detach: it outlives this program (later anim2d-cli
    commands reuse it and its open project); otherwise it stops when this program ends."""
    cmd = server_command() + ["--port", "0", "--announce", "--idle-timeout", str(idle_timeout), *(extra or [])]
    if not detach:
        cmd.append("--exit-with-stdin")
    flags = 0
    if sys.platform == "win32":
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        if detach:
            flags |= getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    try:
        proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL if detach else subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL,
                                creationflags=flags, start_new_session=detach and sys.platform != "win32",
                                text=True)
    except OSError as exc:
        raise ClientError(f"Could not start Anim2D ({' '.join(cmd)}): {exc}") from None
    lines: queue.Queue[str] = queue.Queue()

    def pump() -> None:  # readline blocks, so it runs here and the deadline below holds
        for text in proc.stdout or ():
            lines.put(text)
        lines.put("")

    threading.Thread(target=pump, name="anim2d-headless-stdout", daemon=True).start()
    deadline = time.monotonic() + timeout
    while (left := deadline - time.monotonic()) > 0:
        try:
            line = lines.get(timeout=min(left, 0.5))
        except queue.Empty:
            continue
        if not line:
            stop_process(proc)  # it closed its output: it may still be alive, so stop it for sure
            raise ClientError(f"Anim2D's headless server exited (code {proc.returncode}). Is Anim2D installed "
                              "correctly? Try running Anim2D once.")
        if line.startswith("ANIM2D_AUTOMATION "):
            try:
                info = json.loads(line.split(" ", 1)[1])
                return f"http://127.0.0.1:{int(info['port'])}", proc
            except (ValueError, KeyError, TypeError):
                break
    stop_process(proc)
    raise ClientError("Anim2D's headless server did not start in time")


class McpClient:
    """Minimal MCP client over Streamable HTTP (2026-07-28 envelope, which Anim2D also accepts bare)."""

    def __init__(self, base: str, timeout: float = 900.0):
        from .. import __version__
        CLIENT_INFO["version"] = __version__
        self.base = _base(base)
        self.timeout = timeout

    @property
    def url(self) -> str:
        return self.base + "/mcp"

    def post(self, message: dict[str, Any] | list) -> tuple[int, Any]:
        """Send one JSON-RPC message as is; returns (HTTP status, parsed body or None)."""
        headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
        if isinstance(message, dict):
            params = message.get("params") if isinstance(message.get("params"), dict) else {}
            meta = params.get("_meta") if isinstance(params.get("_meta"), dict) else {}
            version = meta.get("io.modelcontextprotocol/protocolVersion")
            if version:
                headers["MCP-Protocol-Version"] = version
                if isinstance(message.get("method"), str):
                    headers["Mcp-Method"] = message["method"]
                name = params.get("uri" if message.get("method") == "resources/read" else "name")
                if isinstance(name, str):
                    headers["Mcp-Name"] = name if name.isascii() and name.isprintable() and name == name.strip() \
                        else "=?base64?" + base64.b64encode(name.encode("utf-8")).decode("ascii") + "?="
        body = json.dumps(message).encode("utf-8")
        request = urllib.request.Request(self.url, data=body, headers=headers, method="POST")
        try:
            with _opener().open(request, timeout=self.timeout) as r:
                raw = r.read()
                return r.status, (json.loads(raw) if raw else None)
        except urllib.error.HTTPError as exc:
            raw = exc.read()
            try:
                return exc.code, (json.loads(raw) if raw else None)
            except ValueError:
                return exc.code, None
        except (OSError, urllib.error.URLError) as exc:
            if isinstance(getattr(exc, "reason", exc), ConnectionRefusedError):
                raise NotSent(f"Anim2D isn't answering at {self.base} (connection refused)") from None
            raise ClientError(f"Lost the connection to Anim2D at {self.base}: {getattr(exc, 'reason', exc)}. The request "
                              "may have run: check the project (anim2d_inspect) before sending it again.") from None

    def request(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        params = dict(params or {})
        params["_meta"] = {"io.modelcontextprotocol/protocolVersion": PROTOCOL,
                           "io.modelcontextprotocol/clientInfo": CLIENT_INFO,
                           "io.modelcontextprotocol/clientCapabilities": {}}
        status, body = self.post({"jsonrpc": "2.0", "id": next(_ids), "method": method, "params": params})
        if not isinstance(body, dict):
            raise ClientError(f"Anim2D answered HTTP {status} without a result")
        if "error" in body:
            raise ClientError(body["error"].get("message", "error"))
        return body.get("result") or {}

    def tool(self, name: str, arguments: dict[str, Any]) -> tuple[bool, str, list[bytes]]:
        """Call a tool: (ok, text, PNG images)."""
        result = self.request("tools/call", {"name": name, "arguments": arguments})
        texts, images = [], []
        for item in result.get("content", []):
            if item.get("type") == "text":
                texts.append(item.get("text", ""))
            elif item.get("type") == "image":
                images.append(base64.b64decode(item.get("data", "")))
        return not result.get("isError", False), "\n".join(texts), images


def connect(url: str | None = None, port: int | None = None, start: bool = True, idle_timeout: int = 900,
            detach: bool = False, new: bool = False) -> tuple[McpClient, subprocess.Popen | None]:
    """A client for the running Anim2D, or for a headless one started now (returned so it can be stopped).
    new: always start a hidden one of its own, never touching an open Anim2D."""
    if new:
        base, proc = start_headless(idle_timeout, detach=detach)
        return McpClient(base), proc
    base = find_server(url, port)
    if base:
        return McpClient(base), None
    if url or port:
        raise ClientError(f"Nothing answers at {url or f'port {port}'}. Is Anim2D open with its AI server on "
                          "(Settings > AI & Automation)?")
    if not start:
        raise ClientError("Anim2D is not running (or its AI server is off in Settings > AI & Automation).")
    base, proc = start_headless(idle_timeout, detach=detach)
    return McpClient(base), proc


def stop_process(proc: subprocess.Popen | None) -> None:
    if proc is not None and proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(5)
        except subprocess.TimeoutExpired:
            proc.kill()
            try:
                proc.wait(5)  # reap it, so it doesn't linger as a zombie
            except subprocess.TimeoutExpired:
                pass

