"""Graph editor, Maya-style: box select, move and scale keys, tangent types, break/unify, weighted."""

from __future__ import annotations

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")

from PySide6.QtCore import QPointF, Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402

from anim2d.editor.document import Document, EditorError, KeyRef  # noqa: E402
from anim2d.editor.graph import GraphView  # noqa: E402
from anim2d.formats import curves as cv  # noqa: E402
from test_animation_ui import ROTATE, mouse, show_graph  # noqa: E402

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


def test_unweighted_handle_keeps_its_time_offset(g, panel):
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
    assert h[0] == pytest.approx(0.5 / 3, abs=1e-3)  # time offset kept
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


def test_shift_delete_removes_every_key_of_the_shown_bone(g):
    graph, sheet, doc, at, refresh = g
    other = {n: list(t) for n, t in doc.data["animations"]["wave"]["bones"].items() if n != "arm"}
    assert graph.shown_owner() == "arm"
    graph.setFocus()
    QTest.keyClick(graph, Qt.Key.Key_Delete, SHIFT)  # nothing selected: the arm's keys all go
    assert "arm" not in doc.data["animations"]["wave"].get("bones", {})
    assert {n: list(t) for n, t in doc.data["animations"]["wave"].get("bones", {}).items()} == other
    assert doc.has_bone("arm") and not sheet.selected
    doc.undo()  # one undo step brings them back
    assert len(doc.data["animations"]["wave"]["bones"]["arm"]["rotate"]) == 3


def test_delete_with_nothing_selected_keeps_the_keys(g):
    graph, sheet, doc, at, refresh = g
    graph.setFocus()
    QTest.keyClick(graph, Qt.Key.Key_Delete)
    assert len(doc.data["animations"]["wave"]["bones"]["arm"]["rotate"]) == 3


def test_delete_in_the_graph_wins_over_the_window_shortcut(qapp, tmp_path):
    """In the full window, Delete with the Graph dock raised and the graph focused deletes keys,
    not the selected bone (the key goes through the window, as a real key press does)."""
    from PySide6.QtCore import QSettings

    from anim2d.editor.document import Document
    from anim2d.editor.main_window import EditorWindow
    doc = Document()
    doc.add_bone("root", "arm", length=50)
    doc.add_animation("wave")
    for t, v in ((0, 0), (0.5, 60), (1.0, -20)):
        doc.set_bone_key("wave", "arm", "rotate", t, value=v)
    doc.dirty = False
    win = EditorWindow(doc, settings_store=QSettings(str(tmp_path / "editor.ini"), QSettings.Format.IniFormat))
    try:
        win.show()
        win.activateWindow()
        win.state.set_mode("animate")
        win.state.set_animation("wave")
        win.state.select("bone", "arm")
        graph, sheet = win.timeline.graph, win.timeline.sheet
        win.graph_dock.show()
        win.graph_dock.raise_()  # the window starts with the Dopesheet tab in front
        qapp.processEvents()
        sheet.selected = {rot(0.5)}
        graph.setFocus()
        qapp.processEvents()
        assert graph.isVisible() and graph.hasFocus()
        QTest.keyClick(win.windowHandle(), Qt.Key.Key_Delete)  # delivered to the focused widget
        qapp.processEvents()
        assert doc.has_bone("arm"), "Delete in the graph must not delete the bone"
        times = [k["time"] for k in doc.data["animations"]["wave"]["bones"]["arm"]["rotate"]]
        assert times == [0, 1.0]
    finally:
        win.doc.dirty = False
        win.close()


# --- review fixes -----------------------------------------------------------------------------


def _wave_doc():
    """arm: rotate keys (0, 0), (0.5, 60), (1.0, -20); translate keys at 0 (0, 0) and 1 (10, 20)."""
    doc = Document()
    doc.add_bone("root", "arm", length=50)
    doc.add_animation("wave")
    for t, v in ((0, 0), (0.5, 60), (1.0, -20)):
        doc.set_bone_key("wave", "arm", "rotate", t, value=v)
    doc.set_bone_key("wave", "arm", "translate", 0, x=0, y=0)
    doc.set_bone_key("wave", "arm", "translate", 1.0, x=10, y=20)
    return doc


