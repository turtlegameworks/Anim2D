"""The command registry: every action an assistant or script can take, described from its Python signature.

A command is a callable plus a JSON Schema of its arguments. Most come straight from the editor's own
code, so new editor features become commands without extra work:

* every public Document method (add_bone, set_bone_key, add_ik, export_spine_json, undo, ...): the
  core vocabulary, named as in the code;
* functions of the editor's tool modules that take the document first (mesh.auto_weights,
  retime.scale_time, physics.add_physics, ...), named <module>.<function>;
* a few written here for what has no single function (project.open, view.render, fx.insert, ...).

Arguments arrive as JSON and are converted by the parameter's annotation: paths, KeyRefs
({"group", "owner", "timeline", "time"}), tuples, sets and dataclasses (PackSettings, MediaExport,
UnitySettings) from objects. Results go back through to_json. `record` parameters are hidden: every
change is recorded, so it can be undone in the editor like any other edit.
"""

from __future__ import annotations

import base64
import dataclasses
import difflib
import inspect
import math
import types
import typing
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

HIDDEN_PARAMS = {"self", "cls", "record", "progress", "mapper"}
# Document members that are plumbing, not actions, or that project.* commands replace (load/save/import
# need the window to know about the new document; evaluator returns a live object).
DOC_EXCLUDED = {"checkpoint", "notify", "state_snapshot", "restore_snapshot", "evaluator", "load", "save",
                "save_copy", "import_spine_json", "import_spine_project", "unique_name", "listeners",
                "pack_atlas", "pack_atlases"}


class CommandError(Exception):
    """A problem with the call itself (unknown command, bad arguments): reported to the caller as is."""


@dataclass
class ImageResult:
    """A rendered picture: MCP sends it as image content, the CLI writes it to a file."""
    png: bytes
    width: int
    height: int
    meta: dict[str, Any] = field(default_factory=dict)

    def to_json(self) -> dict[str, Any]:
        return {"image": "png", "width": self.width, "height": self.height, "bytes": len(self.png), **self.meta}


@dataclass
class Param:
    name: str
    hint: Any  # the resolved annotation (or inspect.Parameter.empty)
    default: Any
    required: bool
    description: str = ""

    def schema(self) -> dict[str, Any]:
        s = schema_of(self.hint)
        if self.description:
            s["description"] = self.description
        if not self.required and self.default is not inspect.Parameter.empty and _jsonable(self.default):
            s["default"] = to_json(self.default)
        return s


