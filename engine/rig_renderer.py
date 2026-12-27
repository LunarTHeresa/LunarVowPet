"""60 FPS hierarchical 9-bone Spine-2D chibi renderer using native segmented textures."""

from __future__ import annotations

import json
import math
import pathlib
from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence

from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import QColor, QImage, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap

from core.models import AccessoryId, PetMood
from core.paths import RESOURCE_ROOT
from engine.accessories import paint_head_accessories, paint_luna_racket
from engine.animator import RenderPose

DEFAULT_RIG_DIR = RESOURCE_ROOT / "assets" / "rig"
DEFAULT_HOMU_PATH = RESOURCE_ROOT / "assets" / "accessories" / "homu_plush.png"
DEFAULT_UMBRELLA_PATH = RESOURCE_ROOT / "assets" / "accessories" / "gothic_umbrella.png"
DEFAULT_UMBRELLA_FRONT_PATH = RESOURCE_ROOT / "assets" / "accessories" / "gothic_umbrella_front.png"
DEFAULT_UMBRELLA_BACK_PATH = RESOURCE_ROOT / "assets" / "accessories" / "gothic_umbrella_back.png"


@dataclass
class _RigPart:
    pixmap: QPixmap
    pivot_canvas: QPointF
    pivot_local: QPointF
    orig_w: float
    orig_h: float
    src_rect: QRectF
    dst_rect: QRectF
    file_path: pathlib.Path