def tr(t):
    return KeyRef("bones", "arm", "translate", t)


def test_export_keeps_a_bone_named_like_the_editor_key_field():
    doc = Document()
    doc.add_bone("root", "a2dBroken", length=50)
    doc.add_animation("wave")
    for t, v in ((0, 0), (0.5, 60), (1.0, -20)):
        doc.set_bone_key("wave", "a2dBroken", "rotate", t, value=v)
    doc.set_tangents_broken("wave", [(KeyRef("bones", "a2dBroken", "rotate", 0.5), 0)], True)
    exported, _ = doc.export_data()
    keys = exported["animations"]["wave"]["bones"]["a2dBroken"]["rotate"]
    assert len(keys) == 3 and not any("a2dBroken" in k for k in keys)


def test_a_tangent_command_that_changes_nothing_keeps_redo():
    doc = _wave_doc()
    doc.set_bone_key("wave", "arm", "rotate", 0.5, value=30)
    doc.undo()
    assert doc.can_redo
    assert doc.set_tangents("wave", [(rot(0.25), 0)], "auto") == 0  # no key there
    assert doc.can_redo


def test_stepped_needs_every_channel_of_the_key():
    doc = _wave_doc()
    depth = len(doc._undo)
    with pytest.raises(EditorError, match="every channel"):
        doc.set_tangents("wave", [(tr(0), 0)], "stepped")  # x only: y would hold too
    assert doc.timeline_keys("wave", tr(0))[0].get("curve") is None and len(doc._undo) == depth
    assert doc.set_tangents("wave", [(tr(0), 0), (tr(0), 1)], "stepped") == 2
    assert doc.timeline_keys("wave", tr(0))[0]["curve"] == "stepped"


def test_a_tangent_type_replaces_stepped_on_the_whole_key():
    doc = _wave_doc()
    doc.set_tangents("wave", [(rot(0), 0)], "stepped")
    assert doc.set_tangents("wave", [(rot(0), 0)], "flat") == 1
    curve = doc.timeline_keys("wave", ROTATE)[0]["curve"]
    assert isinstance(curve, list) and curve[1] == pytest.approx(0)  # flat out of the first key
    assert curve[3] == pytest.approx(40)  # the other end still straight towards 60 (1/3 of the way back)
    doc.set_tangents("wave", [(tr(0), 0), (tr(0), 1)], "stepped")
    with pytest.raises(EditorError, match="stepped"):
        doc.set_tangents("wave", [(tr(0), 0)], "flat")  # x alone can't stop y holding
    assert doc.timeline_keys("wave", tr(0))[0]["curve"] == "stepped"
    # the hold before a key is the previous key's: a tangent on the next key leaves it
    assert doc.set_tangents("wave", [(tr(1.0), 0), (tr(1.0), 1)], "flat") == 0
    assert doc.timeline_keys("wave", tr(0))[0]["curve"] == "stepped"


def test_unify_lines_up_a_handle_with_a_linear_neighbour():
    doc = _wave_doc()
    doc.set_key_handles("wave", rot(0.5), 0, (0.6, 80, 0.9, 0))  # custom out handle, linear segment in
    doc.set_tangents_broken("wave", [(rot(0.5), 0)], False)
    keys = doc.timeline_keys("wave", ROTATE)
    assert isinstance(keys[0]["curve"], list)
    out = (keys[1]["curve"][1] - 60) / (keys[1]["curve"][0] - 0.5)
    inn = (60 - keys[0]["curve"][3]) / (0.5 - keys[0]["curve"][2])
    assert inn == pytest.approx(out, rel=1e-3)
    doc2 = _wave_doc()  # linear on both sides: nothing to line up, the motion stays
    doc2.set_tangents_broken("wave", [(rot(0.5), 0)], False)
    assert doc2.timeline_keys("wave", ROTATE)[0].get("curve") is None


