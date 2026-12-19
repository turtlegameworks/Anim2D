"""Built-in documentation: what anim2d_help, `anim2d-cli help`, GET /llms.txt and the MCP resources serve.

Written for assistants first (short, exact, example-led), and readable by people. The command reference
is generated from the registry, so it is always the running version's.
"""

from __future__ import annotations

import json
from typing import Any

from . import DEFAULT_PORT
from .registry import Command, CommandError, Registry

OVERVIEW = """\
# Anim2D automation

Anim2D is a 2D skeletal animation editor (bones, slots, image/mesh attachments, skins, IK/transform/path/
physics constraints, animations with keys and curves) that reads and writes Spine data and exports to
game engines, GIF/MP4/PNG and texture atlases. Everything you can do in its window you can do here.

## How to work
1. Look first: `project.info` (or the anim2d_inspect tool) shows bones, slots, animations, problems.
2. Change things with commands (anim2d_run, or anim2d_batch for several in one undoable step).
3. Check: `view.render` (anim2d_view) returns a picture with the bones drawn; `validate` lists problems.
4. Save (`project.save`) and export (`export_spine_json`, `export.media`, `export.unity`, ...).
Every change is one undo step in the editor (`undo`/`redo` work too), and the window updates live.

## Conventions
- World and bone space are y-up; angles in degrees, counter-clockwise; time in seconds.
- Names (bones, slots, animations, ...) are unique per kind; most commands take names, not ids.
- Images are named relative to the project's images folder, without extension ("arm", "fx/flash").
- Bone values are local to the parent bone. Setup pose vs animation: `set_bone` edits the setup pose,
  `set_bone_key` keys an animation (rotate value is added to the setup rotation, translate is an offset,
  scale multiplies), like Spine.
- Keys are addressed with KeyRefs: {"group": "bones", "owner": "arm", "timeline": "rotate", "time": 0.5};
  `anim.keys` lists them.
- Relative file paths are taken from the project's folder.

## Help
- anim2d_help topic=<command>  full signature, arguments and meaning (e.g. "add_bone", "export.media")
- anim2d_help topic=<group>    the commands of a group (e.g. "mesh", "keys", "export")
- anim2d_help topic=<words>    search (e.g. "weights", "ease")
- Topics: concepts, rigging, animating, keys, meshes, export, fx, batch, cli, connect
"""