@dataclass
class Command:
    name: str
    group: str
    func: Callable[..., Any]  # called as func(session, **arguments)
    params: list[Param]
    doc: str
    extra: str | None = None  # name of a **kwargs parameter: more fields may be passed
    extra_doc: str = ""
    mutates: bool = True
    gui_only: bool = False
    source: str = ""  # where it comes from, e.g. "Document.add_bone"

    @property
    def summary(self) -> str:
        return (self.doc.strip().splitlines() or [""])[0]

    def signature(self) -> str:
        parts = []
        for p in self.params:
            t = type_name(p.hint)
            parts.append(f"{p.name}: {t}" if p.required else f"{p.name}: {t} = {_short(p.default)}")
        if self.extra:
            parts.append(f"**{self.extra}")
        return f"{self.name}({', '.join(parts)})"

    def input_schema(self) -> dict[str, Any]:
        props = {p.name: p.schema() for p in self.params}
        schema: dict[str, Any] = {"type": "object", "properties": props,
                                  "required": [p.name for p in self.params if p.required]}
        schema["additionalProperties"] = self.extra is not None
        return schema

    def describe(self) -> dict[str, Any]:
        return {"name": self.name, "group": self.group, "signature": self.signature(), "doc": self.doc.strip(),
                "extra_fields": self.extra_doc or None if self.extra else None, "changes_document": self.mutates,
                "needs_editor_window": self.gui_only, "arguments": self.input_schema()}

    def bind(self, args: dict[str, Any] | None) -> dict[str, Any]:
        """JSON arguments -> Python keyword arguments, checked against the signature."""
        args = dict(args or {})
        known = {p.name: p for p in self.params}
        hidden = sorted(k for k in args if k in HIDDEN_PARAMS)
        if hidden:  # plumbing (record=False would skip the undo checkpoint), even where **fields takes extras
            raise CommandError(f"{self.name} has no argument {', '.join(repr(k) for k in hidden)}. "
                               f"Signature: {self.signature()}")
        unknown = [k for k in args if k not in known]
        if unknown and self.extra is None:
            hints = []
            for k in unknown:
                close = difflib.get_close_matches(k, known, n=1)
                hints.append(f"'{k}'" + (f" (did you mean '{close[0]}'?)" if close else ""))
            raise CommandError(f"{self.name} has no argument {', '.join(hints)}. Signature: {self.signature()}")
        missing = [p.name for p in self.params if p.required and p.name not in args]
        if missing:
            raise CommandError(f"{self.name} needs {', '.join(missing)}. Signature: {self.signature()}")
        out: dict[str, Any] = {}
        for k, v in args.items():
            p = known.get(k)
            try:
                out[k] = convert(v, p.hint if p else inspect.Parameter.empty)
            except (TypeError, ValueError, KeyError) as exc:
                raise CommandError(f"{self.name}: argument '{k}' should be {type_name(p.hint) if p else 'a value'}"
                                   f" ({exc})") from None
        return out


# --- types: schema, conversion, names -------------------------------------------------------------

def _is_keyref(t: Any) -> bool:
    return isinstance(t, type) and t.__name__ == "KeyRef" and dataclasses.is_dataclass(t)


def _args(t: Any) -> tuple:
    return typing.get_args(t)


def _origin(t: Any) -> Any:
    return typing.get_origin(t)


def _is_union(t: Any) -> bool:
    return _origin(t) in (typing.Union, types.UnionType)


KEYREF_SCHEMA = {
    "type": "object",
    "description": "A key: {group: bones|slots|ik|transform|path|physics|deform|events|drawOrder, owner: bone, "
                   "slot or constraint name ('slot\\nattachment' for deform, '' for events/drawOrder), "
                   "timeline: rotate|translate|scale|shear|rgba|attachment|..., time: seconds}",
    "properties": {"group": {"type": "string"}, "owner": {"type": "string"}, "timeline": {"type": "string"},
                   "time": {"type": "number"}},
    "required": ["group", "owner", "timeline", "time"],
}


