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


USAGE = """Anim2D {version}: 2D skeletal animation editor.

  Anim2D [FILE]                open the editor (with a .anim2d project or a Spine JSON)
  Anim2D --fx-builder          open the FX Builder
  Anim2D --cli COMMAND ...     command line for scripts and AI assistants (Anim2D --cli help)
  Anim2D --mcp                 stdio MCP server for AI assistants
  Anim2D --automation-server   headless automation server (no window)
  Anim2D --help, --version     this help, the version
"""


def main() -> int:
    args = sys.argv[1:]
    if args[:1] in (["--help"], ["-h"], ["--version"], ["-V"]):
        from . import __version__
        _attach_console()
        print(__version__ if args[0] in ("--version", "-V") else USAGE.format(version=__version__))
        return 0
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