def test_bulk_tangents_match_one_by_one():
    doc_a, doc_b = _wave_doc(), _wave_doc()
    items = [(rot(t), 0) for t in (0, 0.5, 1.0)] + [(tr(t), c) for t in (0, 1.0) for c in (0, 1)]
    for kind in ("auto", "spline", "plateau"):
        doc_a.set_tangents("wave", items, kind)
        for item in items:
            doc_b.set_tangents("wave", [item], kind)
        assert doc_a.data == doc_b.data


def test_channel_selection_index_follows_the_selection(g):
    graph, sheet, doc, at, refresh = g
    sheet.selected = {rot(0.5), rot(1.0)}
    graph.channel_sel = {(rot(0.5), 0)}
    assert graph.is_selected(rot(0.5), 0) and graph.is_selected(rot(1.0), 0)  # 1.0: picked whole
    graph.channel_sel = {(rot(1.0), 0)}
    assert graph.is_selected(rot(1.0), 0) and graph.is_selected(rot(0.5), 0)
    graph.channel_sel = set()
    assert graph.is_selected(rot(0.5), 0)


def test_vertical_alt_zoom_leaves_the_time_axis(g):
    graph, sheet, doc, at, refresh = g
    sheet.scroll_x = 0.0
    frame_px = sheet.frame_px
    right = Qt.MouseButton.RightButton
    a = QPointF(190, 200)  # NAME_W: left of time 0 (time 0 is 8 px further right)
    gdrag(graph, a, a + QPointF(0, 60), right, Qt.KeyboardModifier.AltModifier)
    assert sheet.scroll_x == 0.0 and sheet.frame_px == frame_px


def test_clicking_a_key_under_the_move_gizmo_selects_just_it(g):
    graph, sheet, doc, at, refresh = g
    doc.set_bone_key("wave", "arm", "rotate", 0.5, value=-10)  # the middle key at the centre of the three
    graph.fit()
    graph.set_channel_selection({(rot(0), 0), (rot(0.5), 0), (rot(1.0), 0)})
    refresh()
    assert _zone(graph, "center") == at(0.5, -10)
    click(graph, at(0.5, -10))
    assert set(graph.selected_channels()) == {(rot(0.5), 0)}
    assert graph.state.time == pytest.approx(0.5)


def test_a_box_keeps_the_rows_it_starts_from(g):
    graph, sheet, doc, at, refresh = g
    graph.state.select(None)  # rows come from the dopesheet selection only
    sheet.selected = {rot(0.5)}
    sheet.selection_changed.emit()
    refresh()
    assert graph.rows()
    a, b = at(0.9, -10), at(1.1, -30)
    mouse(graph, "press", a, LEFT, NONE)
    refresh()  # a repaint before the drag: the rows (and their keys) must still be there
    for i in range(1, 5):
        mouse(graph, "move", a + (b - a) * (i / 4), LEFT, NONE)
        refresh()
    mouse(graph, "release", b, LEFT, NONE)
    assert set(graph.selected_channels()) == {(rot(1.0), 0)}


def test_moving_keys_together_stops_at_zero(g):
    graph, sheet, doc, at, refresh = g
    graph.set_channel_selection({(rot(0.5), 0), (rot(1.0), 0)})
    refresh()
    px = sheet.fps * sheet.frame_px
    gdrag(graph, at(0.75, 10), at(0.75, 10) - QPointF(1.2 * px, 0), MID)  # 1.2 s left: stops after 0.5 s
    keys = doc.timeline_keys("wave", ROTATE)
    assert [k["time"] for k in keys] == [0, pytest.approx(0.5)]  # the moved keys keep their spacing
    assert [k["value"] for k in keys] == [60, -20]


