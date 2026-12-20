"""What commands act on, and running them.

A Session wraps an EditorState: the open editor window's (the GUI app) or one of its own (headless:
anim2d-cli serve, tests). Commands get the session and reach the document through it, so an
assistant's edits show in the window at once and land in its undo history like the user's own.

run() and batch() are called on the thread that owns the document (the Qt main thread in the app;
server.py hands calls over with an executor).
"""

from __future__ import annotations

import copy
import io
import json
import logging
import time
import traceback
from contextlib import redirect_stdout
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..editor.document import UNDO_LIMIT
from .registry import CommandError, ImageResult, Registry, to_json

log = logging.getLogger(__name__)


@dataclass
class Outcome:
    """One command's result: ok with a value, or an error message (and a hint)."""
    command: str
    ok: bool
    value: Any = None
    error: str = ""
    images: list[ImageResult] = field(default_factory=list)
    seconds: float = 0.0
    rolled_back: bool | None = None  # a failed step of an atomic batch: whether the batch was undone

    def to_json(self) -> dict[str, Any]:
        out: dict[str, Any] = {"command": self.command, "ok": self.ok}
        if self.ok:
            out["result"] = to_json(self.value)
        else:
            out["error"] = self.error
        return out


class Session:
    def __init__(self, state=None, window=None, library=None, allow_scripts: bool = False):
        if state is None:
            from ..editor.state import EditorState
            state = window.state if window is not None else EditorState()
        self.state = state
        self.window = window
        self._library = library
        self.allow_scripts = allow_scripts
        from .catalog import build_registry
        self.registry: Registry = build_registry()

    # --- what commands use -----------------------------------------------------------------

    @property
    def doc(self):
        return self.state.doc

    @property
    def headless(self) -> bool:
        return self.window is None

    @property
    def library(self):
        if self.window is not None:
            return self.window.library
        if self._library is None:
            from ..presets.library import PresetLibrary, default_user_library_dir
            self._library = PresetLibrary.load(None, default_user_library_dir())
        return self._library

    def set_document(self, doc) -> None:
        if self.window is not None:
            self.window.set_document(doc)
        else:
            self.state.set_document(doc)

    def saved(self, path: Path) -> None:
        """After project.save: the window lists it in Recent Projects and updates its title."""
        if self.window is not None:
            self.window.add_recent(path)
            self.window._doc_changed()

    def base_dir(self) -> Path:
        """Relative paths in arguments are taken from the project's folder (else the images folder, else
        the current directory)."""
        if self.doc.path is not None:
            return Path(self.doc.path).parent
        if self.doc.images_dir is not None:
            return Path(self.doc.images_dir)
        return Path.cwd()

    def _absolute(self, value: Any) -> Any:
        if isinstance(value, Path):
            return value if value.is_absolute() else (self.base_dir() / value)
        if isinstance(value, list) and value and all(isinstance(v, Path) for v in value):
            return [self._absolute(v) for v in value]
        return value

    # --- running ---------------------------------------------------------------------------

    def run(self, name: str, args: dict[str, Any] | None = None) -> Outcome:
        """Run one command. If it fails part-way, the skeleton is put back as it was."""
        start = time.perf_counter()
        mark = None
        try:
            cmd = self.registry.get(name)
            if cmd.gui_only and self.window is None:
                raise CommandError(f"{name} needs the editor window; this is a headless session "
                                   "(start Anim2D and turn on its AI server, or use view.render).")
            if args is not None and not isinstance(args, dict):
                raise CommandError(f"{name}: arguments must be an object of named values")
            kwargs = {k: self._absolute(v) for k, v in cmd.bind(args).items()}
            if cmd.mutates:
                mark = _Mark(self.doc)
            value = cmd.func(self, **kwargs)
            if mark is not None:  # whatever the command changed is one undo step
                mark.record(self.doc, "Python script" if name == "script.python" else None)
        except Exception as exc:  # editor errors (EditorError, KeyError for missing names, ...) go back as text
            if mark is not None and mark.changed(self.doc):
                mark.restore(self.doc)
            message = str(exc) if isinstance(exc, CommandError) else _describe(exc)
            return Outcome(name, False, error=message, seconds=time.perf_counter() - start)
        images = [value] if isinstance(value, ImageResult) else []
        return Outcome(name, True, value, images=images, seconds=time.perf_counter() - start)

    def batch(self, steps: list[dict[str, Any]], atomic: bool = True, label: str = "") -> list[Outcome]:
        """Run steps in order. atomic: stop at the first failure and put the skeleton back as it was;
        on success the changes are one undo step (named label). Not atomic: run every step and keep
        what worked."""
        if not isinstance(steps, list) or not all(isinstance(s, dict) and isinstance(s.get("command"), str)
                                                  for s in steps):
            return [Outcome("batch", False, error="steps must be a list of {\"command\": name, \"args\": {...}}")]
        if atomic:
            final = [s["command"] for s in steps if s["command"] in NOT_UNDOABLE]
            if final:
                return [Outcome(final[0], False, error=(
                    f"{final[0]} writes files or replaces the project, which a rollback can't undo, so it can't "
                    "be part of an atomic batch. Run it on its own after the batch, or pass atomic=false."),
                    rolled_back=True)]
        doc = self.doc
        mark = _Mark(doc)
        out: list[Outcome] = []
        for step in steps:
            outcome = self.run(step["command"], step.get("args") or {})
            out.append(outcome)
            if not outcome.ok and atomic:
                outcome.rolled_back = mark.restore(self.doc)
                if outcome.rolled_back:
                    outcome.error += " (the batch was rolled back: nothing it did is kept)"
                else:
                    outcome.error += (" (the steps before it could not be rolled back because the open project "
                                      "was replaced; check it before running them again)")
                return out
        if atomic:
            mark.record(self.doc, label or f"Assistant: {len(steps)} steps")
        return out

    def run_python(self, code: str) -> dict[str, Any]:
        """Settings > AI & Automation > Allow Python scripts: run code with the session at hand."""
        if not self.allow_scripts:
            raise CommandError("Python scripts are off. Turn on Settings > AI & Automation > "
                               "'Allow Python scripts' in Anim2D to use this.")
        import anim2d
        namespace: dict[str, Any] = {"session": self, "doc": self.doc, "state": self.state, "window": self.window,
                                     "run": self._script_run, "anim2d": anim2d,
                                     "result": None}
        buffer = io.StringIO()
        with redirect_stdout(buffer):
            exec(compile(code, "<assistant>", "exec"), namespace)  # noqa: S102 - the user turned this on
        if self.doc.listeners:
            self.doc.notify()
        return {"stdout": buffer.getvalue()[-20000:], "result": to_json(namespace.get("result"))}

    def _script_run(self, command: str, /, **args: Any) -> Any:
        """run('add_bone', name='arm', ...) inside a script: the command's value, or RuntimeError."""
        return _unwrap(self.run(command, args))