def schema_of(t: Any, depth: int = 0) -> dict[str, Any]:
    if t is inspect.Parameter.empty or t is Any or depth > 4:
        return {}
    if t is type(None):
        return {"type": "null"}
    if _is_union(t):
        arms = [a for a in _args(t) if a is not type(None)]
        nullable = len(arms) != len(_args(t))
        if len(arms) == 1:
            s = schema_of(arms[0], depth + 1)
            if nullable and s.get("type") and isinstance(s["type"], str):
                s = {**s, "type": [s["type"], "null"]}
            elif nullable and s:
                s = {"anyOf": [s, {"type": "null"}]}
            return s
        return {"anyOf": [schema_of(a, depth + 1) for a in arms] + ([{"type": "null"}] if nullable else [])}
    if t is bool:
        return {"type": "boolean"}
    if t is int:
        return {"type": "integer"}
    if t is float:
        return {"type": "number"}
    if t is str:
        return {"type": "string"}
    if isinstance(t, type) and issubclass(t, Path):
        return {"type": "string", "description": "a file or folder path (absolute, or relative to the project)"}
    if _is_keyref(t):
        return dict(KEYREF_SCHEMA)
    if isinstance(t, type) and dataclasses.is_dataclass(t):
        hints = _type_hints(t)
        props = {}
        for f in dataclasses.fields(t):
            s = schema_of(hints.get(f.name, inspect.Parameter.empty), depth + 1)
            if f.default is not dataclasses.MISSING and _jsonable(f.default):
                s["default"] = to_json(f.default)
            props[f.name] = s
        return {"type": "object", "properties": props, "description": f"{t.__name__} fields (all optional)"}
    origin = _origin(t)
    if origin in (list, set, frozenset) or t in (list, set):
        items = _args(t)
        return {"type": "array", **({"items": schema_of(items[0], depth + 1)} if items else {})}
    if origin is tuple or t is tuple:
        items = _args(t)
        if items and items[-1] is not Ellipsis:
            return {"type": "array", "prefixItems": [schema_of(a, depth + 1) for a in items],
                    "minItems": len(items), "maxItems": len(items)}
        return {"type": "array", **({"items": schema_of(items[0], depth + 1)} if items else {})}
    if origin is dict or t is dict:
        items = _args(t)
        if items and items[0] is not str and items[0] is not Any:
            return {"type": "array", "description": "a list of [key, value] pairs",
                    "items": {"type": "array", "prefixItems": [schema_of(items[0], depth + 1),
                                                               schema_of(items[1], depth + 1)]}}
        return {"type": "object", **({"additionalProperties": schema_of(items[1], depth + 1)} if items else {})}
    if origin is typing.Literal:
        return {"enum": list(_args(t))}
    return {}


def convert(v: Any, t: Any) -> Any:
    """A JSON value -> the Python value the annotation t asks for."""
    if t is inspect.Parameter.empty or t is Any or v is None:
        return v
    if _is_union(t):
        arms = [a for a in _args(t) if a is not type(None)]
        errors = []
        for arm in arms:
            try:
                return convert(v, arm)
            except (TypeError, ValueError, KeyError) as exc:
                errors.append(str(exc))
        raise ValueError("; ".join(errors))
    if t is bool:
        if isinstance(v, str) and v.lower() in ("true", "false", "1", "0", "yes", "no", "on", "off"):
            return v.lower() in ("true", "1", "yes", "on")
        if not isinstance(v, (bool, int)):
            raise TypeError(f"expected true or false, got {v!r}")
        return bool(v)
    if t is int:
        if isinstance(v, bool) or not isinstance(v, (int, float, str)):
            raise TypeError(f"expected a whole number, got {v!r}")
        f = float(v)
        if not f.is_integer():
            raise ValueError(f"expected a whole number, got {v!r}")
        return int(f)
    if t is float:
        if isinstance(v, bool) or not isinstance(v, (int, float, str)):
            raise TypeError(f"expected a number, got {v!r}")
        return float(v)
    if t is str:
        if not isinstance(v, str):
            raise TypeError(f"expected text, got {v!r}")
        return v
    if isinstance(t, type) and issubclass(t, Path):
        if not isinstance(v, str):
            raise TypeError(f"expected a path, got {v!r}")
        return Path(v).expanduser()
    if _is_keyref(t):
        if isinstance(v, (list, tuple)) and len(v) == 4:
            v = dict(zip(("group", "owner", "timeline", "time"), v))
        if not isinstance(v, dict):
            raise TypeError(f"expected a key {{group, owner, timeline, time}}, got {v!r}")
        return t(group=str(v["group"]), owner=str(v.get("owner", "")), timeline=str(v["timeline"]),
                 time=float(v["time"]))
    if isinstance(t, type) and dataclasses.is_dataclass(t):
        if dataclasses.is_dataclass(v):
            return v
        if not isinstance(v, dict):
            raise TypeError(f"expected an object of {t.__name__} fields, got {v!r}")
        hints = _type_hints(t)
        names = {f.name for f in dataclasses.fields(t)}
        bad = [k for k in v if k not in names]
        if bad:
            raise KeyError(f"{t.__name__} has no field {', '.join(bad)}; fields: {', '.join(sorted(names))}")
        return t(**{k: convert(x, hints.get(k, inspect.Parameter.empty)) for k, x in v.items()})
    origin = _origin(t)
    if origin in (list, set, frozenset) or t in (list, set):
        if not isinstance(v, (list, tuple)):
            raise TypeError(f"expected a list, got {v!r}")
        items = _args(t)
        out = [convert(x, items[0]) if items else x for x in v]
        return set(out) if origin in (set, frozenset) or t is set else out
    if origin is tuple or t is tuple:
        if not isinstance(v, (list, tuple)):
            raise TypeError(f"expected a list, got {v!r}")
        items = _args(t)
        if items and items[-1] is not Ellipsis:
            if len(items) != len(v):
                raise ValueError(f"expected {len(items)} items, got {len(v)}")
            return tuple(convert(x, a) for x, a in zip(v, items))
        return tuple(convert(x, items[0]) if items else x for x in v)
    if origin is dict or t is dict:
        items = _args(t)
        if items and items[0] is not str and items[0] is not Any:
            pairs = v.items() if isinstance(v, dict) else v
            if not isinstance(pairs, (list, tuple)) and not isinstance(v, dict):
                raise TypeError(f"expected a list of [key, value] pairs, got {v!r}")
            out = {}
            for pair in pairs:
                if not isinstance(pair, (list, tuple)) or len(pair) != 2:
                    raise TypeError(f"expected [key, value], got {pair!r}")
                key = pair[0]
                if items[0] is int and isinstance(key, str):
                    key = int(key)
                out[convert(key, items[0])] = convert(pair[1], items[1])
            return out
        if not isinstance(v, dict):
            raise TypeError(f"expected an object, got {v!r}")
        return {k: convert(x, items[1]) if items else x for k, x in v.items()}
    return v


