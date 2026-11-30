"""Graph editor, Maya-style: box select, move and scale keys, tangent types, break/unify, weighted."""

from __future__ import annotations

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")

from PySide6.QtCore import QPointF, Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402

from anim2d.editor.document import KeyRef  # noqa: E402
from anim2d.formats import curves as cv  # noqa: E402
from test_animation_ui import ROTATE, mouse, panel, qapp, show_graph  # noqa: E402,F401

MID = Qt.MouseButton.MiddleButton
LEFT = Qt.MouseButton.LeftButton
NONE = Qt.KeyboardModifier.NoModifier
SHIFT, CTRL = Qt.KeyboardModifier.ShiftModifier, Qt.KeyboardModifier.ControlModifier


def gdrag(widget, a: QPointF, b: QPointF, button=LEFT, modifiers=NONE, steps: int = 4):
    mouse(widget, "press", a, button, modifiers)
    for i in range(1, steps + 1):
        mouse(widget, "move", a + (b - a) * (i / steps), button, modifiers)
    mouse(widget, "release", b, button, modifiers)


def click(widget, pos: QPointF, modifiers=NONE):
    mouse(widget, "press", pos, LEFT, modifiers)
    mouse(widget, "release", pos, LEFT, modifiers)


def rot(t):
    return KeyRef("bones", "arm", "rotate", t)


@pytest.fixture
def g(panel, qapp):
    """The graph showing only the arm's rotate curve: keys (0, 0), (0.5, 60), (1.0, -20)."""
    show_graph(panel, qapp)
    graph = panel.graph
    panel.sheet.selected = set()
    panel.state.select("bone", "arm")
    graph.hidden = {(r, c) for r in graph.rows() if r.timeline == "translate" for c in (0, 1)}
    graph.fit()
    graph.repaint()
    qapp.processEvents()

    def at(t, v):
        return QPointF(panel.sheet.time_to_x(t), graph.value_to_y(v))

    def refresh():
        graph.repaint()
        qapp.processEvents()

    return graph, panel.sheet, panel.state.doc, at, refresh


def test_box_select_with_maya_modifiers(g):
    graph, sheet, doc, at, refresh = g
    top, bottom = 64, -24  # inside the fitted value range
    gdrag(graph, at(0.5, top) + QPointF(10, 0), at(0, bottom) - QPointF(5, 0))  # dragged leftwards
    assert set(graph.selected_channels()) == {(rot(0), 0), (rot(0.5), 0)}
    assert sheet.selected == {rot(0), rot(0.5)}
    # Shift+box toggles: the key at 0.5 goes, the one at 1.0 comes
    gdrag(graph, at(0.5, top) - QPointF(10, 0), at(1.0, bottom) + QPointF(10, 0), modifiers=SHIFT)
    assert set(graph.selected_channels()) == {(rot(0), 0), (rot(1.0), 0)}
    refresh()
    click(graph, at(0, 0), CTRL)  # Ctrl removes
    assert set(graph.selected_channels()) == {(rot(1.0), 0)}
    click(graph, at(0.5, 60), CTRL | SHIFT)  # Ctrl+Shift adds
    assert set(graph.selected_channels()) == {(rot(0.5), 0), (rot(1.0), 0)}
    click(graph, at(0.25, -25))  # a plain click in empty space clears
    assert not graph.selected_channels() and not sheet.selected


def test_one_channel_of_a_key_can_be_picked(panel, qapp):
    show_graph(panel, qapp)
    graph, sheet, doc = panel.graph, panel.sheet, panel.state.doc
    tr = KeyRef("bones", "arm", "translate", 0.5)
    sheet.selected = {tr}
    sheet.selection_changed.emit()
    graph.fit()
    graph.repaint()
    qapp.processEvents()
    assert set(graph.selected_channels()) == {(tr, 0), (tr, 1)}  # from the dopesheet: the whole key
    x = sheet.time_to_x(0.5)
    click(graph, QPointF(x, graph.value_to_y(10)))
    assert set(graph.selected_channels()) == {(tr, 0)}
    gdrag(graph, QPointF(x, graph.value_to_y(10)), QPointF(x, graph.value_to_y(9)))
    key = doc.timeline_keys("wave", tr)[0]
    assert key["x"] == pytest.approx(9, abs=0.2) and key["y"] == 5  # only x moved


