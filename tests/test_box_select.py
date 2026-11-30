"""Box (marquee) selection in the viewport: drag from empty space to select bones or mesh vertices."""

from __future__ import annotations

import os
import shutil
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")

from PySide6.QtCore import QPointF, QSettings, Qt  # noqa: E402
from PySide6.QtGui import QMouseEvent  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from anim2d.editor import mesh_ops  # noqa: E402
from anim2d.editor.document import Document  # noqa: E402
from anim2d.editor.main_window import EditorWindow  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
NONE = Qt.KeyboardModifier.NoModifier


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def _window(doc, folder: Path):
    doc.dirty = False
    w = EditorWindow(doc, settings_store=QSettings(str(folder / "editor.ini"), QSettings.Format.IniFormat))
    w.resize(1300, 900)
    w.show()
    w.viewport.frame_all()
    QApplication.processEvents()
    return w


@pytest.fixture
def win(qapp, tmp_path):
    doc = Document()
    doc.add_bone("root", "a", x=-150, y=0, length=60)
    doc.add_bone("root", "b", x=150, y=0, length=60)
    w = _window(doc, tmp_path)
    w.state.tool = "select"
    yield w
    w.doc.dirty = False
    w.close()


def drag(widget, a: QPointF, b: QPointF, mods=NONE):
    events = [(QMouseEvent.Type.MouseButtonPress, a, Qt.MouseButton.LeftButton)]
    events += [(QMouseEvent.Type.MouseMove, a + (b - a) * (i / 4), Qt.MouseButton.LeftButton) for i in range(1, 5)]
    events.append((QMouseEvent.Type.MouseButtonRelease, b, Qt.MouseButton.NoButton))
    for kind, pos, buttons in events:
        QApplication.sendEvent(widget, QMouseEvent(kind, pos, widget.mapToGlobal(pos), Qt.MouseButton.LeftButton,
                                                   buttons, mods))


def screen(win, x, y):
    return win.viewport.to_screen(x, y)


def test_box_selects_every_bone_inside(win):
    drag(win.viewport, screen(win, -220, 80), screen(win, 240, -80))
    assert set(win.state.selected_bones()) >= {"a", "b"}


def test_box_selects_only_what_it_touches(win):
    drag(win.viewport, screen(win, -200, 60), screen(win, -100, -60))
    assert win.state.selected_bones() == ["a"]


def test_shift_box_adds_to_the_selection(win):
    win.state.select("bone", "a")
    drag(win.viewport, screen(win, 100, 60), screen(win, 230, -60), Qt.KeyboardModifier.ShiftModifier)
    assert win.state.selected_bones() == ["a", "b"]


def test_box_over_nothing_clears_and_click_on_empty_clears(win):
    win.state.select("bone", "a")
    drag(win.viewport, screen(win, -40, 300), screen(win, 40, 250))
    assert win.state.selection.kind is None
    win.state.select("bone", "a")
    p = screen(win, 0, 300)
    drag(win.viewport, p, p + QPointF(1, 1))
    assert win.state.selection.kind is None


def test_ctrl_box_with_a_transform_tool_adds_bones(win):
    win.state.tool = "translate"
    win.state.select("bone", "a")
    drag(win.viewport, screen(win, 100, 60), screen(win, 230, -60), Qt.KeyboardModifier.ControlModifier)
    assert win.state.selected_bones() == ["a", "b"]
    assert win.doc.bone("a")["x"] == -150 and win.doc.bone("b")["x"] == 150  # nothing moved


@pytest.mark.parametrize("tool", ["translate", "rotate", "scale"])
def test_transform_tool_drag_on_empty_space_box_selects(win, tool):
    # like Maya: with Move / Rotate / Scale, a drag from empty space box-selects (the gizmo transforms)
    win.state.tool = tool
    win.state.select("bone", "b")
    drag(win.viewport, screen(win, -220, 80), screen(win, -100, -80))
    assert win.state.selected_bones() == ["a"]
    assert win.doc.bone("a")["x"] == -150 and win.doc.bone("b")["x"] == 150  # nothing moved


def test_transform_tool_click_on_empty_space_keeps_the_selection(win):
    win.state.tool = "translate"
    win.state.select("bone", "b")
    p = screen(win, 0, 300)
    drag(win.viewport, p, p + QPointF(1, 1))
    assert win.state.selected_bones() == ["b"]
    assert win.doc.bone("b")["x"] == 150


def test_translate_gizmo_still_moves(win):
    win.state.tool = "translate"
    win.state.select("bone", "b")
    win.viewport.repaint()  # draws the gizmo
    QApplication.processEvents()
    origin = screen(win, 150, 0)
    drag(win.viewport, origin, origin + QPointF(50, 0))  # the free-move box at the bone's origin
    assert win.doc.bone("b").get("x", 0) > 150
    assert win.state.selected_bones() == ["b"]


def test_box_selects_mesh_vertices(qapp, tmp_path):
    images = tmp_path / "images"
    images.mkdir()
    shutil.copy(ROOT / "src" / "anim2d" / "preset_library" / "impact_basic" / "images" / "ray.png", images / "arm.png")
    doc = Document(images_dir=images)
    doc.add_bone("root", "upper", length=100)
    doc.add_slot("upper", "arm", image="arm")
    doc.set_attachment("arm", "arm", x=100, scaleX=200 / 256, scaleY=1.5)
    mesh_ops.convert_to_mesh(doc, "arm", "arm", 4, 1)
    w = _window(doc, tmp_path)
    try:
        w.state.tool = "select"
        w.state.select("slot", "arm")
        verts = w.state.evaluator().mesh_world_vertices("arm", "arm", w.state.time)
        left = min(x for x, _ in verts)
        top, bottom = max(y for _, y in verts), min(y for _, y in verts)
        # A box around the left column only, started outside the image.
        drag(w.viewport, screen(w, left - 30, top + 30), screen(w, left + 10, bottom - 30))
        expected = {i for i, (x, _) in enumerate(verts) if x <= left + 10}
        assert expected and w.state.vertex_selection == expected
        assert w.state.selection.kind == "slot"  # the mesh stays selected
    finally:
        w.doc.dirty = False
        w.close()


def test_the_box_ends_where_the_mouse_is_released(win):
    """The last mouse move can stop short of the release point; the release point completes the box."""
    vp = win.viewport
    a, last, release = screen(win, 100, 60), screen(win, 140, -60), screen(win, 240, -60)
    events = [(QMouseEvent.Type.MouseButtonPress, a, Qt.MouseButton.LeftButton),
              (QMouseEvent.Type.MouseMove, last, Qt.MouseButton.LeftButton),
              (QMouseEvent.Type.MouseButtonRelease, release, Qt.MouseButton.NoButton)]
    for kind, pos, buttons in events:
        QApplication.sendEvent(vp, QMouseEvent(kind, pos, vp.mapToGlobal(pos), Qt.MouseButton.LeftButton,
                                               buttons, NONE))
    assert win.state.selected_bones() == ["b"]