def type_name(t: Any) -> str:
    if t is inspect.Parameter.empty or t is Any:
        return "any"
    if t is type(None):
        return "null"
    if _is_union(t):
        return " | ".join(type_name(a) for a in _args(t))
    if isinstance(t, type) and issubclass(t, Path):
        return "path"
    if isinstance(t, type) and t in (int, float, str, bool):
        return {"int": "int", "float": "number", "str": "str", "bool": "bool"}[t.__name__]
    origin = _origin(t)
    if origin is not None:
        name = getattr(origin, "__name__", str(origin))
        return f"{name}[{', '.join('...' if a is Ellipsis else type_name(a) for a in _args(t))}]"
    return getattr(t, "__name__", str(t))


def _type_hints(obj: Any) -> dict[str, Any]:
    try:
        return typing.get_type_hints(obj)
    except Exception:  # an annotation that can't be resolved: schema without it
        hints = {}
        for name, raw in getattr(obj, "__annotations__", {}).items():
            try:
                hints[name] = typing.get_type_hints(types.SimpleNamespace(__annotations__={name: raw}),
                                                    vars(inspect.getmodule(obj)))[name]
            except Exception:
                hints[name] = inspect.Parameter.empty
        return hints


def _jsonable(v: Any) -> bool:
    return v is None or isinstance(v, (bool, int, float, str)) or (isinstance(v, (list, tuple)) and len(v) < 16)


def _short(v: Any) -> str:
    if v is inspect.Parameter.empty:
        return "?"
    text = repr(v)
    return text if len(text) < 40 else text[:37] + "..."


