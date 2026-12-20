# Changelog

All notable changes to Anim2D. Versions follow [semantic versioning](https://semver.org/). Before 1.0,
minor versions may change file formats, but older files keep opening.

## 0.23.0 (2026-12-20)

AI assistants and scripts can drive Anim2D: a built-in MCP server and the anim2d-cli command line.

### Added

* **AI & automation**: Anim2D runs an [MCP](https://modelcontextprotocol.io) server on `127.0.0.1` while it is
  open, so AI assistants (Claude, ChatGPT / Codex, Gemini, Cursor, VS Code, Windsurf) and scripts can rig,
  animate, ease, optimize, add FX and export. A few generic tools (help, inspect, run, batch, view) reach about
  220 commands, each documented by Anim2D itself. Changes show up live and undo like your own; a batch is one
  undo step and rolls back if a step fails. See [AI & automation](docs/automation.md).
* **Settings → AI & Automation**: turn the server on or off, change its port, allow Python scripts (off by
  default), and copy the setup for your assistant.
* **anim2d-cli** (installed next to Anim2D): the same commands from a terminal, with `--json` output, a REPL,
  and a stdio MCP bridge for assistants that start servers as programs. It starts a hidden Anim2D when none is
  open.

## 0.22.0 (2026-12-13)

Lighter exports: a vertex limit, one power-of-two atlas page, and a Reduce vertices slider.

### Added

* **Reduce vertices** (mesh Properties, Setup mode): a 0–100 % slider that removes the least visible vertices
  of a rigged, animated mesh, previewed live on the canvas and applied on release as one undo step. Vertices
  where the mesh bends in any animation (between bones, at deform keys) go last; the vertices that stay keep
  their weights and deform keys, so the rig and animations still work. **Keep outline** (on by default) leaves
  the silhouette untouched.
* **Optimize meshes on export** (Export → JSON or Binary): **Limit vertices to** (3,000 by default) reduces the
  meshes in the exported data until the whole skeleton fits, for engines with a vertex budget (Unity,
  Unreal). Every mesh gives up the same share, least visible vertices first; the project keeps every vertex.
* **Delete keys** in the Graph: **Delete keys** and **Delete all** buttons, and Shift+Del to delete every key on
  the shown curves (all keys of the selected bone in this animation) in one undo step.

### Changed

* Exported texture atlas pages (File → Export with **Pack**, packed PNG / JPEG frames, Export for game engine, the
  Unity bridge) are always **one page** (one PNG) with power-of-two sides: 512×512, 1024×512, 2048×2048 and so on
  (**Square** in Pack settings makes it square too). Max width × height is that page: images that don't fit it are
  scaled down just enough to fill it, and the export says by how much. A maximum that isn't a power of two is
  rounded down to one. The standalone Texture Packer keeps its own choices.
* Mesh triangulation (adding or deleting vertices, Re-triangulate, Trace) is about twice as fast on large
  meshes, with the same triangles.

### Fixed

* Reducing vertices with **Keep outline(s)** off no longer cuts visible parts of an image away: an outline
  corner is only removed where the piece it cuts off is transparent. Before, 4-corner meshes (common in Spine
  exports) became triangles that hid half the image, such as half of a face. The Export window now also says when
  Keep outlines stops the limit from being reached, because every vertex left is on an outline.
* Deleting mesh vertices no longer shifts the vertices that stay by a pixel or so in animated poses (weighted
  meshes with deform keys): their stored data is now copied as is instead of being re-encoded.
* **.spine import:** animations inside folders keep their folder path (`UI/Happy`, not `Happy`), so same-named
  animations in different folders no longer overwrite each other; a draw-order key that lists a slot twice keeps
  the last offset, in slot order (Spine 3.8 and 4.2 projects).

## 0.21.0 (2026-12-01)

A Maya-style Graph editor, box selection in the viewport, and the Fire Eruption preset.

### Added

* **Graph editor tools** (the Graph window, with a toolbar): box-select keys (Shift toggles, Ctrl removes,
  Ctrl+Shift adds), a **Move** tool (W) and a **Scale** tool (R) with on-curve gizmos, middle-drag to move or
  scale the selected keys (Shift+middle-drag keeps to one direction), and per-channel selection (translate x
  without y).
* **Tangent types** in the Graph: Auto, Spline, Clamped, Linear, Flat, Plateau and Stepped, baked into the
  bezier handles; **Break** / **Unify** tangents; **Weighted** handles. Double-click a curve to add a key.
* **Graph view:** F frames the selection, A frames everything, Alt+middle-drag pans, Alt+right-drag zooms,
  Ctrl+wheel stretches time around the cursor (also in the dopesheet).
* **Box select in the viewport:** drag from empty space to select bones, or the vertices of the mesh or shape
  being edited. Shift or Ctrl adds to the selection.
* **Fire Eruption** preset: a fire circle opens, a column of flame erupts with swirling ribbons, then breaks
  into rising embers.

### Changed

* In the Graph, dragging a key moves it with the Move or Scale tool instead of only changing its value.
* Delete with the Graph focused deletes the selected keys, never the selected bone or slot.

## 0.20.0 (2026-11-18)

Export for Spine 4.1, 4.2 and 4.3 runtimes, Playblast, and working on several bones at once.

### Added

* **Playblast** (File → Playblast…, Ctrl+Shift+B): records an animation as the viewport frames it, without tools
  or selection, to MP4, MOV, AVI, GIF, WebP, APNG or a PNG or JPEG sequence, with optional bones, grid and a
  frame-number HUD. Frames are encoded on worker threads while the next one paints, and MP4, MOV, AVI and image
  sequences are written as they come, so memory stays flat for any length. Cancelling removes what was written.
* **Several bones at once:** Ctrl+click bones in the viewport or the Tree to select several. Translate, rotate,
  scale and shear drags, keying (K) and Delete act on all of them.
* **Show / hide bones** (View → Show bones, Ctrl+H; Control+H on a Mac) and a 🦴 Bones button on the mode bar.
* **Steam Rise** preset: soft puffs of steam that rise, swell, curl and fade, in a seamless loop.

* **Export for Spine 4.3, 4.2 and 4.1.** **File → Export** (Version), **Export for game engine** and the **Unity
  Bridge** write JSON in the layout of each version, for runtimes such as spine-unity 4.3. The Unity Bridge picks
  the version of the spine-unity it finds in the project. The data is the same as the 4.0 export: Esoteric's
  example rigs exported for 4.1, 4.2 and 4.3 pose the same in the official runtimes of those versions as the 4.0
  export does in 4.0. Binary (`.skel`) stays 4.0 only.
* Spine changed some runtime math in 4.2 and 4.3, which no data can undo. The export names each constraint
  that depends on it: world transform constraints whose shear a later constraint reads back (4.2+), local
  transform constraints that mix rotation or shear partway (4.2+), and local transform constraints that mix
  scale into scaled bones (4.3).

### Changed

* MP4 export (File → Export and Playblast) gives up after two minutes without progress instead of after two
  minutes in all, so long videos finish.
* The note that physics is not exported, and the physics window, now say that no Spine runtime plays Anim2D's
  physics (bake it to keys), not only 3.8 and 4.0.

## 0.19.0 (unreleased)

A particle emitter for the FX Builder, and a new logo.

### Added

* **Particle emitter** for the FX Builder: particles are emitted over time and moved by gravity, drag, wind,
  turbulence and an attractor, then baked to plain Spine keys. Emit from a point, line, circle, ring or a curved
  **path**, where the spawn point travels along the curve or is spread over it. Size, spin, facing the direction of
  travel, fades and colour over life. The same seed always gives the same effect.
* **Loops and animation sets**: an emitter's **Phase** makes a one-shot, an intro, a seamless loop or an outro.
  **Animation set** exports intro, loop and outro together, cut from one simulation, so they hand over without a
  jump.
* Five presets that use it: **Fire Embers**, **Blizzard**, **Galaxy Swirl**, **Dust Motes** (a loop) and
  **Blazing Trail** (along a path).
* **Insert FX → Trigger on event**: the FX plays each time the chosen event fires in the animation, instead of
  once at a start time. An animation set is inserted as `<animation>_intro`, `_loop` and `_outro`.

### Changed

* **New logo.** The app icon is an "A" drawn as a rig (a joint dot, two bone legs ending in ring joints); the
  new Anim2D wordmark is on the About page, the website and the README.
* **File → Open** opens Spine `.spine` projects and `.json` exports directly.

### Fixed

* Spine projects whose art is all in named skins (the default skin holding only a clipping mask, say) opened
  showing bare bones. The editor now opens on the first animation's skin, and an animation named exactly like a
  skin uses that skin. Images missing from the images folder are listed on import.
* Clipping masks in `.spine` projects with no end slot clipped nothing; they now clip to the end of the draw order.
* `anim2d-fx generate` without `--name` failed with an instance-name error; it now names the instance
  `fx_<preset>_01`.

## 0.18.1 (2026-10-30)

Fixes for the Mac app, and a website. 0.18.0 can't update itself on a Mac: download this version from the release
page.

### Added

* **A website**, [turtlegameworks.github.io/Anim2D](https://turtlegameworks.github.io/Anim2D/): downloads for this
  computer from the latest release, and every guide as a web page. **Help → Documentation** (F1) opens the guides;
  About has **Website** and **Documentation** buttons.

### Fixed

* Preferences and About Anim2D closed with an error (`KeyError: 'mac'`) on the Mac app.
* Check for Updates failed on macOS with `CERTIFICATE_VERIFY_FAILED`: the app had no certificates to check
  GitHub's against. Update checks now use the certificates the system trusts (the Keychain on macOS).
* The editor guide's Setup mode screenshot was missing.

## 0.18.0 (2026-10-29)

Anim2D runs on Macs.

### Added

* **macOS app**, for Apple silicon and Intel Macs (macOS 14 or later): a disk image per processor, to drag
  Anim2D into Applications. `.anim2d` projects open from Finder. The FX Builder is FX → Open FX Builder.
* On a Mac, **Check for Updates** downloads the right disk image for that Mac to Downloads and checks it.
* Releases have this changelog and a table of downloads in their description.

### Changed

* On macOS, Anim2D's own files are in `~/Library/Application Support/Anim2D`, its log in
  `~/Library/Logs/Anim2D`; your work is in `~/Documents/Anim2D` as on Windows.

### Fixed

* Export → Open after export only worked on Windows.

## 0.17.1 (2026-10-24)

### Changed

* **Your work has one home: `Documents\Anim2D`**, with `Projects`, `FX Templates` and `FX Output` in it.
  Saving and opening start in `Projects`. The folders 0.17.0 and earlier used (`Documents\Anim2D Templates`,
  `Documents\Anim2D FX Output`) are moved there once, never merged into a folder that already exists.
  Documents is found the way Windows has it, so a Documents folder redirected to OneDrive works.
* Anim2D's own files are in `%LOCALAPPDATA%\Anim2D`: downloaded updates and the new log.
* Menus follow the Windows conventions: every command has an access key (Alt, then the underlined
  letter), File → Exit instead of Quit, and no emoji in menu labels. Shortcuts you set keep working.
* Browse buttons say Browse… instead of "…"; FX → Open FX Builder had its old name.

### Added

* **A log**, `%LOCALAPPDATA%\Anim2D\logs\anim2d.log`, and a message box for errors nothing else caught,
  with **Open log folder** and **Copy details**, instead of the program doing nothing.
* Settings → General → **Folders**, and About → **Open log folder**.
* After an update, the status bar says **Updated to x.y.z · What's new**, linking to the release notes.

## 0.17.0 (2026-10-24)

The first version that can update itself: from here on, new releases install with one click.

### Added

* **Settings** is one window with pages: General, Appearance, Shortcuts, Updates, Plugins and About.
  View → Appearance… opens its Appearance page.
* **Updates.** A daily check for new releases, Help → Check for Updates…, and one-click install: the update is
  verified against the release's checksums, Anim2D asks to save, then restarts on the new version. Versions
  can be skipped, and the daily check turned off. The portable program downloads the new one next to itself.
* **Installer.** Choose Anim2D, the FX Builder or both. Pages for welcome, options, progress and finish;
  updating an existing installation keeps its folder and choices; files still in use are retried, with a
  Retry button instead of an error. The uninstaller can also remove your settings and downloaded updates, and
  your FX templates (both off by default). Projects are never removed.
* Help → Report a Bug… and About Anim2D.
* For contributors: `tools/dev_build.py` makes local test builds (`Anim2D-Dev.exe`), kept apart from an
  installed Anim2D and labelled DEV BUILD; see CONTRIBUTING.md.

### Changed

* Releases name the portable program `Anim2D-Portable-<version>.exe`, so it's easy to tell apart from
  the installer, and write `SHA256SUMS.txt` with LF line endings so `sha256sum -c` works everywhere.

### Fixed

* The uninstaller left itself (`Uninstall Anim2D.exe`) behind, and installing again into that folder was
  refused.

## 0.16.0 (2026-10-23)

First public release, under the MIT License.

### Renamed

* The editor (previously *RigWorks 2D*) and the FX builder (previously *Spine FX Preset Builder*) are
  now **Anim2D** and **Anim2D FX Builder**: `Anim2D.exe`, `Anim2D-Setup-<version>.exe`, the `anim2d`
  Python package and the `anim2d`, `anim2d-fx-builder` and `anim2d-fx` commands.
* Projects are saved as `.anim2d`. Older `.rig2d` projects still open.
* Settings are copied once from the old names. FX templates in `Documents\Spine FX Templates` keep
  working until `Documents\Anim2D Templates` exists. `SPINE_FX_LIBRARY` and `SPINE_FX_USER_LIBRARY`
  still work as fallbacks for `ANIM2D_LIBRARY` and `ANIM2D_USER_LIBRARY`.
* Installing the Unity bridge script replaces the old `RigWorksBridge.cs`.

### Fixed

* Unpacking an atlas could write or read files outside the chosen folders through region or page names.
* Exporting with a packed atlas could overwrite existing page images even with overwrite off.
* Weighted meshes merged with **Import Data** or **Insert FX** could end up bound to the wrong bones.
* Animation clean-up could shorten an animation by removing its last key.
* **Save Project As** into another folder lost a relative audio folder.
* Portal Swirl failed validation at its shortest collapse time.
* A project file without skeleton data, or a preset with a non-numeric bound, crashed instead of giving
  an error.
* The uninstaller now removes only the files, shortcuts and registry entry the installer created.
* Installed copies (wheel) were missing the preset library and icon, and multimedia support wasn't
  declared as a dependency.

### Added

* Windows CI (lint, tests on Python 3.11 and 3.13, build and self-test) and tagged releases with
  checksums.
* Contributor guide, security policy, issue and pull request templates, CodeRabbit review config.
