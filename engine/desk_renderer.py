"""Symmetric 1-point perspective Bongo-Cat-Mver renderer with live shoulder follow-through & constant-arc-length arms."""

from __future__ import annotations

import json
import math
import random
from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence, Tuple

from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import (
    QColor,
    QFont,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QPolygonF,
    QRadialGradient,
)

from core.models import AccessoryId, PetMood
from core.paths import RESOURCE_ROOT
from engine.animator import RenderPose
from engine.rig_renderer import ChibiRigRenderer
from engine.vfx import VfxEngine
from services.input_monitor import DeskInputSnapshot

DESK_BASE_W = 400
DESK_BASE_H = 360

_KB_COLS = 10
_KB_ROWS = 4

_DESK_DIR = RESOURCE_ROOT / "assets" / "desk"
_META_PATH = _DESK_DIR / "desk_meta.json"
_HOMU_PATH = RESOURCE_ROOT / "assets" / "accessories" / "homu_plush.png"

_INK = QColor(51, 27, 36)
_DESK_FRAME_TOP = QColor(110, 46, 73)
_DESK_FRAME_BOT = QColor(76, 30, 51)
_DESK_MAT_TOP = QColor(251, 241, 243)
_DESK_MAT_BOT = QColor(240, 217, 225)
_GOLD = QColor(233, 197, 137)
_CRIMSON = QColor(216, 56, 98)
_CRIMSON_SHADE = QColor(158, 32, 68)
_CRIMSON_CUFF = QColor(188, 36, 70)
_SLEEVE_TOP = QColor(68, 46, 56)
_SLEEVE_BOT = QColor(46, 28, 37)
_SLEEVE_SHEEN = QColor(124, 92, 108, 145)
_LEGEND_COLOR = QColor(138, 88, 110, 215)

_DEFAULT_META: Dict[str, object] = {
    "canvas_size": [400, 360],
    "desk_slope_deg": 4.4,
    "desk_base_tilt_deg": 2.0,
    "desk_quad": [[44.0, 236.0], [356.0, 260.0], [370.0, 338.0], [24.0, 311.5]],
    "desk_top_y": 248.0,
    "rig_rect": [24.0, -22.0, 352.0, 440.0],
    "pad_uv": [0.14, 0.13, 0.43, 0.86],
    "pad_quad": [[85.7, 249.22], [177.46, 256.27], [173.53, 312.17], [74.57, 304.59]],
    "kb_uv": [0.47, 0.13, 0.85, 0.87],
    "kb_quad": [[190.12, 257.25], [310.36, 266.49], [316.94, 323.93], [187.14, 313.99]],
    "homu_uv": [0.085, 0.16],
    "homu_h": 46.0,
    "ringbox_uv": [0.075, 0.78],
    "teacup_uv": [0.915, 0.34],
    "teacup_h": 36.0,
    "counter_uv": [0.5, 1.07],
}


@dataclass(frozen=True)
class _KeycapSpec:
    u0: float
    u1: float
    v_row: int  # 0 = top edge facing Luna (Spacebar), 3 = bottom edge facing viewer (Q..T, Esc)
    label: str
    accent: str  # "ivory", "blush", "crimson", "space"


_KEYCAP_LAYOUT: Tuple[_KeycapSpec, ...] = (
    # Row 0 (TOP edge — logical row 3)
    _KeycapSpec(0.01, 0.19, 0, "", "blush"),
    _KeycapSpec(0.20, 0.74, 0, "", "space"),
    _KeycapSpec(0.75, 0.99, 0, "", "blush"),
    # Row 1 (logical row 2)
    _KeycapSpec(0.01, 0.19, 1, "", "crimson"),
    _KeycapSpec(0.20, 0.355, 1, "B", "ivory"),
    _KeycapSpec(0.36, 0.515, 1, "V", "blush"),
    _KeycapSpec(0.52, 0.675, 1, "C", "ivory"),
    _KeycapSpec(0.68, 0.835, 1, "X", "blush"),
    _KeycapSpec(0.84, 0.99, 1, "Z", "ivory"),
    # Row 2 (logical row 1)
    _KeycapSpec(0.01, 0.19, 2, "", "blush"),
    _KeycapSpec(0.20, 0.355, 2, "G", "blush"),
    _KeycapSpec(0.36, 0.515, 2, "F", "ivory"),
    _KeycapSpec(0.52, 0.675, 2, "D", "blush"),
    _KeycapSpec(0.68, 0.835, 2, "S", "ivory"),
    _KeycapSpec(0.84, 0.99, 2, "A", "blush"),
    # Row 3 (BOTTOM edge — logical row 0)
    _KeycapSpec(0.01, 0.165, 3, "T", "ivory"),
    _KeycapSpec(0.17, 0.325, 3, "R", "blush"),
    _KeycapSpec(0.33, 0.485, 3, "E", "ivory"),
    _KeycapSpec(0.49, 0.645, 3, "W", "blush"),
    _KeycapSpec(0.65, 0.805, 3, "Q", "ivory"),
    _KeycapSpec(0.815, 0.99, 3, "", "crimson"),
)


@dataclass
class _DeskSpark:
    x: float
    y: float
    vx: float
    vy: float
    age: float
    life: float
    color: QColor


def _bilerp_quad(quad: Sequence[Sequence[float]], u: float, v: float) -> QPointF:
    tl, tr, br, bl = quad[0], quad[1], quad[2], quad[3]
    top_x = float(tl[0]) + (float(tr[0]) - float(tl[0])) * u
    top_y = float(tl[1]) + (float(tr[1]) - float(tl[1])) * u
    bot_x = float(bl[0]) + (float(br[0]) - float(bl[0])) * u
    bot_y = float(bl[1]) + (float(br[1]) - float(bl[1])) * u
    return QPointF(top_x + (bot_x - top_x) * v, top_y + (bot_y - top_y) * v)


def _rounded_quad_path(quad: Sequence[Sequence[float]], r_frac: float = 0.08, dy: float = 0.0, dx: float = 0.0) -> QPainterPath:
    pts = [QPointF(float(pt[0]) + dx, float(pt[1]) + dy) for pt in quad]
    n = len(pts)
    path = QPainterPath()
    for i in range(n):
        prev_p = pts[(i - 1) % n]
        cur_p = pts[i]
        next_p = pts[(i + 1) % n]
        in_len = math.hypot(cur_p.x() - prev_p.x(), cur_p.y() - prev_p.y())
        out_len = math.hypot(next_p.x() - cur_p.x(), next_p.y() - cur_p.y())
        rad = min(in_len, out_len) * r_frac
        p_in = QPointF(
            cur_p.x() + (prev_p.x() - cur_p.x()) * (rad / max(1e-4, in_len)),
            cur_p.y() + (prev_p.y() - cur_p.y()) * (rad / max(1e-4, in_len)),
        )
        p_out = QPointF(
            cur_p.x() + (next_p.x() - cur_p.x()) * (rad / max(1e-4, out_len)),
            cur_p.y() + (next_p.y() - cur_p.y()) * (rad / max(1e-4, out_len)),
        )
        if i == 0:
            path.moveTo(p_in)
        else:
            path.lineTo(p_in)
        path.quadTo(cur_p, p_out)
    path.closeSubpath()
    return path


def _point_in_poly(pt: QPointF, poly: Sequence[Sequence[float]]) -> bool:
    inside = False
    n = len(poly)
    px, py = pt.x(), pt.y()
    j = n - 1
    for i in range(n):
        xi, yi = float(poly[i][0]), float(poly[i][1])
        xj, yj = float(poly[j][0]), float(poly[j][1])
        if ((yi > py) != (yj > py)) and (px < (xj - xi) * (py - yi) / (yj - yi) + xi):
            inside = not inside
        j = i
    return inside


