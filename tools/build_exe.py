r"""Builds the Windows program and its installer with PyInstaller.

    .venv\Scripts\python -m pip install -e .[build]
    .venv\Scripts\python tools\build_exe.py [--dist DIR]

Output:
  dist\Anim2D.exe                    the program (both tools; --fx-builder opens the FX builder)
  dist\anim2d-cli.exe                the command line and stdio MCP bridge for AI assistants (small, no Qt)
  dist\Anim2D-Setup-<version>.exe    per-user installer with Start-menu/desktop shortcuts and uninstaller

Verify a build: Anim2D.exe --self-test <folder>   /   Anim2D.exe --fx-builder --self-test <folder>

The macOS app and its disk images are built by tools/build_mac.py, with the same pyinstaller().
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from anim2d import __version__ as VERSION  # noqa: E402

SEP = ";" if sys.platform == "win32" else ":"
PACKAGE = ROOT / "src" / "anim2d"
ICON = PACKAGE / "assets" / "anim2d.ico"
DIST = ROOT / "dist"
BUILD = ROOT / "build"
# Qt modules the program never imports; excluding them keeps it smaller.
QT_EXCLUDES = ["PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets", "PySide6.QtQml", "PySide6.QtQuick",
               "PySide6.Qt3DCore", "PySide6.QtPdf", "tkinter", "pytest"]  # QtMultimedia: MP4 export


def pyinstaller(name: str, script: Path, *, data: list[tuple[Path, str]], excludes: list[str],
                distpath: Path, icon: Path = ICON, work: Path = BUILD, log=None, extra: list[str] = (),
                windowed: bool = True) -> Path:
    """One windowed program: a single .exe on Windows, an .app bundle (one folder) on macOS. work holds
    PyInstaller's spec and work files; log, if given, is a file that receives PyInstaller's output instead
    of the console (tools/dev_build.py); extra are more PyInstaller options (tools/build_mac.py).
    windowed=False: a console program, always a single file (anim2d-cli.exe)."""
    bundle = "--onedir" if sys.platform == "darwin" and windowed else "--onefile"  # a onefile .app is deprecated
    args = [sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", bundle,
            "--windowed" if windowed else "--console", *extra,
            "--name", name, "--icon", str(icon), "--paths", str(ROOT / "src"),
            "--distpath", str(distpath), "--workpath", str(work / "pyinstaller" / name), "--specpath", str(work)]
    for source, dest in data:
        args += ["--add-data", f"{source}{SEP}{dest}"]
    for module in excludes:
        args += ["--exclude-module", module]
    subprocess.run([*args, str(script)], check=True, cwd=ROOT, stdout=log, stderr=subprocess.STDOUT if log else None)
    if sys.platform == "darwin":
        return distpath / (f"{name}.app" if windowed else name)
    return distpath / (f"{name}.exe" if sys.platform == "win32" else name)


def launcher_script() -> Path:
    launchers = BUILD / "launchers"
    launchers.mkdir(parents=True, exist_ok=True)
    program_script = launchers / "Anim2D.py"
    program_script.write_text("from anim2d.launcher import main\nraise SystemExit(main())\n", encoding="utf-8")
    return program_script


# anim2d-cli.exe: the standard-library client (anim2d.automation.cli). It reaches the editor's automation
# server, or starts Anim2D.exe --automation-server next to it, so it needs neither Qt nor Pillow.
CLI_NAME = "anim2d-cli"
CLI_EXCLUDES = ["PySide6", "shiboken6", "PIL", "numpy", "tkinter", "pytest", "truststore",
                # the editor side of the package, which the client reaches through the server instead
                "anim2d.editor", "anim2d.preview", "anim2d.ui", "anim2d.generation", "anim2d.formats",
                "anim2d.templates", "anim2d.packaging", "anim2d.presets", "anim2d.models", "anim2d.validation",
                "anim2d.spine_adapters", "anim2d.automation.host", "anim2d.automation.session",
                "anim2d.automation.catalog", "anim2d.automation.render"]


def cli_script(work: Path = BUILD) -> Path:
    launchers = work / "launchers"
    launchers.mkdir(parents=True, exist_ok=True)
    script = launchers / f"{CLI_NAME}.py"
    script.write_text("from anim2d.automation.cli import main\nraise SystemExit(main())\n", encoding="utf-8")
    return script


def build_cli(distpath: Path, work: Path = BUILD, log=None, icon: Path = ICON,
              data: list[tuple[Path, str]] = ()) -> Path:
    """data: build_info.json for a test build, so it finds the test build's server, not the installed one's."""
    return pyinstaller(CLI_NAME, cli_script(work), data=list(data), excludes=CLI_EXCLUDES, distpath=distpath,
                       icon=icon, work=work, log=log, windowed=False)


# Resources go where anim2d.resources.bundle_root() looks for them: <bundle>/anim2d/...
PROGRAM_DATA = [(PACKAGE / "preset_library", "anim2d/preset_library"), (PACKAGE / "assets", "anim2d/assets")]


def main() -> None:
    # --dist DIR writes the program and installer elsewhere (e.g. while dist\Anim2D.exe is running).
    dist = Path(sys.argv[sys.argv.index("--dist") + 1]).resolve() if "--dist" in sys.argv else DIST
    program = pyinstaller("Anim2D", launcher_script(), data=PROGRAM_DATA, excludes=QT_EXCLUDES, distpath=dist)
    print(f"built {program}")
    cli = build_cli(dist)
    print(f"built {cli}")

    version_file = BUILD / "VERSION"
    version_file.write_text(VERSION + "\n", encoding="utf-8")
    setup_script = ROOT / "installer" / "anim2d_setup.py"
    small = ["PySide6", "PIL", "numpy", "pytest"]
    uninstaller = pyinstaller("uninstaller", setup_script, data=[(ICON, "payload"), (version_file, "payload")],
                              excludes=small, distpath=BUILD / "uninstaller")
    setup = pyinstaller(f"Anim2D-Setup-{VERSION}", setup_script,
                        data=[(program, "payload"), (cli, "payload"), (uninstaller, "payload"), (ICON, "payload"),
                              (version_file, "payload")],
                        excludes=small, distpath=dist)
    print(f"built {setup}")


if __name__ == "__main__":
    raise SystemExit(main())
