"""Graph editor: each value channel of the shown timelines as a curve over time.

Rows shown: the rows of the keys selected in the dopesheet, or else every row of the selected
bone, slot or IK constraint. Maya-style controls:

* Click a key to select it, drag in empty space to box-select. Shift toggles, Ctrl removes,
  Ctrl+Shift adds (click or box).
* Move tool (W): drag a key, or middle-drag anywhere, to move the selected keys in time and
  value. Shift+middle-drag keeps the move to time or value, whichever way you drag first.
* Scale tool (R): drag a key, or middle-drag anywhere, to scale the selected keys around the
  point you pressed (right/left: time, up/down: value). Shift+middle-drag keeps it to one direction.
* Tangents (toolbar or right-click): Auto, Spline, Clamped, Linear, Flat, Plateau, Stepped;
  Break / Unify; Weighted (free handle length) or not (a handle keeps its time offset from the
  key, only the angle changes).
* Drag a bezier handle to shape the curve; double-click a curve to add a key there.
* Alt+middle-drag (or middle-drag with nothing selected) pans, Alt+right-drag zooms, wheel zooms
  values, Ctrl+wheel zooms time, F frames the selection, A frames everything.

Selection is per key and channel (translate x can be selected without y); the dopesheet shows
the keys. Moving in time moves the whole key (all its channels): a Spine key holds every channel.
"""

from __future__ import annotations

import math

from PySide6.QtCore import QEvent, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QAction, QColor, QPainter, QPainterPath, QPen, QPolygonF
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QMenu, QMessageBox, QScrollArea, QToolButton, QVBoxLayout,
                               QWidget)

from ..formats import curves as cv
from ..formats import timelines40 as tl40
from .document import EditorError, KeyRef
from .state import EditorState

NAME_W = 190  # same layout as the dopesheet (timeline.py)
RULER_H = 22
PALETTE = ["#ff6b6b", "#6bd66b", "#6ba8ff", "#e8e8e8", "#ffb36b", "#d9a0ff", "#7fe0d0"]
HANDLE_R = 4.5
POINT_R = 4.0
DRAG_PX = 3  # movement before a press becomes a drag
SCALE_PX = 150.0  # pixels of drag that double (or halve) the scale
UNIFIED_DEG = 3.0  # handles within this angle of one line move together (unified tangents)
GIZMO_ARROW = 46  # move gizmo: arrow length in pixels
GIZMO_HANDLE = 5  # half size of a gizmo handle square
GIZMO_MIN = 14  # half size of the scale box around a single key (or a flat row of keys)
GIZMO_COLOR = {"time": "#ff6b6b", "value": "#6bd66b", "free": "#ffcf40"}
ZONE_CURSORS = {"center": Qt.CursorShape.SizeAllCursor, "arrow_t": Qt.CursorShape.SizeHorCursor,
                "arrow_v": Qt.CursorShape.SizeVerCursor, "l": Qt.CursorShape.SizeHorCursor,
                "r": Qt.CursorShape.SizeHorCursor, "t": Qt.CursorShape.SizeVerCursor,
                "b": Qt.CursorShape.SizeVerCursor, "tl": Qt.CursorShape.SizeFDiagCursor,
                "br": Qt.CursorShape.SizeFDiagCursor, "tr": Qt.CursorShape.SizeBDiagCursor,
                "bl": Qt.CursorShape.SizeBDiagCursor}
TANGENTS = (("Auto", "auto"), ("Spline", "spline"), ("Clamped", "clamped"), ("Linear", "linear"),
            ("Flat", "flat"), ("Plateau", "plateau"), ("Stepped", "stepped"))

Mod = Qt.KeyboardModifier