def _logical_to_keycap_uv(col: int, row: int) -> Tuple[float, float, float, float]:
    """Map logical (col 0..9, row 0..3) onto the chunky 4-row Elysia-style trapezoid key grid."""
    c = max(0, min(_KB_COLS - 1, int(col)))
    r = max(0, min(_KB_ROWS - 1, int(row)))
    v_row = (_KB_ROWS - 1) - r
    v0 = 0.06 + v_row * 0.228
    v1 = v0 + 0.195

    if v_row == 0:
        if c in (3, 4, 5, 6):
            return 0.20, 0.74, v0, v1
        if c < 3:
            return 0.75, 0.99, v0, v1
        return 0.01, 0.19, v0, v1
    if v_row in (1, 2):
        if c >= 8:
            return 0.01, 0.19, v0, v1
        slot = min(4, max(0, (7 - c) * 5 // 8))
        u0 = 0.20 + slot * 0.16
        return u0, u0 + 0.15, v0, v1
    if c == 0:
        return 0.815, 0.99, v0, v1
    slot = min(4, max(0, (9 - c) * 5 // 9))
    u0 = 0.01 + slot * 0.16
    return u0, u0 + 0.15, v0, v1


def _key_quad(kb_quad: Sequence[Sequence[float]], col: int, row: int) -> QPolygonF:
    u0, u1, v0, v1 = _logical_to_keycap_uv(col, row)
    return QPolygonF([
        _bilerp_quad(kb_quad, u0, v0),
        _bilerp_quad(kb_quad, u1, v0),
        _bilerp_quad(kb_quad, u1, v1),
        _bilerp_quad(kb_quad, u0, v1),
    ])


def _key_center(kb_quad: Sequence[Sequence[float]], col: int, row: int) -> QPointF:
    u0, u1, v0, v1 = _logical_to_keycap_uv(col, row)
    return _bilerp_quad(kb_quad, (u0 + u1) * 0.5, (v0 + v1) * 0.5)


def _mouse_pos(pad_quad: Sequence[Sequence[float]], nx: float, ny: float) -> QPointF:
    # 180-degree true Bongo-Cat perspective: Luna sits facing viewer!
    # User moves RIGHT (nx=1) -> Luna pushes mouse outward to viewer-LEFT (u=0.36).
    # User pushes UP/forward (ny=0) -> Luna pushes mouse forward toward viewer (v=0.64).
    u = 0.36 + (1.0 - max(0.0, min(1.0, nx))) * 0.28
    v = 0.36 + (1.0 - max(0.0, min(1.0, ny))) * 0.28
    return _bilerp_quad(pad_quad, u, v)


class DeskModeRenderer:
    """Renders 1-point perspective Bongo-Cat-Mver companion with synced body tilt, live shoulder lean & soft chibi paws."""

    def __init__(self) -> None:
        self._meta = self._load_meta()
        self._desk_slope_deg = float(self._meta.get("desk_slope_deg", 4.4))  # type: ignore[arg-type]
        self._desk_base_tilt_deg = float(self._meta.get("desk_base_tilt_deg", 4.2))  # type: ignore[arg-type]
        self._desk_quad: List[List[float]] = self._meta["desk_quad"]  # type: ignore[assignment]
        self._desk_top_y = float(self._meta.get("desk_top_y", 248.0))  # type: ignore[arg-type]
        self._rig_rect: List[float] = self._meta["rig_rect"]  # type: ignore[assignment]
        self._pad_quad: List[List[float]] = self._meta["pad_quad"]  # type: ignore[assignment]
        self._kb_quad: List[List[float]] = self._meta["kb_quad"]  # type: ignore[assignment]
        self._homu_uv: List[float] = self._meta.get("homu_uv", [0.085, 0.16])  # type: ignore[assignment]
        self._homu_h = float(self._meta.get("homu_h", 46.0))  # type: ignore[arg-type]
        self._ringbox_uv: List[float] = self._meta.get("ringbox_uv", [0.075, 0.78])  # type: ignore[assignment]
        self._teacup_uv: List[float] = self._meta.get("teacup_uv", [0.915, 0.34])  # type: ignore[assignment]
        self._teacup_h = float(self._meta.get("teacup_h", 36.0))  # type: ignore[arg-type]
        self._counter_uv: List[float] = self._meta.get("counter_uv", [0.5, 1.07])  # type: ignore[assignment]

        self._assets_loaded = False
        self._pm_mouse: Optional[QPixmap] = None
        self._pm_teacup: Optional[QPixmap] = None
        self._pm_homu: Optional[QPixmap] = None

        self._desk_cache: Optional[QPixmap] = None
        self._desk_cache_key: Tuple[int, int] = (0, 0)

        self._sparks: List[_DeskSpark] = []
        self._time = 0.0
        self._kb_u = 0.48
        self._kb_press_amt = 0.0
        self._ms_world = _mouse_pos(self._pad_quad, 0.5, 0.5)
        self._prev_kb_age = 9.0
        self._prev_lmb = 0.0
        self._prev_rmb = 0.0
        self._active_col = 4

        # Live shoulder / torso / head follow-through driven by mouse & typing!
        self._lean_dx = 0.0
        self._lean_dy = 0.0
        self._lean_torso_rot = 0.0
        self._lean_head_rot = 0.0

        self._font_legend = QFont("Microsoft YaHei UI", 7, QFont.Weight.Bold)
        self._font_counter = QFont("Consolas", 8, QFont.Weight.Bold)
        self._font_apm = QFont("Microsoft YaHei UI", 8, QFont.Weight.Bold)

    @staticmethod
    def _load_meta() -> Dict[str, object]:
        meta = dict(_DEFAULT_META)
        if _META_PATH.exists():
            try:
                loaded = json.loads(_META_PATH.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    meta.update(loaded)
            except Exception:
                pass
        return meta

    def _ensure_assets(self) -> None:
        if self._assets_loaded:
            return
        self._assets_loaded = True

        def _load(path) -> Optional[QPixmap]:
            if path.exists():
                pm = QPixmap(str(path))
                if not pm.isNull():
                    return pm
            return None

        self._pm_mouse = _load(_DESK_DIR / "desk_mouse.png")
        self._pm_teacup = _load(_DESK_DIR / "desk_teacup.png")
        self._pm_homu = _load(_HOMU_PATH)

    def _spawn_sparks(self, bx: float, by: float, count: int = 2, gold: bool = False) -> None:
        for _ in range(count):
            col = QColor(255, 224, 146, 235) if gold else QColor(255, 118, 158, 235)
            self._sparks.append(
                _DeskSpark(
                    x=bx + random.uniform(-4.5, 4.5),
                    y=by + random.uniform(-3.0, 2.0),
                    vx=random.uniform(-28.0, 28.0),
                    vy=random.uniform(-54.0, -20.0),
                    age=0.0,
                    life=random.uniform(0.22, 0.36),
                    color=col,
                )
            )
        if len(self._sparks) > 16:
            self._sparks = self._sparks[-16:]

    def step(self, dt: float, inp: DeskInputSnapshot) -> None:
        dt = max(0.001, min(0.08, float(dt)))
        self._time += dt

        # 1. Peeking keyboard paw tracking along top back rim
        kb_down = inp.left_down or inp.right_down
        kb_age = min(inp.left_press_age, inp.right_press_age)
        slot = inp.left_key_slot if inp.left_press_age <= inp.right_press_age else inp.right_key_slot
        if kb_down or kb_age < 0.25:
            self._active_col = slot[0]

        c_inv_n = ((_KB_COLS - 1) - max(0, min(_KB_COLS - 1, self._active_col))) / float(_KB_COLS - 1)
        goal_u = 0.26 + c_inv_n * 0.40
        self._kb_u += (goal_u - self._kb_u) * (1.0 - math.exp(-16.0 * dt))

        press_goal = 1.0 if (kb_down or kb_age < 0.13) else 0.0
        self._kb_press_amt += (press_goal - self._kb_press_amt) * (1.0 - math.exp(-30.0 * dt))

        # 2. Cozy smooth mouse target
        ms_goal = _mouse_pos(self._pad_quad, inp.mouse_nx, inp.mouse_ny)
        a_m = 1.0 - math.exp(-22.0 * dt)
        self._ms_world = QPointF(
            self._ms_world.x() + (ms_goal.x() - self._ms_world.x()) * a_m,
            self._ms_world.y() + (ms_goal.y() - self._ms_world.y()) * a_m,
        )

        # 3. Live shoulder / torso / head follow-through driven by SAME visual direction as mouse hand!
        vis_mx = 0.5 - max(0.0, min(1.0, inp.mouse_nx))
        vis_my = 0.5 - max(0.0, min(1.0, inp.mouse_ny))
        kb_p = self._kb_press_amt
        g_dx = vis_mx * 5.6 + kb_p * 1.2
        g_dy = vis_my * 2.6 + kb_p * 1.2
        g_torso = vis_mx * 3.2 + kb_p * 1.1
        g_head = vis_mx * 3.6 + kb_p * 1.0
        a_l = 1.0 - math.exp(-14.0 * dt)
        self._lean_dx += (g_dx - self._lean_dx) * a_l
        self._lean_dy += (g_dy - self._lean_dy) * a_l
        self._lean_torso_rot += (g_torso - self._lean_torso_rot) * a_l
        self._lean_head_rot += (g_head - self._lean_head_rot) * a_l

        # Tiny tap sparks directly on active keycap / true facing mouse button (LMB=viewer-RIGHT, RMB=viewer-LEFT!)
        if kb_age < self._prev_kb_age and kb_age < 0.12:
            kp = _key_center(self._kb_quad, slot[0], slot[1])
            self._spawn_sparks(kp.x(), kp.y() - 3.0, 2, gold=inp.is_fast_typing)
        if inp.lmb_glow > 0.85 and self._prev_lmb <= 0.85:
            self._spawn_sparks(self._ms_world.x() + 5.0, self._ms_world.y() + 7.0, 2, gold=False)
        if inp.rmb_glow > 0.85 and self._prev_rmb <= 0.85:
            self._spawn_sparks(self._ms_world.x() - 6.0, self._ms_world.y() + 6.0, 2, gold=True)
        self._prev_kb_age = kb_age
        self._prev_lmb = inp.lmb_glow
        self._prev_rmb = inp.rmb_glow

        if self._sparks:
            alive: List[_DeskSpark] = []
            for sp in self._sparks:
                sp.age += dt
                if sp.age < sp.life:
                    sp.x += sp.vx * dt
                    sp.y += sp.vy * dt
                    sp.vy += 105.0 * dt
                    alive.append(sp)
            self._sparks = alive

    def _paint_keycap(
        self,
        p: QPainter,
        u0: float,
        u1: float,
        v0: float,
        v1: float,
        accent: str,
        label: str = "",
        pressed_glow: float = 0.0,
    ) -> None:
        dy_press = 1.6 * pressed_glow
        tl = _bilerp_quad(self._kb_quad, u0, v0)
        tr = _bilerp_quad(self._kb_quad, u1, v0)
        br = _bilerp_quad(self._kb_quad, u1, v1)
        bl = _bilerp_quad(self._kb_quad, u0, v1)

        if pressed_glow > 0.05:
            top_c = QColor(255, 96, 146)
            top_c2 = QColor(238, 60, 114)
            side_c = QColor(168, 28, 70)
            ink_c = QColor(255, 232, 166)
        elif accent in ("crimson", "space"):
            top_c = QColor(226, 70, 112)
            top_c2 = _CRIMSON
            side_c = _CRIMSON_SHADE
            ink_c = _INK
        elif accent == "blush":
            top_c = QColor(248, 206, 218)
            top_c2 = QColor(235, 178, 196)
            side_c = QColor(186, 128, 148)
            ink_c = _INK
        else:
            top_c = QColor(255, 249, 250)
            top_c2 = QColor(244, 228, 234)
            side_c = QColor(196, 166, 178)
            ink_c = _INK

        bevel_h = max(1.6, 3.4 - 1.5 * pressed_glow)
        base_poly = QPolygonF([
            QPointF(bl.x(), bl.y() + dy_press),
            QPointF(br.x(), br.y() + dy_press),
            QPointF(br.x(), br.y() + dy_press + bevel_h),
            QPointF(bl.x(), bl.y() + dy_press + bevel_h),
        ])
        p.setPen(QPen(_INK, 1.05, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        p.setBrush(side_c)
        p.drawPolygon(base_poly)

        side_poly = QPolygonF([
            QPointF(tr.x(), tr.y() + dy_press),
            QPointF(br.x(), br.y() + dy_press),
            QPointF(br.x(), br.y() + dy_press + bevel_h),
            QPointF(tr.x(), tr.y() + dy_press + bevel_h),
        ])
        p.setBrush(side_c.darker(114))
        p.drawPolygon(side_poly)

        top_quad = [
            [tl.x(), tl.y() + dy_press],
            [tr.x(), tr.y() + dy_press],
            [br.x(), br.y() + dy_press],
            [bl.x(), bl.y() + dy_press],
        ]
        top_path = _rounded_quad_path(top_quad, r_frac=0.22)
        g = QLinearGradient(tl.x(), tl.y() + dy_press, br.x(), br.y() + dy_press)
        g.setColorAt(0.0, top_c)
        g.setColorAt(1.0, top_c2)
        p.setPen(QPen(ink_c, 1.15 if pressed_glow > 0.05 else 1.05))
        p.setBrush(g)
        p.drawPath(top_path)

        hi = QPainterPath()
        hi.moveTo(_bilerp_quad(top_quad, 0.14, 0.16))
        hi.lineTo(_bilerp_quad(top_quad, 0.86, 0.16))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QColor(255, 255, 255, 130 if pressed_glow < 0.1 else 160), 0.9, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawPath(hi)

        if label:
            cx = (tl.x() + tr.x() + br.x() + bl.x()) * 0.25
            cy = (tl.y() + tr.y() + br.y() + bl.y()) * 0.25 + dy_press
            p.save()
            p.translate(cx, cy)
            p.rotate(180.0 + self._desk_slope_deg)
            p.setFont(self._font_legend)
            p.setPen(QColor(255, 246, 248, 232) if pressed_glow > 0.15 else _LEGEND_COLOR)
            p.drawText(QRectF(-10.0, -7.0, 20.0, 14.0), Qt.AlignmentFlag.AlignCenter, label)
            p.restore()

    def _get_desk_cache(self, width: int, height: int) -> QPixmap:
        key = (int(width), int(height))
        if self._desk_cache is not None and self._desk_cache_key == key:
            return self._desk_cache

        pm = QPixmap(max(1, width), max(1, height))
        pm.fill(Qt.GlobalColor.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        p.scale(width / float(DESK_BASE_W), height / float(DESK_BASE_H))

        dq = self._desk_quad
        bevel_h = 10.5

        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(22, 6, 16, 86))
        p.drawPath(_rounded_quad_path(dq, r_frac=0.075, dy=bevel_h + 4.5, dx=0.0))
        p.setBrush(QColor(22, 6, 16, 40))
        p.drawPath(_rounded_quad_path(dq, r_frac=0.085, dy=bevel_h + 8.0, dx=0.0))

        slab_lower = _rounded_quad_path(dq, r_frac=0.07, dy=bevel_h)
        bg = QLinearGradient(dq[3][0], dq[3][1], dq[2][0], dq[2][1] + bevel_h)
        bg.setColorAt(0.0, _DESK_FRAME_TOP)
        bg.setColorAt(0.6, _DESK_FRAME_BOT)
        bg.setColorAt(1.0, QColor(52, 18, 34))
        p.setPen(QPen(_INK, 2.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        p.setBrush(bg)
        p.drawPath(slab_lower)

        trim_l = QPointF(dq[3][0] + 10.0, dq[3][1] + bevel_h * 0.62)
        trim_r = QPointF(dq[2][0] - 10.0, dq[2][1] + bevel_h * 0.62)
        p.setPen(QPen(_GOLD, 2.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawLine(trim_l, trim_r)

        outer_top = _rounded_quad_path(dq, r_frac=0.07)
        fg = QLinearGradient(dq[0][0], dq[0][1], dq[2][0], dq[2][1])
        fg.setColorAt(0.0, QColor(126, 54, 84))
        fg.setColorAt(0.55, _DESK_FRAME_TOP)
        fg.setColorAt(1.0, _DESK_FRAME_BOT)
        p.setPen(QPen(_INK, 2.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        p.setBrush(fg)
        p.drawPath(outer_top)

        mat_quad = [
            [_bilerp_quad(dq, 0.028, 0.07).x(), _bilerp_quad(dq, 0.028, 0.07).y()],
            [_bilerp_quad(dq, 0.972, 0.07).x(), _bilerp_quad(dq, 0.972, 0.07).y()],
            [_bilerp_quad(dq, 0.972, 0.92).x(), _bilerp_quad(dq, 0.972, 0.92).y()],
            [_bilerp_quad(dq, 0.028, 0.92).x(), _bilerp_quad(dq, 0.028, 0.92).y()],
        ]
        mat_path = _rounded_quad_path(mat_quad, r_frac=0.065)
        mg = QLinearGradient(mat_quad[0][0], mat_quad[0][1], mat_quad[2][0], mat_quad[2][1])
        mg.setColorAt(0.0, _DESK_MAT_TOP)
        mg.setColorAt(0.62, QColor(246, 228, 234))
        mg.setColorAt(1.0, _DESK_MAT_BOT)
        p.setPen(QPen(_GOLD, 1.8))
        p.setBrush(mg)
        p.drawPath(mat_path)

        p.save()
        p.setClipPath(mat_path)
        stitch_quad = [
            [_bilerp_quad(dq, 0.044, 0.11).x(), _bilerp_quad(dq, 0.044, 0.11).y()],
            [_bilerp_quad(dq, 0.956, 0.11).x(), _bilerp_quad(dq, 0.956, 0.11).y()],
            [_bilerp_quad(dq, 0.956, 0.88).x(), _bilerp_quad(dq, 0.956, 0.88).y()],
            [_bilerp_quad(dq, 0.044, 0.88).x(), _bilerp_quad(dq, 0.044, 0.88).y()],
        ]
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QColor(204, 152, 168, 130), 1.0, Qt.PenStyle.DashLine))
        p.drawPath(_rounded_quad_path(stitch_quad, r_frac=0.06))

        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(214, 156, 174, 160))
        for cu, cv in ((0.052, 0.16), (0.948, 0.83)):
            cp = _bilerp_quad(dq, cu, cv)
            p.drawPolygon(QPolygonF([
                QPointF(cp.x(), cp.y() - 3.2),
                QPointF(cp.x() + 2.8, cp.y()),
                QPointF(cp.x(), cp.y() + 3.2),
                QPointF(cp.x() - 2.8, cp.y()),
            ]))

        chest_sh = _bilerp_quad(dq, 0.50, 0.04)
        ao = QRadialGradient(chest_sh.x(), chest_sh.y(), 76.0)
        ao.setColorAt(0.0, QColor(140, 76, 102, 72))
        ao.setColorAt(0.65, QColor(160, 96, 120, 26))
        ao.setColorAt(1.0, QColor(160, 96, 120, 0))
        p.save()
        p.translate(chest_sh.x(), chest_sh.y())
        p.scale(1.18, 0.24)
        p.setBrush(ao)
        p.drawEllipse(QPointF(0.0, 0.0), 76.0, 76.0)
        p.restore()
        p.restore()

        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(_INK, 2.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        p.drawPath(outer_top)

        # Viewer-LEFT velvet crescent mousepad
        pad_path = _rounded_quad_path(self._pad_quad, r_frac=0.14)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(110, 56, 80, 55))
        p.drawPath(_rounded_quad_path(self._pad_quad, r_frac=0.14, dy=2.2))

        pg = QLinearGradient(self._pad_quad[0][0], self._pad_quad[0][1], self._pad_quad[2][0], self._pad_quad[2][1])
        pg.setColorAt(0.0, QColor(82, 42, 62))
        pg.setColorAt(1.0, QColor(52, 26, 40))
        p.setPen(QPen(_INK, 1.9))
        p.setBrush(pg)
        p.drawPath(pad_path)

        p_in_pad = [
            [_bilerp_quad(self._pad_quad, 0.07, 0.09).x(), _bilerp_quad(self._pad_quad, 0.07, 0.09).y()],
            [_bilerp_quad(self._pad_quad, 0.93, 0.09).x(), _bilerp_quad(self._pad_quad, 0.93, 0.09).y()],
            [_bilerp_quad(self._pad_quad, 0.93, 0.91).x(), _bilerp_quad(self._pad_quad, 0.93, 0.91).y()],
            [_bilerp_quad(self._pad_quad, 0.07, 0.91).x(), _bilerp_quad(self._pad_quad, 0.07, 0.91).y()],
        ]
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QColor(233, 197, 137, 145), 1.0, Qt.PenStyle.DashLine))
        p.drawPath(_rounded_quad_path(p_in_pad, r_frac=0.12))

        mc = _bilerp_quad(self._pad_quad, 0.23, 0.28)
        p.save()
        p.translate(mc.x(), mc.y())
        p.rotate(self._desk_slope_deg - 10.0)
        p.scale(1.0, 0.78)
        moon = QPainterPath()
        moon.addEllipse(QPointF(0.0, 0.0), 8.2, 8.2)
        cut = QPainterPath()
        cut.addEllipse(QPointF(3.3, -2.0), 6.6, 6.6)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(233, 197, 137, 192))
        p.drawPath(moon.subtracted(cut))
        p.setBrush(QColor(246, 224, 174, 210))
        p.drawEllipse(QPointF(6.8, -5.2), 1.3, 1.3)
        p.drawEllipse(QPointF(9.5, -1.0), 0.9, 0.9)
        p.restore()

        # Viewer-RIGHT compact 3D chibi mechanical keypad
        kb_h = 5.5
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(92, 42, 64, 72))
        p.drawPath(_rounded_quad_path(self._kb_quad, r_frac=0.10, dy=kb_h + 1.8))

        p.setPen(QPen(_INK, 2.1, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        p.setBrush(QColor(52, 24, 38))
        p.drawPath(_rounded_quad_path(self._kb_quad, r_frac=0.09, dy=kb_h))

        kb_top = _rounded_quad_path(self._kb_quad, r_frac=0.09)
        kg = QLinearGradient(self._kb_quad[0][0], self._kb_quad[0][1], self._kb_quad[2][0], self._kb_quad[2][1])
        kg.setColorAt(0.0, QColor(88, 46, 66))
        kg.setColorAt(1.0, QColor(58, 28, 44))
        p.setPen(QPen(_GOLD, 1.3))
        p.setBrush(kg)
        p.drawPath(kb_top)

        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(_INK, 2.1, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        p.drawPath(kb_top)

        for spec in _KEYCAP_LAYOUT:
            v0 = 0.06 + spec.v_row * 0.228
            v1 = v0 + 0.195
            self._paint_keycap(p, spec.u0, spec.u1, v0, v1, spec.accent, spec.label, pressed_glow=0.0)

        p.end()
        self._desk_cache = pm
        self._desk_cache_key = key
        return pm

    def _paint_ring_box(self, p: QPainter, pos: QPointF) -> None:
        p.save()
        p.translate(pos.x(), pos.y())
        p.rotate(self._desk_slope_deg - 4.0)

        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(54, 22, 36, 95))
        p.drawEllipse(QPointF(0.0, 7.0), 12.5, 4.2)

        lid = QPainterPath()
        lid.addRoundedRect(QRectF(-10.5, -13.5, 21.0, 12.0), 4.0, 4.0)
        p.setPen(QPen(_INK, 1.7))
        p.setBrush(QColor(156, 30, 62))
        p.drawPath(lid)
        p.setPen(QPen(_GOLD, 1.0))
        p.setBrush(QColor(255, 240, 244))
        p.drawRoundedRect(QRectF(-8.2, -11.4, 16.4, 7.8), 2.5, 2.5)

        base = QPainterPath()
        base.addRoundedRect(QRectF(-11.2, -2.5, 22.4, 10.5), 3.2, 3.2)
        p.setPen(QPen(_INK, 1.8))
        p.setBrush(QColor(128, 22, 50))
        p.drawPath(base)

        p.setPen(QPen(_INK, 0.9))
        p.setBrush(_GOLD)
        p.drawEllipse(QPointF(0.0, 3.2), 2.2, 2.0)

        p.setPen(QPen(_INK, 1.8))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawEllipse(QPointF(0.0, -4.0), 4.6, 4.2)
        p.setPen(QPen(_GOLD, 1.6))
        p.drawEllipse(QPointF(0.0, -4.0), 4.6, 4.2)

        gem = QPolygonF([
            QPointF(0.0, -10.8),
            QPointF(2.8, -8.2),
            QPointF(0.0, -5.6),
            QPointF(-2.8, -8.2),
        ])
        p.setPen(QPen(_INK, 1.0))
        p.setBrush(QColor(255, 68, 114))
        p.drawPolygon(gem)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(255, 240, 246, 220))
        p.drawEllipse(QPointF(-0.9, -8.8), 0.9, 0.9)
        p.restore()

    @staticmethod
    def _paint_sleeve_segment(
        p: QPainter,
        shoulder: QPointF,
        wrist: QPointF,
        r_sh: float,
        r_wr: float,
        bend: float = 0.0,
        target_arc_len: Optional[float] = None,
        bend_sign: float = -1.0,
    ) -> Tuple[QPointF, QPointF]:
        """Paint a constant-arc-length gothic sleeve with open shoulder seam (zero cutoff bar, zero rubber stretch!)."""
        dx = wrist.x() - shoulder.x()
        dy = wrist.y() - shoulder.y()
        dist = math.hypot(dx, dy)
        if dist < 1e-3:
            return QPointF(0.0, 1.0), QPointF(1.0, 0.0)
        tx, ty = dx / dist, dy / dist
        nx, ny = -ty, tx

        if target_arc_len is not None:
            d_eff = min(dist, max(1.0, target_arc_len - 0.5))
            sag = math.sqrt(max(0.0, target_arc_len * target_arc_len - d_eff * d_eff))
            eff_bend = bend_sign * min(7.5, max(2.2, 0.36 * sag))
        else:
            eff_bend = bend

        ctrl = QPointF((shoulder.x() + wrist.x()) * 0.5 + nx * eff_bend, (shoulder.y() + wrist.y()) * 0.5 + ny * eff_bend)

        steps = 12
        left_pts: List[QPointF] = []
        right_pts: List[QPointF] = []
        for i in range(steps + 1):
            t = i / float(steps)
            mt = 1.0 - t
            bx = mt * mt * shoulder.x() + 2.0 * mt * t * ctrl.x() + t * t * wrist.x()
            by = mt * mt * shoulder.y() + 2.0 * mt * t * ctrl.y() + t * t * wrist.y()
            dtx = 2.0 * mt * (ctrl.x() - shoulder.x()) + 2.0 * t * (wrist.x() - ctrl.x())
            dty = 2.0 * mt * (ctrl.y() - shoulder.y()) + 2.0 * t * (wrist.y() - ctrl.y())
            dtl = math.hypot(dtx, dty)
            if dtl < 1e-4:
                pnx, pny = nx, ny
            else:
                pnx, pny = -dty / dtl, dtx / dtl
            rr = r_sh * (1.0 - t) + r_wr * t + math.sin(t * math.pi) * 1.6
            left_pts.append(QPointF(bx + pnx * rr, by + pny * rr))
            right_pts.append(QPointF(bx - pnx * rr, by - pny * rr))

        poly = QPainterPath()
        poly.moveTo(left_pts[0])
        for pt in left_pts[1:]:
            poly.lineTo(pt)
        for pt in reversed(right_pts):
            poly.lineTo(pt)
        poly.closeSubpath()

        g = QLinearGradient(shoulder.x(), shoulder.y(), wrist.x(), wrist.y())
        g.setColorAt(0.0, _SLEEVE_TOP)
        g.setColorAt(0.65, QColor(54, 34, 44))
        g.setColorAt(1.0, _SLEEVE_BOT)

        p.save()
        # Fill interior with NO top outline bar at shoulder root!
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(g)
        p.drawPath(poly)

        # Signature crimson gothic sleeve piping line
        center = QPainterPath()
        center.moveTo(shoulder)
        center.quadTo(ctrl, wrist)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(_CRIMSON_CUFF, 1.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawPath(center)

        # Soft upper cel-highlight sheen
        sheen = QPainterPath()
        sheen.moveTo(left_pts[2])
        for i in range(3, steps - 1):
            sheen.lineTo(QPointF(
                left_pts[i].x() * 0.65 + right_pts[i].x() * 0.35,
                left_pts[i].y() * 0.65 + right_pts[i].y() * 0.35,
            ))
        p.setPen(QPen(_SLEEVE_SHEEN, 1.4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawPath(sheen)

        # Stroke ONLY the two outer side curves (open shoulder seam blends seamlessly into torso!)
        p.setPen(QPen(_INK, 2.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        left_edge = QPainterPath()
        left_edge.moveTo(left_pts[0])
        for pt in left_pts[1:]:
            left_edge.lineTo(pt)
        right_edge = QPainterPath()
        right_edge.moveTo(right_pts[0])
        for pt in right_pts[1:]:
            right_edge.lineTo(pt)
        p.drawPath(left_edge)
        p.drawPath(right_edge)
        p.restore()

        end_tx = wrist.x() - ctrl.x()
        end_ty = wrist.y() - ctrl.y()
        el = math.hypot(end_tx, end_ty)
        if el < 1e-4:
            return QPointF(tx, ty), QPointF(nx, ny)
        return QPointF(end_tx / el, end_ty / el), QPointF(-end_ty / el, end_tx / el)

    @staticmethod
    def _paint_mouse_cuff_and_paw(
        p: QPainter,
        wrist: QPointF,
        dir_vec: QPointF,
        cuff_w: float = 12.0,
        paw_w: float = 11.0,
        paw_l: float = 14.5,
        squash_x: float = 1.0,
        squash_y: float = 1.0,
    ) -> None:
        """Render plush wide 3-scallop Elysia-style chibi mitten-paw & double lace cuff draping over mouse arch."""
        ang_deg = math.degrees(math.atan2(dir_vec.y(), dir_vec.x()))
        p.save()
        p.translate(wrist.x(), wrist.y())
        p.rotate(ang_deg)
        p.scale(squash_y, squash_x)  # local +X points straight along forearm onto mouse

        # Wide soft rounded palm with 3 adorable tiny chibi fingertip scallops
        paw = QPainterPath()
        paw.moveTo(0.8, -paw_w * 0.88)
        paw.cubicTo(paw_l * 0.50, -paw_w * 1.04, paw_l * 0.90, -paw_w * 0.92, paw_l * 0.96, -paw_w * 0.54)
        # 3 soft subtle curved finger bumps (~2px deep — cute chibi, ZERO creepy separated fingers!)
        paw.quadTo(paw_l * 1.12, -paw_w * 0.36, paw_l * 0.98, -paw_w * 0.16)
        paw.quadTo(paw_l * 1.16, 0.04 * paw_w, paw_l * 0.98, paw_w * 0.24)
        paw.quadTo(paw_l * 1.10, paw_w * 0.44, paw_l * 0.92, paw_w * 0.60)
        paw.cubicTo(paw_l * 0.80, paw_w * 0.96, paw_l * 0.44, paw_w * 1.02, 0.8, paw_w * 0.86)
        paw.closeSubpath()

        pg = QLinearGradient(0.0, -paw_w, paw_l, paw_w)
        pg.setColorAt(0.0, QColor(255, 246, 242))
        pg.setColorAt(0.65, QColor(253, 226, 220))
        pg.setColorAt(1.0, QColor(246, 196, 206))
        p.setPen(QPen(_INK, 2.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        p.setBrush(pg)
        p.drawPath(paw)

        # Tiny soft inward thumb bump
        thumb = QPainterPath()
        thumb.moveTo(2.4, -paw_w * 0.82)
        thumb.cubicTo(4.0, -paw_w * 1.38, 8.2, -paw_w * 1.30, 8.0, -paw_w * 0.78)
        p.setBrush(pg)
        p.setPen(QPen(_INK, 1.9, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawPath(thumb)

        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(248, 166, 180, 125))
        p.drawEllipse(QPointF(paw_l * 0.58, 0.0), 4.6, paw_w * 0.44)
        p.setBrush(QColor(255, 255, 255, 205))
        p.drawEllipse(QPointF(paw_l * 0.70, -paw_w * 0.34), 2.3, 1.4)

        # Warm ivory 4-scallop lace cuff
        lace = QPainterPath()
        lace.moveTo(-4.8, -cuff_w)
        lace.lineTo(1.4, -cuff_w)
        span = cuff_w * 2.0
        for i in range(4):
            y0 = -cuff_w + i * (span / 4.0)
            y1 = -cuff_w + (i + 1) * (span / 4.0)
            lace.quadTo(4.8, (y0 + y1) * 0.5, 1.6, y1)
        lace.lineTo(-4.8, cuff_w)
        lace.quadTo(-6.8, 0.0, -4.8, -cuff_w)
        lace.closeSubpath()

        lg = QLinearGradient(-5.0, -cuff_w, 4.0, cuff_w)
        lg.setColorAt(0.0, QColor(255, 250, 248))
        lg.setColorAt(0.65, QColor(244, 228, 232))
        lg.setColorAt(1.0, QColor(222, 204, 212))
        p.setPen(QPen(_INK, 1.9, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        p.setBrush(lg)
        p.drawPath(lace)

        # Crimson ruffled wrist band
        crim = QPainterPath()
        crim.moveTo(-7.2, -cuff_w * 0.90)
        crim.lineTo(-2.4, -cuff_w * 0.90)
        for i in range(3):
            y0 = -cuff_w * 0.90 + i * (cuff_w * 1.80 / 3.0)
            y1 = -cuff_w * 0.90 + (i + 1) * (cuff_w * 1.80 / 3.0)
            crim.quadTo(-0.2, (y0 + y1) * 0.5, -2.4, y1)
        crim.lineTo(-7.2, cuff_w * 0.90)
        crim.quadTo(-8.8, 0.0, -7.2, -cuff_w * 0.90)
        crim.closeSubpath()
        p.setPen(QPen(_INK, 1.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        p.setBrush(_CRIMSON_CUFF)
        p.drawPath(crim)

        p.setPen(QPen(_INK, 0.9))
        p.setBrush(_GOLD)
        p.drawEllipse(QPointF(-4.8, 0.0), 1.6, 1.6)
        p.restore()

    @staticmethod
    def _paint_chibi_keyboard_hand(
        p: QPainter,
        wrist: QPointF,
        dir_vec: QPointF,
        press_amt: float,
    ) -> None:
        """Render organic asymmetric anime chibi keyboard hand + curved double lace cuff aligned with forearm."""
        ang_deg = math.degrees(math.atan2(dir_vec.y(), dir_vec.x()))
        p.save()
        p.translate(wrist.x(), wrist.y())
        # Subtle wrist nod forward when tapping keycap
        p.rotate(ang_deg + 6.0 * press_amt)
        sx_sq = 1.0 + 0.07 * press_amt
        sy_sq = 1.0 - 0.08 * press_amt
        p.scale(sy_sq, sx_sq)  # local +X extends smoothly out from forearm toward fingertips

        # 1. Organic asymmetric rounded anime chibi paw (zero flat rectangle, zero vertical ruler ticks!)
        paw = QPainterPath()
        paw.moveTo(0.8, -8.2)
        # Inward soft thumb curve on viewer-LEFT side (pointing toward mouse/Luna's body: local +Y!)
        paw.cubicTo(6.2, -10.4, 12.6, -8.8, 13.8, -4.6)
        # 3 gentle curved chibi fingertip arcs along front edge
        paw.quadTo(15.6, -2.0, 14.0, 0.2)
        paw.quadTo(15.8, 3.0, 13.8, 5.2)
        paw.quadTo(13.6, 8.6, 9.6, 9.2)
        paw.cubicTo(6.2, 9.8, 3.2, 9.2, 0.8, 8.2)
        paw.closeSubpath()

        pg = QLinearGradient(0.0, -9.0, 15.0, 9.5)
        pg.setColorAt(0.0, QColor(255, 246, 242))
        pg.setColorAt(0.65, QColor(253, 226, 220))
        pg.setColorAt(1.0, QColor(246, 194, 204))
        p.setPen(QPen(_INK, 2.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        p.setBrush(pg)
        p.drawPath(paw)

        # Tiny cozy rounded thumb bump tucked softly on inner side (local +Y = viewer-LEFT when angled down!)
        thumb = QPainterPath()
        thumb.moveTo(2.4, 7.6)
        thumb.cubicTo(4.0, 12.8, 8.2, 12.0, 8.0, 7.4)
        p.setBrush(pg)
        p.setPen(QPen(_INK, 1.9, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawPath(thumb)

        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(248, 166, 180, 122))
        p.drawEllipse(QPointF(8.4, 0.2), 4.6, 4.4)
        p.setBrush(QColor(255, 255, 255, 205))
        p.drawEllipse(QPointF(10.0, -3.2), 2.3, 1.3)

        # 2. Curved warm ivory 4-scallop lace cuff perpendicular to forearm tangent
        cuff_w = 10.6
        lace = QPainterPath()
        lace.moveTo(-4.8, -cuff_w)
        lace.lineTo(1.2, -cuff_w)
        span = cuff_w * 2.0
        for i in range(4):
            y0 = -cuff_w + i * (span / 4.0)
            y1 = -cuff_w + (i + 1) * (span / 4.0)
            lace.quadTo(4.6, (y0 + y1) * 0.5, 1.4, y1)
        lace.lineTo(-4.8, cuff_w)
        lace.quadTo(-6.6, 0.0, -4.8, -cuff_w)
        lace.closeSubpath()

        lg = QLinearGradient(-5.0, -cuff_w, 4.0, cuff_w)
        lg.setColorAt(0.0, QColor(255, 250, 248))
        lg.setColorAt(0.65, QColor(244, 228, 232))
        lg.setColorAt(1.0, QColor(222, 204, 212))
        p.setPen(QPen(_INK, 1.9, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        p.setBrush(lg)
        p.drawPath(lace)

        # 3. Curved crimson velvet ruffled band + gold cuff button
        crim = QPainterPath()
        crim.moveTo(-7.2, -cuff_w * 0.90)
        crim.lineTo(-2.4, -cuff_w * 0.90)
        for i in range(3):
            y0 = -cuff_w * 0.90 + i * (cuff_w * 1.80 / 3.0)
            y1 = -cuff_w * 0.90 + (i + 1) * (cuff_w * 1.80 / 3.0)
            crim.quadTo(-0.2, (y0 + y1) * 0.5, -2.4, y1)
        crim.lineTo(-7.2, cuff_w * 0.90)
        crim.quadTo(-8.8, 0.0, -7.2, -cuff_w * 0.90)
        crim.closeSubpath()
        p.setPen(QPen(_INK, 1.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        p.setBrush(_CRIMSON_CUFF)
        p.drawPath(crim)

        p.setPen(QPen(_INK, 0.9))
        p.setBrush(_GOLD)
        p.drawEllipse(QPointF(-4.8, 0.0), 1.6, 1.6)
        p.restore()

    def _build_desk_back_clip_path(self, sx: float, sy: float, y_pad: float = 7.0) -> QPainterPath:
        tl, tr = self._desk_quad[0], self._desk_quad[1]
        slope = (float(tr[1]) - float(tl[1])) / max(1e-4, float(tr[0]) - float(tl[0]))

        def _edge_y(x_base: float) -> float:
            return (float(tl[1]) + (x_base - float(tl[0])) * slope + y_pad) * sy

        path = QPainterPath()
        path.moveTo(-60.0 * sx, -80.0 * sy)
        path.lineTo((DESK_BASE_W + 60.0) * sx, -80.0 * sy)
        path.lineTo((DESK_BASE_W + 60.0) * sx, _edge_y(DESK_BASE_W + 60.0))
        path.lineTo(-60.0 * sx, _edge_y(-60.0))
        path.closeSubpath()
        return path

    def paint_desk(
        self,
        painter: QPainter,
        rig: ChibiRigRenderer,
        vfx: VfxEngine,
        pose: RenderPose,
        inp: DeskInputSnapshot,
        width: int,
        height: int,
        accessories: Sequence[AccessoryId] = (),
        facing_left: bool = False,
        mouth_open: bool = False,
        blink_amount: float = 0.0,
        weather_effect: str = "clear",
        music_bands: Sequence[float] = (),
        music_energy: float = 0.0,
        show_counter: bool = True,
        show_props: bool = True,
        today_total: int = 0,
    ) -> None:
        del facing_left  # Desk mode ALWAYS flips head_idle.png -> facing_left=True (down-left gaze toward viewer/mouse!)
        self._ensure_assets()
        sx = width / float(DESK_BASE_W)
        sy = height / float(DESK_BASE_H)
        rx, ry, rw, rh = (float(v) for v in self._rig_rect)
        rig_rect = QRectF(rx * sx, ry * sy, rw * sx, rh * sy)
        desk_clip = self._build_desk_back_clip_path(sx, sy, y_pad=7.0)
        head_clip = self._build_desk_back_clip_path(sx, sy, y_pad=5.0)

        # Shared live follow-through values passed identically to BOTH rig render passes AND shoulder sockets!
        base_tilt = self._desk_base_tilt_deg
        ex_dx = self._lean_dx * sx
        ex_dy = self._lean_dy * sy
        ex_torso = self._lean_torso_rot
        ex_head = self._lean_head_rot

        # Layer 0: Back ambient aura + Dual-wing crystal music equalizer
        painter.save()
        vfx.paint_back(painter, width * 0.5, height * 0.44, pose.aura_energy * 0.72)
        vfx.paint_music_spectrum(
            painter,
            width * 0.5,
            height * 0.44,
            music_bands,
            music_energy,
            desk_mode=True,
            desk_top_y=(self._desk_top_y + 2.0) * sy,
        )
        painter.restore()

        # Layer 1: Tucked twin-tails, back rain umbrella pole, and torso tilted +2.0° facing down-left!
        rig.paint_upper_body_for_desk(
            painter,
            pose,
            rig_rect,
            clip_bottom_y=(self._desk_top_y + 12.0) * sy,
            accessories=accessories,
            facing_left=True,
            mouth_open=mouth_open,
            blink_amount=blink_amount,
            weather_effect=weather_effect,
            umbrella_layer="back",
            pass_mode="back_body",
            clip_path=desk_clip,
            desk_tilt_deg=base_tilt,
            extra_dx=ex_dx,
            extra_dy=ex_dy,
            extra_torso_rot=ex_torso,
            extra_head_rot=ex_head,
        )

        # Layer 2: Cached symmetric 1-point perspective desk + active keycaps + props + mouse + counter
        desk_pm = self._get_desk_cache(width, height)
        painter.drawPixmap(0, 0, desk_pm)

        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        painter.scale(sx, sy)

        for (col, row), glow in inp.active_keys.items():
            if glow <= 0.04:
                continue
            u0, u1, v0, v1 = _logical_to_keycap_uv(col, row)
            lbl = ""
            v_r = (_KB_ROWS - 1) - max(0, min(_KB_ROWS - 1, int(row)))
            um = (u0 + u1) * 0.5
            for spec in _KEYCAP_LAYOUT:
                if spec.v_row == v_r and spec.u0 - 0.01 <= um <= spec.u1 + 0.01:
                    lbl = spec.label
                    break
            self._paint_keycap(painter, u0, u1, v0, v1, "crimson", lbl, pressed_glow=min(1.0, glow))

        if AccessoryId.HOMU_PLUSH in set(accessories) and self._pm_homu is not None:
            hp = _bilerp_quad(self._desk_quad, float(self._homu_uv[0]), float(self._homu_uv[1]))
            hh = self._homu_h
            hw = hh * (self._pm_homu.width() / max(1.0, float(self._pm_homu.height())))
            hop = abs(math.sin(self._time * 3.8)) * 2.2 if (inp.is_active or pose.music_energy > 0.08) else 0.0
            painter.save()
            painter.translate(hp.x(), hp.y())
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(68, 30, 48, 86))
            painter.drawEllipse(QPointF(0.0, 2.0), 12.5, 3.8)
            painter.rotate(-3.0 + math.sin(self._time * 2.4) * 2.0)
            painter.drawPixmap(
                QRectF(-hw * 0.5, -hh + 3.5 - hop, hw, hh),
                self._pm_homu,
                QRectF(0.0, 0.0, float(self._pm_homu.width()), float(self._pm_homu.height())),
            )
            painter.restore()

        if show_props:
            rp = _bilerp_quad(self._desk_quad, float(self._ringbox_uv[0]), float(self._ringbox_uv[1]))
            self._paint_ring_box(painter, rp)

            if self._pm_teacup is not None:
                tp = _bilerp_quad(self._desk_quad, float(self._teacup_uv[0]), float(self._teacup_uv[1]))
                th = self._teacup_h
                tw = th * (self._pm_teacup.width() / max(1.0, float(self._pm_teacup.height())))
                painter.save()
                painter.translate(tp.x(), tp.y())
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor(68, 30, 48, 82))
                painter.drawEllipse(QPointF(0.0, 2.0), tw * 0.40, 4.2)
                painter.drawPixmap(
                    QRectF(-tw * 0.5, -th + 5.0, tw, th),
                    self._pm_teacup,
                    QRectF(0.0, 0.0, float(self._pm_teacup.width()), float(self._pm_teacup.height())),
                )
                painter.setBrush(Qt.BrushStyle.NoBrush)
                for idx_s, ox in enumerate((-4.0, 3.2)):
                    ph = self._time * 2.5 + idx_s * 2.1
                    sw1 = math.sin(ph) * 4.4
                    sw2 = math.cos(ph * 0.85) * 3.8
                    sg = QLinearGradient(ox, -th + 8.0, ox, -th - 16.0)
                    sg.setColorAt(0.0, QColor(255, 240, 246, 150))
                    sg.setColorAt(0.55, QColor(255, 244, 248, 95))
                    sg.setColorAt(1.0, QColor(255, 244, 248, 0))
                    painter.setPen(QPen(sg, 1.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
                    steam = QPainterPath()
                    steam.moveTo(ox, -th + 8.0)
                    steam.cubicTo(ox + sw1, -th + 1.0, ox - sw2, -th - 7.0, ox + sw1 * 0.6, -th - 15.0)
                    painter.drawPath(steam)
                painter.restore()

        # Mirrored right-handed Banana mouse (42px): rotate(-122) then scale(-1,1) puts thumb buttons on viewer-RIGHT & wheel pointing 118° down-left!
        if self._pm_mouse is not None:
            mh = 42.0
            mw = mh * (self._pm_mouse.width() / max(1.0, float(self._pm_mouse.height())))
            painter.save()
            painter.translate(self._ms_world.x(), self._ms_world.y() + 3.0)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(18, 6, 14, 122))
            painter.drawEllipse(QPointF(-2.0, 8.0), mw * 0.48, 7.2)
            # True facing right-hand click sides: LMB (index finger) = viewer-RIGHT, RMB (middle finger) = viewer-LEFT!
            if inp.lmb_glow > 0.08:
                painter.setBrush(QColor(246, 70, 122, int(170 * inp.lmb_glow)))
                painter.drawEllipse(QPointF(3.0, 11.5), 11.4, 9.2)
            if inp.rmb_glow > 0.08:
                painter.setBrush(QColor(248, 210, 134, int(170 * inp.rmb_glow)))
                painter.drawEllipse(QPointF(-7.5, 8.5), 11.4, 9.2)
            painter.rotate(-122.0)
            painter.scale(-1.0, 1.0)
            painter.drawPixmap(
                QRectF(-mw * 0.5, -mh * 0.5, mw, mh),
                self._pm_mouse,
                QRectF(0.0, 0.0, float(self._pm_mouse.width()), float(self._pm_mouse.height())),
            )
            painter.restore()

        # Angled front-bevel LCD counter pill + APM flame badge
        if show_counter:
            cp = _bilerp_quad(self._desk_quad, float(self._counter_uv[0]), float(self._counter_uv[1]))
            painter.save()
            painter.translate(cp.x(), cp.y())
            painter.rotate(self._desk_slope_deg)
            cnt_text = f"{today_total:,}"
            painter.setFont(self._font_counter)
            fm = painter.fontMetrics()
            text_w = fm.horizontalAdvance(cnt_text)
            icon_w, icon_gap = 10.0, 3.5
            pill_w = max(58.0, icon_w + icon_gap + text_w + 18.0)
            pill_r = QRectF(-pill_w * 0.5, -8.5, pill_w, 17.0)
            painter.setBrush(QColor(56, 22, 38, 238))
            painter.setPen(QPen(_GOLD, 1.3))
            painter.drawRoundedRect(pill_r, 8.5, 8.5)

            group_x = -(icon_w + icon_gap + text_w) * 0.5
            icon_y = -3.8
            painter.setBrush(QColor(82, 34, 56, 230))
            painter.setPen(QPen(QColor(255, 226, 166, 235), 0.9))
            painter.drawRoundedRect(QRectF(group_x, icon_y, icon_w, 7.6), 1.5, 1.5)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(255, 226, 166, 240))
            for kx_i in range(3):
                painter.drawRect(QRectF(group_x + 1.4 + kx_i * 2.5, icon_y + 1.7, 1.5, 1.2))
            painter.drawRect(QRectF(group_x + 2.0, icon_y + 4.5, 6.0, 1.2))
            painter.setPen(QColor(255, 234, 178))
            painter.drawText(
                QRectF(group_x + icon_w + icon_gap, -8.5, text_w + 4.0, 17.0),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                cnt_text,
            )

            if inp.is_fast_typing:
                apm_pill = QRectF(pill_w * 0.5 + 6.0, -9.0, 64.0, 18.0)
                painter.setBrush(QColor(186, 28, 66, 238))
                painter.setPen(QPen(QColor(255, 226, 152, 230), 1.15))
                painter.drawRoundedRect(apm_pill, 9.0, 9.0)
                apm_text = f"{int(inp.apm)}/m"
                painter.setFont(self._font_apm)
                afm = painter.fontMetrics()
                at_w = afm.horizontalAdvance(apm_text)
                fi_w, fi_gap = 7.5, 3.0
                ag_x = apm_pill.center().x() - (fi_w + fi_gap + at_w) * 0.5
                fc_x = ag_x + fi_w * 0.5
                fc_y = apm_pill.center().y() + 4.0
                flame = QPainterPath()
                flame.moveTo(fc_x, fc_y - 8.4)
                flame.cubicTo(fc_x + 3.8, fc_y - 4.8, fc_x + 4.0, fc_y - 0.6, fc_x, fc_y)
                flame.cubicTo(fc_x - 4.0, fc_y - 0.6, fc_x - 3.8, fc_y - 4.8, fc_x, fc_y - 8.4)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor(255, 206, 108))
                painter.drawPath(flame)
                inner_f = QPainterPath()
                inner_f.moveTo(fc_x, fc_y - 4.6)
                inner_f.cubicTo(fc_x + 1.8, fc_y - 2.6, fc_x + 1.8, fc_y - 0.8, fc_x, fc_y - 0.6)
                inner_f.cubicTo(fc_x - 1.8, fc_y - 0.8, fc_x - 1.8, fc_y - 2.6, fc_x, fc_y - 4.6)
                painter.setBrush(QColor(255, 246, 214))
                painter.drawPath(inner_f)
                painter.setPen(QColor(255, 244, 214))
                painter.drawText(
                    QRectF(ag_x + fi_w + fi_gap, apm_pill.top(), at_w + 4.0, apm_pill.height()),
                    Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                    apm_text,
                )
            painter.restore()
        painter.restore()

        # Layer 3: LIVE shoulder sockets (facing_left=True!) + constant-arc-length mouse arm + real connected keyboard arm!
        l_sh_w, r_sh_w = rig.desk_shoulder_positions(
            pose,
            rig_rect,
            facing_left=True,
            desk_tilt_deg=base_tilt,
            extra_dx=ex_dx,
            extra_dy=ex_dy,
            extra_torso_rot=ex_torso,
            extra_head_rot=ex_head,
        )
        l_sh = QPointF(l_sh_w.x() / max(1e-4, sx) - 2.0, l_sh_w.y() / max(1e-4, sy) - 4.0)
        r_sh = QPointF(r_sh_w.x() / max(1e-4, sx) + 3.0, r_sh_w.y() / max(1e-4, sy) - 3.0)

        lmb_active = inp.lmb_down or inp.lmb_glow > 0.45
        rmb_active = inp.rmb_down or inp.rmb_glow > 0.45
        ms_click = lmb_active or rmb_active
        ms_wrist = QPointF(self._ms_world.x() + 5.0, self._ms_world.y() - (12.0 if not ms_click else 10.0))

        # Connected plump right keyboard arm flowing ~26-32px from r_sh onto top edge of keypad!
        kb_u_mapped = 0.34 + (max(0.26, min(0.66, self._kb_u)) - 0.26) * (0.24 / 0.40)
        kb_v = -0.04 + 0.12 * self._kb_press_amt
        kb_wrist = _bilerp_quad(self._kb_quad, kb_u_mapped, kb_v)
        kb_is_press = self._kb_press_amt >= 0.45

        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.scale(sx, sy)
        l_dir, _ = self._paint_sleeve_segment(
            painter,
            l_sh,
            ms_wrist,
            r_sh=9.2,
            r_wr=10.8,
            target_arc_len=41.0,
            bend_sign=1.0,
        )
        r_dir, _ = self._paint_sleeve_segment(
            painter,
            r_sh,
            kb_wrist,
            r_sh=9.0,
            r_wr=10.6,
            bend=-3.2,
        )
        painter.restore()

        # Layer 4: Luna's mirrored down-left Head + 13 expressions + ALL 7 head accessories clipped cleanly above desk rim!
        rig.paint_upper_body_for_desk(
            painter,
            pose,
            rig_rect,
            clip_bottom_y=height,
            accessories=accessories,
            facing_left=True,
            mouth_open=mouth_open,
            blink_amount=blink_amount,
            weather_effect=weather_effect,
            umbrella_layer="none",
            pass_mode="head",
            clip_path=head_clip,
            desk_tilt_deg=base_tilt,
            extra_dx=ex_dx,
            extra_dy=ex_dy,
            extra_torso_rot=ex_torso,
            extra_head_rot=ex_head,
        )

        # Layer 5: Contact shadows + cradling mouse paw (with LMB/RMB press tilt!) + organic curved keyboard hand
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.scale(sx, sy)

        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(24, 6, 16, 108 if ms_click else 64))
        painter.drawEllipse(QPointF(self._ms_world.x() + 1.5, self._ms_world.y() - 2.0), 11.4, 5.2)

        painter.setBrush(QColor(46, 14, 30, 118 if kb_is_press else 58))
        painter.drawEllipse(
            QPointF(kb_wrist.x() + 1.5, kb_wrist.y() + (12.0 if kb_is_press else 14.0)),
            12.2 if kb_is_press else 10.2,
            4.2,
        )

        # Align mouse paw cleanly with the 118° down-left mouse axis + subtle LMB(-4°)/RMB(+4°) press tilt!
        ms_dir = QPointF(l_dir.x() * 0.45 - 0.25, max(0.76, l_dir.y() * 0.55 + 0.42))
        md_l = math.hypot(ms_dir.x(), ms_dir.y())
        ms_dir = QPointF(ms_dir.x() / max(1e-4, md_l), ms_dir.y() / max(1e-4, md_l))
        if lmb_active and not rmb_active:
            click_rot = math.radians(-4.0)
            cc, ss = math.cos(click_rot), math.sin(click_rot)
            ms_dir = QPointF(ms_dir.x() * cc - ms_dir.y() * ss, ms_dir.x() * ss + ms_dir.y() * cc)
        elif rmb_active and not lmb_active:
            click_rot = math.radians(4.0)
            cc, ss = math.cos(click_rot), math.sin(click_rot)
            ms_dir = QPointF(ms_dir.x() * cc - ms_dir.y() * ss, ms_dir.x() * ss + ms_dir.y() * cc)

        self._paint_mouse_cuff_and_paw(
            painter,
            ms_wrist,
            ms_dir,
            cuff_w=12.0,
            paw_w=11.0,
            paw_l=14.5,
            squash_x=1.05 if ms_click else 1.0,
            squash_y=0.95 if ms_click else 1.0,
        )

        kb_dir = QPointF(r_dir.x() * 0.55 + 0.08, max(0.72, r_dir.y() * 0.65 + 0.35))
        kd_l = math.hypot(kb_dir.x(), kb_dir.y())
        kb_dir = QPointF(kb_dir.x() / max(1e-4, kd_l), kb_dir.y() / max(1e-4, kd_l))
        self._paint_chibi_keyboard_hand(
            painter,
            kb_wrist,
            kb_dir,
            press_amt=self._kb_press_amt,
        )

        if kb_is_press:
            painter.setPen(QPen(QColor(255, 224, 152, 225), 1.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            painter.drawLine(QPointF(kb_wrist.x() - 12.5, kb_wrist.y() + 8.0), QPointF(kb_wrist.x() - 17.0, kb_wrist.y() + 3.5))
            painter.drawLine(QPointF(kb_wrist.x() + 13.5, kb_wrist.y() + 9.0), QPointF(kb_wrist.x() + 18.0, kb_wrist.y() + 4.5))

        painter.setPen(Qt.PenStyle.NoPen)
        for sp in self._sparks:
            fade = max(0.0, 1.0 - sp.age / sp.life)
            c = QColor(sp.color)
            c.setAlpha(int(230 * fade))
            painter.setBrush(c)
            painter.drawEllipse(QPointF(sp.x, sp.y), 2.3 * fade + 0.9, 2.3 * fade + 0.9)
        painter.restore()

        # Layer 6: Full uncropped rain parasol canopy synced to mirrored down-left pose + front VFX
        if weather_effect == "rain" and pose.curr_mood != PetMood.DRAG:
            rig.paint_upper_body_for_desk(
                painter,
                pose,
                rig_rect,
                clip_bottom_y=height,
                accessories=accessories,
                facing_left=True,
                mouth_open=mouth_open,
                blink_amount=blink_amount,
                weather_effect=weather_effect,
                umbrella_layer="front",
                pass_mode="front_umbrella",
                desk_tilt_deg=base_tilt,
                extra_dx=ex_dx,
                extra_dy=ex_dy,
                extra_torso_rot=ex_torso,
                extra_head_rot=ex_head,
            )

        vfx.paint_front(painter)

    @staticmethod
    def is_interactive_at(local_pt: QPointF, width: int, height: int) -> bool:
        if width <= 0 or height <= 0:
            return False
        lx = local_pt.x() * (DESK_BASE_W / float(width))
        ly = local_pt.y() * (DESK_BASE_H / float(height))
        desk_hit = [[40.0, 232.0], [362.0, 256.0], [376.0, 352.0], [18.0, 326.0]]
        if _point_in_poly(QPointF(lx, ly), desk_hit):
            return True
        dx = (lx - 198.0) / 132.0
        dy = (ly - 154.0) / 118.0
        return (dx * dx + dy * dy) <= 1.0
