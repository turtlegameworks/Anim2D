"""anim2d-cli: Anim2D from the command line, for people, scripts and AI agents.

    anim2d-cli status | help [TOPIC] | commands [--group G] | inspect [PATH]
    anim2d-cli run COMMAND [key=value ...] [--args JSON]
    anim2d-cli batch FILE|- [--no-atomic] [--label TEXT]
    anim2d-cli view [--out FILE] [--animation A] [--time T] [--size N] [--no-bones] [--viewport]
    anim2d-cli mcp                 stdio MCP server (Claude Desktop and other clients that start a program)
    anim2d-cli serve [--port N]    headless automation server, no window
    anim2d-cli config [CLIENT]     setup for Claude Code / Desktop, Codex, Cursor, VS Code, Gemini, Windsurf
    anim2d-cli skill               SKILL.md for agents
    anim2d-cli repl                type commands interactively

Commands go to the open Anim2D when its AI server is on; otherwise a hidden Anim2D is started and kept for
15 minutes, so later commands see the same project. Only `serve` needs Qt; the rest is standard library.
"""

from __future__ import annotations

import argparse
import json
import shlex
import shutil
import sys
import threading
from pathlib import Path
from typing import Any

from . import DEFAULT_PORT
from .client import ClientError, McpClient, NotSent, connect, find_server, probe, stop_process

EXIT_OK, EXIT_FAILED, EXIT_USAGE = 0, 1, 2


def parse_pairs(pairs: list[str]) -> dict[str, Any]:
    """key=value arguments: values are JSON when they parse (3, true, ["a","b"], {"x":1}), else text."""
    out: dict[str, Any] = {}
    for pair in pairs:
        if "=" not in pair:
            raise SystemExit(f"anim2d-cli: expected key=value, got '{pair}'")
        key, raw = pair.split("=", 1)
        try:
            out[key.strip()] = json.loads(raw)
        except json.JSONDecodeError:
            out[key.strip()] = raw
    return out


# --- setup snippets ---------------------------------------------------------------------------------

def stdio_command() -> tuple[str, list[str]]:
    """The program and arguments that start the stdio MCP server, as this install has them."""
    if getattr(sys, "frozen", False):
        exe = Path(sys.executable)
        if exe.stem.lower().startswith("anim2d-cli"):
            return str(exe), ["mcp"]
        if sys.platform == "win32":
            cli = exe.with_name("anim2d-cli.exe")
            return (str(cli), ["mcp"]) if cli.is_file() else (str(exe), ["--cli", "mcp"])
        return str(exe), ["--cli", "mcp"]
    found = shutil.which("anim2d-cli")
    if found:
        return found, ["mcp"]
    return sys.executable, ["-m", "anim2d.automation", "mcp"]


CLIENTS = ("claude-code", "claude-desktop", "codex", "cursor", "vscode", "gemini", "windsurf", "stdio", "http")


def config_snippet(client: str, port: int = DEFAULT_PORT) -> tuple[str, str]:
    """(what to paste or run, where it goes) to connect an assistant to Anim2D."""
    url = f"http://127.0.0.1:{port}/mcp"
    command, args = stdio_command()
    stdio = json.dumps({"mcpServers": {"anim2d": {"command": command, "args": args}}}, indent=2)
    if client == "claude-code":
        return f"claude mcp add --transport http anim2d {url}", "Run it in a terminal (add --scope user for every project)."
    if client == "claude-desktop":
        return stdio, ("Claude Desktop > Settings > Developer > Edit Config: merge it into claude_desktop_config.json, "
                       "then restart Claude Desktop. It works whether Anim2D is open or not.")
    if client == "codex":
        return f"codex mcp add anim2d --url {url}", \
            f'Run it in a terminal, or add to ~/.codex/config.toml:\n[mcp_servers.anim2d]\nurl = "{url}"'
    if client == "cursor":
        return json.dumps({"mcpServers": {"anim2d": {"url": url}}}, indent=2), "Merge it into ~/.cursor/mcp.json."
    if client == "vscode":
        return json.dumps({"servers": {"anim2d": {"type": "http", "url": url}}}, indent=2), \
            "Merge it into .vscode/mcp.json, or run MCP: Add Server... > HTTP and paste the URL."
    if client == "gemini":
        return f"gemini mcp add --transport http anim2d {url}", \
            f'Run it in a terminal, or add {{"mcpServers": {{"anim2d": {{"httpUrl": "{url}"}}}}}} to ~/.gemini/settings.json.'
    if client == "windsurf":
        return json.dumps({"mcpServers": {"anim2d": {"serverUrl": url}}}, indent=2), \
            "Merge it into ~/.codeium/windsurf/mcp_config.json."
    if client == "stdio":
        return stdio, "For assistants that start an MCP server program (stdio)."
    return url, "For assistants that connect to an MCP URL (Streamable HTTP)."