def _unwrap(outcome: Outcome) -> Any:
    if not outcome.ok:
        raise RuntimeError(outcome.error)
    return outcome.value


def _describe(exc: Exception) -> str:
    from ..editor.document import EditorError
    if isinstance(exc, EditorError):
        return str(exc)
    if isinstance(exc, KeyError) and exc.args:
        return f"Not found: {exc.args[0]}"
    if isinstance(exc, (ValueError, TypeError, OSError)):
        return f"{type(exc).__name__}: {exc}"
    log.warning("automation command failed:\n%s", traceback.format_exc())
    return f"{type(exc).__name__}: {exc} (an unexpected error; details are in the Anim2D log)"


# Commands whose effects a rollback can't take back: they write files or replace the open project (and a
# script can do anything). Refused inside an atomic batch.
NOT_UNDOABLE = {"project.new", "project.open", "project.save", "project.save_copy", "export.media", "export.video",
                "export.frames", "export.unity", "export_spine_json", "atlas.pack_folder", "atlas.unpack",
                "fx.generate", "fx.insert", "import.import_psd", "import.resync_layers", "script.python"}


class _Mark:
    """The whole project as it was before a command or batch: to roll it back, or to make what it did one
    undo step. Keeps its own copy of the undo history, so the history's size limit doesn't matter."""

    def __init__(self, doc) -> None:
        self.doc = doc
        self.skeleton = doc.skeleton_name
        self.snapshot = doc.state_snapshot()
        self.undo = list(doc._undo)
        self.redo = list(doc._redo)
        self.dirty = doc.dirty
        self.images_dir = doc.images_dir
        self.path = doc.path
        self.settings = json.dumps(to_json(doc.project_settings))
        self.order = list(doc._skeleton_order)
        self.bindings = copy.deepcopy((doc.extra_bound_bones, doc.bind_poses))
        self.others = {name: (json.dumps(data), list(undo), list(redo))
                       for name, (data, undo, redo) in doc.other_skeletons.items()}

    def _others_now(self, doc) -> dict:
        return {name: (json.dumps(data), list(undo), list(redo)) for name, (data, undo, redo)
                in doc.other_skeletons.items()}

    def changed(self, doc) -> bool:
        return (doc is not self.doc or doc.skeleton_name != self.skeleton or doc._undo != self.undo
                or doc.images_dir != self.images_dir or doc.state_snapshot() != self.snapshot
                or self._others_now(doc) != self.others)

    def restore(self, doc) -> bool:
        """Put everything back; False when the open project was replaced meanwhile (that can't be undone)."""
        if doc is not self.doc:
            return False
        doc.skeleton_name = self.skeleton
        doc.restore_snapshot(self.snapshot)
        doc._undo[:] = self.undo
        doc._redo[:] = self.redo
        doc.other_skeletons = {name: (json.loads(data), list(undo), list(redo))
                               for name, (data, undo, redo) in self.others.items()}
        doc._skeleton_order[:] = self.order
        doc.extra_bound_bones, doc.bind_poses = copy.deepcopy(self.bindings)
        doc.project_settings = json.loads(self.settings)
        doc.images_dir = self.images_dir
        doc.path = self.path
        doc.dirty = self.dirty
        doc.revision += 1
        doc.notify()
        return True

    def record(self, doc, label: str | None = None) -> None:
        """Make the edits since the mark one undo step: steps recorded by the commands are folded into one
        (named label, else the last step's name) that goes back to the state at the mark, so edits made
        before a command's first checkpoint are undone too; a change made without recording one gets one."""
        if doc is not self.doc or doc.skeleton_name != self.skeleton:
            return  # switched skeletons: each keeps its own history
        before = {id(entry) for entry in self.undo}
        new = [entry for entry in doc._undo if id(entry) not in before]
        old = [entry for entry in doc._undo if id(entry) in before]
        if old != self.undo[len(self.undo) - len(old):] or (not new and old != self.undo):
            return  # undo / redo moved through the history: leave it as they left it
        if not new:
            if doc.state_snapshot() == self.snapshot:
                return  # nothing changed
            new = [(label or "Assistant edit", self.snapshot)]
            doc._redo.clear()
            doc.revision += 1
            doc.dirty = True
        elif len(new) == 1 and label is None and new[0][1] == self.snapshot:
            return
        doc._undo[:] = old[-(UNDO_LIMIT - 1):] + [(label or new[-1][0], self.snapshot)]
        doc.notify()  # the History panel shows the one step