def test_off_frame_keys_move_together_without_merging(g):
    """Keys between frames (0.10 s and 0.11 s at 30 fps) move by one snapped shift: they keep
    their spacing instead of each snapping to the same frame, even when stopped at 0."""
    graph, sheet, doc, at, refresh = g
    for t, v in ((0.1, 10), (0.11, 12)):
        doc.set_bone_key("wave", "arm", "rotate", t, value=v)
    doc.delete_keys("wave", [rot(0)])
    graph.set_channel_selection({(rot(0.1), 0), (rot(0.11), 0)})
    refresh()
    px = sheet.fps * sheet.frame_px
    start = at(0.3, 30)
    gdrag(graph, start, start + QPointF(2.2 / sheet.fps * px, 0), MID)  # 2.2 frames right: shifted 2 frames
    times = [k["time"] for k in doc.timeline_keys("wave", ROTATE)]
    assert times[:2] == [pytest.approx(0.1 + 2 / sheet.fps, abs=1e-4), pytest.approx(0.11 + 2 / sheet.fps, abs=1e-4)]
    doc.undo()
    graph.set_channel_selection({(rot(0.1), 0), (rot(0.11), 0)})
    refresh()
    gdrag(graph, start, start - QPointF(0.3 * px, 0), MID)  # past 0: the earliest stops at 0
    times = [k["time"] for k in doc.timeline_keys("wave", ROTATE)]
    assert times[:2] == [0, pytest.approx(0.01, abs=1e-4)]


def test_time_scale_never_pushes_keys_before_zero():
    clamp = GraphView._clamp_time_scale
    assert clamp(0.5, 3.0, [0.25, 1.0]) == pytest.approx(2.0)  # 0.25 would go to -0.25: stop at 0
    assert clamp(0.5, 1.5, [0.25, 1.0]) == pytest.approx(1.5)
    assert clamp(-0.5, 0.1, [0.5, 1.0]) == pytest.approx(0.5)  # pivot before 0: 0.5 reaches 0 at 0.5
    assert clamp(0.0, 4.0, [0.0, 1.0]) == pytest.approx(4.0)


def test_unweighted_in_handle_stays_on_the_pointers_side(g):
    graph, sheet, doc, at, refresh = g
    graph.select_all()
    graph.set_tangents("flat")
    graph.set_weighted(False)
    graph.set_broken(True)
    graph.set_channel_selection({(rot(0.5), 0)})
    refresh()
    h = doc.timeline_keys("wave", ROTATE)[0]["curve"]  # the in handle of the key at 0.5: (h[2], h[3])
    gdrag(graph, at(h[2], h[3]), at(0.3, 80))  # left of and above the key
    h = doc.timeline_keys("wave", ROTATE)[0]["curve"]
    assert h[2] == pytest.approx(0.5 - 0.5 / 3, abs=1e-3)  # time offset kept
    assert h[3] > 60  # above the key, like the pointer


def test_undo_during_a_graph_drag_ends_the_drag(qapp, tmp_path):
    from PySide6.QtCore import QSettings

    from anim2d.editor.main_window import EditorWindow
    doc = _wave_doc()
    doc.dirty = False
    win = EditorWindow(doc, settings_store=QSettings(str(tmp_path / "editor.ini"), QSettings.Format.IniFormat))
    try:
        win.show()
        win.state.set_mode("animate")
        win.state.set_animation("wave")
        win.state.select("bone", "arm")
        graph, sheet = win.timeline.graph, win.timeline.sheet
        win.graph_dock.raise_()
        graph.resize(900, 430)
        graph.hidden = {(r, c) for r in graph.rows() if r.timeline == "translate" for c in (0, 1)}
        graph.set_channel_selection({(rot(0.5), 0)})
        graph.fit()
        graph.repaint()
        qapp.processEvents()
        a = QPointF(sheet.time_to_x(0.75), graph.value_to_y(10))
        px = sheet.fps * sheet.frame_px
        mouse(graph, "press", a, MID, NONE)
        mouse(graph, "move", a + QPointF(0.2 * px, 0), MID, NONE)
        assert [k["time"] for k in doc.timeline_keys("wave", ROTATE)][1] == pytest.approx(0.7)
        win.doc_undo()  # Ctrl+Z with the button still held
        mouse(graph, "move", a + QPointF(0.3 * px, 0), MID, NONE)
        mouse(graph, "release", a + QPointF(0.3 * px, 0), MID, NONE)
        assert [k["time"] for k in doc.timeline_keys("wave", ROTATE)] == [0, 0.5, 1.0]
        assert doc.can_redo
        win.doc_redo()
        assert [k["time"] for k in doc.timeline_keys("wave", ROTATE)][1] == pytest.approx(0.7)
    finally:
        win.doc.dirty = False
        win.close()