class GraphView(QWidget):
    selection_changed = Signal()
    tool_changed = Signal(str)
    weighted_changed = Signal(bool)

    def __init__(self, state: EditorState, sheet, parent=None):
        super().__init__(parent)
        self.state = state
        self.sheet = sheet  # the dopesheet: shared key selection, time zoom and scroll
        self.v_min, self.v_max = -1.0, 1.0
        self._fitted_for: tuple | None = None
        self.hidden: set[tuple[KeyRef, int]] = set()
        # Channels picked in the graph; a key selected in the dopesheet (no entry here) has all its
        # channels selected.
        self._channel_sel: set[tuple[KeyRef, int]] = set()
        self._sel_index: tuple[int, int, dict[KeyRef, set[int]]] | None = None  # cached per-key channels
        self.tool = "move"
        self.weighted = True  # Spine handles are free in length, so weighted is the natural default
        self._own_change = False
        self._hits: list[tuple[str, QPointF, tuple]] = []
        self._legend: list[tuple[QRectF, tuple[KeyRef, int]]] = []
        self._drag: dict | None = None
        self.setMinimumHeight(60)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        for sig in (state.document_changed, state.time_changed, state.mode_changed, state.selection_changed):
            sig.connect(self.update)
        sheet.selection_changed.connect(self._sheet_selection_changed)

    # --- what is shown ---------------------------------------------------------------------
    def rows(self) -> list[KeyRef]:
        st = self.state
        if not st.animation:
            return []
        all_rows = [row for row, _ in st.doc.timeline_rows(st.animation)
                    if tl40.channel_names(row.group, row.timeline)]
        picked = {(r.group, r.owner, r.timeline) for r in self.sheet.selected}
        if picked:
            return [r for r in all_rows if (r.group, r.owner, r.timeline) in picked]
        sel = st.selection
        groups = {"bone": "bones", "slot": "slots", "ik": "ik", "transform": "transform", "path": "path"}
        group = groups.get(sel.kind or "")
        if group is None:
            return []
        return [r for r in all_rows if r.group == group and r.owner == sel.name
                or group == "slots" and r.group == "deform" and r.owner.split("\n")[0] == sel.name]

    def _channels(self):
        """(row, channel index, name, keys, values per key) for every visible channel."""
        out = []
        doc, anim = self.state.doc, self.state.animation
        for row in self.rows():
            keys = doc.timeline_keys(anim, row)
            values = [doc.key_channels(row, k) for k in keys]
            for c, name in enumerate(tl40.channel_names(row.group, row.timeline)):
                out.append((row, c, name, keys, [v[c] for v in values]))
        return out

    # --- selection -------------------------------------------------------------------------
    @property
    def channel_sel(self) -> set[tuple[KeyRef, int]]:
        return self._channel_sel

    @channel_sel.setter
    def channel_sel(self, pairs: set[tuple[KeyRef, int]]) -> None:
        self._channel_sel = set(pairs)
        self._sel_index = None

    def _channels_by_key(self) -> dict[KeyRef, set[int]]:
        """The picked channels of each key, built once per selection (painting and the gizmo ask
        for every visible key)."""
        sel = self._channel_sel
        cached = self._sel_index
        if cached is None or cached[0] != id(sel) or cached[1] != len(sel):
            index: dict[KeyRef, set[int]] = {}
            for r, c in sel:
                index.setdefault(r, set()).add(c)
            cached = self._sel_index = (id(sel), len(sel), index)
        return cached[2]

    def is_selected(self, ref: KeyRef, c: int) -> bool:
        if ref not in self.sheet.selected:
            return False
        picked = self._channels_by_key().get(ref)
        return picked is None or c in picked  # a key with no picked channels is selected whole

    def selected_channels(self) -> list[tuple[KeyRef, int]]:
        """Selected (key, channel) pairs on the shown, not hidden channels."""
        out = []
        if not self.sheet.selected:
            return out
        for row, c, _, keys, _ in self._channels():
            if (row, c) in self.hidden:
                continue
            for k in keys:
                ref = KeyRef(row.group, row.owner, row.timeline, k.get("time", 0))
                if self.is_selected(ref, c):
                    out.append((ref, c))
        return out

    def _all_pairs(self) -> set[tuple[KeyRef, int]]:
        return {(KeyRef(row.group, row.owner, row.timeline, k.get("time", 0)), c)
                for row, c, _, keys, _ in self._channels() if (row, c) not in self.hidden for k in keys}

    def set_channel_selection(self, pairs: set[tuple[KeyRef, int]]) -> None:
        """Select exactly these (key, channel) pairs (keys elsewhere, e.g. events picked in the
        dopesheet, stay selected)."""
        shown = {(r.group, r.owner, r.timeline) for r in self.rows()}
        keep = {r for r in self.sheet.selected if (r.group, r.owner, r.timeline) not in shown}
        self.channel_sel = set(pairs)
        self.sheet.selected = keep | {r for r, _ in pairs}
        self._changed_selection()

    def _current_pairs(self) -> set[tuple[KeyRef, int]]:
        return set(self.selected_channels())

    def _combine(self, pairs: set[tuple[KeyRef, int]], modifiers) -> set[tuple[KeyRef, int]]:
        """Maya's rule: Shift toggles, Ctrl removes, Ctrl+Shift adds, no modifier replaces."""
        shift, ctrl = bool(modifiers & Mod.ShiftModifier), bool(modifiers & Mod.ControlModifier)
        current = self._current_pairs()
        if shift and ctrl:
            return current | pairs
        if ctrl:
            return current - pairs
        if shift:
            return current ^ pairs
        return set(pairs)

    def _sheet_selection_changed(self) -> None:
        if not self._own_change:  # picked in the dopesheet: whole keys
            self.channel_sel = set()
        self.update()

    def select_all(self) -> None:
        self.set_channel_selection(self._all_pairs())

    # --- mapping ---------------------------------------------------------------------------
    def value_to_y(self, v: float) -> float:
        top, h = RULER_H + 10, max(10.0, self.height() - RULER_H - 20)
        span = (self.v_max - self.v_min) or 1.0
        return top + (self.v_max - v) / span * h

    def y_to_value(self, y: float) -> float:
        top, h = RULER_H + 10, max(10.0, self.height() - RULER_H - 20)
        return self.v_max - (y - top) / h * ((self.v_max - self.v_min) or 1.0)

    def _time_at(self, x: float) -> float:
        """The time at screen x, not clamped at 0 (left of time 0 is negative)."""
        sheet = self.sheet
        return (x - sheet.time_to_x(0)) / (sheet.fps * sheet.frame_px)

    def _px_per_value(self) -> float:
        return max(10.0, self.height() - RULER_H - 20) / ((self.v_max - self.v_min) or 1.0)

    def fit(self, selected: bool = False, frame_time: bool = False) -> None:
        """Fit the values (and with frame_time the time) of every channel, or only the selected keys."""
        lo, hi = math.inf, -math.inf
        t_lo, t_hi = math.inf, -math.inf
        sel = set(self.selected_channels()) if selected else set()
        for row, c, _, keys, values in self._channels():
            if (row, c) in self.hidden:
                continue
            for i, k in enumerate(keys):
                t = k.get("time", 0)
                if sel and (KeyRef(row.group, row.owner, row.timeline, t), c) not in sel:
                    continue
                v = values[i] if row.group != "deform" else 0.0
                lo, hi, t_lo, t_hi = min(lo, v), max(hi, v), min(t_lo, t), max(t_hi, t)
                h = cv.channel_handles(k.get("curve"), c) if i + 1 < len(keys) else None
                if h is not None and row.group != "deform" and not sel:
                    lo, hi = min(lo, h[1], h[3]), max(hi, h[1], h[3])
        if lo is math.inf:
            lo, hi = -1.0, 1.0
        if hi - lo < 1e-6:
            lo, hi = lo - 1, hi + 1
        pad = (hi - lo) * 0.08
        self.v_min, self.v_max = lo - pad, hi + pad
        if frame_time and t_lo is not math.inf:
            sheet = self.sheet
            span = max(t_hi - t_lo, 1 / sheet.fps)
            width = max(50.0, self.width() - NAME_W - 40)
            sheet.frame_px = max(2.0, min(80.0, width / (span * sheet.fps)))
            sheet.scroll_x = max(0.0, t_lo * sheet.fps * sheet.frame_px - 16)
            sheet.update()
        self.update()

    def _segment_value(self, row: KeyRef, keys, values, c: int, t: float) -> float:
        i = cv.find_segment(keys, t)
        if i is None:
            return values[0]
        if i + 1 >= len(keys):
            return values[-1]
        if row.group == "deform":  # blend 0..1 within each segment, drawn as such
            return cv.segment_value(keys[i], keys[i + 1], t, 0, 0.0, 1.0)
        return cv.segment_value(keys[i], keys[i + 1], t, c, values[i], values[i + 1])

    # --- painting --------------------------------------------------------------------------
    def paintEvent(self, event) -> None:
        signature = (self.state.animation, tuple(self.rows()))
        if signature != self._fitted_for:
            self._fitted_for = signature
            self.fit()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.fillRect(self.rect(), QColor("#1f2126"))
        self.sheet.paint_ruler(p, self.width(), self.height())
        self._paint_value_grid(p)
        self._hits, self._legend = [], []
        channels = self._channels()
        x0, x1 = NAME_W, self.width()
        for n, (row, c, name, keys, values) in enumerate(channels):
            color = QColor(PALETTE[(c if len(channels) <= len(PALETTE) else n) % len(PALETTE)])
            ly = RULER_H + 6 + n * 18
            hidden = (row, c) in self.hidden
            parts = [row.owner.replace("\n", " / "), row.timeline, name]
            label = " · ".join(dict.fromkeys(p for p in parts if p))  # "arm · rotate", "arm · translate · x"
            rect = QRectF(6, ly, NAME_W - 12, 16)
            self._legend.append((rect, (row, c)))
            p.setPen(QColor(color) if not hidden else QColor("#5a5e66"))
            p.drawText(rect, Qt.AlignmentFlag.AlignVCenter, ("○ " if hidden else "● ") + label)
            if hidden or not keys:
                continue
            path = QPainterPath()
            for px in range(int(x0), int(x1) + 1, 2):
                t = self.sheet.x_to_time(px)
                y = self.value_to_y(self._segment_value(row, keys, values, c, t))
                if px == int(x0):
                    path.moveTo(px, y)
                else:
                    path.lineTo(px, y)
            p.setPen(QPen(color, 1.6))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawPath(path)
            for i, k in enumerate(keys):
                t = k.get("time", 0)
                ref = KeyRef(row.group, row.owner, row.timeline, t)
                value = values[i] if row.group != "deform" else 0.0
                pt = QPointF(self.sheet.time_to_x(t), self.value_to_y(value))
                if pt.x() < NAME_W:
                    continue
                is_sel = self.is_selected(ref, c)
                if is_sel:
                    self._paint_handles(p, row, c, keys, values, i, color)
                p.setPen(QPen(QColor("#000"), 1))
                p.setBrush(QColor("#ffcf40") if is_sel else color)
                p.drawRect(QRectF(pt.x() - POINT_R, pt.y() - POINT_R, POINT_R * 2, POINT_R * 2))
                self._hits.append(("key", pt, (row, c, i)))
        x = self.sheet.time_to_x(self.state.time)
        if x >= NAME_W:
            p.setPen(QPen(QColor("#ff5c5c"), 2))
            p.drawLine(QPointF(x, 0), QPointF(x, self.height()))
        p.setPen(QColor(255, 255, 255, 40))
        p.drawLine(QPointF(NAME_W, 0), QPointF(NAME_W, self.height()))
        self._paint_gizmo(p)
        if self._drag and self._drag.get("box"):
            p.setPen(QPen(QColor("#ffcf40"), 1, Qt.PenStyle.DashLine))
            p.setBrush(QColor(255, 207, 64, 30))
            p.drawRect(self._box_rect())
        if channels:
            p.setPen(QColor("#9aa0aa"))
            tool = "Move (W)" if self.tool == "move" else "Scale (R)"
            p.drawText(QRectF(NAME_W, RULER_H + 2, self.width() - NAME_W - 8, 16),
                       Qt.AlignmentFlag.AlignRight, tool + (" · weighted" if self.weighted else ""))
        else:
            p.setPen(QColor("#9aa0aa"))
            p.drawText(QRectF(NAME_W, RULER_H, self.width() - NAME_W, self.height() - RULER_H),
                       Qt.AlignmentFlag.AlignCenter,
                       "Select keys in the dopesheet, or a bone, slot or IK constraint with keys")
        p.end()

    def _paint_value_grid(self, p: QPainter) -> None:
        span = self.v_max - self.v_min
        if span <= 0:
            return
        step = 10 ** math.floor(math.log10(span / 4))
        for mult in (1, 2, 5, 10):
            if span / (step * mult) <= 8:
                step *= mult
                break
        v = math.ceil(self.v_min / step) * step
        while v <= self.v_max:
            y = self.value_to_y(v)
            p.setPen(QColor(255, 255, 255, 45 if abs(v) < step / 2 else 18))
            p.drawLine(QPointF(NAME_W, y), QPointF(self.width(), y))
            p.setPen(QColor("#7d828c"))
            p.drawText(QPointF(NAME_W + 4, y - 2), f"{v:g}")
            v += step

    @staticmethod
    def _segment_handles(row, c, keys, i):
        """Absolute handles of the segment starting at key i, or None (linear, stepped, last key)."""
        if i + 1 >= len(keys):
            return None
        return cv.channel_handles(keys[i].get("curve"), c if row.group != "deform" else 0)

    def _paint_handles(self, p, row, c, keys, values, i, color) -> None:
        """The key's outgoing handle and the previous segment's incoming handle. Deform segments
        blend 0 -> 1, so their handles are drawn on that scale."""
        def at(t, v):
            return QPointF(self.sheet.time_to_x(t), self.value_to_y(v))

        for seg, end in ((i, 0), (i - 1, 1)):
            if seg < 0:
                continue
            h = self._segment_handles(row, c, keys, seg)
            if h is None:
                continue
            anchor_value = float(end) if row.group == "deform" else values[seg + end]
            anchor = at(keys[seg + end].get("time", 0), anchor_value)
            hp = at(h[2 * end], h[2 * end + 1])
            p.setPen(QPen(QColor(255, 255, 255, 120), 1))
            p.drawLine(anchor, hp)
            p.setBrush(QColor("#1f2126"))
            p.setPen(QPen(color, 1.4))
            p.drawEllipse(hp, HANDLE_R, HANDLE_R)
            self._hits.append(("handle", hp, (row, c, seg, end)))

    # --- gizmo -----------------------------------------------------------------------------
    def _selection_rect(self) -> QRectF | None:
        """Screen box around the selected keys (None when nothing selected is shown)."""
        xs, ys = [], []
        for row, c, _, keys, values in self._channels():
            if (row, c) in self.hidden:
                continue
            for i, k in enumerate(keys):
                t = k.get("time", 0)
                if self.is_selected(KeyRef(row.group, row.owner, row.timeline, t), c):
                    xs.append(self.sheet.time_to_x(t))
                    ys.append(self.value_to_y(values[i] if row.group != "deform" else 0.0))
        if not xs:
            return None
        return QRectF(QPointF(min(xs), min(ys)), QPointF(max(xs), max(ys)))

    def gizmo(self) -> list[tuple[str, QRectF, str | None, QPointF | None]]:
        """The tool's gizmo around the selected keys: (zone, hit rect, axis, scale pivot).
        Move: a centre square (free) and arrows for time and value. Scale: a box with corner
        handles (both directions) and edge handles (one direction); the pivot is the opposite side.
        A direction in which the selection has no size (one key, keys at one time) gets no handles."""
        if self._drag and (self._drag.get("box") or "handle" in self._drag):
            return []
        rect = self._selection_rect()
        if rect is None or rect.right() < NAME_W:
            return []
        h = GIZMO_HANDLE
        c = rect.center()

        def square(pt: QPointF, r: float) -> QRectF:
            return QRectF(pt.x() - r, pt.y() - r, 2 * r, 2 * r)

        if self.tool == "move":
            return [("center", square(c, h + 2), None, None),
                    ("arrow_t", QRectF(c.x() + 8, c.y() - 6, GIZMO_ARROW - 4, 12), "time", None),
                    ("arrow_v", QRectF(c.x() - 6, c.y() - GIZMO_ARROW + 4, 12, GIZMO_ARROW - 12), "value", None)]
        box = self._scale_box(rect)
        left, right, top, bottom = box.left(), box.right(), box.top(), box.bottom()
        cx, cy = box.center().x(), box.center().y()
        points = {"tl": (QPointF(left, top), QPointF(right, bottom), None),
                  "tr": (QPointF(right, top), QPointF(left, bottom), None),
                  "bl": (QPointF(left, bottom), QPointF(right, top), None),
                  "br": (QPointF(right, bottom), QPointF(left, top), None),
                  "l": (QPointF(left, cy), QPointF(right, cy), "time"),
                  "r": (QPointF(right, cy), QPointF(left, cy), "time"),
                  "t": (QPointF(cx, top), QPointF(cx, bottom), "value"),
                  "b": (QPointF(cx, bottom), QPointF(cx, top), "value")}
        flat_t, flat_v = rect.width() < 1, rect.height() < 1
        out = []
        for zone, (pt, pivot, axis) in points.items():
            if flat_t and axis != "value" or flat_v and axis != "time":
                continue
            out.append((zone, square(pt, h + 1), axis, pivot))
        return out

    @staticmethod
    def _scale_box(rect: QRectF) -> QRectF:
        box = rect.adjusted(-8, -8, 8, 8)
        if box.width() < 2 * GIZMO_MIN:
            grow = GIZMO_MIN - box.width() / 2
            box.adjust(-grow, 0, grow, 0)
        if box.height() < 2 * GIZMO_MIN:
            grow = GIZMO_MIN - box.height() / 2
            box.adjust(0, -grow, 0, grow)
        return box

    def _gizmo_hit(self, pos: QPointF):
        for zone, rect, axis, pivot in self.gizmo():
            if rect.adjusted(-2, -2, 2, 2).contains(pos):
                return zone, axis, pivot
        return None

    def _paint_gizmo(self, p: QPainter) -> None:
        zones = self.gizmo()
        if not zones:
            return
        rect = self._selection_rect()
        active = self._drag.get("zone") if self._drag else None
        if self.tool == "move":
            c = rect.center()
            if rect.width() >= 1 or rect.height() >= 1:
                p.setPen(QPen(QColor(255, 207, 64, 90), 1, Qt.PenStyle.DashLine))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawRect(rect.adjusted(-6, -6, 6, 6))
            for zone, d, color in (("arrow_t", QPointF(1, 0), GIZMO_COLOR["time"]),
                                   ("arrow_v", QPointF(0, -1), GIZMO_COLOR["value"])):
                end = c + d * GIZMO_ARROW
                col = QColor("#ffffff") if active == zone else QColor(color)
                p.setPen(QPen(col, 2))
                p.drawLine(c, end)
                n = QPointF(-d.y(), d.x())
                p.setBrush(col)
                p.drawPolygon(QPolygonF([end + d * 9, end + n * 5, end - n * 5]))
            p.setPen(QPen(QColor("#000"), 1))
            p.setBrush(QColor("#ffffff") if active == "center" else QColor(GIZMO_COLOR["free"]))
            p.drawRect(QRectF(c.x() - GIZMO_HANDLE, c.y() - GIZMO_HANDLE, 2 * GIZMO_HANDLE, 2 * GIZMO_HANDLE))
            return
        p.setPen(QPen(QColor(255, 207, 64, 170), 1))
        p.setBrush(QColor(255, 207, 64, 18))
        p.drawRect(self._scale_box(rect))
        for zone, hit, axis, _ in zones:
            p.setPen(QPen(QColor("#000"), 1))
            p.setBrush(QColor("#ffffff") if active == zone else QColor(GIZMO_COLOR[axis or "free"]))
            p.drawRect(hit.adjusted(1, 1, -1, -1))

    # --- interaction -----------------------------------------------------------------------
    def _hit(self, pos: QPointF):
        """Nearest key point or handle within 8 px; a handle wins over a key it sits on."""
        best, best_d = None, 8.0
        for kind, pt, payload in self._hits:
            d = math.hypot(pt.x() - pos.x(), pt.y() - pos.y()) - (2 if kind == "handle" else 0)
            if d < best_d:
                best, best_d = (kind, payload), d
        return best

    def _box_rect(self) -> QRectF:
        return self._box_rect_of(self._drag)

    def pairs_in_rect(self, rect: QRectF) -> set[tuple[KeyRef, int]]:
        found = set()
        for kind, pt, payload in self._hits:
            if kind == "key" and rect.adjusted(-POINT_R, -POINT_R, POINT_R, POINT_R).contains(pt):
                row, c, i = payload
                keys = self.state.doc.timeline_keys(self.state.animation, row)
                if i < len(keys):
                    found.add((KeyRef(row.group, row.owner, row.timeline, keys[i].get("time", 0)), c))
        return found

    def mousePressEvent(self, event) -> None:
        pos = event.position()
        st = self.state
        mods = event.modifiers()
        button = event.button()
        if button == Qt.MouseButton.RightButton and mods & Mod.AltModifier:
            self._drag = {"zoom": True, "x": pos.x(), "y": pos.y(), "range": (self.v_min, self.v_max),
                          "frame_px": self.sheet.frame_px, "scroll": self.sheet.scroll_x,
                          # not clamped at 0 (as x_to_time is): a vertical-only zoom leaves the time axis alone
                          "pivot_t": self._time_at(pos.x()), "pivot_v": self.y_to_value(pos.y())}
            return
        if button == Qt.MouseButton.MiddleButton:
            if mods & Mod.AltModifier or not st.animation or not self.selected_channels():
                self._drag = {"pan": True, "x": pos.x(), "y": pos.y(), "scroll": self.sheet.scroll_x,
                              "range": (self.v_min, self.v_max)}
            else:
                self._start_transform(pos, constrain=bool(mods & Mod.ShiftModifier))
            return
        if button != Qt.MouseButton.LeftButton or not st.animation:
            return
        if pos.x() < NAME_W:
            for rect, item in self._legend:
                if rect.contains(pos):
                    self.hidden ^= {item}
                    self.update()
            return
        if pos.y() < RULER_H:
            self._drag = {"scrub": True}
            st.set_time(self.sheet.snap(self.sheet.x_to_time(pos.x())))
            return
        hit = self._hit(pos)
        zone = self._gizmo_hit(pos) if mods == Mod.NoModifier else None
        if zone is not None and (hit is None or hit[0] != "handle"):  # bezier handles win
            name, axis, pivot = zone
            self._start_transform(pos, constrain=False, axis=axis, pivot_px=pivot)
            if self._drag:
                self._drag["zone"] = name
                if hit is not None:  # a key under the gizmo: a click without a drag selects just it
                    _, c, i = hit[1]
                    row = hit[1][0]
                    keys = st.doc.timeline_keys(st.animation, row)
                    if i < len(keys):
                        self._drag["click"] = (KeyRef(row.group, row.owner, row.timeline, keys[i].get("time", 0)), c)
                        self._drag["click_time"] = True
            self.update()
            return
        if hit is None:  # empty space: box select; a plain one replaces the selection on release, so
            # the rows shown because of the selection (and their keys) stay while dragging
            self._drag = {"box": True, "x0": pos.x(), "y0": pos.y(), "x1": pos.x(), "y1": pos.y(), "mods": mods}
            return
        kind, payload = hit
        row = payload[0]
        keys = st.doc.timeline_keys(st.animation, row)
        if kind == "key":
            _, c, i = payload
            pair = (KeyRef(row.group, row.owner, row.timeline, keys[i].get("time", 0)), c)
            if mods & (Mod.ShiftModifier | Mod.ControlModifier):
                self.set_channel_selection(self._combine({pair}, mods))
                return
            already = self.is_selected(*pair)
            if not already:
                self.set_channel_selection({pair})
            st.set_time(pair[0].time)
            self._start_transform(pos, constrain=False)
            if already and self._drag:  # a click without a drag then selects just this key
                self._drag["click"] = pair
        else:
            self._start_handle_drag(payload, pos)

    def _start_transform(self, pos: QPointF, constrain: bool, axis: str | None = None,
                         pivot_px: QPointF | None = None) -> None:
        """Start moving or scaling the selected keys. axis fixes the direction (gizmo arrows and
        edges); pivot_px scales by the ratio of distances to that point (gizmo box handles)."""
        st = self.state
        items = self.selected_channels()
        if not items:
            return
        orig = {}
        for ref, c in items:
            if ref.group == "deform":
                continue
            k = st.doc.key_at(st.animation, ref)
            if k is not None:
                orig[(ref, c)] = st.doc.key_channels(ref, k)[c]
        pivot = pivot_px if pivot_px is not None else pos
        self._drag = {"xf": self.tool, "doc": st.doc, "x": pos.x(), "y": pos.y(), "items": items, "orig": orig,
                      # not clamped at 0: a pivot left of time 0 still scales correctly
                      "pivot_t": self._time_at(pivot.x()),
                      "pivot_v": self.y_to_value(pivot.y()), "pivot_px": pivot_px,
                      "constrain": constrain, "axis": axis, "started": False, "start": None,
                      "other": set(self.sheet.selected) - {r for r, _ in items}}

    def _start_handle_drag(self, payload, pos: QPointF) -> None:
        """Drag one handle; with unified tangents (handles in one line, not broken) the key's other
        handle turns with it and keeps its length."""
        st = self.state
        row, c, seg, end = payload
        keys = st.doc.timeline_keys(st.animation, row)
        ref = KeyRef(row.group, row.owner, row.timeline, keys[seg].get("time", 0))
        ch = c if row.group != "deform" else 0
        drag = {"handle": (ref, c, end), "doc": st.doc, "x": pos.x(), "y": pos.y(), "started": False,
                "mirror": None}
        owner = seg + end  # the key the handle belongs to
        other_seg, other_end = (seg - 1, 1) if end == 0 else (seg + 1, 0)
        h = cv.channel_handles(keys[seg].get("curve"), ch)
        if h is not None:
            drag["width"] = abs(h[2 * end] - keys[owner].get("time", 0))
        if (row.group != "deform" and 0 <= other_seg and other_seg + 1 < len(keys) and h is not None
                and not st.doc.tangents_broken(st.animation, KeyRef(row.group, row.owner, row.timeline,
                                                                    keys[owner].get("time", 0)), c)):
            oh = cv.channel_handles(keys[other_seg].get("curve"), ch)
            if oh is not None:
                kt = keys[owner].get("time", 0)
                kv = st.doc.key_channels(row, keys[owner])[c]
                a1 = self._screen_angle(h[2 * end] - kt, h[2 * end + 1] - kv)
                a2 = self._screen_angle(kt - oh[2 * other_end], kv - oh[2 * other_end + 1])
                if a1 is not None and a2 is not None and abs(a1 - a2) <= UNIFIED_DEG:
                    other_ref = KeyRef(row.group, row.owner, row.timeline, keys[other_seg].get("time", 0))
                    drag["mirror"] = (other_ref, other_end, abs(oh[2 * other_end] - kt), kt, kv)
        self._drag = drag

    def _screen_angle(self, dt: float, dv: float) -> float | None:
        """Angle in degrees on screen of a (time, value) direction pointing forward in time."""
        dx = dt * self.sheet.fps * self.sheet.frame_px
        dy = dv * self._px_per_value()
        if abs(dx) < 1e-9 and abs(dy) < 1e-9:
            return None
        if dx < 0:
            dx, dy = -dx, -dy
        return math.degrees(math.atan2(dy, dx))

    def mouseMoveEvent(self, event) -> None:
        d = self._drag
        pos = event.position()
        if not d:  # hovering: the gizmo zone under the mouse shows its cursor
            zone = self._gizmo_hit(pos)
            if zone is not None:
                self.setCursor(ZONE_CURSORS[zone[0]])
            else:
                self.unsetCursor()
            return
        st = self.state
        if self._edited_elsewhere(d):  # another skeleton, or an edit (K, Delete, undo...) mid-drag:
            self._drag = None  # keep what is there; never restore the drag's old snapshot over it
            return
        if d.get("pan"):
            self.sheet.scroll_x = max(0.0, d["scroll"] - (pos.x() - d["x"]))
            lo, hi = d["range"]
            dv = (pos.y() - d["y"]) / max(10.0, self.height() - RULER_H - 20) * (hi - lo)
            self.v_min, self.v_max = lo + dv, hi + dv
            self.sheet.update()
            self.update()
            return
        if d.get("zoom"):
            fx = 2 ** ((pos.x() - d["x"]) / SCALE_PX)
            fy = 2 ** ((pos.y() - d["y"]) / SCALE_PX)
            sheet = self.sheet
            sheet.frame_px = max(2.0, min(80.0, d["frame_px"] * fx))
            sheet.scroll_x = max(0.0, d["pivot_t"] * sheet.fps * sheet.frame_px - (d["x"] - NAME_W - 8))
            lo, hi = d["range"]
            v = d["pivot_v"]
            self.v_min, self.v_max = v + (lo - v) * fy, v + (hi - v) * fy
            sheet.update()
            self.update()
            return
        if d.get("scrub"):
            st.set_time(self.sheet.snap(self.sheet.x_to_time(pos.x())))
            return
        if d.get("box"):
            d["x1"], d["y1"] = pos.x(), pos.y()
            self.update()
            return
        try:
            if "xf" in d:
                self._drag_transform(d, pos)
            elif "handle" in d:
                self._drag_handle(d, pos)
        except EditorError as exc:
            self._drag = None
            QMessageBox.warning(self, "Anim2D", str(exc))

    def _drag_transform(self, d: dict, pos: QPointF) -> None:
        st = self.state
        dx, dy = pos.x() - d["x"], pos.y() - d["y"]
        axis = d["axis"]
        if not d["started"]:
            if abs(dx) < DRAG_PX and abs(dy) < DRAG_PX:
                return
            if d["constrain"] and axis is None:
                axis = "time" if abs(dx) >= abs(dy) else "value"
        if axis == "time":
            dy = 0.0
        elif axis == "value":
            dx = 0.0
        sheet = self.sheet
        times: dict[KeyRef, float] = {}
        values: dict[tuple[KeyRef, int], float] = {}
        if d["xf"] == "move":
            # As in the dopesheet, the shift is snapped to whole frames (not each key), so the keys
            # keep their spacing and off-frame keys never land on one frame; it stops where the
            # earliest key reaches 0.
            dt = sheet.snap(dx / (sheet.fps * sheet.frame_px))
            dt = max(dt, -min(ref.time for ref, _ in d["items"]))
            dv = self.y_to_value(d["y"] + dy) - self.y_to_value(d["y"])
            for ref, c in d["items"]:
                if dx:
                    times[ref] = round(ref.time + dt, 4)
                if (ref, c) in d["orig"] and dy:
                    values[(ref, c)] = d["orig"][(ref, c)] + dv
        else:
            px = d["pivot_px"]
            if px is not None:  # gizmo handle: the handle follows the mouse
                ox, oy = d["x"] - px.x(), d["y"] - px.y()
                sx = max(0.0, (pos.x() - px.x()) / ox) if abs(ox) > 1 and dx else 1.0
                sy = (pos.y() - px.y()) / oy if abs(oy) > 1 and dy else 1.0
            else:
                sx, sy = 2 ** (dx / SCALE_PX), 2 ** (-dy / SCALE_PX)
            pt, pv = d["pivot_t"], d["pivot_v"]
            if dx:
                sx = self._clamp_time_scale(pt, sx, [ref.time for ref, _ in d["items"]])
            for ref, c in d["items"]:
                if dx:
                    times[ref] = max(0.0, round(pt + (ref.time - pt) * sx, 4))
                if (ref, c) in d["orig"] and dy:
                    values[(ref, c)] = pv + (d["orig"][(ref, c)] - pv) * sy
        if not d["started"]:
            # Record the edit only once it changes something (a time-only drag moved straight up
            # changes nothing): until then the drag stays pending and redo is kept.
            if not any(abs(t - r.time) >= 1e-4 for r, t in times.items()) and \
                    not any(abs(v - d["orig"][item]) > 1e-9 for item, v in values.items()):
                return
            st.doc.checkpoint("Scale keys" if d["xf"] == "scale" else "Move keys")
            d["rev"] = st.doc.revision
            d["start"] = st.doc.state_snapshot()
            d["started"] = True
            d["axis"] = axis
        st.doc.restore_snapshot(d["start"])
        moved = st.doc.transform_keys(st.animation, times, values, record=False)
        self._own_change = True
        try:
            self.channel_sel = {(moved.get(r, r), c) for r, c in d["items"]}
            self.sheet.selected = d["other"] | {r for r, _ in self.channel_sel}
            self.sheet.selection_changed.emit()
        finally:
            self._own_change = False
        self.sheet.update()
        self.update()

    @staticmethod
    def _clamp_time_scale(pivot: float, sx: float, times: list[float]) -> float:
        """The time scale nearest sx that keeps every key at or after 0 (pivot + (t - pivot) * s >= 0),
        so keys never pile up at 0 and replace each other; 1 if no scale can."""
        lo, hi = 0.0, math.inf
        for t in times:
            if t < pivot:
                hi = min(hi, pivot / (pivot - t))
            elif t > pivot and pivot < 0:
                lo = max(lo, -pivot / (t - pivot))
            elif t == pivot and pivot < 0:
                return 1.0
        if lo > hi:
            return 1.0
        return min(max(sx, lo), hi)

    def _drag_handle(self, d: dict, pos: QPointF) -> None:
        st = self.state
        ref, c, end = d["handle"]
        keys = st.doc.timeline_keys(st.animation, ref)
        i = next(j for j, k in enumerate(keys) if abs(k.get("time", 0) - ref.time) < 1e-4)
        ch = c if ref.group != "deform" else 0
        current = cv.channel_handles(keys[i].get("curve"), ch)
        if current is None:
            return
        owner = keys[i + end]
        kt = owner.get("time", 0)
        kv = float(end) if ref.group == "deform" else st.doc.key_channels(ref, owner)[c]
        mt, mv = self.sheet.x_to_time(pos.x()), self.y_to_value(pos.y())
        side = 1 if end == 0 else -1  # the out handle points forward in time, the in handle back
        if not self.weighted and d.get("width"):
            off = (mt - kt) * side  # distance from the key in time, away from it (both handles)
            slope = (mv - kv) / off if off > 1e-6 else math.copysign(1e6, (mv - kv) or 1)
            w = d["width"]  # value change per unit away from the key: the handle stays on the pointer's side
            mt, mv = kt + side * w, kv + slope * w
        h = list(current)
        h[2 * end], h[2 * end + 1] = mt, mv
        t0, t1 = keys[i].get("time", 0), keys[i + 1].get("time", 0)
        h[0], h[2] = min(max(h[0], t0), t1), min(max(h[2], t0), t1)  # as set_key_handles clamps them
        if not d["started"] and [round(v, 5) for v in h] == [round(v, 5) for v in current]:
            return  # nothing changes yet: no undo step, redo kept
        if not d["started"]:
            st.doc.checkpoint("Edit curve")
            d["rev"] = st.doc.revision
            d["started"] = True
        st.doc.set_key_handles(st.animation, ref, ch, tuple(h), record=False)
        mirror = d.get("mirror")
        if mirror:
            other_ref, other_end, w2, kt, kv = mirror
            h = cv.channel_handles(st.doc.timeline_keys(st.animation, ref)[i].get("curve"), ch)
            off = (h[2 * end] - kt) * side
            if off > 1e-9:
                slope = (h[2 * end + 1] - kv) / (h[2 * end] - kt)
                others = st.doc.timeline_keys(st.animation, other_ref)
                j = next(n for n, k in enumerate(others) if abs(k.get("time", 0) - other_ref.time) < 1e-4)
                oh = list(cv.channel_handles(others[j].get("curve"), c))
                ot = kt - side * w2
                oh[2 * other_end], oh[2 * other_end + 1] = ot, kv + slope * (ot - kt)
                st.doc.set_key_handles(st.animation, other_ref, c, tuple(oh), record=False)

    def mouseReleaseEvent(self, event) -> None:
        d, self._drag = self._drag, None
        if d and self._edited_elsewhere(d):
            d = None  # the document changed under the drag: nothing to finish
        pos = event.position()
        moved = d is not None and (abs(pos.x() - d.get("x", pos.x())) >= 1 or abs(pos.y() - d.get("y", pos.y())) >= 1)
        if d and ("xf" in d or "handle" in d and (d.get("started") or moved)):
            try:  # the edit ends where the mouse is let go, not at the last move event
                if "xf" in d:
                    self._drag_transform(d, event.position())
                else:
                    self._drag_handle(d, event.position())
            except EditorError as exc:
                QMessageBox.warning(self, "Anim2D", str(exc))
        if d and d.get("zone"):
            self.update()
        if d and d.get("click") and not d.get("started"):
            self.set_channel_selection({d["click"]})
            if d.get("click_time"):
                self.state.set_time(d["click"][0].time)
        if d and d.get("box"):
            d["x1"], d["y1"] = event.position().x(), event.position().y()
            rect = self._box_rect_of(d)
            if rect.width() >= DRAG_PX or rect.height() >= DRAG_PX:
                self.set_channel_selection(self._combine(self.pairs_in_rect(rect), d["mods"]))
            elif not d["mods"] & (Mod.ShiftModifier | Mod.ControlModifier):
                self.set_channel_selection(set())  # a plain click in empty space clears the selection
            self.update()

    def _edited_elsewhere(self, d: dict) -> bool:
        """Whether the document changed under a drag by something other than the drag itself:
        another document, or (once the drag has recorded its undo step) any later recorded edit,
        undo, redo or skeleton switch."""
        doc = self.state.doc
        if "doc" in d and d["doc"] is not doc:
            return True
        return d.get("rev") is not None and doc.revision != d["rev"]

    def end_drag(self) -> None:
        """Stop a drag now (before undo or redo restores the document), so further mouse moves
        don't re-apply its edit on top of the restored state."""
        if self._drag is not None:
            self._drag = None
            self.unsetCursor()
            self.update()

    @staticmethod
    def _box_rect_of(d: dict) -> QRectF:
        return QRectF(QPointF(min(d["x0"], d["x1"]), min(d["y0"], d["y1"])),
                      QPointF(max(d["x0"], d["x1"]), max(d["y0"], d["y1"])))

    def mouseDoubleClickEvent(self, event) -> None:
        """Double-click a curve: add a key there without changing the motion."""
        pos = event.position()
        st = self.state
        if pos.x() < NAME_W or pos.y() < RULER_H or not st.animation:
            return
        t = self.sheet.snap(self.sheet.x_to_time(pos.x()))
        best = None
        for row, c, _, keys, values in self._channels():
            if (row, c) in self.hidden or not keys:
                continue
            y = self.value_to_y(self._segment_value(row, keys, values, c, self.sheet.x_to_time(pos.x())))
            if abs(y - pos.y()) < 8 and (best is None or abs(y - pos.y()) < best[1]):
                best = (row, abs(y - pos.y()))
        if best is None:
            return
        try:
            ref = st.doc.insert_key(st.animation, best[0], t)
        except EditorError as exc:
            QMessageBox.information(self, "Anim2D", str(exc))
            return
        self.channel_sel = set()
        self.sheet.selected = {ref}
        self._changed_selection()
        st.set_time(ref.time)

    # --- commands --------------------------------------------------------------------------
    def make_bezier(self) -> None:
        """Give the selected keys' segments straight-line bezier handles so they can be dragged."""
        st = self.state
        if not st.animation:
            return
        refs = [r for r in self.sheet.selected if tl40.channel_names(r.group, r.timeline)]
        if not refs:
            return
        st.doc.checkpoint("Make bezier")
        for ref in refs:
            keys = st.doc.timeline_keys(st.animation, ref)
            i = next((j for j, k in enumerate(keys) if abs(k.get("time", 0) - ref.time) < 1e-4), None)
            if i is None or i + 1 >= len(keys) or isinstance(keys[i].get("curve"), list):
                continue
            t0, t1 = keys[i].get("time", 0), keys[i + 1].get("time", 0)
            if ref.group == "deform":
                v0, v1 = 0.0, 1.0
            else:
                v0 = st.doc.key_channels(ref, keys[i])[0]
                v1 = st.doc.key_channels(ref, keys[i + 1])[0]
            st.doc.set_key_handles(st.animation, ref, 0, tuple(cv.to_absolute((1 / 3, 1 / 3, 2 / 3, 2 / 3),
                                                                             t0, v0, t1, v1)), record=False)
        st.doc.notify()

    def _require_selection(self) -> list[tuple[KeyRef, int]] | None:
        items = self.selected_channels()
        if not items or not self.state.animation:
            self.state.message.emit("Select keys in the graph first")
            return None
        return items

    def set_tangents(self, kind: str) -> None:
        items = self._require_selection()
        if items:
            try:
                self.state.doc.set_tangents(self.state.animation, items, kind)
            except EditorError as exc:
                QMessageBox.warning(self, "Anim2D", str(exc))

    def set_broken(self, broken: bool) -> None:
        items = self._require_selection()
        if items:
            self.state.doc.set_tangents_broken(self.state.animation, items, broken)

    def delete_selected_keys(self) -> None:
        """Delete the selected keys (whole keys: every channel of a picked key goes)."""
        self.end_drag()  # a drag in progress would bring the deleted keys back on its next move
        self.channel_sel = set()
        self.sheet.delete_selected()

    def shown_owner(self) -> str | None:
        """The bone, slot or constraint whose curves are shown, when they all belong to one."""
        owners = {r.owner.split("\n")[0] for r in self.rows()}
        return owners.pop() if len(owners) == 1 else None

    def delete_shown_keys(self) -> None:
        """Delete every key on the shown curves: all keys of the selected bone (or slot or
        constraint) in this animation, in one undo step."""
        st = self.state
        if not st.animation:
            return
        refs = [KeyRef(row.group, row.owner, row.timeline, k.get("time", 0))
                for row in self.rows() for k in st.doc.timeline_keys(st.animation, row)]
        if not refs:
            return
        self.end_drag()
        self.channel_sel = set()
        self.sheet.selected.clear()
        st.doc.delete_keys(st.animation, refs)
        self.sheet.selection_changed.emit()

    def set_tool(self, tool: str) -> None:
        self.tool = tool
        self.tool_changed.emit(tool)
        self.update()

    def set_weighted(self, on: bool) -> None:
        self.weighted = on
        self.weighted_changed.emit(on)
        self.update()

    def contextMenuEvent(self, event) -> None:
        if event.modifiers() & Mod.AltModifier or event.pos().x() < NAME_W:
            return
        menu = QMenu(self)
        has = bool(self.selected_channels())
        for label, kind in TANGENTS:
            action = QAction(f"Tangents: {label}", menu)
            action.setEnabled(has)
            action.triggered.connect(lambda _=False, k=kind: self.set_tangents(k))
            menu.addAction(action)
        menu.addSeparator()
        for label, slot in (("Break tangents", lambda: self.set_broken(True)),
                            ("Unify tangents", lambda: self.set_broken(False))):
            action = QAction(label, menu)
            action.setEnabled(has)
            action.triggered.connect(slot)
            menu.addAction(action)
        weighted = QAction("Weighted tangents", menu)
        weighted.setCheckable(True)
        weighted.setChecked(self.weighted)
        weighted.toggled.connect(self.set_weighted)
        menu.addAction(weighted)
        menu.addSeparator()
        delete = QAction("Delete selected keys (Del)", menu)
        delete.setEnabled(bool(self.sheet.selected))
        delete.triggered.connect(self.delete_selected_keys)
        menu.addAction(delete)
        owner = self.shown_owner()
        delete_all = QAction(f"Delete all keys of '{owner}' (Shift+Del)" if owner
                             else "Delete all shown keys (Shift+Del)", menu)
        delete_all.setEnabled(any(self._channels()))
        delete_all.triggered.connect(self.delete_shown_keys)
        menu.addAction(delete_all)
        menu.addSeparator()
        for label, slot in (("Frame selection (F)", lambda: self.fit(selected=True, frame_time=True)),
                            ("Frame all (A)", lambda: self.fit(frame_time=True)),
                            ("Select all keys", self.select_all)):
            action = QAction(label, menu)
            action.triggered.connect(slot)
            menu.addAction(action)
        menu.exec(event.globalPos())

    def wheelEvent(self, event) -> None:
        delta = event.angleDelta().y() or event.angleDelta().x()  # some mice report x while a modifier is held
        if not delta:
            return
        up = delta > 0
        if event.modifiers() & Mod.ControlModifier:
            # Ctrl + wheel stretches (up) or squashes (down) time around the cursor, like Maya
            self.sheet.zoom_time(1.2 ** (delta / 120), event.position().x())
            self.sheet.update()
            event.accept()
        else:
            factor = 1 / 1.2 if up else 1.2
            v = self.y_to_value(event.position().y())
            self.v_min, self.v_max = v + (self.v_min - v) * factor, v + (self.v_max - v) * factor
        self.update()

    GRAPH_KEYS = (Qt.Key.Key_F, Qt.Key.Key_A, Qt.Key.Key_W, Qt.Key.Key_R,
                  Qt.Key.Key_Delete, Qt.Key.Key_Backspace)

    def event(self, event) -> bool:
        # F, A, W, R and Delete (Shift+Delete) act on the graph while it has focus (the window's shortcuts otherwise).
        if (event.type() == QEvent.Type.ShortcutOverride and event.key() in self.GRAPH_KEYS
                and not event.modifiers() & (Mod.ControlModifier | Mod.AltModifier)):
            event.accept()
            return True
        return super().event(event)

    def keyPressEvent(self, event) -> None:
        key = event.key()
        plain = not event.modifiers() & (Mod.ControlModifier | Mod.AltModifier)
        if key == Qt.Key.Key_F and plain:
            self.fit(selected=bool(self.selected_channels()), frame_time=True)
        elif key == Qt.Key.Key_A and plain:
            self.fit(frame_time=True)
        elif key == Qt.Key.Key_W and plain:
            self.set_tool("move")
        elif key == Qt.Key.Key_R and plain:
            self.set_tool("scale")
        elif key == Qt.Key.Key_A and event.modifiers() & Mod.ControlModifier:
            self.select_all()
        elif key in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
            if event.modifiers() & Mod.ShiftModifier:
                self.delete_shown_keys()
            else:
                self.delete_selected_keys()
        else:
            super().keyPressEvent(event)

    def _changed_selection(self) -> None:
        self._own_change = True
        try:
            self.sheet.selection_changed.emit()
        finally:
            self._own_change = False
        self.selection_changed.emit()
        self.sheet.update()
        self.update()