def test_middle_drag_moves_and_shift_constrains(g):
    graph, sheet, doc, at, refresh = g
    graph.set_channel_selection({(rot(0.5), 0)})
    refresh()
    depth = len(doc._undo)
    gdrag(graph, at(0.3, 20), at(0.6, 30), MID)  # middle-drag works anywhere
    keys = doc.timeline_keys("wave", ROTATE)
    assert [k["time"] for k in keys] == [0, pytest.approx(0.8, abs=1e-4), 1.0]
    assert keys[1]["value"] == pytest.approx(70, abs=0.5)
    assert len(doc._undo) == depth + 1, "one undo step per drag"
    assert set(graph.selected_channels()) == {(rot(0.8), 0)}  # the selection follows the key
    refresh()
    gdrag(graph, at(0.3, 20), at(0.2, 23), MID, SHIFT)  # mostly sideways: time only
    keys = doc.timeline_keys("wave", ROTATE)
    assert keys[1]["time"] == pytest.approx(0.7, abs=1e-4) and keys[1]["value"] == pytest.approx(70, abs=0.5)
    doc.undo()
    doc.undo()
    assert [k["time"] for k in doc.timeline_keys("wave", ROTATE)] == [0, 0.5, 1.0]


def test_left_drag_on_a_key_moves_it(g):
    graph, sheet, doc, at, refresh = g
    gdrag(graph, at(0.5, 60), at(0.6, 40))
    keys = doc.timeline_keys("wave", ROTATE)
    assert keys[1]["time"] == pytest.approx(0.6, abs=1e-4) and keys[1]["value"] == pytest.approx(40, abs=0.5)


def test_scale_tool_scales_around_the_press_point(g, panel):
    graph, sheet, doc, at, refresh = g
    graph.setFocus()
    QTest.keyClick(graph, Qt.Key.Key_R)
    assert graph.tool == "scale" and panel.graph_panel.tool_buttons["scale"].isChecked()
    graph.set_channel_selection({(rot(0.5), 0), (rot(1.0), 0)})
    refresh()
    pivot = at(0.5, 0)
    gdrag(graph, pivot, pivot + QPointF(150, 0), MID, SHIFT)  # 150 px right doubles time; Shift: time only
    keys = doc.timeline_keys("wave", ROTATE)
    assert [k["time"] for k in keys] == [0, pytest.approx(0.5, abs=1e-3), pytest.approx(1.5, abs=1e-3)]
    assert [k["value"] for k in keys] == [0, 60, -20]
    refresh()
    pivot = at(1.0, 0)
    gdrag(graph, pivot, pivot - QPointF(0, 150), MID, SHIFT)  # up: values double around 0
    assert [k["value"] for k in doc.timeline_keys("wave", ROTATE)] == [0, pytest.approx(120, abs=1),
                                                                        pytest.approx(-40, abs=1)]
    QTest.keyClick(graph, Qt.Key.Key_W)
    assert graph.tool == "move"


def test_tangent_types(g):
    graph, sheet, doc, at, refresh = g
    graph.select_all()
    graph.set_tangents("flat")
    keys = doc.timeline_keys("wave", ROTATE)
    assert keys[0]["curve"][1] == pytest.approx(0) and keys[0]["curve"][3] == pytest.approx(60)
    assert keys[1]["curve"][1] == pytest.approx(60) and keys[1]["curve"][3] == pytest.approx(-20)
    graph.set_tangents("spline")  # key at 0.5: slope (-20 - 0) / 1 = -20 per second
    keys = doc.timeline_keys("wave", ROTATE)
    assert keys[1]["curve"][:2] == [pytest.approx(0.5 + 0.5 / 3, abs=1e-4), pytest.approx(60 - 20 * 0.5 / 3, abs=1e-3)]
    assert keys[0]["curve"][2:] == [pytest.approx(0.5 - 0.5 / 3, abs=1e-4), pytest.approx(60 + 20 * 0.5 / 3, abs=1e-3)]
    graph.set_tangents("auto")  # the key at 0.5 is a peak: flat
    keys = doc.timeline_keys("wave", ROTATE)
    assert keys[1]["curve"][1] == pytest.approx(60) and keys[0]["curve"][3] == pytest.approx(60)
    graph.set_tangents("linear")
    keys = doc.timeline_keys("wave", ROTATE)
    assert keys[0]["curve"] == [pytest.approx(v, abs=1e-3) for v in (0.5 / 3, 20, 1 / 3, 40)]
    graph.set_channel_selection({(rot(0), 0)})
    graph.set_tangents("stepped")
    assert doc.timeline_keys("wave", ROTATE)[0]["curve"] == "stepped"