TOPICS: dict[str, str] = {
    "concepts": """\
# Concepts
- **Bone**: a transform (x, y, rotation, scaleX/Y, shearX/Y, length) relative to its parent. `root` is the top.
- **Slot**: a draw-order entry on a bone that shows at most one attachment at a time (and has a colour).
- **Attachment**: what a slot shows: region (an image), mesh (an image on a deformable triangle mesh, optionally
  weighted to several bones), bounding box, clipping, path, point. Attachments live in skins.
- **Skin**: a set of attachments (and optionally bones/constraints). `default` always exists; others swap looks.
- **Constraints**: IK (bones reach a target), transform (copy another bone's transform), path (follow a path
  attachment), physics (springy follow-through for hair, cloth, tails).
- **Animation**: timelines of keys per bone (rotate, translate, scale, shear, and x/y-only variants), per slot
  (rgba, rgb, alpha, rgba2, rgb2, attachment), per constraint, deform keys for meshes, events and draw order.
  Curves between keys: linear, stepped or bezier.
- **Setup mode** edits the rest pose; **animate mode** turns pose changes into keys at the current time.
- **Project** (.anim2d): one or more skeletons plus the images folder and settings. Spine .spine and .json
  files are imported; Spine JSON/.skel (3.8 to 4.3) is exported.
""",
    "rigging": """\
# Rigging recipe
1. `project.new` {"images_dir": "/path/to/images"} (or `project.set_images_dir`), `project.list_images`.
2. Bones, parents first: `add_bone` {"parent": "root", "name": "hip", "y": 100, "length": 40, "rotation": 90}.
   `set_bone` {"name": "hip", "x": 0, "y": 110}; `reparent_bone`, `rename_bone`, `split_bone`, `delete_bone`.
   Chains: `rig.chain_from_bone`, `rig.bone_chain`; mirror a limb: `rig.mirror_bones` {"bone": "arm_l"}.
3. Images: `add_slot` {"bone": "hip", "name": "body", "image": "body"} places the image at the bone; position it
   with `set_attachment` {"slot": "body", "name": "body", "x": 0, "y": 20, "rotation": -90}.
   Draw order: `move_slot` {"name": "body", "delta": -1}.
4. Meshes: `mesh.convert_to_mesh` or `mesh.trace_mesh` (from the image's alpha: detail, threshold), then
   `mesh.bind` {"slot", "name", "bone_names": [...]} and `mesh.auto_weights`; tidy with `mesh.smooth_weights`,
   `mesh.prune_weights` {"threshold": 0.05, "max_bones": 4}. One click: `rig.rig_mesh`.
5. Constraints: `add_ik_with_target` {"bones": ["thigh", "shin"]} (makes the target bone) or `add_ik`;
   `add_transform`, `add_path`; `physics.add_physics` {"bone": "hair_1"}.
6. Check with `view.render` and `validate`; save with `project.save`.
""",
    "animating": """\
# Animating recipe
- `add_animation` {"name": "walk"}; `editor.set_animation` {"name": "walk"} makes it current in the window.
- Key exact values: `set_bone_key` {"animation": "walk", "bone": "thigh", "timeline": "rotate", "time": 0.5,
  "value": 30}; translate/scale/shear take x and y. Slots: `set_slot_key` {"timeline": "rgba", "value":
  "ff0000ff"} or {"timeline": "attachment", "value": "eyes_closed"}. Constraints: `set_ik_key`,
  `set_transform_key`, `set_path_key`. Events: `add_event` then `key_event`. Draw order: `set_draw_order_key`.
- Or pose like the editor does: `editor.set_mode` animate, `editor.set_time`, `editor.pose_bone`.
- Edit keys: `anim.keys` lists them; `move_keys`, `delete_keys`, `copy_keys`/`paste_keys`, `insert_key`,
  `set_key_channel`, `set_key_handles`, `set_tangents` (auto/flat/linear...).
- Timing and feel: `anim.ease` (presets from `anim.ease_presets`), `anim.scale_time`, `anim.reverse`,
  `anim.loop_section`, `anim.bake` (constraints to keys), `anim.simplify` (drop redundant keys),
  `physics.bake_physics`, `anim.add_image_sequence` (flip-books).
- Look at it: `view.render` {"animation": "walk", "time": 0.25}; export a GIF with `export.video`.
""",
    "keys": """\
# Keys and timelines
A KeyRef names one key: {"group", "owner", "timeline", "time"}.
- group "bones": owner = bone; timeline rotate | translate | translatex | translatey | scale | scalex | scaley |
  shear | shearx | sheary.
- group "slots": owner = slot; timeline rgba | rgb | alpha | rgba2 | rgb2 | attachment.
- group "ik" | "transform" | "path" | "physics": owner = constraint name.
- group "deform": owner = "slot\\nattachment" (mesh deform keys; `mesh.set_deform_key` writes them).
- group "events" / "drawOrder": owner "".
`anim.keys` {"animation": "walk"} lists every row with its key times. Commands that take `refs`/`keys`
take lists of KeyRefs; `transform_keys` takes [[KeyRef, new_time], ...] pairs.
Curves: `anim.ease` {"animation", "keys": [...], "ease": "Ease out" | "linear" | "stepped" | [cx1, cy1, cx2, cy2]}.
""",
    "meshes": """\
# Meshes and weights (setting thresholds, optimizing)
- Make: `mesh.convert_to_mesh` (grid: columns, rows) or `mesh.trace_mesh` (detail = outline tolerance in px,
  threshold = alpha 0..255 counted as solid, padding, interior = spacing of inner vertices, 0 for none).
- Edit: `mesh.add_vertex`, `mesh.remove_vertices`, `mesh.move_vertices_setup`, `mesh.retriangulate`.
- Weights: `mesh.bind` (bones the mesh follows), `mesh.auto_weights`, `mesh.smooth_weights`, `mesh.paint_weights`,
  `mesh.set_vertex_weights`, `mesh.prune_weights` (threshold: drop weights under it; max_bones per vertex),
  `mesh.unbind`, `mesh.update_bindings`, read with `mesh.vertex_weights` / `mesh.vertex_bone_weights`.
- Optimize: `mesh.reduce_vertices` (percent, one mesh), `mesh.optimize` (vertex budget for the whole skeleton),
  `mesh.total_vertices`, `anim.simplify` (tolerance), `atlas.pack_folder` settings (scale, padding, PMA).
""",
    "export": """\
# Export
- Spine data: `export_spine_json` {"out_file": "out/hero.json", "stamp": "4.2.x"?, "binary": false,
  "atlas": {PackSettings} to pack images, "nonessential": true, "cleanup": false, "overwrite": true}.
  Versions: 3.8, 4.0 (default), 4.1, 4.2, 4.3; binary .skel is 4.0.
- Pictures and video: `export.media` {"settings": {"kind": "gif"|"webp"|"apng"|"mp4"|"avi"|"mov"|"png"|"jpeg"|
  "psd", "output": "out/walk.gif", "animations": "current"|"all"|"one", "animation": "walk", "fps": 30,
  "size_mode": "scale", "size": 100, "transparent": true}}; quick: `export.video`; frames: `export.frames`.
- Engines: `export.unity` {"settings": {"project": "C:/Unity/MyGame"}}; texture packer `atlas.pack_folder`,
  unpacker `atlas.unpack`. FX packages: `fx.generate`.
""",
    "fx": """\
# FX
`fx.list` lists 37+ presets (impacts, slashes, explosions, coins, hearts, level-ups, UI pings...) and user
templates. `fx.show` {"preset": "impact_basic"} lists its settings. `fx.insert` {"preset": "impact_basic",
"parent_bone": "hand", "animation": "attack", "start_time": 0.2, "settings": {"scale": 1.5}} adds it to the
skeleton; `fx.generate` writes a standalone Spine package.
""",
    "batch": """\
# Batches
anim2d_batch runs steps in order: {"steps": [{"command": "add_bone", "args": {...}}, ...], "atomic": true}.
Atomic (default): stops at the first error and rolls everything back; on success the batch is ONE undo step.
Example: a two-bone arm with IK
  [{"command": "add_bone", "args": {"parent": "root", "name": "upper", "x": 0, "y": 100, "length": 60}},
   {"command": "add_bone", "args": {"parent": "upper", "name": "lower", "x": 60, "length": 50}},
   {"command": "add_ik_with_target", "args": {"bones": ["upper", "lower"], "name": "arm_ik"}}]
""",
    "cli": """\
# Command line: anim2d-cli
anim2d-cli talks to the running Anim2D (or starts a hidden one when none is running).
  anim2d-cli status                         is Anim2D running, on which port
  anim2d-cli help [TOPIC|COMMAND]           this documentation
  anim2d-cli commands [--group G] [--json]  every command
  anim2d-cli run COMMAND key=value ...      run one (values are JSON: n=3, bones='["a","b"]', name=arm)
  anim2d-cli run COMMAND --args '{...}'     arguments as one JSON object
  anim2d-cli batch steps.json [--no-atomic] several steps, one undo step
  anim2d-cli view --out pose.png            render the pose (--animation, --time, --size)
  anim2d-cli mcp                            a stdio MCP server, for clients that start one
  anim2d-cli serve [--port N]               a headless automation server (no window)
  anim2d-cli config [CLIENT]                setup snippets for Claude, Codex, Cursor, VS Code, Gemini...
  anim2d-cli skill                          a SKILL.md for agents that use skills
Add --json for machine-readable output. Exit code is 0 on success, 1 when a command fails.
In the Windows install the program is anim2d-cli.exe next to Anim2D.exe; on macOS
/Applications/Anim2D.app/Contents/MacOS/Anim2D --cli ...
""",
    "connect": f"""\
# Connecting an assistant
Anim2D runs an MCP server while it is open (Settings > AI & Automation; on by default, port {DEFAULT_PORT},
127.0.0.1 only). Settings > AI & Automation shows ready-to-copy setup for each assistant.
- Streamable HTTP (Claude Code, Codex, Cursor, VS Code, Gemini CLI, Windsurf...): http://127.0.0.1:{DEFAULT_PORT}/mcp
    claude mcp add --transport http anim2d http://127.0.0.1:{DEFAULT_PORT}/mcp
- stdio (Claude Desktop and clients that start a program): command `anim2d-cli`, args ["mcp"]. It connects to
  the open Anim2D, or works headless when Anim2D isn't running.
- Plain HTTP: GET / (status), GET /llms.txt (this documentation).
""",
}


