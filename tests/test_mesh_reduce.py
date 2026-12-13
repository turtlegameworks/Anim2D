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


# --- the export option: a vertex budget for the whole skeleton ------------------------------------

def _two_meshes(doc: Document) -> None:
    """Add a second dense mesh and a region next to the arm fixture's mesh."""
    doc.add_slot("lower", "hand", image="arm")
    doc.set_attachment("hand", "arm", width=120, height=60)
    mesh_ops.convert_to_mesh(doc, "hand", "arm", 6, 4)
    mesh_ops.bind(doc, "hand", "arm", ["lower"])
    doc.add_slot("root", "badge", image="arm")


def test_total_vertices_counts_regions_and_meshes(arm):
    _two_meshes(arm)
    assert mesh_ops.total_vertices(arm) == _count(arm) + 35 + 4


def test_optimize_meshes_reaches_the_limit_sharing_it_out(arm):
    _two_meshes(arm)
    before = mesh_ops.total_vertices(arm)
    limit = before - 20
    result = mesh_ops.optimize_meshes(arm, limit)
    assert result.before == before and result.after == limit and result.reached
    assert mesh_ops.total_vertices(arm) == limit
    assert {r[1] for r in result.reduced} == {"arm", "hand"}, "every mesh gives up a share"
    assert arm.validate()[0] == []


def test_optimize_meshes_reports_an_unreachable_limit(arm):
    _two_meshes(arm)
    result = mesh_ops.optimize_meshes(arm, 10)
    assert not result.reached and result.after > 10
    assert _att(arm)["hull"] == 24, "outlines kept"
    loose = mesh_ops.optimize_meshes(arm, 10, keep_outline=False)
    assert loose.after < result.after


def test_optimize_within_limit_changes_nothing(arm):
    before = json.dumps(arm.data, sort_keys=True)
    result = mesh_ops.optimize_meshes(arm, 100_000)
    assert result.reached and not result.reduced
    assert json.dumps(arm.data, sort_keys=True) == before


def test_export_dialog_limits_vertices_and_keeps_the_project(qapp, arm, tmp_path):
    from PySide6.QtCore import QSettings
    from anim2d.editor.export_dialog import DataExport, ExportContext, ExportDialog
    _two_meshes(arm)
    project = json.dumps(arm.data, sort_keys=True)
    total = mesh_ops.total_vertices(arm)
    store = QSettings(str(tmp_path / "s.ini"), QSettings.Format.IniFormat)
    dlg = ExportDialog(ExportContext(arm, "wave", None, 0.0, project_name="hero", start_dir=str(tmp_path)),
                       store=store)
    assert f"{total:,} vertices" in dlg.vertex_note.text()
    assert not dlg.max_vertices.isEnabled()
    dlg.folder.setText(str(tmp_path / "data"))
    dlg.optimize.setChecked(True)
    dlg.max_vertices.setValue(total - 30)
    limit = dlg.max_vertices.value()
    out = dlg.run_export()[0]
    exported = Document(json.loads(out.read_text(encoding="utf-8")))
    assert mesh_ops.total_vertices(exported) <= limit
    assert any("Optimize meshes" in w for w in dlg.warnings)
    assert json.dumps(arm.data, sort_keys=True) == project, "the project keeps every vertex"
    settings = dlg.data_settings()
    assert (settings.optimize, settings.max_vertices, settings.keep_outline) == (True, limit, True)
    assert DataExport(**{k: v for k, v in vars(settings).items() if k not in ("optimize", "max_vertices",
                                                                              "keep_outline")}).optimize is False


def _uv_area(att) -> float:
    uv, tri = att["uvs"], att["triangles"]
    total = 0.0
    for i in range(0, len(tri), 3):
        (ax, ay), (bx, by), (cx, cy) = [(uv[2 * k], uv[2 * k + 1]) for k in tri[i:i + 3]]
        total += abs((bx - ax) * (cy - ay) - (cx - ax) * (by - ay)) / 2
    return total


@pytest.mark.parametrize("cols,rows", [(1, 1), (6, 3)])
def test_outline_reduction_never_cuts_visible_pixels(tmp_path, cols, rows):
    """An image opaque to its edges (a Spine quad mesh): removing outline vertices may straighten edges but never
    cut a corner off, so the mesh still covers the whole image."""
    from PIL import Image
    images = tmp_path / "images"
    images.mkdir()
    Image.new("RGBA", (100, 60), (200, 120, 40, 255)).save(images / "solid.png")
    doc = Document(images_dir=images)
    doc.add_slot("root", "s", image="solid")
    mesh_ops.convert_to_mesh(doc, "s", "solid", cols, rows)
    order = mesh_ops.reduction_order(doc, "s", "solid", keep_outline=False)
    if cols == 1:
        assert order == [], "a 4-corner mesh over an opaque image keeps every corner"
    else:
        mesh_ops.remove_vertices(doc, "s", "solid", set(order))
    assert _uv_area(doc.attachments("s")["solid"]) == pytest.approx(1.0, abs=1e-6)


def test_outline_reduction_trims_transparent_corners(arm):
    """The fixture's image is a round dot: outline corners over transparent pixels can go."""
    order = mesh_ops.reduction_order(arm, "arm", "arm", keep_outline=False)
    hull = _att(arm)["hull"]
    assert any(v < hull for v in order)


def test_export_dialog_says_when_keep_outlines_blocks_the_limit(qapp, arm, tmp_path):
    from PySide6.QtCore import QSettings
    from anim2d.editor.export_dialog import ExportContext, ExportDialog
    outline = mesh_ops.outline_vertices(arm)
    assert outline == _att(arm)["hull"]
    store = QSettings(str(tmp_path / "s.ini"), QSettings.Format.IniFormat)
    dlg = ExportDialog(ExportContext(arm, "wave", None, 0.0, project_name="hero", start_dir=str(tmp_path)), store=store)
    dlg.optimize.setChecked(True)
    dlg.max_vertices.setValue(outline - 5)
    assert "untick it" in dlg.vertex_note.text()
    dlg.keep_outline.setChecked(False)
    assert "untick it" not in dlg.vertex_note.text()


def test_fractional_corner_over_an_opaque_texel_counts_as_visible():
    from PIL import Image
    alpha = Image.new("L", (8, 8), 0)
    alpha.putpixel((1, 0), 255)
    assert mesh_ops._cuts_pixels(alpha, (3, 1.125), (.625, 2), (.75, 0))
    assert not mesh_ops._cuts_pixels(Image.new("L", (8, 8), 0), (3, 1.125), (.625, 2), (.75, 0))


def test_outline_vertices_count_every_vertex_of_a_mesh_without_hull():
    doc = Document()
    doc.data["skins"] = [{"name": "default", "attachments": {"s": {"m": {
        "type": "mesh", "uvs": [0, 0, 1, 0, 1, 1, 0, 1], "triangles": [0, 1, 2, 0, 2, 3],
        "vertices": [0, 0, 10, 0, 10, 10, 0, 10]}}}}]
    assert mesh_ops.outline_vertices(doc) == 4 == mesh_ops.total_vertices(doc)


def test_unreadable_image_is_an_editor_error(tmp_path):
    from anim2d.editor.document import EditorError

    class Doc:
        def image_file(self, path):
            bad = tmp_path / "bad.png"
            bad.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\0" * 40)
            return bad
    with pytest.raises(EditorError, match="Could not read the image of 'bad'"):
        mesh_ops._image_alpha(Doc(), {"path": "bad"})
