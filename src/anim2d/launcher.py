"""One program for both tools: `Anim2D.exe` opens the editor, `Anim2D.exe --fx-builder`
opens the Anim2D FX Builder. Other arguments are passed on (files to open, --self-test).

Automation: `Anim2D --cli ARGS` is anim2d-cli (see anim2d.automation.cli), `Anim2D --mcp` a stdio MCP
server, `Anim2D --automation-server` the headless server anim2d-cli starts when the editor isn't open."""

from __future__ import annotations

import sys


def _attach_console() -> None:
    """Windows: Anim2D.exe is a windowed program, so typed into a terminal its output would go nowhere.
    Borrow the terminal's console when there is one and nothing was redirected."""
    if sys.platform != "win32" or (sys.stdout is not None and sys.stderr is not None):
        return
    import ctypes
    if ctypes.windll.kernel32.AttachConsole(-1):  # ATTACH_PARENT_PROCESS
        if sys.stdout is None:
            sys.stdout = open("CONOUT$", "w", encoding="utf-8", errors="replace")  # noqa: SIM115
        if sys.stderr is None:
            sys.stderr = open("CONOUT$", "w", encoding="utf-8", errors="replace")  # noqa: SIM115
        if sys.stdin is None:
            sys.stdin = open("CONIN$", encoding="utf-8", errors="replace")  # noqa: SIM115


def main() -> int:
    args = sys.argv[1:]
    if args[:1] in (["--cli"], ["--mcp"], ["--automation-server"]):
        from .automation.cli import main as cli
        if args[0] == "--cli":
            if "mcp" not in args[1:2]:
                _attach_console()
            return cli(args[1:])
        if args[0] == "--mcp":
            return cli(["mcp", *args[1:]])
        return cli(["serve", *args[1:]])
    if "--fx-builder" in sys.argv:
        sys.argv.remove("--fx-builder")
        from .app import main as fx_builder
        return fx_builder()
    from .editor.app import main as editor
    return editor()


if __name__ == "__main__":
    raise SystemExit(main())
