"""Real-texture Live2D rig preserving Nano Banana 3's genuine ruby eyes, lashes, and soft blush."""

from __future__ import annotations

import json
import math
import pathlib
from typing import TYPE_CHECKING, Dict

from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import QColor, QLinearGradient, QPainter, QPainterPath, QPen, QRadialGradient

from core.models import AccessoryId, PetMood
from engine.accessories import paint_head_accessory

if TYPE_CHECKING:
    from engine.animator import RenderPose
    from engine.sprite_bank import SpriteBank

ROOT = pathlib.Path(__file__).resolve().parent.parent
RIG_JSON_PATH = ROOT / "assets" / "sprites" / "face_rig.json"

INK = QColor(51, 27, 36)            # #331B24 warm plum-dark outline matching official art
SKIN_DEFAULT = QColor(252, 241, 235)
SCLERA_WHITE = QColor(255, 251, 250)
MOUTH_DARK = QColor(142, 34, 62)
CORAL_PINK = QColor(246, 142, 166)


def _pen(color: QColor, width: float) -> QPen:
    pen = QPen(color, width)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    return pen


class SpineFaceRig:
    """Composites extracted real iris textures, smooth blinking lids, feathered blush, and official sticker mouths."""

    def __init__(self, config_path: pathlib.Path | None = None) -> None:
        path = config_path or RIG_JSON_PATH
        meta: Dict[str, object] = {}
        if path.exists():
            try:
                meta = json.loads(path.read_text(encoding="utf-8"))
            except Exception:
                meta = {}

        canvas = meta.get("canvas", [768, 960])
        self._cw = float(canvas[0]) if isinstance(canvas, list) and len(canvas) == 2 else 768.0
        self._ch = float(canvas[1]) if isinstance(canvas, list) and len(canvas) == 2 else 960.0

        s_rgb = meta.get("skin_rgb", [252, 241, 235])
        self._skin_color = QColor(int(s_rgb[0]), int(s_rgb[1]), int(s_rgb[2])) if isinstance(s_rgb, list) else SKIN_DEFAULT
        self._face_cx = float(meta.get("face_center_x", 407.0))
        self._crown_y = float(meta.get("crown_y", 175.0))
        self.head_crown_norm_y = float(meta.get("crown_norm_y", 0.1823))

        raw_pivots = meta.get("pivots", {}) if isinstance(meta.get("pivots"), dict) else {}
        self._pivots: Dict[str, tuple[float, float]] = {
            "neck": tuple(float(v) for v in raw_pivots.get("neck", [404.0, 514.0])),
            "tail_left": tuple(float(v) for v in raw_pivots.get("tail_left", [228.0, 578.0])),
            "tail_right": tuple(float(v) for v in raw_pivots.get("tail_right", [544.0, 578.0])),
            "leg_left": tuple(float(v) for v in raw_pivots.get("leg_left", [365.0, 750.0])),
            "leg_right": tuple(float(v) for v in raw_pivots.get("leg_right", [425.0, 750.0])),
        }

        self._left_iris_box = tuple(float(v) for v in meta.get("left_iris_box", [302, 396, 73, 64]))
        self._right_iris_box = tuple(float(v) for v in meta.get("right_iris_box", [442, 397, 69, 63]))
        self._left_lash_box = tuple(float(v) for v in meta.get("left_lash_box", [271, 379, 101, 33]))
        self._right_lash_box = tuple(float(v) for v in meta.get("right_lash_box", [440, 379, 102, 33]))
        self._left_eye = meta.get("left_eye", {"cx": 337.0, "cy": 428.0, "rx": 35.0, "ry": 31.0})
        self._right_eye = meta.get("right_eye", {"cx": 476.0, "cy": 428.0, "rx": 35.0, "ry": 31.0})
        self._left_brow = meta.get("left_brow", {"x0": 326.0, "y0": 353.0, "x1": 366.0, "y1": 347.0})
        self._right_brow = meta.get("right_brow", {"x0": 486.0, "y0": 353.0, "x1": 446.0, "y1": 347.0})
        self._left_blush = meta.get("left_blush", {"cx": 308.0, "cy": 468.0, "rx": 28.0, "ry": 14.0})
        self._right_blush = meta.get("right_blush", {"cx": 496.0, "cy": 468.0, "rx": 28.0, "ry": 14.0})
        self._mouth = meta.get("mouth", {"cx": 407.0, "cy": 489.0})

    @staticmethod
    def _blink_amount(t: float, mood: PetMood, static_bake: bool) -> float:
        """Smooth periodic blinking every ~3.8s on open-eye moods."""
        if static_bake or mood in (PetMood.PAT, PetMood.DRAG, PetMood.EAT):
            return 0.0
        cycle = t % 7.6
        for start, dur in ((3.20, 0.16), (6.50, 0.15), (6.72, 0.15)):
            if start <= cycle <= start + dur:
                u = (cycle - start) / dur
                return math.sin(u * math.pi) ** 1.3
        return 0.0

    def paint_live(
        self,
        painter: QPainter,
        draw_rect: QRectF,
        sprites: SpriteBank,
        pose: RenderPose,
        accessory: AccessoryId = AccessoryId.NONE,
        use_raw_layers: bool = False,
        static_bake: bool = False,
    ) -> None:
        """Render complete articulated 2D Spine Live2D character frame."""
        mood = pose.curr_mood
        blink = self._blink_amount(pose.time_sec, mood, static_bake)
        closed_eyes = mood in (PetMood.PAT, PetMood.DRAG, PetMood.EAT) or blink >= 0.85
        use_yandere = (mood == PetMood.YANDERE) or pose.is_blood_moon

        def _get_layer(name: str):
            if use_raw_layers:
                return sprites.raw_layer_pixmap(name)
            return sprites.layer_pixmap(name)

        canvas_rect = QRectF(0.0, 0.0, self._cw, self._ch)

        def _draw_part(name: str, pivot: tuple[float, float] | None = None, rot_deg: float = 0.0, dx: float = 0.0, dy: float = 0.0) -> None:
            if use_raw_layers:
                pm = sprites.raw_layer_pixmap(name)
                if pm is None:
                    return
                dst_rect = canvas_rect
                src_rect = QRectF(0.0, 0.0, float(pm.width()), float(pm.height()))
            else:
                pair = sprites.layer_cropped(name)
                if pair is not None:
                    pm, dst_rect = pair
                    src_rect = QRectF(0.0, 0.0, float(pm.width()), float(pm.height()))
                else:
                    pm = sprites.layer_pixmap(name)
                    if pm is None:
                        return
                    dst_rect = canvas_rect
                    src_rect = QRectF(0.0, 0.0, float(pm.width()), float(pm.height()))

            if pivot is not None and (abs(rot_deg) > 1e-3 or abs(dx) > 1e-3 or abs(dy) > 1e-3):
                px, py = pivot
                painter.save()
                painter.translate(px + dx, py + dy)
                painter.rotate(rot_deg)
                painter.translate(-px, -py)
                painter.drawPixmap(dst_rect, pm, src_rect)
                painter.restore()
            else:
                painter.drawPixmap(dst_rect, pm, src_rect)

        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.translate(draw_rect.left(), draw_rect.top())
        painter.scale(draw_rect.width() / self._cw, draw_rect.height() / self._ch)

        # 1. Soft ground contact shadow beneath shoes
        if not static_bake and pose.shadow_alpha > 0.01 and pose.shadow_scale > 0.01:
            srx = 124.0 * pose.shadow_scale
            sry = 22.0 * pose.shadow_scale
            painter.save()
            painter.translate(404.0, 916.0)
            painter.scale(1.0, sry / max(1.0, srx))
            sgrad = QRadialGradient(0.0, 0.0, srx)
            a_c = int(max(0, min(255, pose.shadow_alpha * 255)))
            sgrad.setColorAt(0.0, QColor(34, 12, 26, a_c))
            sgrad.setColorAt(0.65, QColor(34, 12, 26, int(a_c * 0.45)))
            sgrad.setColorAt(1.0, QColor(34, 12, 26, 0))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(sgrad)
            painter.drawEllipse(QPointF(0.0, 0.0), srx, srx)
            painter.restore()

        # 2. Articulated twin-tails, dark gothic underskirt lining, & lower legs (behind torso/skirt)
        _draw_part("part_twintail_left", self._pivots["tail_left"], pose.tail_left_deg)
        _draw_part("part_twintail_right", self._pivots["tail_right"], pose.tail_right_deg)
        _draw_part("part_underskirt")
        _draw_part("part_leg_left", self._pivots["leg_left"], pose.leg_left_deg)
        _draw_part("part_leg_right", self._pivots["leg_right"], pose.leg_right_deg)

        # 3. Torso, coattails & raised hands
        _draw_part("part_body")

        # 4. Articulated Head Assembly pivoting around neck
        nx, ny = self._pivots["neck"]
        painter.save()
        painter.translate(nx + pose.head_dx, ny + pose.head_dy)
        painter.rotate(pose.head_rot_deg)
        painter.translate(-nx, -ny)

        _draw_part("part_head_sclera")

        if closed_eyes:
            # Cover eye socket + lower iris rim cleanly behind bangs (never poking past hair contours!)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(self._skin_color)
            for eye_info in (self._left_eye, self._right_eye):
                painter.drawEllipse(
                    QPointF(float(eye_info["cx"]), float(eye_info["cy"]) + 4.5),
                    float(eye_info["rx"]) + 4.5,
                    float(eye_info["ry"]) + 4.5,
                )
            self._paint_closed_eyes(painter, mood)
        else:
            dx = max(-5.5, min(5.5, pose.lean_x * 5.5)) if not static_bake else 0.0
            dy = max(-3.0, min(3.0, pose.lean_y * 3.0)) if not static_bake else 0.0
            if mood == PetMood.SHY:
                dx += 4.2
                dy += 1.2
            elif mood == PetMood.POUT:
                dx -= 4.2
                dy -= 1.2
            elif mood == PetMood.SIT:
                dy += 1.8

            lid_drop = 0.0
            if mood == PetMood.SLEEPY:
                lid_drop = 0.42
            elif mood == PetMood.POUT:
                lid_drop = 0.24
            lid_drop = max(lid_drop, blink * 0.85)

            for is_left, eye_info, iris_box, lash_box in (
                (True, self._left_eye, self._left_iris_box, self._left_lash_box),
                (False, self._right_eye, self._right_iris_box, self._right_lash_box),
            ):
                self._paint_tracked_iris_and_lash(
                    painter,
                    iris_pm=sprites.iris_pixmap(is_left, yandere=use_yandere),
                    lash_pm=sprites.lash_pixmap(is_left),
                    eye_info=eye_info,
                    iris_box=iris_box,
                    lash_box=lash_box,
                    dx=dx,
                    dy=dy,
                    lid_drop=lid_drop,
                    mood=mood,
                    is_left=is_left,
                )

            if use_yandere:
                self._paint_yandere_brow_shadow(painter)

        # Floating bangs & side locks cleanly overlapping eye tops and lowered lids
        _draw_part("part_head_bangs_frame")

        # Expressive dynamic mood eyebrows + soft blush + lips + dainty stickers + head-tracked accessory
        self._paint_eyebrows(painter, mood)
        self._paint_soft_blush(painter, mood)
        self._paint_mouth(painter, mood, voice_rms=0.0 if static_bake else pose.voice_rms)
        self._paint_mini_sticker_accent(painter, mood, pose.is_blood_moon)

        if accessory != AccessoryId.NONE and not static_bake:
            painter.save()
            painter.translate(self._face_cx, 0.0)
            paint_head_accessory(painter, accessory, head_top_y=self._crown_y, head_w=self._cw, t=pose.time_sec)
            painter.restore()

        painter.restore()  # end Head bone
        painter.restore()  # end canvas transform

    def _paint_tracked_iris_and_lash(
        self,
        painter: QPainter,
        iris_pm,
        lash_pm,
        eye_info: Dict[str, float],
        iris_box: tuple[float, ...],
        lash_box: tuple[float, ...],
        dx: float,
        dy: float,
        lid_drop: float,
        mood: PetMood,
        is_left: bool,
    ) -> None:
        if iris_pm is not None:
            ecx = float(eye_info["cx"])
            ecy = float(eye_info["cy"])
            rx = float(eye_info["rx"])
            ry = float(eye_info["ry"])

            socket_clip = QPainterPath()
            socket_clip.addEllipse(QPointF(ecx, ecy - 1.0), rx + 2.0, ry + 1.0)
            painter.save()
            painter.setClipPath(socket_clip)

            ix0, iy0, iw, ih = iris_box
            painter.drawPixmap(
                QRectF(ix0 + dx, iy0 + dy, iw, ih),
                iris_pm,
                QRectF(0.0, 0.0, float(iris_pm.width()), float(iris_pm.height())),
            )

            # Luminous 4-point star sparkle on HAPPY open eyes
            if mood == PetMood.HAPPY:
                sx = ix0 + iw * 0.68 + dx
                sy = iy0 + ih * 0.68 + dy
                sr = 4.6
                star = QPainterPath()
                star.moveTo(sx, sy - sr)
                star.lineTo(sx + sr * 0.30, sy - sr * 0.30)
                star.lineTo(sx + sr, sy)
                star.lineTo(sx + sr * 0.30, sy + sr * 0.30)
                star.lineTo(sx, sy + sr)
                star.lineTo(sx - sr * 0.30, sy + sr * 0.30)
                star.lineTo(sx - sr, sy)
                star.lineTo(sx - sr * 0.30, sy - sr * 0.30)
                star.closeSubpath()
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor(255, 248, 206, 215))
                painter.drawPath(star)
            painter.restore()

            # Skin eyelid hood clipped cleanly inside extended eye dome before drawing single moving real lash
            drop_px = lid_drop * 34.0
            if lid_drop > 0.04:
                lx, ly, lw, lh = lash_box
                hood_bottom = ly + drop_px + lh * 0.62
                hood_clip = QPainterPath()
                hood_clip.addEllipse(QPointF(ecx, ecy + 2.0), rx + 11.0, ry + 15.0)
                painter.save()
                painter.setClipPath(hood_clip)
                hood = QPainterPath()
                hood.moveTo(ecx - 44.0, ecy - 54.0)
                hood.lineTo(ecx + 44.0, ecy - 54.0)
                hood.lineTo(ecx + 44.0, hood_bottom)
                hood.quadTo(ecx, hood_bottom + (2.0 if mood == PetMood.POUT else 4.0), ecx - 44.0, hood_bottom)
                hood.closeSubpath()
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(self._skin_color)
                painter.drawPath(hood)
                painter.restore()
        else:
            drop_px = lid_drop * 34.0

        # Draw SINGLE real extracted upper eyelash translating & tilting naturally with eyelid
        if lash_pm is not None:
            lx, ly, lw, lh = lash_box
            tilt_deg = 0.0
            if mood == PetMood.POUT:
                tilt_deg = 3.2 if is_left else -3.2
            elif mood == PetMood.SLEEPY:
                tilt_deg = -1.5 if is_left else 1.5

            lcx = lx + lw * 0.5
            lcy = ly + lh * 0.5 + drop_px
            painter.save()
            painter.translate(lcx, lcy)
            if abs(tilt_deg) > 1e-3:
                painter.rotate(tilt_deg)
            painter.translate(-lw * 0.5, -lh * 0.5)
            painter.drawPixmap(
                QRectF(0.0, 0.0, lw, lh),
                lash_pm,
                QRectF(0.0, 0.0, float(lash_pm.width()), float(lash_pm.height())),
            )
            painter.restore()

    def _paint_eyebrows(self, painter: QPainter, mood: PetMood) -> None:
        """Draw crisp bold #331B24 tapered curved mood eyebrows readable at all pet scales."""
        if mood in (PetMood.HAPPY, PetMood.EAT):
            o_dy, i_dy, arch, lw = -4.0, -5.5, -7.5, 4.6
        elif mood in (PetMood.SHY, PetMood.PAT):
            o_dy, i_dy, arch, lw = 2.0, -6.5, -5.0, 4.4
        elif mood == PetMood.POUT:
            o_dy, i_dy, arch, lw = -6.0, 8.0, -1.5, 5.2
        elif mood == PetMood.YANDERE:
            o_dy, i_dy, arch, lw = -2.5, 6.0, -2.0, 5.0
        elif mood == PetMood.SLEEPY:
            o_dy, i_dy, arch, lw = 4.5, 1.5, -2.5, 4.4
        elif mood == PetMood.DRAG:
            o_dy, i_dy, arch, lw = 0.0, -10.5, -7.0, 4.8
        else:
            o_dy, i_dy, arch, lw = -0.5, -2.5, -5.0, 4.4

        painter.save()
        painter.setPen(_pen(INK, lw))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        for brow in (self._left_brow, self._right_brow):
            x0, y0 = float(brow["x0"]), float(brow["y0"]) + o_dy
            x1, y1 = float(brow["x1"]), float(brow["y1"]) + i_dy
            mx = (x0 + x1) * 0.5
            my = (y0 + y1) * 0.5 + arch
            p = QPainterPath()
            p.moveTo(x0, y0)
            p.quadTo(mx, my, x1, y1)
            painter.drawPath(p)
        painter.restore()

    @staticmethod
    def _paint_yandere_brow_shadow(painter: QPainter) -> None:
        """Soft translucent anime gloom veil over upper forehead & eye tops."""
        grad = QLinearGradient(407.0, 355.0, 407.0, 434.0)
        grad.setColorAt(0.0, QColor(34, 6, 20, 92))
        grad.setColorAt(0.65, QColor(34, 6, 20, 42))
        grad.setColorAt(1.0, QColor(34, 6, 20, 0))
        painter.save()
        clip = QPainterPath()
        clip.addEllipse(QPointF(406.0, 425.0), 135.0, 82.0)
        painter.setClipPath(clip)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(grad)
        painter.drawRect(QRectF(270.0, 355.0, 275.0, 80.0))
        painter.restore()

    def _paint_closed_eyes(self, painter: QPainter, mood: PetMood) -> None:
        """Plush variable-width studio chibi closed eyes for DRAG (> <), PAT/EAT (^ ^), and blink."""
        for is_left, eye_info in ((True, self._left_eye), (False, self._right_eye)):
            cx = float(eye_info["cx"])
            cy = float(eye_info["cy"]) - 1.5
            side = -1.0 if is_left else 1.0  # -1 = left eye outer left, +1 = right eye outer right

            if mood == PetMood.DRAG:
                # Lush soft plush ＞ ＜ squeeze eyes: rounded bounce curve tapering smoothly into outer wings
                vx = cx - side * 14.5
                ox = cx + side * 24.0
                vy_top, vy_bot = cy - 15.5, cy + 14.5
                plush = QPainterPath()
                plush.moveTo(ox, vy_top)
                plush.quadTo(cx - side * 5.0, cy - 10.5, vx - side * 1.5, cy - 4.0)
                plush.quadTo(vx - side * 5.5, cy, vx - side * 1.5, cy + 4.0)
                plush.quadTo(cx - side * 5.0, cy + 10.5, ox, vy_bot)
                plush.quadTo(cx + side * 2.5, cy + 2.8, vx + side * 8.5, cy)
                plush.quadTo(cx + side * 2.5, cy - 2.8, ox, vy_top)
                plush.closeSubpath()
                painter.setPen(_pen(INK, 5.2))
                painter.setBrush(INK)
                painter.drawPath(plush)

                # Soft cute outer corner lash flicks
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.setPen(_pen(INK, 5.2))
                painter.drawLine(QPointF(ox - side * 2.0, vy_top + 2.0), QPointF(ox + side * 8.5, vy_top - 4.5))

                # Glistening translucent sky-blue anime tear glint at outer eye corner
                tx, ty = ox + side * 5.0, cy + 13.5
                tear = QPainterPath()
                tear.moveTo(tx, ty - 7.5)
                tear.cubicTo(tx + 7.0, ty - 2.0, tx + 6.5, ty + 7.5, tx, ty + 7.5)
                tear.cubicTo(tx - 6.5, ty + 7.5, tx - 7.0, ty - 2.0, tx, ty - 7.5)
                tear.closeSubpath()
                tgrad = QRadialGradient(tx - 1.5, ty + 1.0, 8.0)
                tgrad.setColorAt(0.0, QColor(235, 250, 255, 240))
                tgrad.setColorAt(0.65, QColor(148, 218, 255, 225))
                tgrad.setColorAt(1.0, QColor(102, 186, 242, 210))
                painter.setPen(_pen(INK, 2.2))
                painter.setBrush(tgrad)
                painter.drawPath(tear)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor(255, 255, 255, 245))
                painter.drawEllipse(QPointF(tx - 1.8, ty + 1.5), 2.1, 2.6)

            elif mood in (PetMood.PAT, PetMood.EAT):
                # Thick plush calligraphic ^ ^ happy crescents (~10px thick crest tapering to winged tips)
                ix = cx - side * 24.0
                ox = cx + side * 24.0
                crest = QPainterPath()
                crest.moveTo(ix, cy + 6.0)
                crest.quadTo(cx, cy - 22.0, ox, cy + 5.0)
                crest.quadTo(cx, cy - 11.5, ix, cy + 6.0)
                crest.closeSubpath()
                painter.setPen(_pen(INK, 4.6))
                painter.setBrush(INK)
                painter.drawPath(crest)

                # Cheerful upturned outer lash wing
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.setPen(_pen(INK, 4.8))
                painter.drawLine(QPointF(ox - side * 2.0, cy + 3.0), QPointF(ox + side * 10.5, cy - 6.5))

                # Subtle delicate pink cheek-lift curve underneath happy squint
                painter.setPen(_pen(QColor(238, 146, 168, 150), 2.6))
                under = QPainterPath()
                under.moveTo(ix + side * 4.0, cy + 16.0)
                under.quadTo(cx, cy + 20.5, ox - side * 4.0, cy + 16.0)
                painter.drawPath(under)

            else:
                # Natural silky resting blink ◡
                ix = cx - side * 26.0
                ox = cx + side * 26.0
                blink_arc = QPainterPath()
                blink_arc.moveTo(ix, cy + 5.0)
                blink_arc.quadTo(cx, cy + 19.5, ox, cy + 5.0)
                blink_arc.quadTo(cx, cy + 12.5, ix, cy + 5.0)
                blink_arc.closeSubpath()
                painter.setPen(_pen(INK, 4.2))
                painter.setBrush(INK)
                painter.drawPath(blink_arc)
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.setPen(_pen(INK, 4.2))
                painter.drawLine(QPointF(ox - side * 2.0, cy + 4.5), QPointF(ox + side * 9.5, cy - 2.0))

    def _paint_soft_blush(self, painter: QPainter, mood: PetMood) -> None:
        """Ultra-soft zero-hard-edge feathered radial blush + puffed cheek detail."""
        alpha_map = {
            PetMood.SHY: 124,
            PetMood.PAT: 118,
            PetMood.DRAG: 116,
            PetMood.EAT: 90,
            PetMood.HAPPY: 56,
            PetMood.POUT: 64,
        }
        alpha_center = alpha_map.get(mood, 0)
        if alpha_center <= 0:
            return

        painter.save()
        for info in (self._left_blush, self._right_blush):
            cx, cy = float(info["cx"]), float(info["cy"])
            rx, ry = float(info["rx"]) * 1.20, float(info["ry"]) * 1.26
            painter.save()
            painter.translate(cx, cy)
            painter.scale(1.0, ry / rx)
            grad = QRadialGradient(0.0, 0.0, rx)
            grad.setColorAt(0.0, QColor(244, 122, 148, alpha_center))
            grad.setColorAt(0.55, QColor(246, 148, 168, int(alpha_center * 0.44)))
            grad.setColorAt(1.0, QColor(248, 170, 185, 0))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(grad)
            painter.drawEllipse(QPointF(0.0, 0.0), rx, rx)
            painter.restore()

            if mood in (PetMood.SHY, PetMood.PAT, PetMood.DRAG):
                painter.setPen(_pen(QColor(224, 98, 128, 142), 2.1))
                for dx in (-9.5, 0.0, 9.5):
                    painter.drawLine(QPointF(cx + dx + 2.5, cy - 4.8), QPointF(cx + dx - 2.5, cy + 4.8))

        if mood == PetMood.POUT:
            # Cute puffed lower-left cheek contour highlight
            painter.setPen(_pen(QColor(220, 126, 142, 145), 2.6))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            puff = QPainterPath()
            puff.moveTo(298.0, 476.0)
            puff.quadTo(289.0, 488.0, 300.0, 498.0)
            painter.drawPath(puff)
        painter.restore()

    def _paint_mouth(self, painter: QPainter, mood: PetMood, voice_rms: float) -> None:
        mx = float(self._mouth["cx"])
        my = float(self._mouth["cy"])

        # Smooth 60Hz real-time lip-sync mouth
        if voice_rms >= 0.045:
            open_amt = min(1.0, (voice_rms - 0.045) / 0.28)
            mw = 8.0 + open_amt * 5.0
            mh = 4.5 + open_amt * 8.5
            mpath = QPainterPath()
            mpath.moveTo(mx - mw, my - 1.5)
            mpath.quadTo(mx, my - 3.0, mx + mw, my - 1.5)
            mpath.cubicTo(mx + mw * 0.85, my + mh, mx - mw * 0.85, my + mh, mx - mw, my - 1.5)
            mpath.closeSubpath()
            painter.setPen(_pen(INK, 3.0))
            painter.setBrush(MOUTH_DARK)
            painter.drawPath(mpath)
            if mh > 6.5:
                painter.save()
                painter.setClipPath(mpath)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(CORAL_PINK)
                painter.drawEllipse(QPointF(mx, my + mh * 0.65), mw * 0.7, mh * 0.44)
                painter.restore()
            return

        if mood in (PetMood.HAPPY, PetMood.EAT):
            # Exact user_style_full.jpg compact cheerful coral-pink open smile
            mpath = QPainterPath()
            mpath.moveTo(mx - 11.5, my - 2.0)
            mpath.quadTo(mx, my - 3.5, mx + 11.5, my - 2.0)
            mpath.cubicTo(mx + 10.5, my + 11.5, mx - 10.5, my + 11.5, mx - 11.5, my - 2.0)
            mpath.closeSubpath()
            painter.setPen(_pen(INK, 3.0))
            painter.setBrush(QColor(156, 46, 72))
            painter.drawPath(mpath)
            painter.save()
            painter.setClipPath(mpath)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(CORAL_PINK)
            painter.drawEllipse(QPointF(mx, my + 7.5), 9.0, 6.2)
            # Subtle tiny white fang
            fang = QPainterPath()
            fang.moveTo(mx + 4.2, my - 2.2)
            fang.lineTo(mx + 6.4, my + 2.0)
            fang.lineTo(mx + 8.6, my - 2.2)
            painter.setBrush(SCLERA_WHITE)
            painter.drawPath(fang)
            painter.restore()

        elif mood == PetMood.SHY:
            # Exact user_style_closeup.jpg tiny surprised oval 'o' mouth
            painter.setPen(_pen(INK, 2.8))
            painter.setBrush(QColor(246, 138, 162))
            painter.drawEllipse(QPointF(mx, my + 1.5), 4.8, 4.4)

        elif mood == PetMood.YANDERE:
            # Confident gentle sly smile with delicate tiny fang
            smile = QPainterPath()
            smile.moveTo(mx - 13.5, my - 1.5)
            smile.quadTo(mx, my + 8.5, mx + 14.5, my - 2.2)
            painter.setPen(_pen(INK, 3.1))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(smile)
            fang = QPainterPath()
            fang.moveTo(mx + 5.5, my + 1.5)
            fang.lineTo(mx + 8.2, my + 6.8)
            fang.lineTo(mx + 11.0, my + 0.2)
            fang.closeSubpath()
            painter.setPen(_pen(INK, 2.0))
            painter.setBrush(SCLERA_WHITE)
            painter.drawPath(fang)

        elif mood == PetMood.POUT:
            # Cute tiny puckered sulky lip
            pout = QPainterPath()
            pout.moveTo(mx - 6.5, my + 2.5)
            pout.quadTo(mx, my - 2.5, mx + 6.5, my + 2.5)
            painter.setPen(_pen(INK, 3.0))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(pout)

        elif mood == PetMood.SLEEPY:
            # Cute soft sleepy yawning coral 'o'
            painter.setPen(_pen(INK, 2.8))
            painter.setBrush(QColor(246, 136, 160))
            painter.drawEllipse(QPointF(mx, my + 2.5), 5.8, 7.0)

        elif mood == PetMood.PAT:
            # Soft melted ':3' cat smile
            cat = QPainterPath()
            cat.moveTo(mx - 12.0, my)
            cat.quadTo(mx - 6.0, my + 7.2, mx, my + 0.5)
            cat.quadTo(mx + 6.0, my + 7.2, mx + 12.0, my)
            painter.setPen(_pen(INK, 3.6))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(cat)

        elif mood == PetMood.DRAG:
            # Cute plush flustered wide '▽' / wavy squeal mouth with tongue highlight
            wavy = QPainterPath()
            wavy.moveTo(mx - 11.0, my + 2.5)
            wavy.cubicTo(mx - 4.0, my - 4.0, mx + 4.0, my + 4.5, mx + 11.0, my + 2.5)
            wavy.cubicTo(mx + 9.5, my + 13.5, mx - 9.5, my + 13.5, mx - 11.0, my + 2.5)
            wavy.closeSubpath()
            painter.setPen(_pen(INK, 3.4))
            painter.setBrush(QColor(172, 48, 76))
            painter.drawPath(wavy)
            painter.save()
            painter.setClipPath(wavy)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(CORAL_PINK)
            painter.drawEllipse(QPointF(mx, my + 10.5), 8.5, 6.0)
            painter.restore()

        elif mood == PetMood.SIT:
            # Content sweet smile slightly warmer than IDLE
            hum = QPainterPath()
            hum.moveTo(mx - 9.5, my - 0.5)
            hum.quadTo(mx, my - 1.5, mx + 9.5, my - 0.5)
            hum.quadTo(mx + 6.5, my + 7.5, mx, my + 7.5)
            hum.quadTo(mx - 6.5, my + 7.5, mx - 9.5, my - 0.5)
            painter.setPen(_pen(INK, 2.8))
            painter.setBrush(CORAL_PINK)
            painter.drawPath(hum)

        else:
            # IDLE: matches original delicate Luna smile 1:1
            smile = QPainterPath()
            smile.moveTo(mx - 10.5, my - 0.5)
            smile.quadTo(mx, my + 6.5, mx + 10.5, my - 0.5)
            painter.setPen(_pen(INK, 3.0))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(smile)

    @staticmethod
    def _paint_mini_sticker_accent(painter: QPainter, mood: PetMood, is_blood_moon: bool) -> None:
        """Tasteful, dainty official-sticker-style mini marks matching user_style_closeup.jpg."""
        if mood == PetMood.POUT:
            painter.save()
            painter.translate(534.0, 326.0)
            painter.setPen(_pen(QColor(224, 42, 82), 4.0))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            for ang in (0.0, 90.0, 180.0, 270.0):
                painter.save()
                painter.rotate(ang)
                arc = QPainterPath()
                arc.moveTo(-12.0, -4.0)
                arc.quadTo(-3.0, -3.5, -4.0, -12.0)
                painter.drawPath(arc)
                painter.restore()
            painter.restore()
        elif mood in (PetMood.SHY, PetMood.DRAG):
            painter.save()
            painter.translate(536.0, 338.0)
            drop = QPainterPath()
            drop.moveTo(0.0, -16.0)
            drop.cubicTo(11.0, 0.0, 12.0, 14.0, 0.0, 15.0)
            drop.cubicTo(-12.0, 14.0, -11.0, 0.0, 0.0, -16.0)
            painter.setPen(_pen(INK, 3.0))
            painter.setBrush(QColor(192, 236, 255))
            painter.drawPath(drop)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(255, 255, 255, 230))
            painter.drawEllipse(QPointF(-3.2, 3.0), 2.8, 4.4)
            painter.restore()
        elif mood == PetMood.PAT:
            painter.save()
            painter.translate(536.0, 330.0)
            h = QPainterPath()
            h.moveTo(0.0, 12.0)
            h.cubicTo(-14.0, 3.0, -14.0, -11.0, -6.0, -11.0)
            h.cubicTo(-1.5, -11.0, 0.0, -6.0, 0.0, -4.5)
            h.cubicTo(0.0, -6.0, 1.5, -11.0, 6.0, -11.0)
            h.cubicTo(14.0, -11.0, 14.0, 3.0, 0.0, 12.0)
            painter.setPen(_pen(INK, 3.0))
            painter.setBrush(QColor(248, 96, 136))
            painter.drawPath(h)
            painter.restore()
        elif mood == PetMood.SIT:
            painter.save()
            painter.translate(538.0, 332.0)
            painter.setPen(_pen(INK, 3.6))
            painter.setBrush(QColor(232, 62, 108))
            painter.drawEllipse(QPointF(-5.0, 10.0), 8.0, 6.5)
            stem = QPainterPath()
            stem.moveTo(2.0, 10.0)
            stem.lineTo(2.0, -14.0)
            stem.quadTo(14.0, -11.0, 12.0, -1.0)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(stem)
            painter.restore()
        elif mood == PetMood.YANDERE or is_blood_moon:
            # Subtle dramatic crimson-gold spark beside temple
            painter.save()
            painter.translate(538.0, 330.0)
            sp = QPainterPath()
            sp.moveTo(0.0, -14.0)
            sp.lineTo(3.5, -3.5)
            sp.lineTo(14.0, 0.0)
            sp.lineTo(3.5, 3.5)
            sp.lineTo(0.0, 14.0)
            sp.lineTo(-3.5, 3.5)
            sp.lineTo(-14.0, 0.0)
            sp.lineTo(-3.5, -3.5)
            sp.closeSubpath()
            painter.setPen(_pen(INK, 2.8))
            painter.setBrush(QColor(242, 46, 92))
            painter.drawPath(sp)
            painter.restore()
