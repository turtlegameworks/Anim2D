<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="src/anim2d/assets/anim2d-logo-light.png">
  <img src="src/anim2d/assets/anim2d-logo.png" width="360" alt="Anim2D">
</picture>

# Anim2D

**A free, open-source 2D skeletal animation editor and FX builder for Windows and macOS.**

[![CI](https://github.com/turtlegameworks/Anim2D/actions/workflows/ci.yml/badge.svg)](https://github.com/turtlegameworks/Anim2D/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/turtlegameworks/Anim2D?include_prereleases)](https://github.com/turtlegameworks/Anim2D/releases)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
![Platform: Windows | macOS](https://img.shields.io/badge/platform-Windows%20%7C%20macOS-0078d4)

[Website](https://turtlegameworks.github.io/Anim2D/) · [Download](#install) · [Editor guide](docs/editor.md) · [FX presets](docs/fx_presets.md) · [Contributing](CONTRIBUTING.md)

</div>

![Anim2D editor](docs/screenshots/editor_editor.png)

Anim2D lets you rig and animate 2D characters with bones, meshes and constraints, then export them for
major game engines and runtimes (Unity, Godot, Cocos, Phaser, Pixi, libGDX and more). It also comes
with an FX builder that turns 37 ready-made effects into editable skeletons you can tweak, insert into
a character, or export straight into your project.

It is a single program, for Windows and macOS, with two modes:

* **Anim2D**, the editor. Bones, slots, region and mesh attachments, IK / transform / path constraints,
  skins, weight painting, mesh tracing, a dopesheet and graph editor, crossfade preview, texture packing
  and GIF / MP4 / PNG-sequence export.
* **Anim2D FX Builder**. Pick a preset (impacts, slashes, explosions, coin bursts, hearts, level-ups,
  UI pings…), adjust it with live preview, and generate a Spine package or insert it straight into the
  editor.

## Features

| | |
| --- | --- |
| **File formats** | Opens skeletal animation JSON and binary project files across established format versions. Exports JSON or binary `.skel` with an optional packed `.atlas` |
| **Rigging** | Bones with shear and inheritance, slots, draw order, skins with their own bones and constraints, IK, transform and path constraints, bounding boxes, clipping, points |
| **Meshes** | Mesh editing and tracing from alpha, weight painting, a Spine-style weights view, linked meshes, deform keys |
| **Animation** | Dopesheet and bezier graph editor, ease presets, retiming, motion paths, onion skinning, crossfade preview, events with audio, reference footage for rotoscoping |
| **Tools** | Auto-rig, physics baking, mirror, pose tools, frame sequences, PSD / OpenRaster import with live resync, command search, customisable shortcuts, themes |
| **Export** | Texture packer and unpacker, GIF, APNG, WebP, MP4, AVI, MOV, PSD and PNG / JPEG sequences, plus a Unity bridge that exports straight into a spine-unity project |
| **AI & automation** | A built-in MCP server and `anim2d-cli`, so Claude, ChatGPT, Gemini, Cursor and other assistants or scripts can rig, animate and export ([guide](docs/automation.md)) |
| **FX** | 37 parametric presets ([catalogue](docs/fx_presets.md)), your own templates registered from Spine exports ([round trip](docs/template_round_trip.md)), deterministic seeded generation |

## Install

### Windows

1. Download `Anim2D-Setup-<version>.exe` from the [latest release](https://github.com/turtlegameworks/Anim2D/releases/latest).
2. Run it and pick what you want: **Anim2D** (the editor), **Anim2D FX Builder**, or both (the default).
   It installs for your user only, so it doesn't need administrator rights, into
   `%LOCALAPPDATA%\Programs\Anim2D`, with Start-menu shortcuts and desktop shortcuts if you want them.
   Running it again on a machine that has Anim2D updates that installation in place.

The builds are not code-signed yet, so Windows SmartScreen may say *"Windows protected your PC"* the
first time. Choose **More info → Run anyway**. Each release lists SHA-256 checksums in
`SHA256SUMS.txt` if you want to verify the download.

**Updates.** Anim2D checks GitHub for a new release once a day. When there is one, it tells you what's new;
**Install update** downloads it, checks it against the release's checksums, asks you to save your work, and
restarts on the new version. You can also skip a version, check by hand with **Help → Check for Updates…**,
or turn the daily check off in **Settings → Updates**. The check only asks GitHub for the latest release.

**Where things go.** Your work is in `Documents\Anim2D`: `Projects` (where saving starts), `FX Templates`
and `FX Output`. Anim2D's own files are in `%LOCALAPPDATA%\Anim2D`: downloaded updates and `logs\anim2d.log`,
which is worth attaching to a bug report. Settings → General lists them all with an Open button. Settings
themselves are kept in the registry (`HKEY_CURRENT_USER\Software\Anim2D`).

To uninstall, use Windows **Settings → Apps → Installed apps**, or *Uninstall Anim2D* in the Start
menu. Your projects are always kept. Two options, both off unless you tick them, also remove your
settings, downloaded updates and logs, and your FX templates.

Prefer not to install? Each release also has `Anim2D-Portable-<version>.exe`: one file that runs as is,
with no shortcuts or uninstall entry. Run it with `--fx-builder` to open the FX builder.

### macOS

Anim2D needs macOS 14 (Sonoma) or later, on an Apple silicon (M1 and later) or Intel Mac.

1. From the [latest release](https://github.com/turtlegameworks/Anim2D/releases/latest), download the disk
   image for your Mac: `Anim2D-<version>-macOS-AppleSilicon.dmg`, or `Anim2D-<version>-macOS-Intel.dmg` for an
   Intel Mac (Apple menu → About This Mac says which).
2. Open it and drag **Anim2D** into **Applications**.
3. The builds are not signed with an Apple Developer ID yet, so the first time you open Anim2D macOS says it
   can't check it. Choose **Done**, then **System Settings → Privacy & Security**, and **Open Anyway** next to
   Anim2D. After that it opens normally.

The FX builder is **FX → Open FX Builder**. `.anim2d` projects open from Finder. **Help → Check for Updates…**
downloads the new disk image for your Mac to Downloads and checks it against the release's checksums; open it
and drag Anim2D into Applications again. Your work is in `~/Documents/Anim2D`; Anim2D's own files are in
`~/Library/Application Support/Anim2D`, its log in `~/Library/Logs/Anim2D`, and its settings in
`~/Library/Preferences`. To uninstall, drag Anim2D from Applications to the Bin.

Linux builds aren't available. Running from source (below) may work there, but isn't tested.

## Quick start

1. **File → Import Project…** opens a Spine JSON export or `.spine` project. Or start a new skeleton and
   use **File → Set Images Folder…**.
2. Build bones in **Setup** mode, attach images to slots, and switch to **Animate** (`Ctrl+Tab`) to key
   poses on the timeline.
3. **File → Save** writes an `.anim2d` project. **File → Export…** (`Ctrl+E`) writes data for your engine.
4. **FX → Insert FX into skeleton…** (`Ctrl+I`) drops a generated effect onto a bone at the current time.

The [editor guide](docs/editor.md) covers every panel, tool and shortcut.

## Run from source

You need Windows or macOS 14+, [Python 3.11+](https://www.python.org/downloads/) (CI uses 3.11 and 3.13) and
Git. Node.js 22 is optional: it's only used by the runtime-parity tests. The commands below are for Windows;
on a Mac use `.venv/bin/` in place of `.venv\Scripts\` and `/` in paths.

```bash
git clone https://github.com/turtlegameworks/Anim2D.git
cd Anim2D
python -m venv .venv
.venv\Scripts\python -m pip install -e ".[dev]"
```

| Command | What it opens |
| --- | --- |
| `.venv\Scripts\anim2d` | the editor (`anim2d path\to\project.anim2d` opens a project) |
| `.venv\Scripts\anim2d-fx-builder` | the FX builder |
| `.venv\Scripts\anim2d-fx` | the FX command line (below) |

### FX command line

```bash
anim2d-fx list
anim2d-fx show impact_basic
anim2d-fx generate impact_basic --name fx_impact_01 --out output --set ray_count=12 --set primary_color=3aa0ff
anim2d-fx generate impact_basic --variant output\fx_impact_01\fx_impact_01.settings.json --name fx_impact_02 --out output
anim2d-fx register path\to\export.json --id my_hit --name "My Hit"
```

Each package holds the Spine JSON, its images, the settings that reproduce it, a generation report and
`IMPORT_IN_SPINE.md`. Existing folders are never overwritten. See [preset authoring](docs/preset_authoring.md)
to write your own presets.

### Tests

```bash
.venv\Scripts\python tools\fetch_spine_runtime.py
.venv\Scripts\python -m pytest
```

`fetch_spine_runtime.py` downloads pinned runtime fixtures for the format-parity tests; without Node.js
or that step, those tests are skipped. Some tests look for project files you already have locally and
skip if they are not available (see `ANIM2D_SPINE_EXAMPLES` and `ANIM2D_SPINE_PROJECTS`).

### Build the Windows program

```bash
.venv\Scripts\python -m pip install -e ".[build]"
.venv\Scripts\python tools\build_exe.py
```

This writes `dist\Anim2D.exe` and `dist\Anim2D-Setup-<version>.exe`. `tools\self_test.ps1` runs the
built program's own checks.

### Build the macOS app

On a Mac (it builds for that Mac's processor: Apple silicon or Intel):

```bash
.venv/bin/python -m pip install -e ".[build]"
.venv/bin/python tools/build_mac.py
.venv/bin/python tools/self_test.py dist/Anim2D-*-macOS-*.dmg
```

This writes `dist/Anim2D.app` and its disk image, `dist/Anim2D-<version>-macOS-AppleSilicon.dmg` (or `-Intel`).
`tools/self_test.py` mounts the disk image and runs the app's own checks from inside it.

### Website

The product site, [turtlegameworks.github.io/Anim2D](https://turtlegameworks.github.io/Anim2D/), is the landing
page in `site/` plus every guide in `docs/` as a web page (and the Install section above as its install guide).
`.github/workflows/pages.yml` publishes it to GitHub Pages on every push to `main` that changes them. To build it
locally:

```bash
.venv\Scripts\python -m pip install -e ".[site]"
.venv\Scripts\python tools\build_site.py
```

It writes `build\site\` and fails if a page links to a file or image that doesn't exist.

### Releases

CI tests on Windows and on Apple silicon and Intel Macs, and builds all three on every push. Pushing a
`v<version>` tag that matches `anim2d.__version__` publishes a release: the Windows installer and portable
program, both disk images and `SHA256SUMS.txt`, with the version's `CHANGELOG.md` entry and a downloads table
as its description (`tools/release_notes.py`). A version without a changelog entry is not released.
Without a clone, **Actions → Release → Run workflow** on `main` does the same and creates the tag itself.

## Project layout

```text
src/anim2d/
  automation/      MCP server, command catalog and anim2d-cli for AI assistants and scripts
  editor/          the editor: document model, viewport, panels, timeline, tools, exporters
  formats/         skeletal animation formats, atlas packer, project file reader
  preview/         pose evaluator, constraint solver, mesh and Qt renderer
  generation/      FX generators and registry
  models/          FX effect model, parameters, presets, settings and variants
  presets/         preset library discovery
  spine_adapters/  format adapters for FX package export
  templates/       registering Spine exports as FX templates
  packaging/       FX package and engine export
  validation/      output checks
  ui/              FX builder window
  preset_library/  the built-in presets (data and art only)
  assets/          icon
installer/         per-user Windows installer and uninstaller
tools/             build, self-test, runtime fetch, and art/icon generators
tests/             pytest suite (runs headless)
examples/          sample FX packages
docs/              guides, compatibility record, audit, screenshots
```

## Contributing

Bug reports, ideas and pull requests are welcome. Start with [CONTRIBUTING.md](CONTRIBUTING.md). Every
pull request gets CI and an automated [CodeRabbit](https://coderabbit.ai) review. Known gaps are tracked
in the issues. To report a security problem, see [SECURITY.md](SECURITY.md).

## License

Anim2D is released under the [MIT License](LICENSE). The presets' art is original and covered by the
same licence.
