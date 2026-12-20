"""Every command, in groups: built from the editor's code (registry.py), plus the ones written here.

Groups written here: project (open, save, inspect raw data), editor (mode, time, selection, posing in
the window), view (render a picture of the pose), fx (presets), export (media, frames, video, Unity,
atlases), script (Python, when allowed). The rest come from the Document class and the tool modules.
"""

from __future__ import annotations

import copy
import json
from functools import lru_cache
from pathlib import Path
from typing import Any

from ..editor.document import KeyRef
from ..editor.media_export import MediaExport
from ..formats import atlas
from .registry import CommandError, ImageResult, Registry, to_json

# Tool-module functions offered as commands: (module, command prefix, group, functions). Imported by
# name here (not dynamically) so the built program bundles them.
from ..editor import autorig, bake, easing, mesh_ops, mesh_trace, mirror, physics, psd_import, retime, sequences  # noqa: E402

MODULE_COMMANDS = [
    (mesh_ops, "mesh", "mesh", ["convert_to_mesh", "add_vertex", "remove_vertices", "move_vertices_setup",
                                "retriangulate", "reduce_vertices", "bind", "bind_more", "unbind",
                                "auto_weights", "smooth_weights", "prune_weights", "set_vertex_weights",
                                "vertex_weights", "vertex_bone_weights", "bound_bones", "remove_bone_weights",
                                "update_bindings", "paint_weights", "set_deform_key", "vertex_world",
                                "total_vertices", "outline_vertices", "bones_used_by_weights"]),
    (mesh_trace, "mesh", "mesh", ["trace_mesh"]),
    (autorig, "rig", "rigging", ["bone_chain", "chain_from_bone", "rig_mesh", "bones_reaching", "path_points"]),
    (mirror, "rig", "rigging", ["mirror_bones"]),
    (physics, "physics", "physics", ["add_physics", "set_physics", "delete_physics", "constraints", "constraint",
                                     "bake_physics"]),
    (retime, "anim", "animations", ["scale_time", "reverse", "loop_section"]),
    (bake, "anim", "animations", ["bake", "simplify", "constrained_bones"]),
    (easing, "anim", "keys", ["bake_ease", "copy_curve", "paste_curve"]),
    (sequences, "anim", "animations", ["add_image_sequence"]),
    (psd_import, "import", "import", ["resync_layers"]),  # import_psd: _extras (checks for overwrites)
]


@lru_cache(maxsize=1)
def _document_registry() -> tuple:
    """(name, function) for every public Document method, computed once."""
    import inspect
    from ..editor.document import Document
    from .registry import DOC_EXCLUDED
    out = []
    for name, member in inspect.getmembers(Document):
        if name.startswith("_") or name in DOC_EXCLUDED or not callable(member) or isinstance(member, type):
            continue
        out.append((name, member))
    return tuple(out)


def build_registry() -> Registry:
    reg = Registry()
    for name, func in _document_registry():
        reg.document_method(name, func)
    for module, prefix, group, names in MODULE_COMMANDS:
        for fname in names:
            reg.module_function(prefix, getattr(module, fname), group)
    _project(reg)
    _editor(reg)
    _view(reg)
    _fx(reg)
    _export(reg)
    _extras(reg)
    _import_psd(reg)
    from .docs import register_help
    register_help(reg)
    return reg


# --- project ---------------------------------------------------------------------------------------

