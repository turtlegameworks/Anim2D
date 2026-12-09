"""Reduce vertices: a rigged, animated mesh loses vertices without its rig or animations breaking."""

from __future__ import annotations

import json
import os
import shutil
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from anim2d.editor import mesh_ops  # noqa: E402
from anim2d.editor.document import Document  # noqa: E402
from anim2d.preview.mesh import parse_vertices  # noqa: E402
from anim2d.preview.triangulate import hull_is_simple  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def arm(tmp_path) -> Document:
    """A dense 8x4 grid mesh bound to two bones, with a 'wave' animation that bends the elbow and a deform key."""
    images = tmp_path / "images"
    images.mkdir()
    shutil.copy(ROOT / "src" / "anim2d" / "preset_library" / "minimal_pop" / "images" / "dot.png", images / "arm.png")
    doc = Document(images_dir=images)
    doc.add_bone("root", "upper", y=50, length=100)
    doc.add_bone("upper", "lower", x=100, length=100)
    doc.add_slot("upper", "arm", image="arm")
    doc.set_attachment("arm", "arm", x=100, width=200, height=60)
    mesh_ops.convert_to_mesh(doc, "arm", "arm", 8, 4)
    mesh_ops.bind(doc, "arm", "arm", ["upper", "lower"])
    doc.add_animation("wave")
    doc.set_bone_key("wave", "lower", "rotate", 0.0, angle=0)
    doc.set_bone_key("wave", "lower", "rotate", 1.0, angle=70)
    start = mesh_ops.vertex_world(doc, "arm", "arm", "wave", 0.5)
    mesh_ops.set_deform_key(doc, "wave", "arm", "arm", 0.5, {3: (start[3][0] + 12, start[3][1] + 8)})
    return doc


def _att(doc):
    return doc.attachments("arm")["arm"]


def _count(doc) -> int:
    return parse_vertices(_att(doc)).count


def test_order_keeps_outline_and_removes_by_percent(arm):
    total, hull = _count(arm), _att(arm)["hull"]
    order = mesh_ops.reduction_order(arm, "arm", "arm")
    assert order and all(i >= hull for i in order), "the outline is kept"
    assert len(set(order)) == len(order)
    removed = mesh_ops.reduce_vertices(arm, "arm", "arm", 40)
    assert removed == mesh_ops.reduction_count(total, len(order), 40)
    assert _count(arm) == total - removed
    assert _att(arm)["hull"] == hull
    assert arm.validate()[0] == []


def test_kept_vertices_animate_exactly_as_before(arm):
    """The rig is not damaged: every vertex that stays has the same weights and deform keys, so it lands
    in exactly the same place in every pose."""
    times = (0.0, 0.25, 0.5, 0.75, 1.0)
    before = {t: mesh_ops.vertex_world(arm, "arm", "arm", "wave", t) for t in times}
    order = mesh_ops.reduction_order(arm, "arm", "arm")
    gone = set(order[:mesh_ops.reduction_count(_count(arm), len(order), 50)])
    mesh_ops.reduce_vertices(arm, "arm", "arm", 50)
    kept = [i for i in range(len(before[0.0])) if i not in gone]
    for t in times:
        after = mesh_ops.vertex_world(arm, "arm", "arm", "wave", t)
        assert len(after) == len(kept)
        for new, old in enumerate(kept):
            assert after[new] == pytest.approx(before[t][old], abs=0.02)


def test_bent_area_is_removed_last(arm):
    """Vertices where the mesh bends (around the elbow at x=100) cost more than ones along a straight bone."""
    order = mesh_ops.reduction_order(arm, "arm", "arm")
    setup = mesh_ops.vertex_world(arm, "arm", "arm")
    elbow = [abs(setup[i][0] - 100) for i in order]
    first, last = elbow[:len(elbow) // 3], elbow[-(len(elbow) // 3):]
    assert sum(first) / len(first) > sum(last) / len(last)


def test_outline_can_be_simplified(arm):
    hull = _att(arm)["hull"]
    order = mesh_ops.reduction_order(arm, "arm", "arm", keep_outline=False)
    assert any(i < hull for i in order)
    mesh_ops.reduce_vertices(arm, "arm", "arm", 100, keep_outline=False)
    att = _att(arm)
    assert 3 <= att["hull"] < hull
    uvs = att["uvs"]
    assert hull_is_simple([(uvs[i], uvs[i + 1]) for i in range(0, len(uvs), 2)], att["hull"])
    assert arm.validate()[0] == []


def test_reducer_previews_and_undoes(arm):
    original = json.dumps(arm.data, sort_keys=True)
    undo_depth = len(arm._undo)
    r = mesh_ops.VertexReducer(arm, "arm", "arm")
    r.begin()
    r.preview(10)
    assert _count(arm) == r.total - 10
    r.preview(15)
    assert _count(arm) == r.total - 15
    r.preview(500)
    assert _count(arm) == r.total - len(r.order), "capped at what can go"
    r.preview(0)
    assert json.dumps(arm.data, sort_keys=True) == original, "dragging back restores every vertex"
    assert r.finish() is False
    assert len(arm._undo) == undo_depth, "nothing removed, no undo step"

    r = mesh_ops.VertexReducer(arm, "arm", "arm")
    r.begin()
    r.preview(30)
    r.preview(12)
    assert r.finish() is True
    assert _count(arm) == r.total - 12
    assert len(arm._undo) == undo_depth + 1, "one undo step for the whole drag"
    arm.undo()
    assert json.dumps(arm.data, sort_keys=True) == original


def test_properties_slider(qapp, arm):
    from PySide6.QtWidgets import QSlider
    from anim2d.editor.properties import PropertiesPanel
    from anim2d.editor.state import EditorState
    state = EditorState(arm)
    state.select("attachment", "arm", "arm")
    panel = PropertiesPanel(state)
    slider = panel.findChild(QSlider)
    assert slider is not None
    total = _count(arm)
    slider.setSliderDown(True)
    slider.setValue(30)
    assert _count(arm) < total, "the canvas previews while dragging"
    slider.setValue(0)
    assert _count(arm) == total
    slider.setValue(20)
    slider.setSliderDown(False)  # release: keep it
    qapp.processEvents()
    assert _count(arm) == total - round(total * 0.2)
    assert panel._reducer is None
    arm.undo()
    assert _count(arm) == total