def test_a_tangent_type_shapes_both_ends_of_a_stepped_segment_it_replaces():
    doc = _wave_doc()
    doc.set_tangents("wave", [(rot(0), 0)], "stepped")
    doc.set_tangents("wave", [(rot(0), 0), (rot(0.5), 0)], "flat")  # both keys of the stepped segment
    curve = doc.timeline_keys("wave", ROTATE)[0]["curve"]
    assert curve[1] == pytest.approx(0) and curve[3] == pytest.approx(60)  # flat out of 0 and into 0.5


def test_a_drag_that_changes_nothing_records_no_undo(g):
    graph, sheet, doc, at, refresh = g
    doc.set_bone_key("wave", "arm", "rotate", 0.5, value=50)
    doc.undo()
    assert doc.can_redo
    graph.set_channel_selection({(rot(0.5), 0), (rot(1.0), 0)})
    refresh()
    a = _zone(graph, "arrow_t")
    gdrag(graph, a, a - QPointF(0, 30))  # the time arrow dragged straight up: no time change
    assert doc.can_redo and [k["time"] for k in doc.timeline_keys("wave", ROTATE)] == [0, 0.5, 1.0]


def test_a_drag_ends_where_the_mouse_is_released(g):
    graph, sheet, doc, at, refresh = g
    mouse(graph, "press", at(0.5, 60), LEFT, NONE)
    mouse(graph, "move", at(0.6, 40), LEFT, NONE)
    mouse(graph, "release", at(0.7, 40), LEFT, NONE)  # no move event at the release point
    keys = doc.timeline_keys("wave", ROTATE)
    assert keys[1]["time"] == pytest.approx(0.7, abs=1e-4) and keys[1]["value"] == pytest.approx(40, abs=0.5)


def test_delete_during_a_drag_ends_it(g):
    graph, sheet, doc, at, refresh = g
    graph.set_channel_selection({(rot(0.5), 0)})
    refresh()
    graph.setFocus()
    a = at(0.75, 10)
    px = sheet.fps * sheet.frame_px
    mouse(graph, "press", a, MID, NONE)
    mouse(graph, "move", a + QPointF(0.2 * px, 0), MID, NONE)
    QTest.keyClick(graph, Qt.Key.Key_Delete)  # the moved key goes
    mouse(graph, "move", a + QPointF(0.3 * px, 0), MID, NONE)  # and stays gone
    mouse(graph, "release", a + QPointF(0.3 * px, 0), MID, NONE)
    assert [k["time"] for k in doc.timeline_keys("wave", ROTATE)] == [0, 1.0]


def test_opening_another_skeleton_mid_drag_drops_the_drag(qapp, tmp_path):
    from PySide6.QtCore import QSettings

    from anim2d.editor.main_window import EditorWindow
    doc = _wave_doc()
    doc.dirty = False
    win = EditorWindow(doc, settings_store=QSettings(str(tmp_path / "editor.ini"), QSettings.Format.IniFormat))
    try:
        win.show()
        win.state.set_mode("animate")
        win.state.set_animation("wave")
        win.state.select("bone", "arm")
        graph, sheet = win.timeline.graph, win.timeline.sheet
        graph.resize(900, 430)
        graph.hidden = {(r, c) for r in graph.rows() if r.timeline == "translate" for c in (0, 1)}
        graph.set_channel_selection({(rot(0.5), 0)})
        graph.fit()
        graph.repaint()
        qapp.processEvents()
        a = QPointF(sheet.time_to_x(0.75), graph.value_to_y(10))
        px = sheet.fps * sheet.frame_px
        mouse(graph, "press", a, MID, NONE)
        mouse(graph, "move", a + QPointF(0.2 * px, 0), MID, NONE)
        other = Document()
        other.add_bone("root", "leg", length=40)
        other.add_animation("walk")
        other.dirty = False
        win.set_document(other)  # e.g. File > Open with the button still held
        before = other.data
        mouse(graph, "move", a + QPointF(0.3 * px, 0), MID, NONE)
        mouse(graph, "release", a + QPointF(0.3 * px, 0), MID, NONE)
        assert win.doc.data is before and win.doc.has_bone("leg") and not win.doc.has_bone("arm")
    finally:
        win.doc.dirty = False
        doc.dirty = False
        win.close()