def outline(doc) -> dict[str, Any]:
    """A compact picture of the whole skeleton (what anim2d_inspect returns without a path)."""
    d = doc.data
    bones = {}
    for b in d["bones"]:
        bones[b["name"]] = {k: b[k] for k in ("parent", "length", "x", "y", "rotation", "scaleX", "scaleY")
                            if k in b}
    slots = []
    for s in d["slots"]:
        atts = doc.all_attachment_names(s["name"]) if doc.has_slot(s["name"]) else set()
        slots.append({"name": s["name"], "bone": s["bone"], "attachment": s.get("attachment"),
                      "attachments": sorted(atts)})
    animations = {n: {"duration": round(doc.animation_duration(n), 4),
                      "timelines": sorted(k for k, v in doc.animation(n).items() if v)}
                  for n in doc.animation_names()}
    constraints = {kind: [c["name"] for c in d.get(kind, [])] for kind in ("ik", "transform", "path", "physics")
                   if d.get(kind)}
    errors, warnings = doc.validate()
    return {"project": str(doc.path) if doc.path else None, "unsaved_changes": doc.dirty,
            "images_dir": str(doc.images_dir) if doc.images_dir else None,
            "skeleton": doc.skeleton_name, "skeletons": doc.skeleton_names(), "fps": doc.fps,
            "spine_version": d["skeleton"].get("spine"), "bones": bones, "slots": slots,
            "skins": doc.skin_names(), "edit_skin": doc.edit_skin, "constraints": constraints,
            "events": sorted(d.get("events", {})), "animations": animations,
            "images": doc.image_paths()[:200], "missing_images": doc.missing_images(),
            "validation": {"errors": errors, "warnings": warnings},
            "undo": doc.undo_label() or None, "redo": doc.redo_label() or None}


def _resolve(data: Any, path: str) -> tuple[Any, list[str]]:
    """Walk a /-separated path through the skeleton data. Lists of named items (bones, slots, skins, ik, ...)
    take a name or an index."""
    node = data
    walked: list[str] = []
    for part in [p for p in path.strip().strip("/").split("/") if p != ""]:
        part = part.replace("~1", "/").replace("~0", "~")
        if isinstance(node, dict):
            if part not in node:
                raise CommandError(f"'{'/'.join(walked) or '/'}' has no '{part}'; it has: "
                                   f"{', '.join(list(node)[:40])}")
            node = node[part]
        elif isinstance(node, list):
            named = [i for i, item in enumerate(node) if isinstance(item, dict) and item.get("name") == part]
            if named:
                node = node[named[0]]
            elif part.lstrip("-").isdigit() and -len(node) <= int(part) < len(node):
                node = node[int(part)]
            else:
                names = [str(i.get("name")) for i in node if isinstance(i, dict) and "name" in i][:40]
                raise CommandError(f"'{'/'.join(walked)}' has no item '{part}'"
                                   + (f"; names: {', '.join(names)}" if names else f" (it has {len(node)} items)"))
        else:
            raise CommandError(f"'{'/'.join(walked)}' is a value, not a group")
        walked.append(part)
    return node, walked


def _trim(node: Any, depth: int | None) -> Any:
    if depth is None:
        return node
    if depth <= 0:
        if isinstance(node, dict):
            return f"{{{len(node)} entries}}"
        if isinstance(node, list):
            return f"[{len(node)} items]"
        return node
    if isinstance(node, dict):
        return {k: _trim(v, depth - 1) for k, v in node.items()}
    if isinstance(node, list):
        return [_trim(v, depth - 1) for v in node]
    return node