def command_doc(cmd: Command) -> str:
    lines = [f"# {cmd.name}", "", f"    {cmd.signature()}", ""]
    if cmd.doc:
        lines += [cmd.doc, ""]
    props = cmd.input_schema()["properties"]
    if props:
        lines.append("Arguments:")
        for p in cmd.params:
            s = props[p.name]
            desc = s.get("description", "")
            req = "required" if p.required else f"default {json.dumps(s['default'])}" if "default" in s else "optional"
            lines.append(f"- {p.name} ({_type_word(s)}, {req})" + (f": {desc}" if desc else ""))
    if cmd.extra:
        lines.append(f"- ...more named values: {cmd.extra_doc}")
    notes = []
    if not cmd.mutates:
        notes.append("reads only")
    if cmd.gui_only:
        notes.append("needs the editor window")
    if notes:
        lines += ["", f"({', '.join(notes)})"]
    lines += ["", "Run: anim2d_run {\"command\": \"%s\", \"args\": {...}}" % cmd.name]
    return "\n".join(lines)


def _type_word(s: dict[str, Any]) -> str:
    t = s.get("type")
    if isinstance(t, list):
        return " or ".join(t)
    if t:
        return t
    if "anyOf" in s:
        return " or ".join(_type_word(a) for a in s["anyOf"])
    if "enum" in s:
        return "one of " + ", ".join(map(str, s["enum"]))
    return "any"