def config_text(client: str, port: int = DEFAULT_PORT) -> str:
    code, note = config_snippet(client, port)
    return f"{code}\n\n{note}"


# --- output -----------------------------------------------------------------------------------------

def _print_result(ok: bool, text: str, as_json: bool) -> None:
    if as_json:
        try:
            value = json.loads(text)
        except json.JSONDecodeError:
            value = text
        print(json.dumps({"ok": ok, "result" if ok else "error": value}, ensure_ascii=False, indent=1))
        return
    stream = sys.stdout if ok else sys.stderr
    print(text, file=stream)


def _save_images(images: list[bytes], out: str | None, overwrite: bool = False) -> list[str]:
    """Write PNG results. An existing file is only replaced with overwrite; without --out a free name is
    chosen (anim2d-view.png, anim2d-view-2.png, ...). Raises OSError (FileExistsError) otherwise."""
    written = []
    for i, png in enumerate(images):
        path = Path(out or "anim2d-view.png")
        if i:
            path = path.with_name(f"{path.stem}_{i}{path.suffix}")
        if out is None and not overwrite:
            stem, n = path.stem, 2
            while path.exists():
                path, n = path.with_name(f"{stem}-{n}{path.suffix}"), n + 1
        if path.exists() and not overwrite:
            raise FileExistsError(f"{path} already exists (add --overwrite to replace it)")
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "wb" if overwrite else "xb") as f:
            f.write(png)
        written.append(str(path))
    return written


# --- stdio bridge -----------------------------------------------------------------------------------

