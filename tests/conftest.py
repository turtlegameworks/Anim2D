from __future__ import annotations

import json
import os
import sys
import shutil
from pathlib import Path

import pytest

from anim2d.models.settings import validate_settings
from anim2d.presets.library import PresetLibrary

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(autouse=True)
def isolated_user_library(tmp_path, monkeypatch):
    """Keep tests away from the real Documents (templates, projects, FX output), AppData and ~/Library
    (updates, logs) and the home folder."""
    path = tmp_path / "user_templates"
    monkeypatch.setenv("ANIM2D_USER_LIBRARY", str(path))
    monkeypatch.setenv("ANIM2D_AUTOMATION", "0")  # editor windows don't start the MCP server in tests
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "LocalAppData"))
    monkeypatch.delenv("XDG_DATA_HOME", raising=False)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path / "home"))
    from anim2d import paths
    monkeypatch.setattr(paths, "documents", lambda: tmp_path / "Documents")
    return path


@pytest.fixture(scope="session")
def library() -> PresetLibrary:
    lib = PresetLibrary.load(ROOT / "src" / "anim2d" / "preset_library")
    assert not lib.errors, lib.errors
    return lib


@pytest.fixture
def make_settings(library):
    def _make(preset_id: str, name: str = "fx_test_01", **values):
        settings, report = validate_settings(library.get(preset_id), name, values)
        assert settings is not None, report.errors
        return settings
    return _make


@pytest.fixture
def preset_dir(tmp_path, library):
    """A writable copy of impact_basic for malformed-preset tests."""
    target = tmp_path / "lib" / "impact_basic"
    shutil.copytree(library.get("impact_basic").directory, target)

    def _edit(**changes):
        path = target / "preset.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        data.update(changes)
        path.write_text(json.dumps(data), encoding="utf-8")
        return path
    return target, _edit


# --- Qt fixtures shared by the animation editor tests (dopesheet and graph editor) ----------------
@pytest.fixture(scope="module")
def qapp():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


@pytest.fixture
def panel(qapp):
    """A dopesheet/graph panel on a two-bone rig whose "wave" animation keys arm's rotate (0, 0.5,
    1 s) and translate (0.5 s)."""
    from anim2d.editor.document import Document
    from anim2d.editor.state import EditorState
    from anim2d.editor.timeline import TimelinePanel
    doc = Document()
    doc.add_bone("root", "arm", length=50)
    doc.add_bone("root", "leg", length=50)
    doc.add_animation("wave")
    for t, v in ((0, 0), (0.5, 60), (1.0, -20)):
        doc.set_bone_key("wave", "arm", "rotate", t, value=v)
    doc.set_bone_key("wave", "arm", "translate", 0.5, x=10, y=5)
    state = EditorState(doc)
    state.set_mode("animate")
    p = TimelinePanel(state)
    p.resize(900, 300)
    p.show()
    p.sheet.resize(900, 300)
    p.sheet.show()
    qapp.processEvents()
    return p


# On GitHub's Windows Server runners Qt crashes while the interpreter shuts down, after every test has
# finished, which turns a green run red. On CI, exit with pytest's own status before that teardown.
def pytest_sessionfinish(session, exitstatus):
    session.config.stash[_EXIT_STATUS] = int(exitstatus)


@pytest.hookimpl(trylast=True)
def pytest_unconfigure(config):
    if os.environ.get("CI") and _EXIT_STATUS in config.stash:
        sys.stdout.flush()
        sys.stderr.flush()
        os._exit(config.stash[_EXIT_STATUS])


_EXIT_STATUS = pytest.StashKey[int]()