def group_doc(reg: Registry, group: str) -> str:
    cmds = reg.groups().get(group, [])
    lines = [f"# {group} ({len(cmds)} commands)", ""]
    for c in cmds:
        lines.append(f"- {c.signature()}" + (f"  — {c.summary}" if c.summary else ""))
    return "\n".join(lines)


def index(reg: Registry) -> str:
    lines = ["## Commands by group (anim2d_help topic=<group> for signatures)"]
    for group, cmds in reg.groups().items():
        lines.append(f"- **{group}**: " + ", ".join(c.name for c in cmds))
    return "\n".join(lines)


def help_text(reg: Registry, topic: str = "") -> str:
    topic = (topic or "").strip()
    if not topic or topic.lower() in ("overview", "start", "index"):
        return OVERVIEW + "\n" + index(reg)
    if topic in reg.commands:
        return command_doc(reg.commands[topic])
    key = topic.lower()
    if key in TOPICS:
        return TOPICS[key]
    groups = reg.groups()
    if key in groups:
        return group_doc(reg, key)
    found = reg.search(topic)
    if found:
        return f"# Commands matching '{topic}'\n\n" + "\n".join(
            f"- {c.signature()}" + (f"  — {c.summary}" if c.summary else "") for c in found[:60])
    try:
        reg.get(topic)
    except CommandError as exc:
        return f"Nothing about '{topic}'. {exc}"
    return ""


def llms_txt(reg: Registry) -> str:
    """GET /llms.txt: everything an assistant needs in one fetch."""
    parts = [OVERVIEW, TOPICS["connect"], TOPICS["concepts"], TOPICS["keys"], TOPICS["batch"], index(reg)]
    return "\n\n".join(parts)


def catalog(reg: Registry) -> list[dict[str, Any]]:
    return [c.describe() for c in sorted(reg.commands.values(), key=lambda c: c.name)]


SKILL = """\
---
name: anim2d
description: Drive the Anim2D 2D skeletal animation editor (rigging, meshes, weights, animation, FX, export) through its anim2d MCP tools or the anim2d-cli command.
---

# Anim2D

Use the `anim2d` MCP tools when they are connected, else the `anim2d-cli` command (same commands).

1. `anim2d_help` (or `anim2d-cli help`) for the overview, `anim2d_help topic=<command|group|words>` for details.
2. `anim2d_inspect` / `project.info` before changing anything.
3. Change with `anim2d_run` / `anim2d-cli run <command> key=value ...`; several related steps with
   `anim2d_batch` (atomic, one undo step).
4. Check with `anim2d_view` / `anim2d-cli view --out pose.png` and `validate`.
5. `project.save`, then export (`export_spine_json`, `export.media`, `export.unity`).

Coordinates are y-up, degrees counter-clockwise, seconds. Images are named relative to the images folder
without extension. Every change can be undone (`undo`).
"""