def test_tangent_slopes_do_not_overshoot():
    times, values = [0, 1, 2], [0, 10, 11]
    s_auto = cv.tangent_slopes(times, values, 1, "auto")[0]
    s_plateau = cv.tangent_slopes(times, values, 1, "plateau")[0]
    assert 0 < s_auto <= 3 and 0 < s_plateau <= 3  # a handle at 1/3 of the segment stays below 11
    assert cv.tangent_slopes(times, values, 1, "spline") == (5.5, 5.5)
    assert cv.tangent_slopes(times, [0, 10, 10], 1, "clamped") == (0.0, 0.0)
    assert cv.tangent_slopes(times, values, 0, "auto") == (0.0, 0.0)
    assert cv.tangent_slopes(times, values, 2, "linear") == (1.0, 1.0)


def _slopes(doc):
    keys = doc.timeline_keys("wave", ROTATE)
    out = (keys[1]["curve"][1] - 60) / (keys[1]["curve"][0] - 0.5)
    inn = (60 - keys[0]["curve"][3]) / (0.5 - keys[0]["curve"][2])
    return inn, out


def test_unified_handles_turn_together_and_break(g):
    graph, sheet, doc, at, refresh = g
    graph.select_all()
    graph.set_tangents("flat")
    graph.set_channel_selection({(rot(0.5), 0)})
    refresh()
    h = doc.timeline_keys("wave", ROTATE)[1]["curve"]
    gdrag(graph, at(h[0], h[1]), at(h[0], 50))  # pull the out handle down
    slope_in, slope_out = _slopes(doc)
    assert slope_out == pytest.approx(-60, rel=0.05) and slope_in == pytest.approx(slope_out, rel=0.01)
    graph.set_broken(True)
    assert doc.tangents_broken("wave", rot(0.5), 0)
    refresh()
    before_in = list(doc.timeline_keys("wave", ROTATE)[0]["curve"])
    h = doc.timeline_keys("wave", ROTATE)[1]["curve"]
    gdrag(graph, at(h[0], h[1]), at(h[0], 70))
    assert doc.timeline_keys("wave", ROTATE)[0]["curve"] == before_in  # broken: the in handle stays
    exported, _ = doc.export_data()
    assert "a2dBroken" not in str(exported)
    graph.set_broken(False)  # unify lines the two handles up again
    slope_in, slope_out = _slopes(doc)
    assert slope_in == pytest.approx(slope_out, rel=1e-3) and not doc.tangents_broken("wave", rot(0.5), 0)


def test_unweighted_handle_keeps_its_length(g, panel):
    graph, sheet, doc, at, refresh = g
    graph.select_all()
    graph.set_tangents("flat")
    graph.set_weighted(False)
    assert not panel.graph_panel.weighted_button.isChecked()
    graph.set_channel_selection({(rot(0), 0)})
    refresh()
    h = doc.timeline_keys("wave", ROTATE)[0]["curve"]
    gdrag(graph, at(h[0], h[1]), at(0.4, 30))  # further out in time
    h = doc.timeline_keys("wave", ROTATE)[0]["curve"]
    assert h[0] == pytest.approx(0.5 / 3, abs=1e-3)  # length kept
    assert h[1] / h[0] == pytest.approx(30 / 0.4, rel=0.05)  # the angle follows the mouse


def test_frame_all_and_frame_selection(g):
    graph, sheet, doc, at, refresh = g
    graph.setFocus()
    QTest.keyClick(graph, Qt.Key.Key_A)
    assert graph.v_min < -20 and graph.v_max > 60
    assert sheet.time_to_x(1.0) < graph.width()
    graph.set_channel_selection({(rot(0.5), 0)})
    QTest.keyClick(graph, Qt.Key.Key_F)
    assert graph.v_min < 60 < graph.v_max and graph.v_max - graph.v_min < 10


def _zone(graph, name):
    return next((rect.center() for zone, rect, _, _ in graph.gizmo() if zone == name), None)


def test_move_gizmo_arrows_keep_to_one_direction(g):
    graph, sheet, doc, at, refresh = g
    graph.set_channel_selection({(rot(0.5), 0), (rot(1.0), 0)})
    refresh()
    assert {z for z, _, _, _ in graph.gizmo()} == {"center", "arrow_t", "arrow_v"}
    a = _zone(graph, "arrow_t")
    gdrag(graph, a, a + QPointF(sheet.frame_px * sheet.fps * 0.2, 40))  # sideways and down: time only
    keys = doc.timeline_keys("wave", ROTATE)
    assert [k["time"] for k in keys] == [0, pytest.approx(0.7, abs=1e-4), pytest.approx(1.2, abs=1e-4)]
    assert [k["value"] for k in keys] == [0, 60, -20]
    refresh()
    a = _zone(graph, "arrow_v")
    gdrag(graph, a, a + QPointF(50, graph.value_to_y(0) - graph.value_to_y(10)))  # down by 10, sideways ignored
    keys = doc.timeline_keys("wave", ROTATE)
    assert keys[1]["time"] == pytest.approx(0.7, abs=1e-4)
    assert [k["value"] for k in keys] == [0, pytest.approx(50, abs=0.3), pytest.approx(-30, abs=0.3)]
    refresh()
    a = _zone(graph, "center")
    gdrag(graph, a, a + QPointF(sheet.frame_px * sheet.fps * -0.1, graph.value_to_y(0) - graph.value_to_y(-5)))
    keys = doc.timeline_keys("wave", ROTATE)
    assert keys[1]["time"] == pytest.approx(0.6, abs=1e-4) and keys[1]["value"] == pytest.approx(55, abs=0.3)