def to_json(x: Any, depth: int = 0) -> Any:
    """Any result -> JSON-friendly data."""
    if depth > 60:
        return repr(x)
    if x is None or isinstance(x, (bool, int, str)):
        return x
    if isinstance(x, float):
        return None if math.isnan(x) or math.isinf(x) else round(x, 6)
    if isinstance(x, Path):
        return str(x)
    if isinstance(x, ImageResult):
        return x.to_json()
    if isinstance(x, bytes):
        return {"base64": base64.b64encode(x).decode("ascii")}
    if dataclasses.is_dataclass(x) and not isinstance(x, type):
        if type(x).__name__ == "KeyRef":
            return {"group": x.group, "owner": x.owner, "timeline": x.timeline, "time": to_json(x.time)}
        return {f.name: to_json(getattr(x, f.name), depth + 1) for f in dataclasses.fields(x)}
    if isinstance(x, dict):
        if all(isinstance(k, str) for k in x):
            return {k: to_json(v, depth + 1) for k, v in x.items()}
        return [[to_json(k, depth + 1), to_json(v, depth + 1)] for k, v in x.items()]
    if isinstance(x, (set, frozenset)):
        items = [to_json(v, depth + 1) for v in x]
        try:
            return sorted(items)
        except TypeError:
            return items
    if isinstance(x, (list, tuple)):
        return [to_json(v, depth + 1) for v in x]
    if hasattr(x, "width") and hasattr(x, "height") and callable(getattr(x, "width")):  # QImage, QRectF
        return {"type": type(x).__name__, "width": x.width(), "height": x.height()}
    if hasattr(x, "size") and hasattr(x, "mode"):  # PIL image
        return {"type": "image", "size": list(x.size), "mode": x.mode}
    return repr(x)


# --- building commands from functions -------------------------------------------------------------

def _doc_of(func: Callable) -> str:
    return inspect.cleandoc(func.__doc__ or "").strip()


def params_of(func: Callable, skip_first: int = 0, descriptions: dict[str, str] | None = None
              ) -> tuple[list[Param], str | None]:
    sig = inspect.signature(func)
    hints = _type_hints(func)
    params: list[Param] = []
    extra = None
    for i, (name, p) in enumerate(sig.parameters.items()):
        if i < skip_first or name in HIDDEN_PARAMS:
            continue
        if p.kind is inspect.Parameter.VAR_KEYWORD:
            extra = name
            continue
        if p.kind is inspect.Parameter.VAR_POSITIONAL:
            continue
        params.append(Param(name, hints.get(name, inspect.Parameter.empty), p.default,
                            p.default is inspect.Parameter.empty, (descriptions or {}).get(name, "")))
    return params, extra


READ_PREFIXES = ("has_", "is_", "can_", "all_", "bone_world", "inherit_flags", "key_", "skin_", "timeline_",
                 "event_keys", "event_names", "draw_order_at", "used_images", "missing_images", "image_",
                 "animation_", "skeleton_", "history", "children", "descendants", "slots_of_bone", "validate",
                 "export_data", "undo_label", "redo_label", "tangents_broken", "constraint_kind", "starting_skin",
                 "transform_constraint", "path_constraint", "attachments", "animation", "bone", "slot", "ik",
                 "copy_keys", "constraints", "constraint", "vertex_", "bound_bones", "total_vertices",
                 "outline_vertices", "bones_", "find_", "path_points", "constrained_bones", "copy_curve",
                 "frame_order", "event_times", "detect_runtime", "is_unity", "target_folder")
WRITERS = {"key_event"}  # named like a reader, but they change the skeleton


def _reads(name: str) -> bool:
    return name not in WRITERS and name.startswith(READ_PREFIXES)


GROUP_WORDS = [  # first match names the group of a Document method
    ("skeleton", "skeletons"), ("event", "events"), ("ik", "constraints"), ("transform", "constraints"),
    ("constraint", "constraints"), ("path", "constraints"), ("skin", "skins"), ("attachment", "slots"),
    ("slot", "slots"), ("bone", "bones"), ("inherit", "bones"), ("key", "keys"), ("curve", "keys"),
    ("tangent", "keys"), ("timeline", "keys"), ("draw_order", "keys"), ("animation", "animations"),
    ("bounding", "shapes"), ("clipping", "shapes"), ("point", "shapes"), ("polygon", "shapes"),
    ("shape", "shapes"), ("undo", "history"), ("redo", "history"), ("history", "history"),
    ("image", "images"), ("export", "export"), ("merge", "export"), ("validate", "project"),
]