def register_help(reg: Registry) -> None:
    apply_notes(reg)

    @reg.command("help", "help", mutates=False, descriptions={
        "topic": "A command (add_bone), a group (mesh), a topic (concepts, rigging, animating, keys, meshes, export, "
                 "fx, batch, cli, connect) or words to search. Empty: the overview."})
    def help_command(session, topic: str = ""):
        """Documentation: the overview, a topic, a group's commands or one command in full."""
        return help_text(session.registry, topic)

    @reg.command("commands", "help", mutates=False)
    def commands(session, group: str = "", detail: bool = False):
        """Every command (name, group, signature, summary); detail adds argument schemas."""
        out = []
        for c in sorted(session.registry.commands.values(), key=lambda c: (c.group, c.name)):
            if group and c.group != group:
                continue
            out.append(c.describe() if detail else {"name": c.name, "group": c.group, "signature": c.signature(),
                                                     "summary": c.summary})
        return out


# One-line meanings for editor methods that carry no docstring of their own (help, tool schemas).
NOTES: dict[str, str] = {
    "add_animation": "Add an empty animation; returns its name (a unique default when none is given).",
    "add_attachment": "Add a region attachment showing an image (name relative to the images folder, no extension) "
                      "to a slot; set_visible makes the slot show it.",
    "add_bone": "Add a bone under parent at local x, y with rotation (degrees) and length; returns its name.",
    "add_bounding_box": "Add a bounding-box polygon attachment (points in the slot bone's space) to a slot.",
    "add_clipping": "Add a clipping polygon to a slot; it clips the slots after it up to `end` (default: all).",
    "add_event": "Define an event (then key it with key_event). Defaults: int, float, string, audio, volume, balance.",
    "add_ik": "Add an IK constraint: bones (1 or 2, parent first) reach for the target bone.",
    "add_point": "Add a point attachment (a position and rotation, for spawning things) to a slot.",
    "add_skin": "Add an empty skin; returns its name.",
    "add_slot": "Add a slot on a bone, optionally showing an image (it becomes a region attachment); returns its name.",
    "add_transform": "Add a transform constraint: bones copy the target's transform. Fields: local, relative, "
                     "rotation, x, y, scaleX, scaleY, shearY offsets and mixRotate, mixX, mixY, mixScaleX, "
                     "mixScaleY, mixShearY (0..1).",
    "all_attachment_names": "Every attachment name the slot has in any skin.",
    "animation": "An animation's raw timelines (Spine 4.0 JSON layout).",
    "animation_duration": "An animation's length in seconds (its last key).",
    "animation_names": "Every animation's name.",
    "bone": "A bone's setup values (name, parent, x, y, rotation, scaleX/Y, shearX/Y, length, ...).",
    "bone_world_setup": "Every bone's world transform in the setup pose: (a, b, c, d, x, y) with x' = a*x + c*y + x.",
    "children": "Names of a bone's direct children.",
    "constraint_kind": "Which kind a constraint is: ik, transform, path or physics.",
    "delete_animation": "Delete an animation.",
    "delete_attachment": "Delete an attachment from a slot (in the skin being edited).",
    "delete_bone": "Delete a bone with its children, their slots and keys.",
    "delete_constraint": "Delete a transform or path constraint (delete_ik for IK, physics.delete_physics for physics).",
    "delete_event_key": "Delete an animation's event key by its index (event_keys lists them).",
    "delete_ik": "Delete an IK constraint.",
    "delete_keys": "Delete keys (KeyRefs); returns how many were deleted.",
    "delete_skin": "Delete a skin (not 'default').",
    "delete_slot": "Delete a slot and its attachments and keys.",
    "descendants": "Names of every bone below a bone.",
    "duplicate_animation": "Copy an animation; returns the copy's name.",
    "duplicate_skin": "Copy a skin under a new name.",
    "event_keys": "An animation's event keys in time order (time, name, values).",
    "event_names": "Every defined event's name.",
    "has_bone": "Whether a bone exists.",
    "has_slot": "Whether a slot exists.",
    "ik": "An IK constraint's settings.",
    "image_file": "The file an image name resolves to in the images folder (null when missing).",
    "inherit_flags": "Whether a bone inherits rotation, scale and reflection from its parent.",
    "insert_polygon_vertex": "Insert a vertex into a bounding box or clipping polygon after index `after`.",
    "key_at": "The raw key a KeyRef names (null when there is none).",
    "key_event": "Key an event in an animation at a time.",
    "path_constraint": "A path constraint's settings.",
    "redo": "Redo the last undone change; false when there is nothing to redo.",
    "redo_label": "What redo would redo.",
    "remove_path_points": "Remove points (indices) from a path attachment.",
    "remove_polygon_vertices": "Remove vertices (indices) from a bounding box or clipping polygon.",
    "rename_animation": "Rename an animation.", "rename_attachment": "Rename an attachment (keys follow).",
    "rename_bone": "Rename a bone (slots, constraints, weights and keys follow).",
    "rename_constraint": "Rename a transform, path or physics constraint.", "rename_event": "Rename an event.",
    "rename_ik": "Rename an IK constraint.", "rename_skeleton": "Rename one of the project's skeletons.",
    "rename_skin": "Rename a skin.", "rename_slot": "Rename a slot (keys and constraints follow).",
    "set_attachment": "Change a region attachment: x, y, rotation, scaleX, scaleY, width, height, path (image), "
                      "color ('rrggbbaa').",
    "set_bone": "Change a bone's setup values: x, y, rotation, scaleX, scaleY, shearX, shearY, length, color, "
                "transform (inherit mode), skin (skin-only bone).",
    "set_bone_key": "Key a bone in an animation. rotate takes value (degrees, added to the setup rotation); "
                    "translate/shear take x, y (offsets); scale takes x, y (multipliers); translatex/translatey/"
                    "scalex/scaley/shearx/sheary take value. Replaces a key at the same time.",
    "set_ik": "Change an IK constraint: mix (0..1), softness, bendPositive, compress, stretch, uniform, target.",
    "set_path": "Change a path constraint: positionMode, spacingMode, rotateMode, rotation, position, spacing, "
                "mixRotate, mixX, mixY, bones, target.",
    "set_path_options": "Change a path attachment: closed, constantSpeed, color.",
    "set_slot": "Change a slot: attachment (name or null), color ('rrggbbaa'), dark (tint black), blend "
                "(normal, additive, multiply, screen), bone.",
    "set_slot_key": "Key a slot. timeline rgba/rgb/alpha/rgba2/rgb2 takes a colour value ('ff0000ff'); "
                    "attachment takes an attachment name or null (hide).",
    "set_transform": "Change a transform constraint's offsets and mixes (see add_transform), bones or target.",
    "skin_data": "A skin's raw data.", "skin_names": "Every skin's name.", "slot": "A slot's setup data.",
    "slots_of_bone": "Names of the slots on a bone.",
    "tangents_broken": "Whether a key channel's in and out tangents are broken (move separately).",
    "transform_constraint": "A transform constraint's settings.",
    "undo": "Undo the last change (the user's or an assistant's); false when there is nothing to undo.",
    "undo_label": "What undo would undo.", "used_images": "Images that attachments use.",
    "validate": "Problems that would stop an export (errors) or that look wrong (warnings).",
    "mesh.retriangulate": "Rebuild a mesh's triangles from its vertices.",
    "mesh.unbind": "Remove a mesh's weights: it follows only its slot's bone again.",
    "mesh.vertex_weights": "One vertex's weights: {bone: weight}.",
    "physics.set_physics": "Change a physics constraint: inertia, strength, damping, mass, wind, gravity, mix, limit.",
    "physics.delete_physics": "Delete a physics constraint.",
    "physics.constraints": "Every physics constraint with its settings.",
    "physics.constraint": "One physics constraint's settings.",
    "anim.paste_curve": "Apply a curve copied with anim.copy_curve to keys.",
}


def apply_notes(reg: Registry) -> None:
    for name, note in NOTES.items():
        cmd = reg.commands.get(name)
        if cmd is not None and not cmd.doc:
            cmd.doc = note