def test_a_handle_drag_that_changes_nothing_records_no_undo(g):
    graph, sheet, doc, at, refresh = g
    graph.select_all()
    graph.set_tangents("flat")
    doc.set_bone_key("wave", "arm", "rotate", 1.0, value=-25)
    doc.undo()
    assert doc.can_redo
    graph.set_channel_selection({(rot(0), 0)})
    refresh()
    doc.set_key_handles("wave", rot(0), 0, (0.5, 0, 0.5 - 0.5 / 3, 60), record=False)  # out handle at the edge
    refresh()
    h = doc.timeline_keys("wave", ROTATE)[0]["curve"]
    gdrag(graph, at(h[0], h[1]), at(h[0], h[1]) + QPointF(40, 0))  # further right: clamped, no change
    assert doc.can_redo and doc.timeline_keys("wave", ROTATE)[0]["curve"] == h


def _start_move(graph, sheet, at):
    """Middle-drag the selected key at 0.5 right by 0.2 s, without releasing. Returns the press point."""
    graph.set_channel_selection({(rot(0.5), 0)})
    graph.repaint()
    a = at(0.75, 10)
    mouse(graph, "press", a, MID, NONE)
    mouse(graph, "move", a + QPointF(0.2 * sheet.fps * sheet.frame_px, 0), MID, NONE)
    return a


def test_an_edit_during_a_drag_ends_it(g):
    """A key set (K) or any other recorded edit mid-drag ends the drag: its next move must not
    restore the drag's starting snapshot over the edit."""
    graph, sheet, doc, at, refresh = g
    a = _start_move(graph, sheet, at)
    doc.set_bone_key("wave", "arm", "rotate", 0.25, value=30)  # e.g. K with the button still held
    px = sheet.fps * sheet.frame_px
    mouse(graph, "move", a + QPointF(0.3 * px, 0), MID, NONE)
    mouse(graph, "release", a + QPointF(0.3 * px, 0), MID, NONE)
    times = [k["time"] for k in doc.timeline_keys("wave", ROTATE)]
    assert times == [0, 0.25, pytest.approx(0.7), 1.0]  # the new key stays; the move stops where it was


def test_switching_skeleton_in_the_project_mid_drag_drops_the_drag(g):
    graph, sheet, doc, at, refresh = g
    a = _start_move(graph, sheet, at)
    doc.add_skeleton("other")  # the same Document now edits another skeleton
    other = doc.data
    px = sheet.fps * sheet.frame_px
    mouse(graph, "move", a + QPointF(0.3 * px, 0), MID, NONE)
    mouse(graph, "release", a + QPointF(0.3 * px, 0), MID, NONE)
    assert doc.data is other and "wave" not in doc.data.get("animations", {})


def test_a_pending_handle_drag_applies_its_release_position(g):
    graph, sheet, doc, at, refresh = g
    graph.select_all()
    graph.set_tangents("flat")
    graph.set_channel_selection({(rot(0), 0)})
    refresh()
    doc.set_key_handles("wave", rot(0), 0, (0.5, 0, 0.5 - 0.5 / 3, 60), record=False)  # out handle at the edge
    refresh()
    h = doc.timeline_keys("wave", ROTATE)[0]["curve"]
    p = at(h[0], h[1])
    mouse(graph, "press", p, LEFT, NONE)
    mouse(graph, "move", p + QPointF(40, 0), LEFT, NONE)  # clamped at the edge: nothing changes yet
    mouse(graph, "release", at(h[0], 20) + QPointF(40, 0), LEFT, NONE)  # let go higher up
    assert doc.timeline_keys("wave", ROTATE)[0]["curve"][1] == pytest.approx(20, abs=0.5)
    depth = len(doc._undo)
    h = doc.timeline_keys("wave", ROTATE)[0]["curve"]
    click(graph, at(h[0], h[1]))  # a click on a handle changes nothing and records nothing
    assert len(doc._undo) == depth and doc.timeline_keys("wave", ROTATE)[0]["curve"] == h
