"""Sprite-driven animated official chibi HOMU character renderer for Desktop Badminton."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Dict, Optional, Tuple

from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import (
    QColor,
    QFont,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QRadialGradient,
)

from core.paths import RESOURCE_ROOT
from engine.accessories import paint_luna_racket


@dataclass
class HomuAnimState:
    """Real-time kinematic and expression pose for playable official chibi HOMU."""

    facing: int = 1               # +1 facing right (toward net), -1 facing left (retreating)
    vx: float = 0.0
    vy: float = 0.0
    on_ground: bool = True
    altitude: float = 0.0         # height above court floor in px
    run_phase: float = 0.0
    idle_phase: float = 0.0
    profile_amt: float = 0.28     # preserved for kinematics compatibility
    charge: float = 0.0           # 0.0..1.0 hold-to-charge power
    swing_flash: float = 0.0      # 0.0..1.0 active swing slash decay
    swing_power: float = 0.0      # 0.0..1.0 power of latest swing
    dash_timer: float = 0.0       # > 0.0 while Shift dash lunge is active
    dash_ready: float = 1.0       # 0.0..1.0 dash stamina bar fill
    land_squash: float = 0.0      # 0.0..1.0 touchdown squash impulse
    look_dx: float = 0.85
    look_dy: float = -0.35
    emote: str = "normal"         # "normal" | "charge" | "win" | "miss"
    aim_mode: str = "drive"       # "clear" | "drive" | "smash" | "drop"


class _HomuSpriteBank:
    """Lazy-cached official multi-pose HOMU QPixmap atlas with safe fallback."""

    FILES: Tuple[Tuple[str, str], ...] = (
        ("idle", "homu_idle.png"),
        ("run_1", "homu_run_1.png"),
        ("run_2", "homu_run_2.png"),
        ("jump", "homu_jump.png"),
        ("charge", "homu_charge.png"),
        ("miss", "homu_miss.png"),
    )

    def __init__(self) -> None:
        self.pixmaps: Dict[str, QPixmap] = {}
        homu_dir = RESOURCE_ROOT / "assets" / "homu"
        for key, fn in self.FILES:
            p = homu_dir / fn
            if p.exists():
                pm = QPixmap(str(p))
                if not pm.isNull():
                    self.pixmaps[key] = pm

        fallback = RESOURCE_ROOT / "assets" / "accessories" / "homu_plush.png"
        if "idle" not in self.pixmaps and fallback.exists():
            pm = QPixmap(str(fallback))
            if not pm.isNull():
                self.pixmaps["idle"] = pm

    def get(self, key: str) -> Optional[QPixmap]:
        return self.pixmaps.get(key) or self.pixmaps.get("idle")


_BANK: Optional[_HomuSpriteBank] = None
_FONT_AIM: Optional[QFont] = None
_FONT_MAX: Optional[QFont] = None
_FONT_WIN: Optional[QFont] = None


def _get_homu_fonts() -> Tuple[QFont, QFont, QFont]:
    global _FONT_AIM, _FONT_MAX, _FONT_WIN
    if _FONT_AIM is None:
        _FONT_AIM = QFont("Microsoft YaHei UI", 8, QFont.Weight.Bold)
        _FONT_MAX = QFont("Microsoft YaHei UI", 8, QFont.Weight.ExtraBold)
        _FONT_WIN = QFont("Microsoft YaHei UI", 12, QFont.Weight.Bold)
    assert _FONT_MAX is not None and _FONT_WIN is not None
    return _FONT_AIM, _FONT_MAX, _FONT_WIN


def _sprite_bank() -> _HomuSpriteBank:
    global _BANK
    if _BANK is None:
        _BANK = _HomuSpriteBank()
    return _BANK


def select_homu_pose(st: HomuAnimState) -> str:
    """Pick discrete animation frame key from live HOMU kinematics and state."""
    if st.emote == "miss":
        return "miss"
    if not st.on_ground:
        return "jump"
    if st.charge > 0.04:
        return "charge"
    if abs(st.vx) > 35.0 or st.dash_timer > 0.0:
        return "run_1" if (int(st.run_phase / math.pi) % 2 == 0) else "run_2"
    return "idle"


def _paint_aim_arrow(p: QPainter, ox: float, oy: float, aim_mode: str, charge: float, on_ground: bool) -> None:
    """Draw directional trajectory preview arrow showing shot vector & power while charging."""
    mode = "smash" if (not on_ground and aim_mode != "drop") else aim_mode
    angles = {
        "clear": -48.0,
        "drive": -6.0,
        "smash": 26.0,
        "drop": -22.0,
    }
    labels = {
        "clear": "↗ 高远",
        "drive": "→ 平抽",
        "smash": "↘ 扣杀",
        "drop": "⤵ 轻吊",
    }
    ang_deg = angles.get(mode, -10.0)
    ang = math.radians(ang_deg)
    length = 42.0 + 38.0 * max(0.0, min(1.0, charge))

    if charge >= 0.92:
        col = QColor(255, 238, 122, 235)
    elif mode == "drop":
        col = QColor(148, 238, 212, 220)
    elif mode == "smash":
        col = QColor(255, 118, 146, 230)
    else:
        col = QColor(255, 196, 98, 225)

    p.save()
    ex = ox + math.cos(ang) * length
    ey = oy + math.sin(ang) * length
    ctrl_y = oy - 16.0 if mode == "drop" else (oy + math.sin(ang) * length * 0.45)
    ctrl_x = ox + math.cos(ang) * length * 0.52

    path = QPainterPath()
    path.moveTo(ox, oy)
    path.quadTo(ctrl_x, ctrl_y, ex, ey)
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.setPen(QPen(col, 3.0 + 1.5 * charge, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    p.drawPath(path)

    tip_ang = math.atan2(ey - ctrl_y, ex - ctrl_x)
    head_len = 9.0 + 2.5 * charge
    p.setBrush(col)
    p.setPen(Qt.PenStyle.NoPen)
    head = QPainterPath()
    head.moveTo(ex, ey)
    head.lineTo(ex - math.cos(tip_ang - 0.55) * head_len, ey - math.sin(tip_ang - 0.55) * head_len)
    head.lineTo(ex - math.cos(tip_ang + 0.55) * head_len, ey - math.sin(tip_ang + 0.55) * head_len)
    head.closeSubpath()
    p.drawPath(head)

    if charge >= 0.22:
        lbl = labels.get(mode, "")
        if lbl:
            tag_w, tag_h = 54.0, 16.0
            tx = max(6.0, ex - 6.0)
            ty = ey - 20.0
            pill = QRectF(tx, ty, tag_w, tag_h)
            p.setBrush(QColor(28, 10, 22, 215))
            p.setPen(QPen(col, 1.1))
            p.drawRoundedRect(pill, 5.0, 5.0)
            p.setPen(col)
            font_aim, _, _ = _get_homu_fonts()
            p.setFont(font_aim)
            p.drawText(pill, Qt.AlignmentFlag.AlignCenter, lbl)
    p.restore()


def paint_animated_homu(
    p: QPainter,
    cx: float,
    foot_y: float,
    st: HomuAnimState,
    scale: float = 1.0,
) -> None:
    """Paint animated official multi-pose HOMU sprite holding a crimson-gold badminton racket."""
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
    p.translate(cx, foot_y)
    if abs(scale - 1.0) > 1e-3:
        p.scale(scale, scale)

    speed = abs(st.vx)
    run_amt = min(1.0, speed / 220.0) if st.on_ground else 0.0
    c = max(0.0, min(1.0, st.charge))
    sw = max(0.0, min(1.0, st.swing_flash))
    pose_key = select_homu_pose(st)

    # 1. Ground contact shadow & discrete dash stamina bar
    sh_y = min(38.0, st.altitude * 0.48)
    sh_scale = max(0.55, 1.0 - min(1.0, st.altitude / 180.0) * 0.38)
    sh_alpha = int(145 * sh_scale)
    p.save()
    p.translate(0.0, sh_y + 2.0)
    p.scale(1.0, 0.28)
    sh_g = QRadialGradient(0.0, 0.0, 38.0 * sh_scale)
    sh_g.setColorAt(0.0, QColor(28, 10, 22, sh_alpha))
    sh_g.setColorAt(1.0, QColor(28, 10, 22, 0))
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(sh_g)
    p.drawEllipse(QPointF(0.0, 0.0), 38.0 * sh_scale, 38.0 * sh_scale)
    p.restore()

    dash_bar = QRectF(-26.0, sh_y + 12.0, 52.0, 5.0)
    d_fill = max(0.0, min(1.0, st.dash_ready))
    p.setPen(QPen(QColor(255, 224, 152, 165 if d_fill >= 0.99 else 90), 1.0))
    p.setBrush(QColor(32, 14, 28, 185))
    p.drawRoundedRect(dash_bar, 2.5, 2.5)
    if d_fill > 0.02:
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(118, 232, 255) if d_fill >= 0.99 else QColor(220, 148, 86))
        p.drawRoundedRect(QRectF(-24.5, sh_y + 13.2, 49.0 * d_fill, 2.6), 1.3, 1.3)

    # 2. Hold-to-charge ring & MAX! callout (un-mirrored!)
    if c > 0.02:
        ring_r = 56.0
        ring_cy = -54.0
        ring_rect = QRectF(-ring_r, ring_cy - ring_r, ring_r * 2.0, ring_r * 2.0)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QColor(46, 18, 36, 140), 5.0))
        p.drawEllipse(ring_rect)
        if c >= 0.92:
            arc_c = QColor(255, 240, 138)
        elif c >= 0.45:
            arc_c = QColor(255, 184, 72)
        else:
            arc_c = QColor(255, 92, 138)
        p.setPen(QPen(arc_c, 4.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawArc(ring_rect, 90 * 16, int(-c * 360 * 16))
        if c >= 0.92:
            mbadge = QRectF(-24.0, ring_cy - ring_r - 18.0, 48.0, 16.0)
            p.setPen(QPen(QColor(255, 244, 178), 1.2))
            p.setBrush(QColor(186, 36, 74, 235))
            p.drawRoundedRect(mbadge, 6.0, 6.0)
            p.setPen(QColor(255, 246, 182))
            _, font_max, _ = _get_homu_fonts()
            p.setFont(font_max)
            p.drawText(mbadge, Qt.AlignmentFlag.AlignCenter, "MAX!")

    # 3. Directional aiming arrow (always points forward toward net on right)
    if c > 0.02:
        _paint_aim_arrow(p, 40.0, -58.0, st.aim_mode, c, st.on_ground)

    # 4. Dash speed lines & heel dust puffs
    if st.dash_timer > 0.0:
        trail_dir = -1.0 if st.vx >= 0 else 1.0
        p.setPen(QPen(QColor(255, 232, 152, 185), 2.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        for sy_off, ln in ((-72.0, 34.0), (-50.0, 46.0), (-26.0, 32.0)):
            p.drawLine(QPointF(trail_dir * 18.0, sy_off), QPointF(trail_dir * (18.0 + ln), sy_off))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(255, 240, 212, 140))
        p.drawEllipse(QPointF(trail_dir * 28.0, -6.0), 10.0, 5.5)
        p.drawEllipse(QPointF(trail_dir * 40.0, -9.0), 7.0, 4.0)

    # 5. Sprite + Racket assembly (mirrored cleanly by `facing`: +1 right, -1 left)
    p.save()
    p.scale(1.0 if st.facing >= 0 else -1.0, 1.0)

    idle_bob = math.sin(st.idle_phase * 2.6) * 2.0 * (1.0 - run_amt) if pose_key == "idle" else 0.0
    stride_hop = abs(math.sin(st.run_phase)) * 6.0 * run_amt if pose_key in ("run_1", "run_2") else 0.0
    jitter = math.sin(st.idle_phase * 40.0) * 1.4 * c if c > 0.35 else 0.0

    sx = 1.0 + 0.10 * c + 0.11 * st.land_squash - 0.05 * sw
    sy = 1.0 - 0.10 * c - 0.10 * st.land_squash + 0.04 * sw
    lean = 0.0
    if st.dash_timer > 0.0:
        lean = 14.0
    elif pose_key in ("run_1", "run_2"):
        lean = 6.0 * run_amt
    elif pose_key == "jump":
        lean = -4.0 if st.vy < 0 else 6.0
    elif c > 0.02:
        lean = -5.0 * c
    elif sw > 0.05:
        lean = 9.0 * sw

    p.save()
    p.translate(jitter, -stride_hop + idle_bob + 4.0 * st.land_squash + 3.0 * c)
    p.rotate(lean)
    p.scale(sx, sy)

    pm = _sprite_bank().get(pose_key)
    draw_h = 122.0 if pose_key == "miss" else 130.0
    if pm is not None and not pm.isNull():
        draw_w = draw_h * (pm.width() / max(1.0, float(pm.height())))
        p.drawPixmap(
            QRectF(-draw_w * 0.5, -draw_h, draw_w, draw_h),
            pm,
            QRectF(0.0, 0.0, float(pm.width()), float(pm.height())),
        )
    else:
        p.setPen(QPen(QColor(74, 38, 24), 2.4))
        p.setBrush(QColor(249, 198, 56))
        p.drawEllipse(QPointF(0.0, -48.0), 28.0, 38.0)

    # Sparkly win flair above head when scoring a point
    if st.emote == "win":
        p.setPen(QColor(255, 224, 118))
        _, _, font_win = _get_homu_fonts()
        p.setFont(font_win)
        p.drawText(QRectF(-38.0, -draw_h - 14.0, 76.0, 22.0), Qt.AlignmentFlag.AlignCenter, "★ ♪ ★")

    # Active Swing Crescent Slash
    if sw > 0.05:
        p.save()
        if st.swing_power >= 0.72:
            slash_col = QColor(255, 234, 118, int(235 * sw))
            w_s = 6.5
        elif st.swing_power >= 0.32:
            slash_col = QColor(255, 178, 92, int(220 * sw))
            w_s = 5.0
        else:
            slash_col = QColor(255, 124, 164, int(195 * sw))
            w_s = 3.8
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(slash_col, w_s, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawArc(QRectF(6.0, -96.0, 72.0, 78.0), -42 * 16, 120 * 16)
        p.restore()

    # Held crimson-gold badminton racket aligned cleanly with HOMU's front paw
    if pose_key == "miss":
        hand_x, hand_y, r_ang = 26.0, -26.0, 48.0
    elif sw > 0.02:
        hand_x, hand_y = 26.0 + 8.0 * sw, -46.0 - 6.0 * sw
        r_ang = 24.0 + 62.0 * sw
    elif c > 0.01:
        hand_x, hand_y = 18.0 - 12.0 * c, -38.0 - 14.0 * c
        r_ang = 12.0 - 74.0 * c
    elif pose_key == "jump":
        hand_x, hand_y, r_ang = 24.0, -56.0, -14.0
    elif pose_key in ("run_1", "run_2"):
        pump = math.sin(st.run_phase + math.pi) * 5.0 * run_amt
        hand_x, hand_y = 26.0 + pump, -44.0 - pump * 0.4
        r_ang = 22.0 + math.sin(st.run_phase) * 14.0 * run_amt
    else:
        hand_x, hand_y, r_ang = 22.0, -40.0, 18.0

    p.save()
    p.translate(hand_x, hand_y)
    p.rotate(r_ang)
    paint_luna_racket(
        p,
        scale_unit=0.56,
        smash_glow=max(c * 0.9, sw),
        is_player=True,
    )
    p.restore()

    p.restore()  # end squash/lean
    p.restore()  # end facing mirror
    p.restore()  # end outer