class ChibiRigRenderer:
    """Renders hierarchical 9-bone skeleton (head->tails+accessory, waist->torso+arms+skirt, grounded legs)."""

    _BODY_KEYS = (
        "tail_left",
        "tail_right",
        "skirt_back",
        "leg_left",
        "leg_right",
        "torso",
        "arm_left",
        "arm_right",
    )
    _SIDE_BODY_KEYS = (
        "tail_far_side",
        "tail_near_side",
        "arm_back_side",
        "skirt_back_side",
        "leg_back_side",
        "leg_front_side",
        "torso_side",
        "arm_front_side",
    )

    def __init__(self, rig_dir: Optional[pathlib.Path] = None) -> None:
        self._dir = rig_dir or DEFAULT_RIG_DIR
        self._parts: Dict[str, _RigPart] = {}
        self._heads: Dict[str, _RigPart] = {}
        self._side_parts: Dict[str, _RigPart] = {}
        self._side_heads: Dict[str, _RigPart] = {}
        self._meta: dict = {}
        self._homu_pm: Optional[QPixmap] = None
        self._homu_loaded: bool = False
        self._umbrella_pm: Optional[QPixmap] = None
        self._umbrella_loaded: bool = False
        self._umbrella_front_pm: Optional[QPixmap] = None
        self._umbrella_back_pm: Optional[QPixmap] = None
        self._umbrella_layers_loaded: bool = False
        self._cache_w: float = 560.0
        self._cache_h: float = 700.0
        self._mipmap_ratio: float = 1.0
        self._side_loaded: bool = False
        self.ready: bool = False
        self.has_side_rig: bool = False
        self._load()

    def _get_homu_pixmap(self) -> Optional[QPixmap]:
        if not self._homu_loaded:
            self._homu_loaded = True
            if DEFAULT_HOMU_PATH.exists():
                pm = QPixmap(str(DEFAULT_HOMU_PATH))
                if not pm.isNull():
                    self._homu_pm = pm
        return self._homu_pm

    def _get_umbrella_pixmap(self) -> Optional[QPixmap]:
        if not self._umbrella_loaded:
            self._umbrella_loaded = True
            if DEFAULT_UMBRELLA_PATH.exists():
                pm = QPixmap(str(DEFAULT_UMBRELLA_PATH))
                if not pm.isNull():
                    self._umbrella_pm = pm
        return self._umbrella_pm

    def _get_umbrella_layers(self) -> tuple[Optional[QPixmap], Optional[QPixmap]]:
        if not self._umbrella_layers_loaded:
            self._umbrella_layers_loaded = True
            if DEFAULT_UMBRELLA_FRONT_PATH.exists():
                pf = QPixmap(str(DEFAULT_UMBRELLA_FRONT_PATH))
                if not pf.isNull():
                    self._umbrella_front_pm = pf
            if DEFAULT_UMBRELLA_BACK_PATH.exists():
                pb = QPixmap(str(DEFAULT_UMBRELLA_BACK_PATH))
                if not pb.isNull():
                    self._umbrella_back_pm = pb
        if self._umbrella_front_pm is not None and self._umbrella_back_pm is not None:
            return self._umbrella_front_pm, self._umbrella_back_pm
        return None, self._get_umbrella_pixmap()

    def _draw_gothic_umbrella(
        self,
        painter: QPainter,
        pose: RenderPose,
        upper_dy: float,
        side: bool = False,
        layer: str = "back",
        desk_mode: bool = False,
    ) -> None:
        """Render split 2-layer chibi gothic parasol (back=underside+pole behind Luna, front=dome+bow over crown)."""
        front_pm, back_pm = self._get_umbrella_layers()
        pm = front_pm if layer == "front" else back_pm
        if pm is None:
            return
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        if side:
            target_h = 520.0
            ax = 316.0 + pose.head_dx * 0.4
            ay = 406.0 + upper_dy
            rot_deg = 10.0 + math.sin(pose.time_sec * 2.4) * 1.8
        elif desk_mode:
            target_h = 490.0
            ax = 376.0 + pose.head_dx * 0.4
            ay = 426.0 + upper_dy
            rot_deg = -14.5 + math.sin(pose.time_sec * 2.2) * 1.8
        else:
            target_h = 545.0
            ax = 376.0 + pose.head_dx * 0.4
            ay = 408.0 + upper_dy
            rot_deg = -14.5 + math.sin(pose.time_sec * 2.2) * 1.8
        scale_u = target_h / max(1.0, float(pm.height()))
        draw_w = pm.width() * scale_u
        grip_x = draw_w * 0.50
        grip_y = target_h * 0.87
        painter.translate(ax, ay)
        painter.rotate(rot_deg)
        dst = QRectF(-grip_x, -grip_y, draw_w, target_h)
        painter.drawPixmap(dst, pm, QRectF(0.0, 0.0, float(pm.width()), float(pm.height())))
        painter.restore()

    @staticmethod
    def _tier_ratio_for(scale: float, dpr: float) -> float:
        eff = max(0.25, float(scale) * max(1.0, float(dpr)))
        if eff <= 0.78:
            return 0.5
        if eff <= 1.25:
            return 0.75
        return 1.0

    def _build_part(self, fp: pathlib.Path, pc: Sequence[float], pl: Sequence[float]) -> Optional[_RigPart]:
        if not fp.exists():
            return None
        qimg = QImage(str(fp))
        if qimg.isNull():
            return None
        orig_w = float(qimg.width())
        orig_h = float(qimg.height())
        ratio = self._mipmap_ratio
        if ratio < 0.999:
            tw = max(1, int(round(orig_w * ratio)))
            th = max(1, int(round(orig_h * ratio)))
            qimg = qimg.scaled(tw, th, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)
        pm = QPixmap.fromImage(qimg)
        if pm.isNull():
            return None
        pl_x = float(pl[0])
        pl_y = float(pl[1])
        return _RigPart(
            pixmap=pm,
            pivot_canvas=QPointF(float(pc[0]), float(pc[1])),
            pivot_local=QPointF(pl_x, pl_y),
            orig_w=orig_w,
            orig_h=orig_h,
            src_rect=QRectF(0.0, 0.0, float(pm.width()), float(pm.height())),
            dst_rect=QRectF(-pl_x, -pl_y, orig_w, orig_h),
            file_path=fp,
        )

    def _load_part_entry(self, info: Optional[dict]) -> Optional[_RigPart]:
        if not info:
            return None
        return self._build_part(self._dir / info["file"], info["pivot_canvas"], info["pivot_local"])

    def set_render_scale(self, scale: float, dpr: float = 1.0) -> None:
        """Select optimal mipmap tier (0.5 / 0.75 / 1.0) and refresh loaded parts only on tier transitions."""
        new_ratio = self._tier_ratio_for(scale, dpr)
        if abs(new_ratio - self._mipmap_ratio) < 1e-3:
            return
        self._mipmap_ratio = new_ratio
        for bucket in (self._parts, self._heads, self._side_parts, self._side_heads):
            for key, part in list(bucket.items()):
                rebuilt = self._build_part(
                    part.file_path,
                    (part.pivot_canvas.x(), part.pivot_canvas.y()),
                    (part.pivot_local.x(), part.pivot_local.y()),
                )
                if rebuilt is not None:
                    bucket[key] = rebuilt

    def _load(self) -> None:
        meta_path = self._dir / "rig_meta.json"
        if not meta_path.exists():
            self.ready = False
            self.has_side_rig = False
            return
        try:
            self._meta = json.loads(meta_path.read_text(encoding="utf-8"))
            cw, ch = self._meta.get("cache_size", [560, 700])
            self._cache_w = float(cw)
            self._cache_h = float(ch)
            parts_meta = self._meta.get("parts", {})
            for key in self._BODY_KEYS:
                part = self._load_part_entry(parts_meta.get(key))
                if part is None:
                    self.ready = False
                    return
                self._parts[key] = part
            self._ensure_head("idle")
            self.ready = "idle" in self._heads

            # Verify side-profile files exist without decoding PNGs until walking occurs
            side_meta = self._meta.get("side_parts", {})
            side_ok = bool(side_meta)
            if side_ok:
                for key in (*self._SIDE_BODY_KEYS, "head_side_idle"):
                    info = side_meta.get(key)
                    if not info or not (self._dir / info["file"]).exists():
                        side_ok = False
                        break
            self.has_side_rig = side_ok
        except Exception:
            self.ready = False
            self.has_side_rig = False

    def _ensure_side_rig_loaded(self) -> None:
        if self._side_loaded or not self.has_side_rig:
            return
        self._side_loaded = True
        side_meta = self._meta.get("side_parts", {})
        for key in self._SIDE_BODY_KEYS:
            part = self._load_part_entry(side_meta.get(key))
            if part is None:
                self.has_side_rig = False
                return
            self._side_parts[key] = part
        for opt_key in (
            "leg_front_upper_side",
            "leg_front_lower_side",
            "leg_back_upper_side",
            "leg_back_lower_side",
            "arm_front_upper_side",
            "arm_front_lower_side",
        ):
            opt_part = self._load_part_entry(side_meta.get(opt_key))
            if opt_part is not None:
                self._side_parts[opt_key] = opt_part
        self._ensure_side_head("idle")
        if "idle" not in self._side_heads:
            self.has_side_rig = False

    def _ensure_head(self, key: str) -> Optional[_RigPart]:
        if key in self._heads:
            return self._heads[key]
        part = self._load_part_entry(self._meta.get("parts", {}).get(f"head_{key}"))
        if part is not None:
            self._heads[key] = part
        return part

    def _ensure_side_head(self, key: str) -> Optional[_RigPart]:
        if not self._side_loaded:
            self._ensure_side_rig_loaded()
        if key in self._side_heads:
            return self._side_heads[key]
        part = self._load_part_entry(self._meta.get("side_parts", {}).get(f"head_side_{key}"))
        if part is not None:
            self._side_heads[key] = part
        return part

    def _resolve_head(self, key: str) -> Optional[_RigPart]:
        part = self._ensure_head(key)
        if part is not None:
            return part
        if key in ("eat", "cheer"):
            part = self._ensure_head("happy")
            if part is not None:
                return part
        return self._ensure_head("idle")

    def _resolve_side_head(self, key: str) -> Optional[_RigPart]:
        part = self._ensure_side_head(key)
        if part is not None:
            return part
        if key in ("eat", "cheer"):
            part = self._ensure_side_head("happy")
            if part is not None:
                return part
        return self._ensure_side_head("idle")

    def _blit_part(self, painter: QPainter, part: _RigPart) -> None:
        if self._mipmap_ratio >= 0.999:
            painter.drawPixmap(part.dst_rect.topLeft(), part.pixmap)
        else:
            painter.drawPixmap(part.dst_rect, part.pixmap, part.src_rect)

    def _draw_part(
        self,
        painter: QPainter,
        part: Optional[_RigPart],
        origin_ref: QPointF,
        deg: float = 0.0,
        dx: float = 0.0,
        dy: float = 0.0,
        sy: float = 1.0,
    ) -> None:
        if part is None:
            return
        painter.save()
        painter.translate(
            part.pivot_canvas.x() - origin_ref.x() + dx,
            part.pivot_canvas.y() - origin_ref.y() + dy,
        )
        if abs(deg) > 1e-3:
            painter.rotate(deg)
        if abs(sy - 1.0) > 1e-3:
            painter.scale(1.0, sy)
        self._blit_part(painter, part)
        painter.restore()

    def _draw_rel(
        self,
        painter: QPainter,
        key: str,
        origin_ref: QPointF,
        deg: float = 0.0,
        dx: float = 0.0,
        dy: float = 0.0,
        sy: float = 1.0,
    ) -> None:
        self._draw_part(painter, self._parts.get(key), origin_ref, deg=deg, dx=dx, dy=dy, sy=sy)

    def _draw_articulated_side_limb(
        self,
        painter: QPainter,
        upper_key: str,
        lower_key: str,
        fallback_key: str,
        hip_deg: float,
        joint_deg: float,
        dy: float = 0.0,
        sy: float = 1.0,
        origin_ref: Optional[QPointF] = None,
        racket_smash_glow: Optional[float] = None,
    ) -> None:
        """Render 2-segment side limb (hip/shoulder -> knee/elbow) with seamless fallback."""
        up = self._side_parts.get(upper_key)
        lo = self._side_parts.get(lower_key)
        ref = origin_ref or QPointF(0.0, 0.0)
        if up is None or lo is None:
            fb = self._side_parts.get(fallback_key)
            if fb is not None and racket_smash_glow is not None:
                painter.save()
                painter.translate(fb.pivot_canvas.x() - ref.x(), fb.pivot_canvas.y() - ref.y() + dy)
                painter.rotate(hip_deg)
                painter.translate(8.0, 104.0)
                painter.rotate(88.0)
                paint_luna_racket(painter, scale_unit=1.18, smash_glow=racket_smash_glow)
                painter.restore()
            self._draw_part(painter, fb, ref, deg=hip_deg, dy=dy, sy=sy)
            return
        painter.save()
        painter.translate(up.pivot_canvas.x() - ref.x(), up.pivot_canvas.y() - ref.y() + dy)
        if abs(hip_deg) > 1e-3:
            painter.rotate(hip_deg)
        if abs(sy - 1.0) > 1e-3:
            painter.scale(1.0, sy)
        self._blit_part(painter, up)
        painter.translate(lo.pivot_canvas.x() - up.pivot_canvas.x(), lo.pivot_canvas.y() - up.pivot_canvas.y())
        if abs(joint_deg) > 1e-3:
            painter.rotate(joint_deg)
        if racket_smash_glow is not None:
            painter.save()
            painter.translate(8.0, 62.0)
            painter.rotate(88.0)
            paint_luna_racket(painter, scale_unit=1.18, smash_glow=racket_smash_glow)
            painter.restore()
        self._blit_part(painter, lo)
        painter.restore()

    def _draw_homu_plush(self, painter: QPainter, cx_rel: float, cy_rel: float, pose: RenderPose, side: bool = False) -> None:
        """Render the golden HOMU plushie cradled in Luna's arms with elastic hug squish."""
        pm = self._get_homu_pixmap()
        if pm is None:
            return
        target_h = 172.0 if side else 196.0
        target_w = target_h * (pm.width() / max(1.0, float(pm.height())))
        sq = pose.homu_squish
        sx = (1.0 + 0.045 * sq) * (-1.0 if side else 1.0)
        sy = 1.0 - 0.035 * sq
        painter.save()
        painter.translate(cx_rel, cy_rel + sq * 2.0)
        painter.rotate(10.0 if side else pose.homu_rot_deg)
        painter.scale(sx, sy)
        dst = QRectF(-target_w * 0.5, -target_h * 0.5, target_w, target_h)
        painter.drawPixmap(dst, pm, QRectF(0.0, 0.0, float(pm.width()), float(pm.height())))
        painter.restore()

    @staticmethod
    def _paint_side_sunglasses(painter: QPainter, head_pivot: QPointF, t: float) -> None:
        """Render true 90° side-profile dark crimson sunglasses with ear temple bar."""
        bob = math.sin(t * 3.1) * 0.8
        eye_x = 349.8 - head_pivot.x()
        eye_y = 309.9 - head_pivot.y() + bob
        ear_x = 240.0 - head_pivot.x()
        ear_y = 326.0 - head_pivot.y() + bob * 0.6

        ink = QColor(51, 27, 36)
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        # Sleek temple arm running from side lens back to ear
        painter.setPen(QPen(ink, 4.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        painter.drawLine(QPointF(ear_x, ear_y), QPointF(eye_x - 10.0, eye_y - 2.0))
        painter.setPen(QPen(QColor(232, 188, 114), 2.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        painter.drawLine(QPointF(ear_x, ear_y), QPointF(eye_x - 10.0, eye_y - 2.0))

        # Single foreshortened crimson-tinted side lens covering the side eye cleanly
        lens = QPainterPath()
        lens.addRoundedRect(QRectF(eye_x - 19.0, eye_y - 19.0, 36.0, 36.0), 12.0, 12.0)
        lgrad = QLinearGradient(eye_x, eye_y - 19.0, eye_x, eye_y + 17.0)
        lgrad.setColorAt(0.0, QColor(42, 14, 30, 232))
        lgrad.setColorAt(0.55, QColor(118, 18, 48, 215))
        lgrad.setColorAt(1.0, QColor(28, 10, 22, 235))
        painter.setPen(QPen(ink, 4.4))
        painter.setBrush(lgrad)
        painter.drawPath(lens)
        painter.save()
        painter.setClipPath(lens)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(255, 226, 238, 108))
        shine = QPainterPath()
        shine.moveTo(eye_x - 9.0, eye_y - 19.0)
        shine.lineTo(eye_x - 1.0, eye_y - 19.0)
        shine.lineTo(eye_x - 11.0, eye_y + 17.0)
        shine.lineTo(eye_x - 18.0, eye_y + 17.0)
        shine.closeSubpath()
        painter.drawPath(shine)
        painter.restore()
        painter.restore()

    def _paint_side_layers(
        self,
        painter: QPainter,
        pose: RenderPose,
        active_accs: List[AccessoryId],
        curr_key: str,
        prev_key: Optional[str],
        upper_dy: float,
        weather_effect: str = "clear",
    ) -> None:
        self._ensure_side_rig_loaded()
        if not self.has_side_rig:
            return
        torso_part = self._side_parts["torso_side"]
        torso_pivot = torso_part.pivot_canvas
        curr_head = self._resolve_side_head(curr_key)
        prev_head = self._resolve_side_head(prev_key) if prev_key is not None else None
        zero_pt = QPointF(0.0, 0.0)
        show_homu = ((AccessoryId.HOMU_PLUSH in active_accs) or pose.is_hugging_homu) and pose.allow_homu
        show_umbrella = (
            weather_effect == "rain"
            and abs(pose.air_tilt_deg) < 1.0
            and pose.curr_mood != PetMood.DRAG
        )

        # 1. Parasol back interior + shaft & head-locked twin-tails behind shoulders/torso
        if show_umbrella:
            self._draw_gothic_umbrella(painter, pose, upper_dy, side=True, layer="back")
        if curr_head is not None:
            head_pivot = curr_head.pivot_canvas
            painter.save()
            painter.translate(torso_pivot.x(), torso_pivot.y() + upper_dy)
            if abs(pose.side_torso_rot_deg) > 1e-3:
                painter.rotate(pose.side_torso_rot_deg)
            painter.translate(
                head_pivot.x() - torso_pivot.x() + pose.head_dx * 0.8,
                head_pivot.y() - torso_pivot.y() + pose.head_dy * 2.0,
            )
            if abs(pose.side_head_rot_deg) > 1e-3:
                painter.rotate(pose.side_head_rot_deg)
            self._draw_part(painter, self._side_parts.get("tail_far_side"), head_pivot, deg=pose.side_tail_far_deg)
            self._draw_part(painter, self._side_parts.get("tail_near_side"), head_pivot, deg=pose.side_tail_near_deg)
            painter.restore()

        # 2. Far background arm BEHIND torso & trailing coat-tail
        painter.save()
        painter.translate(torso_pivot.x(), torso_pivot.y() + upper_dy)
        if abs(pose.side_torso_rot_deg) > 1e-3:
            painter.rotate(pose.side_torso_rot_deg)
        self._draw_part(painter, self._side_parts.get("arm_back_side"), torso_pivot, deg=pose.side_arm_back_deg)
        painter.restore()

        # 3. Trailing coat-tails & articulated 2-segment far/near 90° stride legs
        self._draw_part(painter, self._side_parts.get("skirt_back_side"), zero_pt, deg=pose.side_skirt_rot_deg, dy=upper_dy * 0.85)
        self._draw_articulated_side_limb(
            painter,
            "leg_back_upper_side",
            "leg_back_lower_side",
            "leg_back_side",
            hip_deg=pose.side_leg_back_deg,
            joint_deg=pose.side_knee_back_deg,
            dy=pose.side_leg_back_dy * 2.0,
            sy=pose.side_leg_back_sy,
        )
        self._draw_articulated_side_limb(
            painter,
            "leg_front_upper_side",
            "leg_front_lower_side",
            "leg_front_side",
            hip_deg=pose.side_leg_front_deg,
            joint_deg=pose.side_knee_front_deg,
            dy=pose.side_leg_front_dy * 2.0,
            sy=pose.side_leg_front_sy,
        )

        # 4. Foreground upper body: 90° torso -> optional HOMU -> articulated near arm -> 90° head + stacked accessories
        painter.save()
        painter.translate(torso_pivot.x(), torso_pivot.y() + upper_dy)
        if abs(pose.side_torso_rot_deg) > 1e-3:
            painter.rotate(pose.side_torso_rot_deg)
        self._blit_part(painter, torso_part)
        if show_homu:
            self._draw_homu_plush(painter, 48.0, -44.0, pose, side=True)
        self._draw_articulated_side_limb(
            painter,
            "arm_front_upper_side",
            "arm_front_lower_side",
            "arm_front_side",
            hip_deg=pose.side_arm_front_deg,
            joint_deg=pose.side_elbow_front_deg,
            origin_ref=torso_pivot,
            racket_smash_glow=pose.racket_smash_glow if pose.holding_racket else None,
        )

        if curr_head is not None:
            head_pivot = curr_head.pivot_canvas
            painter.save()
            painter.translate(
                head_pivot.x() - torso_pivot.x() + pose.head_dx * 0.8,
                head_pivot.y() - torso_pivot.y() + pose.head_dy * 2.0,
            )
            if abs(pose.side_head_rot_deg) > 1e-3:
                painter.rotate(pose.side_head_rot_deg)
            if prev_head is not None:
                painter.setOpacity(1.0)
                self._blit_part(painter, prev_head)
                painter.setOpacity(max(0.0, min(1.0, pose.blend)))
                self._blit_part(painter, curr_head)
            else:
                painter.setOpacity(1.0)
                self._blit_part(painter, curr_head)
            painter.setOpacity(1.0)

            head_only = [a for a in active_accs if a not in (AccessoryId.NONE, AccessoryId.HOMU_PLUSH)]
            if AccessoryId.SUNGLASSES in head_only:
                self._paint_side_sunglasses(painter, head_pivot, pose.time_sec)
            other_head = [a for a in head_only if a != AccessoryId.SUNGLASSES]
            if other_head:
                painter.translate(
                    self._cache_w * 0.5 - head_pivot.x() - 2.0,
                    self._cache_h - head_pivot.y() + 8.0,
                )
                paint_head_accessories(
                    painter,
                    other_head,
                    head_top_y=-self._cache_h * 0.81,
                    head_w=self._cache_w,
                    t=pose.time_sec,
                    side_profile=True,
                )
            painter.restore()
        painter.restore()
        if show_umbrella:
            self._draw_gothic_umbrella(painter, pose, upper_dy, side=True, layer="front")

    def paint_rig(
        self,
        painter: QPainter,
        pose: RenderPose,
        sr: QRectF,
        accessory: AccessoryId = AccessoryId.NONE,
        accessories: Sequence[AccessoryId] = (),
        facing_left: bool = False,
        mouth_open: bool = False,
        blink_amount: float = 0.0,
        weather_effect: str = "clear",
    ) -> None:
        """Render complete hierarchical 9-bone rig inside sprite rect `sr`."""
        if not self.ready:
            return

        active_accs: List[AccessoryId] = []
        seen = set()
        for a in (*accessories, accessory):
            if a != AccessoryId.NONE and a not in seen:
                seen.add(a)
                active_accs.append(a)

        torso_part = self._parts["torso"]
        torso_pivot = torso_part.pivot_canvas

        curr_key = pose.curr_mood.value
        if pose.curr_mood == PetMood.IDLE and mouth_open and blink_amount < 0.65:
            curr_key = "talk"
        elif pose.curr_mood == PetMood.IDLE and blink_amount >= 0.65:
            curr_key = "blink"
        curr_head = self._resolve_head(curr_key)
        prev_head = self._resolve_head(pose.prev_mood.value) if pose.blend < 0.99 and pose.prev_mood != pose.curr_mood else None

        pivot_x = sr.center().x() + pose.offset_x * (sr.width() / 280.0)
        pivot_y = sr.bottom() + pose.offset_y * (sr.height() / 350.0)

        painter.save()
        if abs(pose.air_tilt_deg) > 1e-3:
            mid_y = sr.bottom() - sr.height() * 0.46 + pose.offset_y * (sr.height() / 350.0)
            painter.translate(pivot_x, mid_y)
            painter.rotate(pose.air_tilt_deg)
            painter.translate(0.0, pivot_y - mid_y)
        else:
            painter.translate(pivot_x, pivot_y)
        # Screen-space pendulum tilt applied cleanly BEFORE horizontal flip so facing_left never reverses inertia!
        if abs(pose.rotation_deg) > 1e-3:
            painter.rotate(pose.rotation_deg)

        twirl = pose.twirl_scale_x
        if abs(twirl) < 0.14:
            twirl = 0.14 if twirl >= 0.0 else -0.14
        sx_sign = (-1.0 if facing_left else 1.0) * twirl
        turn_sx = 1.0 - 0.34 * math.sin(max(0.0, min(1.0, pose.walk_side_blend)) * math.pi)
        painter.scale(
            pose.scale_x * sx_sign * turn_sx * (sr.width() / self._cache_w),
            pose.scale_y * (sr.height() / self._cache_h),
        )
        painter.translate(-self._cache_w * 0.5, -self._cache_h)

        upper_dy = pose.body_dy * 2.0
        if self.has_side_rig and pose.walk_side_blend >= 0.45:
            self._ensure_side_rig_loaded()
            if self.has_side_rig:
                prev_k = pose.prev_mood.value if pose.blend < 0.99 and pose.prev_mood != pose.curr_mood else None
                self._paint_side_layers(
                    painter,
                    pose,
                    active_accs,
                    curr_key,
                    prev_k,
                    upper_dy,
                    weather_effect=weather_effect,
                )
                painter.restore()
                return

        zero_pt = QPointF(0.0, 0.0)
        show_homu = ((AccessoryId.HOMU_PLUSH in active_accs) or pose.is_hugging_homu) and pose.allow_homu
        show_umbrella = (
            weather_effect == "rain"
            and abs(pose.air_tilt_deg) < 1.0
            and pose.curr_mood != PetMood.DRAG
        )

        # 0. Chibi gothic parasol back underside + extended pole behind hair & right arm
        if show_umbrella:
            self._draw_gothic_umbrella(painter, pose, upper_dy, side=False, layer="back")

        # 1. Back Pass — Twin-tails rendered as children of upper_body -> head so they lock onto head rotation!
        if curr_head is not None:
            head_pivot = curr_head.pivot_canvas
            painter.save()
            painter.translate(torso_pivot.x(), torso_pivot.y() + upper_dy)
            if abs(pose.torso_rot_deg) > 1e-3:
                painter.rotate(pose.torso_rot_deg)
            painter.translate(
                head_pivot.x() - torso_pivot.x() + pose.head_dx * 2.0,
                head_pivot.y() - torso_pivot.y() + pose.head_dy * 2.0,
            )
            if abs(pose.head_rot_deg) > 1e-3:
                painter.rotate(pose.head_rot_deg)
            self._draw_rel(painter, "tail_left", head_pivot, deg=pose.tail_left_deg)
            self._draw_rel(painter, "tail_right", head_pivot, deg=pose.tail_right_deg)
            painter.restore()

        # 2. Coat-tails behind legs (moves subtly with waist)
        self._draw_rel(painter, "skirt_back", zero_pt, deg=pose.skirt_rot_deg, dy=upper_dy * 0.65)

        # 3. Grounded articulated legs (independent of breathing bob; knee lift & foreshortening)
        self._draw_rel(painter, "leg_left", zero_pt, deg=pose.leg_left_deg, dy=pose.leg_left_dy * 2.0, sy=pose.leg_left_sy)
        self._draw_rel(painter, "leg_right", zero_pt, deg=pose.leg_right_deg, dy=pose.leg_right_dy * 2.0, sy=pose.leg_right_sy)

        # 4. Upper-Body Tree: Torso -> Arms (+ cradled HOMU plushie) -> Head + Stackable Head Accessories
        painter.save()
        painter.translate(torso_pivot.x(), torso_pivot.y() + upper_dy)
        if abs(pose.torso_rot_deg) > 1e-3:
            painter.rotate(pose.torso_rot_deg)

        self._blit_part(painter, torso_part)

        if show_homu:
            self._draw_rel(painter, "arm_right", torso_pivot, deg=pose.arm_right_deg, dx=pose.arm_right_dx * 2.0, dy=pose.arm_right_dy * 2.0)
        else:
            self._draw_rel(painter, "arm_left", torso_pivot, deg=pose.arm_left_deg, dx=pose.arm_left_dx * 2.0, dy=pose.arm_left_dy * 2.0)
            if pose.holding_racket:
                arm_r = self._parts.get("arm_right")
                if arm_r is not None:
                    painter.save()
                    painter.translate(
                        arm_r.pivot_canvas.x() - torso_pivot.x() + pose.arm_right_dx * 2.0,
                        arm_r.pivot_canvas.y() - torso_pivot.y() + pose.arm_right_dy * 2.0,
                    )
                    if abs(pose.arm_right_deg) > 1e-3:
                        painter.rotate(pose.arm_right_deg)
                    painter.save()
                    painter.translate(52.0, 92.0)
                    painter.rotate(84.0)
                    paint_luna_racket(painter, scale_unit=1.22, smash_glow=pose.racket_smash_glow)
                    painter.restore()
                    self._blit_part(painter, arm_r)
                    painter.restore()
            else:
                self._draw_rel(painter, "arm_right", torso_pivot, deg=pose.arm_right_deg, dx=pose.arm_right_dx * 2.0, dy=pose.arm_right_dy * 2.0)

        if curr_head is not None:
            head_pivot = curr_head.pivot_canvas
            painter.save()
            painter.translate(
                head_pivot.x() - torso_pivot.x() + pose.head_dx * 2.0,
                head_pivot.y() - torso_pivot.y() + pose.head_dy * 2.0,
            )
            if abs(pose.head_rot_deg) > 1e-3:
                painter.rotate(pose.head_rot_deg)
            if prev_head is not None:
                painter.setOpacity(1.0)
                self._blit_part(painter, prev_head)
                painter.setOpacity(max(0.0, min(1.0, pose.blend)))
                self._blit_part(painter, curr_head)
            else:
                painter.setOpacity(1.0)
                self._blit_part(painter, curr_head)
            painter.setOpacity(1.0)

            head_only = [a for a in active_accs if a not in (AccessoryId.NONE, AccessoryId.HOMU_PLUSH)]
            if head_only:
                painter.translate(
                    self._cache_w * 0.5 - head_pivot.x(),
                    self._cache_h - head_pivot.y(),
                )
                paint_head_accessories(
                    painter,
                    head_only,
                    head_top_y=-self._cache_h * 0.81,
                    head_w=self._cache_w,
                    t=pose.time_sec,
                    side_profile=False,
                )
            painter.restore()

        if show_homu:
            # Draw HOMU + hugging left arm after head so rabbit ears & cheeks tuck warmly beside Luna's cheek (matching Image 2)
            self._draw_homu_plush(painter, 68.0, -34.0, pose, side=False)
            self._draw_rel(painter, "arm_left", torso_pivot, deg=pose.arm_left_deg, dx=pose.arm_left_dx * 2.0, dy=pose.arm_left_dy * 2.0)

        painter.restore()
        if show_umbrella:
            self._draw_gothic_umbrella(painter, pose, upper_dy, side=False, layer="front")
        painter.restore()

    def desk_shoulder_positions(
        self,
        pose: RenderPose,
        sr: QRectF,
        facing_left: bool = False,
        desk_tilt_deg: float = 0.0,
        extra_dx: float = 0.0,
        extra_dy: float = 0.0,
        extra_torso_rot: float = 0.0,
        extra_head_rot: float = 0.0,
    ) -> Tuple[QPointF, QPointF]:
        """Compute Luna's exact live (screen-left, screen-right) shoulder sockets inside `sr`."""
        del extra_head_rot
        if not self.ready:
            return (
                QPointF(sr.center().x() - 32.0 + extra_dx, sr.top() + sr.height() * 0.6 + extra_dy),
                QPointF(sr.center().x() + 32.0 + extra_dx, sr.top() + sr.height() * 0.6 + extra_dy),
            )
        torso_pivot = self._parts["torso"].pivot_canvas
        arm_l = self._parts["arm_left"].pivot_canvas
        arm_r = self._parts["arm_right"].pivot_canvas
        sx_sign = -1.0 if facing_left else 1.0
        scale_x = pose.scale_x * sx_sign * (sr.width() / self._cache_w)
        scale_y = pose.scale_y * (sr.height() / self._cache_h)
        upper_dy = pose.body_dy * 1.35
        total_torso_deg = pose.torso_rot_deg * 0.72 + extra_torso_rot
        rad_t = math.radians(total_torso_deg)
        ct, st = math.cos(rad_t), math.sin(rad_t)

        piv_wx = sr.center().x() + extra_dx
        piv_wy = sr.bottom() - sr.height() * 0.40 + extra_dy
        rad_b = math.radians(desk_tilt_deg)
        cb, sb = math.cos(rad_b), math.sin(rad_b)

        def _map(pt: QPointF) -> QPointF:
            lx = pt.x() - torso_pivot.x()
            ly = pt.y() - torso_pivot.y()
            rx = lx * ct - ly * st
            ry = lx * st + ly * ct
            cx = torso_pivot.x() + rx - self._cache_w * 0.5
            cy = torso_pivot.y() + upper_dy + ry - self._cache_h
            wx = sr.center().x() + extra_dx + cx * scale_x
            wy = sr.bottom() + extra_dy + cy * scale_y
            if abs(desk_tilt_deg) > 1e-4:
                dx = wx - piv_wx
                dy = wy - piv_wy
                wx = piv_wx + dx * cb - dy * sb
                wy = piv_wy + dx * sb + dy * cb
            return QPointF(wx, wy)

        p_l = _map(arm_l)
        p_r = _map(arm_r)
        return (p_r, p_l) if facing_left else (p_l, p_r)

    def paint_upper_body_for_desk(
        self,
        painter: QPainter,
        pose: RenderPose,
        sr: QRectF,
        clip_bottom_y: float,
        accessories: Sequence[AccessoryId] = (),
        facing_left: bool = False,
        mouth_open: bool = False,
        blink_amount: float = 0.0,
        weather_effect: str = "clear",
        umbrella_layer: str = "both",
        pass_mode: str = "all",
        clip_path: Optional[QPainterPath] = None,
        desk_tilt_deg: float = 0.0,
        extra_dx: float = 0.0,
        extra_dy: float = 0.0,
        extra_torso_rot: float = 0.0,
        extra_head_rot: float = 0.0,
    ) -> None:
        """Render Luna's desk-mode passes ('all', 'back_body', 'head', or 'front_umbrella') for true Live2D Z-order."""
        if not self.ready:
            return

        active_accs: List[AccessoryId] = []
        seen = set()
        for a in accessories:
            if a not in (AccessoryId.NONE, AccessoryId.HOMU_PLUSH) and a not in seen:
                seen.add(a)
                active_accs.append(a)

        torso_part = self._parts["torso"]
        torso_pivot = torso_part.pivot_canvas

        curr_key = pose.curr_mood.value
        if pose.curr_mood == PetMood.IDLE and mouth_open and blink_amount < 0.65:
            curr_key = "talk"
        elif pose.curr_mood == PetMood.IDLE and blink_amount >= 0.65:
            curr_key = "blink"
        curr_head = self._resolve_head(curr_key)
        prev_head = self._resolve_head(pose.prev_mood.value) if pose.blend < 0.99 and pose.prev_mood != pose.curr_mood else None

        sx_sign = -1.0 if facing_left else 1.0
        scale_x = pose.scale_x * sx_sign * (sr.width() / self._cache_w)
        scale_y = pose.scale_y * (sr.height() / self._cache_h)
        upper_dy = pose.body_dy * 1.35
        total_torso_deg = pose.torso_rot_deg * 0.72 + extra_torso_rot
        total_head_deg = pose.head_rot_deg + extra_head_rot
        show_umbrella = weather_effect == "rain" and pose.curr_mood != PetMood.DRAG

        piv_wx = sr.center().x() + extra_dx
        piv_wy = sr.bottom() - sr.height() * 0.40 + extra_dy

        def _apply_world_transform() -> None:
            if abs(desk_tilt_deg) > 1e-4:
                painter.translate(piv_wx, piv_wy)
                painter.rotate(desk_tilt_deg)
                painter.translate(-piv_wx, -piv_wy)
            painter.translate(sr.center().x() + extra_dx, sr.bottom() + extra_dy)
            painter.scale(scale_x, scale_y)
            painter.translate(-self._cache_w * 0.5, -self._cache_h)

        painter.save()
        if umbrella_layer == "front" or pass_mode == "front_umbrella":
            if show_umbrella:
                _apply_world_transform()
                self._draw_gothic_umbrella(painter, pose, upper_dy, side=False, layer="front", desk_mode=True)
            painter.restore()
            return

        if pass_mode in ("all", "back_body", "head"):
            if clip_path is not None:
                painter.setClipPath(clip_path)
            elif pass_mode in ("all", "back_body"):
                painter.setClipRect(QRectF(0.0, 0.0, max(1000.0, sr.right() + 220.0), max(10.0, clip_bottom_y)))
        _apply_world_transform()

        if pass_mode in ("all", "back_body"):
            if show_umbrella and umbrella_layer in ("back", "both"):
                self._draw_gothic_umbrella(painter, pose, upper_dy, side=False, layer="back", desk_mode=True)

            # Twin-tails locked to head transform (tucked inward & up so blurry inner seam hides behind head/torso!)
            if curr_head is not None:
                head_pivot = curr_head.pivot_canvas
                painter.save()
                painter.translate(torso_pivot.x(), torso_pivot.y() + upper_dy)
                if abs(total_torso_deg) > 1e-3:
                    painter.rotate(total_torso_deg)
                painter.translate(
                    head_pivot.x() - torso_pivot.x() + pose.head_dx * 1.6,
                    head_pivot.y() - torso_pivot.y() + pose.head_dy * 1.8,
                )
                if abs(total_head_deg) > 1e-3:
                    painter.rotate(total_head_deg)
                self._draw_rel(painter, "tail_left", head_pivot, deg=pose.tail_left_deg, dx=18.0, dy=-26.0)
                self._draw_rel(painter, "tail_right", head_pivot, deg=pose.tail_right_deg, dx=-18.0, dy=-26.0)
                painter.restore()

        # Upper torso (back_body/all) + head/accessories (head/all)
        painter.save()
        painter.translate(torso_pivot.x(), torso_pivot.y() + upper_dy)
        if abs(total_torso_deg) > 1e-3:
            painter.rotate(total_torso_deg)
        if pass_mode in ("all", "back_body"):
            self._blit_part(painter, torso_part)

        if pass_mode in ("all", "head") and curr_head is not None:
            head_pivot = curr_head.pivot_canvas
            painter.save()
            painter.translate(
                head_pivot.x() - torso_pivot.x() + pose.head_dx * 1.6,
                head_pivot.y() - torso_pivot.y() + pose.head_dy * 1.8,
            )
            if abs(total_head_deg) > 1e-3:
                painter.rotate(total_head_deg)
            if prev_head is not None:
                painter.setOpacity(1.0)
                self._blit_part(painter, prev_head)
                painter.setOpacity(max(0.0, min(1.0, pose.blend)))
                self._blit_part(painter, curr_head)
            else:
                painter.setOpacity(1.0)
                self._blit_part(painter, curr_head)
            painter.setOpacity(1.0)

            if active_accs:
                painter.translate(
                    self._cache_w * 0.5 - head_pivot.x(),
                    self._cache_h - head_pivot.y(),
                )
                paint_head_accessories(
                    painter,
                    active_accs,
                    head_top_y=-self._cache_h * 0.81,
                    head_w=self._cache_w,
                    t=pose.time_sec,
                    side_profile=False,
                )
            painter.restore()
        painter.restore()

        if pass_mode == "all" and show_umbrella and umbrella_layer == "both":
            self._draw_gothic_umbrella(painter, pose, upper_dy, side=False, layer="front", desk_mode=True)
        painter.restore()