def _project(reg: Registry) -> None:
    @reg.command("project.info", "project", mutates=False)
    def info(session):
        """Overview of the open project: bones (tree), slots and their attachments, skins, constraints,
        events, animations with durations, images, validation problems and what undo would undo.
        Start here before changing anything."""
        return outline(session.doc)

    @reg.command("project.get", "project", mutates=False, descriptions={
        "path": "Slash path into the skeleton data, e.g. 'bones/arm', 'slots/head', 'animations/walk/bones/arm', "
                "'skins/default/attachments/head', 'skeleton'. Lists take a name or an index. Empty: everything.",
        "depth": "Levels to expand; deeper ones are summarised as {n entries} (keeps answers small)."})
    def get(session, path: str = "", depth: int | None = None):
        """Read any part of the skeleton data, which follows the Spine 4.0 JSON layout."""
        node, _ = _resolve(session.doc.data, path)
        return _trim(copy.deepcopy(node), depth)

    @reg.command("project.set", "project", descriptions={
        "path": "Slash path, as for project.get; the last part is created if it doesn't exist.",
        "value": "The new JSON value."})
    def set_data(session, path: str, value: Any):
        """Set any value in the skeleton data directly, for what no other command covers (e.g. skeleton/fps,
        skeleton/width). One undo step. Refused, and nothing changes, if the skeleton stops validating.
        Prefer the specific commands: they keep names and references consistent."""
        doc = session.doc
        parts = [p for p in path.strip().strip("/").split("/") if p]
        if not parts:
            raise CommandError("project.set needs a path below the top (e.g. 'skeleton/fps')")
        parent, _ = _resolve(doc.data, "/".join(parts[:-1]))
        before = doc.state_snapshot()
        key = parts[-1]
        doc.checkpoint(f"Set {path}")
        try:
            if isinstance(parent, dict):
                parent[key] = value
            elif isinstance(parent, list):
                idx = next((i for i, item in enumerate(parent) if isinstance(item, dict) and item.get("name") == key),
                           int(key) if key.lstrip("-").isdigit() else None)
                if idx is None:
                    raise CommandError(f"no item '{key}' in {'/'.join(parts[:-1])}")
                parent[idx] = value
            else:
                raise CommandError(f"'{'/'.join(parts[:-1])}' is a value, not a group")
            errors, _ = doc.validate()
            if errors:
                raise CommandError("That leaves the skeleton invalid, so nothing was changed: " + "; ".join(errors[:5]))
        except Exception:
            doc.restore_snapshot(before)
            doc._undo.pop()
            raise
        doc.notify()
        return {"path": path, "value": value}

    @reg.command("project.new", "project", descriptions={
        "images_dir": "Folder with the images to use (region attachments name images relative to it).",
        "fps": "Frames per second of the new skeleton.",
        "discard_changes": "Required when the open project has unsaved changes: they are lost."})
    def new(session, images_dir: Path | None = None, fps: float | None = None, discard_changes: bool = False):
        """Start a new, empty skeleton (just a root bone)."""
        _check_discard(session, discard_changes)
        from ..editor.document import Document
        doc = Document(images_dir=images_dir)
        default_fps = session.window.settings.default_fps if session.window is not None else 30
        doc.data["skeleton"]["fps"] = fps or default_fps
        session.set_document(doc)
        return outline(doc)

    @reg.command("project.open", "project", descriptions={
        "path": "An Anim2D project (.anim2d), a Spine project (.spine, 3.8/4.2) or a Spine JSON export (.json).",
        "images_dir": "Images folder for a Spine import (default: found next to the file).",
        "discard_changes": "Required when the open project has unsaved changes: they are lost."})
    def open_project(session, path: Path, images_dir: Path | None = None, discard_changes: bool = False):
        """Open a project, or import a Spine project or JSON export as a new project."""
        _check_discard(session, discard_changes)
        from ..editor.document import PROJECT_SUFFIXES, Document
        if not path.is_file():
            raise CommandError(f"No file at {path}")
        suffix = path.suffix.lower()
        warnings: list[str] = []
        if suffix in PROJECT_SUFFIXES:
            doc = Document.load(path)
        elif suffix == ".spine":
            doc, warnings = Document.import_spine_project(path, images_dir)
        else:
            doc, warnings = Document.import_spine_json(path, images_dir)
        session.set_document(doc)
        if suffix in PROJECT_SUFFIXES:
            session.saved(path)
        return {**outline(doc), "import_warnings": warnings}

    @reg.command("project.save", "project", descriptions={
        "path": "Where to save (.anim2d is added). Default: the project's own file.",
        "overwrite": "Replace another file that is already at path (saving over the project's own file never "
                     "needs it)."})
    def save(session, path: Path | None = None, overwrite: bool = False):
        """Save the project (Save, or Save As with a path)."""
        from ..editor.document import PROJECT_SUFFIX
        doc = session.doc
        if path is None and doc.path is None:
            raise CommandError("This project has never been saved: give a path (e.g. ~/Documents/Anim2D/"
                               "Projects/hero.anim2d)")
        target = Path(path).with_suffix(PROJECT_SUFFIX) if path is not None else Path(doc.path)
        own = doc.path is not None and target.resolve() == Path(doc.path).resolve()
        if not own:
            _refuse_overwrite([target], overwrite)
        target.parent.mkdir(parents=True, exist_ok=True)
        doc.save(target)
        session.saved(target)
        return {"saved": str(target)}

    @reg.command("project.save_copy", "project", mutates=False)
    def save_copy(session, path: Path, overwrite: bool = False):
        """Write a copy of the project to path; the open project keeps its own file. overwrite: replace a file
        already there."""
        _refuse_overwrite([path], overwrite)
        path.parent.mkdir(parents=True, exist_ok=True)
        session.doc.save_copy(path)
        return {"saved": str(path)}

    @reg.command("project.set_images_dir", "project")
    def set_images_dir(session, path: Path):
        """Set the folder that image attachments are read from (what File > Images Folder does)."""
        if not path.is_dir():
            raise CommandError(f"No folder at {path}")
        session.doc.images_dir = path
        session.doc.dirty = True
        session.doc.notify()
        return {"images_dir": str(path), "missing_images": session.doc.missing_images()}

    @reg.command("project.list_images", "project", mutates=False)
    def list_images(session):
        """Image files in the images folder that attachments can use (names relative to it, no extension)."""
        doc = session.doc
        if doc.images_dir is None or not Path(doc.images_dir).is_dir():
            return {"images_dir": None, "images": [], "note": "No images folder: use project.set_images_dir"}
        root = Path(doc.images_dir)
        names = sorted(str(p.relative_to(root).with_suffix("")).replace("\\", "/")
                       for p in root.rglob("*") if p.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp"))
        return {"images_dir": str(root), "images": names[:2000], "used": sorted(doc.used_images())}


def _refuse_overwrite(paths, overwrite: bool) -> None:
    """Files are only replaced when the caller says so."""
    taken = [str(p) for p in paths if Path(p).exists()]
    if taken and not overwrite:
        raise CommandError(f"Already there: {', '.join(taken[:5])}{' ...' if len(taken) > 5 else ''}. Pass "
                           "overwrite=true to replace, or choose another path.")


def _check_discard(session, discard: bool) -> None:
    if session.doc.dirty and not discard:
        raise CommandError("The open project has unsaved changes. Save it first (project.save) or pass "
                           "discard_changes=true to drop them.")


# --- editor (selection, time, posing) --------------------------------------------------------------

def _editor(reg: Registry) -> None:
    @reg.command("editor.state", "editor", mutates=False)
    def state(session):
        """The editor's mode (setup/animate), current animation and time, selection, tool and Auto Key."""
        s = session.state
        sel = s.selection
        return {"mode": s.mode, "animation": s.animation, "time": round(s.time, 4), "auto_key": s.auto_key,
                "tool": s.tool, "selection": None if sel.empty else {"kind": sel.kind, "name": sel.name,
                                                                     "owner": sel.owner or None},
                "selected_bones": s.selected_bones(), "window": session.window is not None}

    @reg.command("editor.set_mode", "editor", mutates=False)
    def set_mode(session, mode: str):
        """'setup' edits the setup pose; 'animate' turns changes into keys at the current time (making an
        animation if there is none)."""
        if mode not in ("setup", "animate"):
            raise CommandError("mode is 'setup' or 'animate'")
        session.state.set_mode(mode)
        return {"mode": session.state.mode, "animation": session.state.animation}

    @reg.command("editor.set_animation", "editor", mutates=False)
    def set_animation(session, name: str):
        """Make an animation the current one (what the timeline shows and editor.pose_bone keys into)."""
        if name not in session.doc.data["animations"]:
            raise CommandError(f"No animation named '{name}'; there are: {', '.join(session.doc.animation_names())}")
        session.state.set_animation(name)
        return {"animation": name}

    @reg.command("editor.set_time", "editor", mutates=False)
    def set_time(session, time: float):
        """Move the playhead (seconds)."""
        session.state.set_time(time)
        return {"time": session.state.time}

    @reg.command("editor.select", "editor", mutates=False, descriptions={
        "kind": "bone, slot, attachment, animation, event, image, ik, transform, path, skin; empty to deselect",
        "owner": "The slot, for an attachment."})
    def select(session, kind: str = "", name: str = "", owner: str = ""):
        """Select something in the editor, as a click in the tree would (shows its properties)."""
        session.state.select(kind or None, name, owner)
        return {"selection": None if session.state.selection.empty else
                {"kind": kind, "name": name, "owner": owner or None}}

    @reg.command("editor.pose_bone", "editor", descriptions={
        "bone": "The bone to pose.",
        "x": "Local x position the bone should have.", "rotation": "Local rotation it should have (degrees, "
                                                                    "counter-clockwise)."})
    def pose_bone(session, bone: str, x: float | None = None, y: float | None = None, rotation: float | None = None,
                  scaleX: float | None = None, scaleY: float | None = None, shearX: float | None = None,  # noqa: N803
                  shearY: float | None = None):  # noqa: N803
        """Pose a bone like the editor's transform tools. The values are the bone's resulting local pose (what
        the Properties panel shows), not offsets. Setup mode: edits the setup pose. Animate mode: keys the
        bone at the current time of the current animation (Anim2D stores the difference from the setup pose,
        as Spine does). set_bone_key keys raw timeline values instead."""
        values = {k: v for k, v in dict(x=x, y=y, rotation=rotation, scaleX=scaleX, scaleY=scaleY, shearX=shearX,
                                        shearY=shearY).items() if v is not None}
        if not values:
            raise CommandError("Give at least one of x, y, rotation, scaleX, scaleY, shearX, shearY")
        session.doc.bone(bone)
        if not session.state.auto_key and session.state.animating:
            session.state.set_auto_key(True)
        session.state.apply_bone_pose(bone, **values)
        return {"bone": bone, "mode": session.state.mode, "animation": session.state.animation,
                "time": session.state.time, **values}

    @reg.command("editor.set_auto_key", "editor", mutates=False)
    def set_auto_key(session, on: bool):
        """Animate mode: whether changes become keys at once (on) or stay a pose until keyed (off)."""
        session.state.set_auto_key(on)
        return {"auto_key": on}

    @reg.command("editor.frame_all", "editor", mutates=False, gui_only=True)
    def frame_all(session):
        """Zoom the viewport to show the whole skeleton."""
        session.window.viewport.frame_all()
        return {"ok": True}


# --- view -------------------------------------------------------------------------------------------

def _view(reg: Registry) -> None:
    @reg.command("view.render", "view", mutates=False, descriptions={
        "animation": "Animation to pose from (default: the editor's current one in animate mode; '' for the "
                     "setup pose).",
        "time": "Seconds into the animation (default: the editor's time).",
        "size": "Image size in pixels (square, 64..2048).",
        "bones": "Draw the bones (lines with joints) and their names over the images.",
        "background": "A colour like '#303030', or 'transparent'."})
    def render(session, animation: str | None = None, time: float | None = None, size: int = 512,
               bones: bool = True, background: str = "#2b2b2b"):
        """A picture of the skeleton at a moment: images, plus bones if asked. Use it to check your work."""
        from .render import render_pose
        state = session.state
        if animation is None:
            animation = state.animation if state.animating else ""
        if time is None:
            time = state.time if animation else 0.0
        if animation and animation not in session.doc.data["animations"]:
            raise CommandError(f"No animation named '{animation}'")
        png, w, h = render_pose(session.doc, animation or "", float(time), max(64, min(2048, size)), bones,
                                background)
        return ImageResult(png, w, h, {"animation": animation or None, "time": time})

    @reg.command("view.screenshot", "view", mutates=False, gui_only=True, descriptions={
        "what": "'viewport' (the canvas, as the user sees it, with bones and gizmos) or 'window' (everything)."})
    def screenshot(session, what: str = "viewport"):
        """What the user sees in the editor window right now."""
        from PySide6.QtCore import QBuffer, QByteArray, QIODevice
        from PySide6.QtWidgets import QApplication
        QApplication.processEvents()
        widget = session.window.viewport if what == "viewport" else session.window
        pixmap = widget.grab()
        data = QByteArray()
        buf = QBuffer(data)
        buf.open(QIODevice.OpenModeFlag.WriteOnly)
        pixmap.save(buf, "PNG")
        return ImageResult(bytes(data.data()), pixmap.width(), pixmap.height(), {"what": what})


# --- FX ---------------------------------------------------------------------------------------------

def _fx(reg: Registry) -> None:
    @reg.command("fx.list", "fx", mutates=False)
    def fx_list(session, search: str = ""):
        """FX presets (impacts, slashes, explosions, coins, UI pings...) and user templates."""
        lib = session.library
        return [{"id": s.id, "name": s.name, "category": s.category, "description": s.description,
                 "source": lib.get(s.id).source} for s in lib.list_presets(search)]

    @reg.command("fx.show", "fx", mutates=False)
    def fx_show(session, preset: str):
        """A preset's settings: name, type, default, range, unit and meaning of each."""
        p = _preset(session, preset)
        return {"id": p.id, "name": p.name, "version": p.version, "description": p.description,
                "settings": [{"name": s.name, "type": s.type, "default": to_json(s.default), "min": s.min,
                              "max": s.max, "unit": s.unit, "description": s.description} for s in p.parameters]}

    @reg.command("fx.insert", "fx", descriptions={
        "settings": "Preset settings to change from their defaults (fx.show lists them).",
        "name": "Instance name; its bones and slots are prefixed with it (default fx_<preset>_01).",
        "parent_bone": "Bone the FX hangs from (default: the root).",
        "animation": "Animation it plays in (default: the current one, or a new 'fx' animation).",
        "start_time": "When it starts, seconds.",
        "trigger_event": "Instead of start_time: play it each time this event fires in the animation."})
    def fx_insert(session, preset: str, settings: dict[str, Any] | None = None, name: str = "",
                  parent_bone: str = "", animation: str = "", start_time: float = 0.0, trigger_event: str = ""):
        """Generate an FX preset and insert it into the skeleton (bones, slots, images and keys)."""
        from ..editor.fx_insert import insert_fx
        from ..models.settings import validate_settings
        p = _preset(session, preset)
        values, report = validate_settings(p, name or f"fx_{p.id}_01"[:48], settings or {})
        if values is None:
            raise CommandError("; ".join(report.errors))
        doc = session.doc
        anim = animation or session.state.animation or "fx"
        if anim not in doc.data["animations"]:
            doc.add_animation(anim)
        result = insert_fx(doc, p, values, parent_bone or doc.root_name, anim, start_time,
                           trigger_event=trigger_event or None)
        return {**to_json(result), "settings_warnings": report.warnings}

    @reg.command("fx.generate", "fx", mutates=False, descriptions={
        "out": "Folder the package folder is written into.", "settings": "Preset settings (fx.show)."})
    def fx_generate(session, preset: str, out: Path, name: str = "", settings: dict[str, Any] | None = None):
        """Generate a standalone Spine package (JSON, images, import notes) from a preset, like the FX Builder."""
        from ..models.settings import validate_settings
        from ..packaging.package import write_package
        p = _preset(session, preset)
        values, report = validate_settings(p, name or f"fx_{p.id}_01"[:48], settings or {})
        if values is None:
            raise CommandError("; ".join(report.errors))
        result = write_package(p, values, out)
        if not result.ok:
            raise CommandError("; ".join(result.report.errors))
        return {"output": str(result.output_dir), "stats": result.stats,
                "warnings": report.warnings + result.report.warnings}


def _import_psd(reg: Registry) -> None:
    @reg.command("import.import_psd", "import", descriptions={
        "bone": "Bone the layers' slots hang from (default: the root).",
        "overwrite": "Replace the layer images of an earlier import of a file with this name (to update an "
                     "import, import.resync_layers is usually what you want)."})
    def import_psd(session, path: Path, bone: str | None = None, scale: float = 1.0, overwrite: bool = False):
        """Add a .psd/.ora file's layers as slots (images saved under the images folder, in a folder named
        after the file). import.resync_layers updates them when the file changes."""
        doc = session.doc
        if doc.images_dir:
            folder = Path(doc.images_dir) / psd_import._safe(Path(path).stem)
            _refuse_overwrite(list(folder.glob("*.png")) if folder.is_dir() else [], overwrite)
        return psd_import.import_psd(doc, path, bone, scale)


def _preset(session, preset_id: str):
    try:
        return session.library.get(preset_id)
    except KeyError:
        ids = sorted(session.library.presets)
        raise CommandError(f"No FX preset '{preset_id}'. Presets: {', '.join(ids)}") from None


# --- export -----------------------------------------------------------------------------------------

def _export(reg: Registry) -> None:
    @reg.command("export.media", "export", mutates=False, descriptions={
        "settings": "MediaExport fields: kind (gif, webp, apng, mp4, avi, mov, png, jpeg, psd), output (file, or "
                    "prefix for frame sequences), export_type (animation/current/setup), animations "
                    "(current/all/one), fps, size_mode + size, transparent, background, bones, images, ...",
        "animation": "The animation for animations='current' (default: the editor's).",
        "skin": "Skin to show (default: the current one).", "time": "For export_type 'current': the moment."})
    def media(session, settings: MediaExport, animation: str | None = None, skin: str | None = None,
              time: float = 0.0, overwrite: bool = False):
        """Image and video export, like File > Export (GIF, WebP, APNG, MP4, AVI, MOV, PNG/JPEG sequences, PSD)."""
        from ..editor.media_export import export_media
        if settings.output and not Path(settings.output).is_absolute():
            settings.output = str(session.base_dir() / settings.output)
        if not settings.output:
            raise CommandError("settings.output is required (a file, or a prefix for frame sequences)")
        notes: list[str] = []
        files = export_media(session.doc, settings, animation or session.state.animation, skin, time,
                             overwrite=overwrite, notes=notes)
        return {"files": [str(f) for f in files], "notes": notes}

    @reg.command("export.video", "export", mutates=False, descriptions={
        "fmt": "gif, webp, apng or mp4", "size": "Pixels (square).", "background": "'#rrggbb' (mp4 default "
                                                                                   "#202020), else transparent"})
    def video(session, animation: str, path: Path, fmt: str = "gif", size: int = 512, fps: float | None = None,
              background: str | None = None, repeat: int = 1, loop: bool = True, overwrite: bool = False):
        """Quick animated export of one animation (simpler than export.media)."""
        from ..editor.video import export_animation
        color = None
        if background:
            from PySide6.QtGui import QColor
            color = QColor(background)
        out = export_animation(session.doc, animation, path, fmt, size, fps, color, repeat, loop, overwrite)
        return {"file": str(out), "bytes": out.stat().st_size}

    from ..editor.render import render_frames
    reg.module_function("export", render_frames, "export", name="frames", mutates=False)

    @reg.command("export.unity", "export", mutates=False, descriptions={
        "settings": "UnitySettings: project (Unity project folder), folder (default Assets/Spine), version "
                    "(4.0, 4.1, 4.2, 4.3 or 3.8), premultiply_alpha, scale. Default: the project's saved ones."})
    def unity(session, settings: dict[str, Any] | None = None, overwrite: bool = False):
        """Export straight into a Unity project for spine-unity (the Unity bridge). Updating an earlier
        export replaces its files: pass overwrite=true for that."""
        from ..editor.unity_bridge import UnitySettings, export_to_unity, target_folder
        from .registry import convert
        s = UnitySettings.of(session.doc)
        if settings:
            merged = {**to_json(s), **settings}
            s = convert(merged, UnitySettings)
        folder = target_folder(session.doc, s)
        _refuse_overwrite([folder] if folder.is_dir() and any(folder.iterdir()) else [], overwrite)
        folder, warnings = export_to_unity(session.doc, s)
        return {"folder": str(folder), "warnings": warnings}

    from ..formats import atlas
    @reg.command("atlas.pack_folder", "export", mutates=False, descriptions={
        "settings": "PackSettings: max_width, max_height, padding, rotation, scale, power_of_two, "
                    "premultiply_alpha, strip_whitespace, ..."})
    def pack_folder(session, input_dir: Path, output_dir: Path, name: str,
                    settings: atlas.PackSettings | None = None, overwrite: bool = False):
        """Texture packer: pack a folder of images into <name>.atlas and page PNGs. overwrite: replace an
        earlier pack with that name in output_dir."""
        settings = settings or atlas.PackSettings()
        outputs = {(settings.atlas_extension or ".atlas").lower(), ".png", ".jpg", ".jpeg"}
        if Path(output_dir).is_dir():  # the atlas and its pages: <name><ext>, <name>.png, <name>2.png, ...
            # compared without case: on Windows and macOS HERO.json is the file hero.json would replace
            _refuse_overwrite([p for p in Path(output_dir).iterdir() if p.is_file()
                               and p.name.lower().startswith(name.lower())
                               and (p.suffix.lower() in outputs or p.name.lower().endswith(tuple(outputs)))],
                              overwrite)
        files = atlas.pack_folder(input_dir, output_dir, name, settings)
        return {"files": [str(f) for f in files]}

    @reg.command("atlas.unpack", "export", mutates=False)
    def unpack(session, atlas_file: Path, output_dir: Path, images_dir: Path | None = None, overwrite: bool = False):
        """Texture unpacker: cut an .atlas back into one image per region. output_dir must hold no images yet,
        unless overwrite=true."""
        if Path(output_dir).is_dir():
            _refuse_overwrite([p for p in Path(output_dir).rglob("*.png")], overwrite)
        return {"files": [str(f) for f in atlas.unpack(atlas_file, output_dir, images_dir)]}


# --- extras: commands that need a little glue -------------------------------------------------------

def _extras(reg: Registry) -> None:

    @reg.command("anim.ease_presets", "keys", mutates=False)
    def ease_presets(session):
        """Named ease curves for anim.ease (and their bezier handles)."""
        return {**{k: list(v) for k, v in easing.EASE_PRESETS.items()}, "Bounce": "keys", "Elastic": "keys"}

    @reg.command("anim.ease", "keys", descriptions={
        "keys": "The keys whose segment (from each key to the next) gets the ease.",
        "ease": "A name from anim.ease_presets, 'linear', 'stepped', or [cx1, cy1, cx2, cy2]."})
    def ease(session, animation: str, keys: list[KeyRef], ease: Any):
        """Apply an ease to keys: a preset name, linear, stepped or a custom bezier."""
        doc = session.doc
        if isinstance(ease, str):
            if ease.lower() == "linear":
                doc.set_curve(animation, keys, None)
                return {"ease": "linear"}
            if ease.lower() == "stepped":
                doc.set_curve(animation, keys, "stepped")
                return {"ease": "stepped"}
            match = {k.lower(): k for k in easing.EASE_PRESETS}.get(ease.lower())
            if match:
                doc.set_curve(animation, keys, easing.EASE_PRESETS[match])
                return {"ease": match}
            if ease.lower() in ("bounce", "elastic"):
                return {"ease": ease, "keys_added": easing.bake_ease(doc, animation, keys, ease.capitalize())}
            raise CommandError(f"Unknown ease '{ease}'; see anim.ease_presets")
        doc.set_curve(animation, keys, tuple(float(v) for v in ease))
        return {"ease": list(ease)}

    @reg.command("anim.keys", "keys", mutates=False, descriptions={
        "owner": "Only rows of this bone, slot or constraint."})
    def keys(session, animation: str, owner: str = ""):
        """Every keyed row of an animation and the times of its keys, as KeyRefs you can pass to move_keys,
        delete_keys, anim.ease, copy_keys..."""
        rows = session.doc.timeline_rows(animation)
        out = []
        for row, times in rows:
            if owner and row.owner != owner:
                continue
            out.append({"group": row.group, "owner": row.owner, "timeline": row.timeline,
                        "times": [round(t, 4) for t in times]})
        return out

    @reg.command("mesh.optimize", "mesh", descriptions={
        "limit": "Total vertex budget for the whole skeleton (regions count 4).",
        "keep_outline": "Never remove outline vertices."})
    def optimize(session, limit: int, keep_outline: bool = True):
        """Bring the skeleton's total vertex count down to a budget, taking the least visible vertices first
        from every mesh. One undo step."""
        doc = session.doc
        doc.checkpoint("Optimize meshes")
        result = mesh_ops.optimize_meshes(doc, limit, keep_outline)
        doc.notify()
        return result

    @reg.command("anim.find_sequences", "animations", mutates=False)
    def find_sequences(session, minimum: int = 2):
        """Numbered images in the project (fire_01 ... fire_12) that anim.add_image_sequence can play."""
        from ..editor.sequences import find_sequences as find
        return find(session.doc.image_paths(), minimum)

    @reg.command("script.python", "script", descriptions={
        "code": "Python source. Names available: doc (the Document), state, session, window (None headless), "
                "run(name, **args) to call any command, anim2d. Set `result` to return a value; print() output "
                "is returned too."})
    def python(session, code: str):
        """Run Python inside Anim2D, for what the commands don't cover. Only when the user has turned on
        Settings > AI & Automation > Allow Python scripts."""
        return session.run_python(code)


def json_dumps(value: Any) -> str:
    return json.dumps(to_json(value), ensure_ascii=False, separators=(",", ":"))