def run_stdio_bridge(url: str | None, port: int | None) -> int:
    """MCP over stdio, forwarded to the open Anim2D (or to a headless one started for this session)."""
    stdin, stdout = _binary_stdio()
    proc = None
    client: McpClient | None = None
    lock = threading.Lock()

    def ensure() -> McpClient:
        nonlocal client, proc
        if client is None or not probe(client.base, timeout=1.0):
            base = find_server(url, port)
            if base is None:
                stop_process(proc)
                client, proc = connect(url, port, start=True, idle_timeout=0)
                print(f"anim2d-cli: Anim2D is not open; using a hidden Anim2D at {client.base}", file=sys.stderr)
            else:
                client = McpClient(base)
                print(f"anim2d-cli: connected to Anim2D at {client.base}", file=sys.stderr)
        return client

    def write(body: Any) -> None:
        data = (json.dumps(body, ensure_ascii=False) + "\n").encode("utf-8")
        with lock:
            stdout.write(data)
            stdout.flush()

    try:
        for raw in iter(stdin.readline, b""):
            line = raw.strip()
            if not line:
                continue
            try:
                message = json.loads(line)
            except json.JSONDecodeError as exc:
                write({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": f"Parse error: {exc}"}})
                continue
            msg_id = message.get("id") if isinstance(message, dict) else None
            try:
                try:
                    status, body = ensure().post(message)
                except NotSent:
                    client = None  # Anim2D went away before this reached it: find it again (or start one), retry
                    status, body = ensure().post(message)
                except ClientError:
                    client = None  # it may have run: never send it twice, but reconnect for the next message
                    raise
            except ClientError as exc:
                if isinstance(message, dict) and "id" in message:
                    write({"jsonrpc": "2.0", "id": msg_id, "error": {"code": -32000, "message": str(exc)}})
                continue
            if body is not None:
                write(body)
            elif isinstance(message, dict) and "id" in message:
                write({"jsonrpc": "2.0", "id": msg_id, "error": {"code": -32603,
                                                                  "message": f"Anim2D answered HTTP {status}"}})
    except KeyboardInterrupt:
        pass
    finally:
        stop_process(proc)
    return EXIT_OK


def _binary_stdio():
    """stdin/stdout as byte streams; on Windows a windowed program started with pipes may have no sys.stdin,
    so the standard handles are opened directly."""
    if sys.stdin is not None and sys.stdout is not None:
        return sys.stdin.buffer, sys.stdout.buffer
    import msvcrt  # Windows only: the windowed Anim2D.exe
    import os
    from ctypes import windll
    handles = [windll.kernel32.GetStdHandle(n) for n in (-10, -11)]
    fds = [msvcrt.open_osfhandle(h, os.O_RDONLY if i == 0 else 0) for i, h in enumerate(handles)]
    return os.fdopen(fds[0], "rb", buffering=0), os.fdopen(fds[1], "wb", buffering=0)


# --- headless server --------------------------------------------------------------------------------

def run_server(port: int, idle_timeout: int, announce: bool, allow_scripts: bool, open_path: str | None,
               exit_with_stdin: bool = False) -> int:
    import os
    if "QT_QPA_PLATFORM" not in os.environ:  # no window, no Dock icon; fall back to the native platform
        native = {"win32": "windows", "darwin": "cocoa"}.get(sys.platform, "xcb")
        os.environ["QT_QPA_PLATFORM"] = f"offscreen;{native}"
    try:
        from PySide6.QtCore import QTimer
        from PySide6.QtGui import QGuiApplication
    except ImportError:
        print("anim2d-cli serve needs the full Anim2D (Qt). Run Anim2D --automation-server instead.", file=sys.stderr)
        return EXIT_USAGE
    app = QGuiApplication.instance() or QGuiApplication(sys.argv[:1])
    from .. import logs
    logs.setup("automation")
    from .host import AutomationHost, AutomationSettings
    host = AutomationHost(kind="headless")
    if open_path:
        outcome = host.session.run("project.open", {"path": open_path})
        if not outcome.ok:
            print(f"anim2d-cli: {outcome.error}", file=sys.stderr)
            return EXIT_FAILED
    host.settings = AutomationSettings(enabled=True, port=port, allow_scripts=allow_scripts)
    host.session.allow_scripts = allow_scripts
    if not host.start(port):  # port 0: any free port
        print(f"anim2d-cli: {host.error}", file=sys.stderr)
        return EXIT_FAILED
    info = {"port": host.server.port, "url": host.url, "pid": os.getpid()}
    if announce:
        print("ANIM2D_AUTOMATION " + json.dumps(info), flush=True)
    else:
        print(f"Anim2D automation server at {host.url} (headless). Ctrl+C to stop.", file=sys.stderr, flush=True)
    if idle_timeout > 0:
        import time
        timer = QTimer()

        def check() -> None:
            if time.monotonic() - host.server.last_activity > idle_timeout:
                app.quit()
        timer.timeout.connect(check)
        timer.start(5000)
    if exit_with_stdin:  # started by a stdio bridge: stop when it goes away, however it ends
        stdin_closed = _StdinWatch(app)
        stdin_closed.start()
    import signal
    signal.signal(signal.SIGINT, lambda *_: app.quit())
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, lambda *_: app.quit())
    ticker = QTimer()  # lets Python see Ctrl+C while Qt's loop runs
    ticker.timeout.connect(lambda: None)
    ticker.start(250)
    try:
        app.exec()
    finally:
        host.stop()
    return EXIT_OK


class _StdinWatch(threading.Thread):
    """Quits the Qt app when stdin reaches its end (the process that started us has gone)."""

    def __init__(self, app):
        super().__init__(daemon=True, name="anim2d-stdin-watch")
        from PySide6.QtCore import QObject, Signal

        class Relay(QObject):
            closed = Signal()
        self.relay = Relay()
        self.relay.closed.connect(app.quit)

    def run(self) -> None:
        try:
            while sys.stdin is not None and sys.stdin.buffer.read(4096):
                pass
        except (OSError, ValueError):
            pass
        self.relay.closed.emit()


# --- REPL -------------------------------------------------------------------------------------------

def run_repl(client: McpClient, as_json: bool) -> int:
    print(f"Anim2D at {client.base}. Type a command with key=value arguments, 'help [topic]', or 'quit'.")
    while True:
        try:
            line = input("anim2d> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return EXIT_OK
        if not line:
            continue
        if line in ("quit", "exit"):
            return EXIT_OK
        try:
            words = shlex.split(line)
        except ValueError as exc:
            print(exc, file=sys.stderr)
            continue
        try:
            if words[0] == "help":
                ok, text, _ = client.tool("anim2d_help", {"topic": " ".join(words[1:])})
            else:
                ok, text, _ = client.tool("anim2d_run", {"command": words[0], "args": parse_pairs(words[1:])})
        except (ClientError, SystemExit) as exc:
            print(exc, file=sys.stderr)
            continue
        _print_result(ok, text, as_json)


# --- main -------------------------------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="anim2d-cli", description="Control Anim2D from the command line, scripts and "
                                "AI agents. `anim2d-cli help` explains everything Anim2D can do.",
                                formatter_class=argparse.RawDescriptionHelpFormatter,
                                epilog="Examples:\n  anim2d-cli run add_bone parent=root name=arm y=100 length=60\n"
                                       "  anim2d-cli run project.open path=hero.anim2d\n"
                                       "  anim2d-cli view --out pose.png --animation walk --time 0.5\n"
                                       "  anim2d-cli help mesh")
    p.add_argument("--url", help="Anim2D's MCP URL (default: find the open Anim2D)")
    p.add_argument("--port", type=int, help="Anim2D's automation port (default: find it)")
    p.add_argument("--json", action="store_true", help="machine-readable output")
    p.add_argument("--no-start", action="store_true", help="fail instead of starting a hidden Anim2D")
    p.add_argument("--new", action="store_true",
                   help="use a hidden Anim2D of its own (a fresh project), stopped when the command ends")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status", help="is Anim2D running, where")
    h = sub.add_parser("help", help="documentation: overview, a command, a group, a topic")
    h.add_argument("topic", nargs="*")
    c = sub.add_parser("commands", help="list every command")
    c.add_argument("--group", default="")
    c.add_argument("--detail", action="store_true", help="with argument schemas (use with --json)")
    i = sub.add_parser("inspect", help="the project outline, or part of its data")
    i.add_argument("path", nargs="?", default="")
    i.add_argument("--depth", type=int)
    r = sub.add_parser("run", help="run one command")
    r.add_argument("command")
    r.add_argument("pairs", nargs="*", metavar="key=value")
    r.add_argument("--args", help="arguments as one JSON object")
    r.add_argument("--out", help="where to write an image result (view.render)")
    r.add_argument("--overwrite", action="store_true", help="replace an existing --out file")
    b = sub.add_parser("batch", help="run a JSON list of steps (one undo step)")
    b.add_argument("file", help="JSON file with [{\"command\": ..., \"args\": {...}}, ...], or - for stdin")
    b.add_argument("--no-atomic", action="store_true", help="keep going after a failing step")
    b.add_argument("--label", default="", help="undo step name")
    v = sub.add_parser("view", help="render the pose to a PNG")
    v.add_argument("--out", help="PNG to write (default: anim2d-view.png, or the next free name)")
    v.add_argument("--overwrite", action="store_true", help="replace an existing --out file")
    v.add_argument("--animation")
    v.add_argument("--time", type=float)
    v.add_argument("--size", type=int, default=512)
    v.add_argument("--no-bones", action="store_true")
    v.add_argument("--viewport", action="store_true", help="screenshot the editor's viewport instead")
    sub.add_parser("mcp", help="stdio MCP server, bridged to Anim2D")
    s = sub.add_parser("serve", help="headless automation server (no window)")
    s.add_argument("--port", dest="serve_port", type=int, default=DEFAULT_PORT)
    s.add_argument("--idle-timeout", type=int, default=0, help="stop after this many idle seconds (0: never)")
    s.add_argument("--announce", action="store_true", help=argparse.SUPPRESS)
    s.add_argument("--allow-scripts", action="store_true", help="offer the Python tool")
    s.add_argument("--open", dest="open_path", help="project to open first")
    s.add_argument("--exit-with-stdin", action="store_true", help=argparse.SUPPRESS)
    g = sub.add_parser("config", help="setup snippet for an assistant")
    g.add_argument("client", nargs="?", choices=CLIENTS)
    sub.add_parser("skill", help="print a SKILL.md for agents")
    sub.add_parser("repl", help="interactive prompt")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.cmd == "serve":
        return run_server(args.serve_port, args.idle_timeout, args.announce, args.allow_scripts, args.open_path,
                          args.exit_with_stdin)
    if args.cmd == "mcp":
        return run_stdio_bridge(args.url, args.port)
    if args.cmd == "config":
        port = args.port or DEFAULT_PORT
        if args.client:
            print(config_text(args.client, port))
        else:
            for client in CLIENTS:
                print(f"## {client}\n{config_text(client, port)}\n")
        return EXIT_OK
    if args.cmd == "skill":
        from .docs import SKILL
        print(SKILL)
        return EXIT_OK
    if args.cmd == "status":
        base = find_server(args.url, args.port)
        info = probe(base) if base else None
        if args.json:
            print(json.dumps({"running": bool(info), **(info or {})}, indent=1))
        elif info:
            print(f"Anim2D {info.get('version')} ({info.get('kind')}) at {info.get('mcp')}"
                  + (f", project {info['project']}" if info.get("project") else ""))
        else:
            print("Anim2D is not running, or its AI server is off (Settings > AI & Automation).")
        return EXIT_OK if info else EXIT_FAILED
    args.proc = None
    try:
        return _command(args)
    finally:
        stop_process(args.proc)  # --new: its own hidden Anim2D


def _command(args: argparse.Namespace) -> int:
    """The commands that talk to Anim2D."""
    try:
        client, args.proc = connect(args.url, args.port, start=not args.no_start, detach=not args.new,
                                    new=args.new)
        if args.cmd == "repl":
            return run_repl(client, args.json)
        images: list[bytes] = []
        out = None
        if args.cmd == "help":
            ok, text, _ = client.tool("anim2d_help", {"topic": " ".join(args.topic)})
        elif args.cmd == "commands":
            ok, text, _ = client.tool("anim2d_run", {"command": "commands",
                                                      "args": {"group": args.group, "detail": args.detail}})
            if ok and not args.json:
                text = "\n".join(f"{c['signature']}" + (f"\n    {c['summary']}" if c.get("summary") else "")
                                 for c in json.loads(text))
        elif args.cmd == "inspect":
            ok, text, _ = client.tool("anim2d_inspect", {"path": args.path, **({"depth": args.depth}
                                                                               if args.depth is not None else {})})
        elif args.cmd == "run":
            run_args = parse_pairs(args.pairs)
            if args.args:
                extra = json.loads(args.args)
                if not isinstance(extra, dict):
                    print('anim2d-cli: --args must be a JSON object, like {"name": "arm"}', file=sys.stderr)
                    return EXIT_USAGE
                run_args.update(extra)
            ok, text, images = client.tool("anim2d_run", {"command": args.command, "args": run_args})
            out = args.out
        elif args.cmd == "batch":
            raw = sys.stdin.read() if args.file == "-" else Path(args.file).read_text(encoding="utf-8")
            ok, text, images = client.tool("anim2d_batch", {"steps": json.loads(raw), "atomic": not args.no_atomic,
                                                            "label": args.label})
        elif args.cmd == "view":
            view = {"source": "viewport" if args.viewport else "render", "size": args.size, "bones": not args.no_bones}
            if args.animation is not None:
                view["animation"] = args.animation
            if args.time is not None:
                view["time"] = args.time
            ok, text, images = client.tool("anim2d_view", view)
            out = args.out
        else:
            return EXIT_USAGE
    except ClientError as exc:
        print(f"anim2d-cli: {exc}", file=sys.stderr)
        return EXIT_USAGE
    except (json.JSONDecodeError, OSError) as exc:
        print(f"anim2d-cli: {exc}", file=sys.stderr)
        return EXIT_USAGE
    if images:
        try:
            written = _save_images(images, out, getattr(args, "overwrite", False))
        except OSError as exc:
            print(f"anim2d-cli: could not write the image: {exc}", file=sys.stderr)
            return EXIT_FAILED
        if args.json:
            try:
                value = json.loads(text) if text else {}
            except json.JSONDecodeError:
                value = text
            print(json.dumps({"ok": ok, "result": value, "files": written}, ensure_ascii=False, indent=1))
            return EXIT_OK if ok else EXIT_FAILED
        text = f"Wrote {', '.join(written)}"
    _print_result(ok, text, args.json)
    return EXIT_OK if ok else EXIT_FAILED


if __name__ == "__main__":
    raise SystemExit(main())