def test_scale_gizmo_handles_scale_around_the_opposite_side(g):
    graph, sheet, doc, at, refresh = g
    graph.set_tool("scale")
    graph.set_channel_selection({(rot(0.5), 0), (rot(1.0), 0)})
    refresh()
    assert {z for z, _, _, _ in graph.gizmo()} == {"tl", "tr", "bl", "br", "l", "r", "t", "b"}
    box = graph._scale_box(graph._selection_rect())
    # the right edge handle: time only, pivot on the left edge (8 px before the key at 0.5)
    r = _zone(graph, "r")
    target = QPointF(box.left() + (r.x() - box.left()) * 2, r.y() + 30)  # twice as far from the pivot
    gdrag(graph, r, target)
    keys = doc.timeline_keys("wave", ROTATE)
    pivot_t = 0.5 - 8 / (sheet.fps * sheet.frame_px)
    assert keys[2]["time"] == pytest.approx(pivot_t + (1.0 - pivot_t) * 2, abs=2e-3)
    assert keys[1]["time"] == pytest.approx(pivot_t + (0.5 - pivot_t) * 2, abs=2e-3)
    assert [k["value"] for k in keys] == [0, 60, -20]


def test_one_key_has_a_move_gizmo_but_nothing_to_scale(g):
    graph, sheet, doc, at, refresh = g
    graph.set_channel_selection({(rot(0.5), 0)})
    refresh()
    assert _zone(graph, "center") == at(0.5, 60)
    graph.set_tool("scale")
    assert graph.gizmo() == []
    graph.set_channel_selection({(rot(0), 0), (rot(1.0), 0), (rot(0.5), 0)})
    assert {z for z, _, _, _ in graph.gizmo()} == {"tl", "tr", "bl", "br", "l", "r", "t", "b"}


def test_delete_key_removes_picked_keys(g):
    graph, sheet, doc, at, refresh = g
    click(graph, at(0.5, 60))
    assert sheet.selected == {rot(0.5)}
    graph.setFocus()
    QTest.keyClick(graph, Qt.Key.Key_Delete)
    assert sheet.selected == set() and not graph.channel_sel
    times = [k["time"] for k in doc.data["animations"]["wave"]["bones"]["arm"]["rotate"]]
    assert 0.5 not in times and len(times) == 2


def test_delete_in_the_graph_wins_over_the_window_shortcut(qapp):
    """In the full window, Delete with the graph focused deletes keys, not the selected bone."""
    import tempfile

    from PySide6.QtCore import QSettings

    from anim2d.editor.document import Document
    from anim2d.editor.main_window import EditorWindow
    doc = Document()
    doc.add_bone("root", "arm", length=50)
    doc.add_animation("wave")
    for t, v in ((0, 0), (0.5, 60), (1.0, -20)):
        doc.set_bone_key("wave", "arm", "rotate", t, value=v)
    doc.dirty = False
    win = EditorWindow(doc, settings_store=QSettings(tempfile.mktemp(suffix=".ini"), QSettings.Format.IniFormat))
    try:
        win.show()
        win.state.set_mode("animate")
        win.state.set_animation("wave")
        win.state.select("bone", "arm")
        graph, sheet = win.timeline.graph, win.timeline.sheet
        sheet.selected = {rot(0.5)}
        graph.show()
        graph.activateWindow()
        graph.setFocus()
        qapp.processEvents()
        QTest.keyClick(graph, Qt.Key.Key_Delete)
        qapp.processEvents()
        assert doc.has_bone("arm"), "Delete in the graph must not delete the bone"
        times = [k["time"] for k in doc.data["animations"]["wave"]["bones"]["arm"]["rotate"]]
        assert times == [0, 1.0]
    finally:
        win.doc.dirty = False
        win.close()