def _doc_group(name: str) -> str:
    for word, group in GROUP_WORDS:
        if word in name:
            return group
    return "document"


class Registry:
    def __init__(self) -> None:
        self.commands: dict[str, Command] = {}

    def add(self, cmd: Command) -> Command:
        self.commands[cmd.name] = cmd
        return cmd

    def get(self, name: str) -> Command:
        cmd = self.commands.get(name)
        if cmd is None:
            close = difflib.get_close_matches(name, self.commands, n=3, cutoff=0.5)
            tail = f" Did you mean {', '.join(close)}?" if close else ""
            raise CommandError(f"Unknown command '{name}'.{tail} anim2d_help lists every command "
                               "(or `anim2d-cli commands`).")
        return cmd

    def groups(self) -> dict[str, list[Command]]:
        out: dict[str, list[Command]] = {}
        for cmd in sorted(self.commands.values(), key=lambda c: (c.group, c.name)):
            out.setdefault(cmd.group, []).append(cmd)
        return out

    def search(self, text: str) -> list[Command]:
        words = text.lower().split()
        hits = [c for c in self.commands.values() if all(w in f"{c.name} {c.group} {c.doc}".lower() for w in words)]
        # names and groups that match first, then the ones that only mention it
        return sorted(hits, key=lambda c: (not all(w in f"{c.name} {c.group}" for w in words), c.name))

    # builders

    def document_method(self, name: str, func: Callable) -> Command:
        params, extra = params_of(func, skip_first=1)

        def call(session, _name=name, **kwargs):
            return getattr(session.doc, _name)(**kwargs)
        return self.add(Command(name, _doc_group(name), call, params, _doc_of(func), extra,
                                _extra_doc(func, extra), mutates=not _reads(name), source=f"Document.{name}"))

    def module_function(self, prefix: str, func: Callable, group: str | None = None, name: str | None = None,
                        mutates: bool | None = None, descriptions: dict[str, str] | None = None) -> Command:
        params, extra = params_of(func, skip_first=1, descriptions=descriptions)
        cmd_name = f"{prefix}.{name or func.__name__}"

        def call(session, _func=func, **kwargs):
            return _func(session.doc, **kwargs)
        return self.add(Command(cmd_name, group or prefix, call, params, _doc_of(func), extra,
                                _extra_doc(func, extra),
                                mutates=(not _reads(func.__name__)) if mutates is None else mutates,
                                source=f"{func.__module__}.{func.__name__}"))

    def command(self, name: str, group: str, *, mutates: bool = True, gui_only: bool = False,
                descriptions: dict[str, str] | None = None):
        """Decorator for a command written here: func(session, **arguments)."""
        def wrap(func: Callable) -> Callable:
            params, extra = params_of(func, skip_first=1, descriptions=descriptions)
            self.add(Command(name, group, func, params, _doc_of(func), extra, _extra_doc(func, extra),
                             mutates=mutates, gui_only=gui_only, source="automation"))
            return func
        return wrap


def _extra_doc(func: Callable, extra: str | None) -> str:
    if not extra:
        return ""
    return {"fields": "Fields to set (the names used in the skeleton data, e.g. x, y, rotation, length, color).",
            "values": "Channel values of the key, e.g. value=45 for rotate, x=10, y=5 for translate.",
            "mixes": "Mix values, e.g. mixRotate=1, mixX=0.5.", "flags": "Inherit flags: rotation, scale, "
            "reflection (true/false).", "defaults": "Event defaults: int, float, string, audio, volume, balance.",
            "options": "IK options: bend_positive, mix, softness, compress, stretch, uniform.",
            "lists": "Skin member lists: bones, ik, transform, path, physics (names)."}.get(
                extra, f"More named values ({extra}).")