class GraphPanel(QWidget):
    """The graph editor with its toolbar: tools, tangent types, break/unify, weighted, framing."""

    def __init__(self, graph: GraphView, parent=None):
        super().__init__(parent)
        self.graph = graph
        bar = QHBoxLayout()
        bar.setContentsMargins(4, 2, 4, 2)
        bar.setSpacing(2)
        self.tool_buttons = {}
        for tool, label, tip in (("move", "Move (W)", "Drag keys, or middle-drag, to move the selected keys. "
                                                       "Shift+middle-drag keeps the move to time or value"),
                                 ("scale", "Scale (R)", "Drag keys, or middle-drag, to scale the selected keys "
                                                        "around where you press. Shift+middle-drag keeps it to one direction")):
            b = self._button(label, tip, lambda _=False, t=tool: graph.set_tool(t), bar)
            b.setCheckable(True)
            self.tool_buttons[tool] = b
        bar.addSpacing(10)
        tips = {"auto": "Smooth, never overshoots the next key (where both keys are Auto or Plateau); "
                        "first, last and peak keys are flat",
                "spline": "Smooth through the keys (may overshoot)",
                "clamped": "Spline, but flat where neighbouring keys have the same value",
                "linear": "Straight towards each neighbouring key",
                "flat": "Horizontal tangents: the motion eases in and out at the key",
                "plateau": "Spline that never goes past the keyed values (where both keys are Auto or Plateau); "
                           "peaks, first and last keys flat",
                "stepped": "Hold the value until the next key (select all of a key's channels)"}
        for label, kind in TANGENTS:
            self._button(label, tips[kind], lambda _=False, k=kind: graph.set_tangents(k), bar)
        bar.addSpacing(10)
        self._button("Break", "Break tangents: the two handles of a key move on their own",
                     lambda: graph.set_broken(True), bar)
        self._button("Unify", "Unify tangents: the two handles stay in one line (lines them up now)",
                     lambda: graph.set_broken(False), bar)
        self.weighted_button = self._button("Weighted", "On: drag a handle to change its length and angle. "
                                                        "Off: a handle keeps its time offset from the key; "
                                                        "only its angle changes",
                                            graph.set_weighted, bar)
        self.weighted_button.setCheckable(True)
        self.weighted_button.setChecked(graph.weighted)
        bar.addSpacing(10)
        self._button("Delete keys", "Delete the selected keys (Del)", graph.delete_selected_keys, bar)
        self._button("Delete all", "Delete every key on the shown curves: all keys of the selected bone "
                                   "in this animation (Shift+Del)", graph.delete_shown_keys, bar)
        bar.addStretch(1)
        self._button("Frame all (A)", "Fit every curve in time and value", lambda: graph.fit(frame_time=True), bar)
        self._button("Frame sel (F)", "Fit the selected keys",
                     lambda: graph.fit(selected=bool(graph.selected_channels()), frame_time=True), bar)
        # the bar scrolls sideways when the window is narrow, so the window can be any size
        holder = QWidget()
        holder.setLayout(bar)
        scroll = QScrollArea()
        scroll.setWidget(holder)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        scroll.setFixedHeight(holder.sizeHint().height() + scroll.horizontalScrollBar().sizeHint().height())
        scroll.setMinimumWidth(40)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(scroll)
        layout.addWidget(graph, 1)
        graph.tool_changed.connect(self._show_tool)
        graph.weighted_changed.connect(self.weighted_button.setChecked)
        self._show_tool(graph.tool)

    @staticmethod
    def _button(label: str, tip: str, slot, bar) -> QToolButton:
        b = QToolButton()
        b.setText(label)
        b.setToolTip(tip)
        b.setAutoRaise(True)
        b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        if slot is not None:
            b.clicked.connect(slot)
        bar.addWidget(b)
        return b

    def _show_tool(self, tool: str) -> None:
        for name, b in self.tool_buttons.items():
            b.setChecked(name == tool)
