"""Crisp QPainter vector-rendered cute accessories anchored to Luna's head transform."""

from __future__ import annotations

import math
from typing import Sequence
from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import QColor, QLinearGradient, QPainter, QPainterPath, QPen, QRadialGradient

from core.models import AccessoryId

HEAD_DRAW_ORDER: tuple[AccessoryId, ...] = (
    AccessoryId.MOON_HALO,
    AccessoryId.CAT_HEADPHONES,
    AccessoryId.CRIMSON_ROSE,
    AccessoryId.VELVET_BOW,
    AccessoryId.CROWN,
    AccessoryId.HEAD_BAT,
    AccessoryId.SUNGLASSES,
)


def paint_head_accessories(
    painter: QPainter,
    accessories: Sequence[AccessoryId],
    head_top_y: float,
    head_w: float,
    t: float,
    side_profile: bool = False,
) -> None:
    """Render all active head-tracked accessories in canonical non-overlapping Z-order."""
    active = set(accessories)
    if not active:
        return
    s = head_w / 280.0
    both_crown_and_bat = (AccessoryId.CROWN in active) and (AccessoryId.HEAD_BAT in active)
    for acc in HEAD_DRAW_ORDER:
        if acc not in active:
            continue
        if side_profile and acc == AccessoryId.SUNGLASSES:
            continue
        if acc == AccessoryId.HEAD_BAT and both_crown_and_bat:
            painter.save()
            if side_profile:
                painter.translate(-20.0 * s, -4.0 * s)
            else:
                painter.translate(26.0 * s, -11.0 * s)
            paint_head_accessory(painter, acc, head_top_y, head_w, t)
            painter.restore()
        else:
            paint_head_accessory(painter, acc, head_top_y, head_w, t)


def paint_head_accessory(painter: QPainter, accessory: AccessoryId, head_top_y: float, head_w: float, t: float) -> None:
    """Render wearable head-tracked accessory inside Luna's transformed coordinate frame."""
    if accessory in (AccessoryId.NONE, AccessoryId.HOMU_PLUSH):
        return

    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    s = head_w / 280.0
    bob = math.sin(t * 3.1) * 1.6 * s
    ink = QColor(51, 27, 36)

    def _star4(cx_s: float, cy_s: float, r_s: float) -> QPainterPath:
        st = QPainterPath()
        st.moveTo(cx_s, cy_s - r_s)
        st.lineTo(cx_s + r_s * 0.28, cy_s - r_s * 0.28)
        st.lineTo(cx_s + r_s, cy_s)
        st.lineTo(cx_s + r_s * 0.28, cy_s + r_s * 0.28)
        st.lineTo(cx_s, cy_s + r_s)
        st.lineTo(cx_s - r_s * 0.28, cy_s + r_s * 0.28)
        st.lineTo(cx_s - r_s, cy_s)
        st.lineTo(cx_s - r_s * 0.28, cy_s - r_s * 0.28)
        st.closeSubpath()
        return st

    if accessory == AccessoryId.MOON_HALO:
        # Level & symmetrically centered radiant crimson-gold crescent halo above true crown
        painter.translate(5.0 * s, head_top_y - 12.0 * s + bob * 0.9)
        painter.scale(s, s)

        halo_glow = QRadialGradient(0.0, 0.0, 56.0)
        halo_glow.setColorAt(0.0, QColor(255, 212, 138, 72))
        halo_glow.setColorAt(0.65, QColor(232, 62, 102, 42))
        halo_glow.setColorAt(1.0, QColor(232, 62, 102, 0))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(halo_glow)
        painter.drawEllipse(QPointF(0.0, 0.0), 56.0, 22.0)

        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(ink, 5.4))
        painter.drawEllipse(QPointF(0.0, 0.0), 46.0, 11.5)
        ring_grad = QLinearGradient(-46.0, 0.0, 46.0, 0.0)
        ring_grad.setColorAt(0.0, QColor(255, 232, 166))
        ring_grad.setColorAt(0.5, QColor(236, 178, 86))
        ring_grad.setColorAt(1.0, QColor(255, 232, 166))
        painter.setPen(QPen(ring_grad, 2.8))
        painter.drawEllipse(QPointF(0.0, 0.0), 46.0, 11.5)

        # Symmetrical sculpted crimson-ruby crescent moon cradling upward at front-center
        moon_outer = QPainterPath()
        moon_outer.addEllipse(QPointF(0.0, 7.5), 10.0, 10.0)
        moon_cut = QPainterPath()
        moon_cut.addEllipse(QPointF(0.0, 3.8), 8.6, 8.6)
        crescent = moon_outer.subtracted(moon_cut)
        mgrad = QRadialGradient(0.0, 10.0, 12.0)
        mgrad.setColorAt(0.0, QColor(255, 92, 128))
        mgrad.setColorAt(0.65, QColor(206, 22, 62))
        mgrad.setColorAt(1.0, QColor(124, 10, 38))
        painter.setPen(QPen(ink, 2.0))
        painter.setBrush(mgrad)
        painter.drawPath(crescent)
        painter.setPen(QPen(QColor(255, 226, 152, 210), 1.0))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(crescent)

        # Four symmetrical twinkling 4-point golden-ivory stars flanking the halo
        for idx, (sx, sy, base_r) in enumerate(((-43.0, -1.0, 5.8), (43.0, -1.0, 5.8), (-21.0, -10.5, 4.2), (21.0, -10.5, 4.2))):
            pulse = base_r * (0.85 + 0.22 * math.sin(t * 4.5 + idx * 1.9))
            painter.setPen(QPen(ink, 1.3))
            painter.setBrush(QColor(255, 240, 186))
            painter.drawPath(_star4(sx, sy, pulse))

    elif accessory == AccessoryId.CROWN:
        # Antique-gold miniature vampire princess crown balanced relative to true crown (x=+7.0)
        painter.translate(-7.0 * s, head_top_y + 7.5 * s + bob * 0.7)
        painter.scale(s, s)
        painter.rotate(-11.0)
        crown = QPainterPath()
        crown.moveTo(-24, 8)
        crown.lineTo(-27, -14)
        crown.lineTo(-12, -4)
        crown.lineTo(0, -22)
        crown.lineTo(12, -4)
        crown.lineTo(27, -14)
        crown.lineTo(24, 8)
        crown.closeSubpath()
        gold = QLinearGradient(0, -22, 0, 8)
        gold.setColorAt(0.0, QColor(255, 232, 162))
        gold.setColorAt(1.0, QColor(204, 148, 62))
        painter.setBrush(gold)
        painter.setPen(QPen(ink, 2.3))
        painter.drawPath(crown)
        painter.setBrush(QColor(224, 34, 72))
        painter.drawEllipse(QPointF(0, -3), 4.6, 5.6)

    elif accessory == AccessoryId.VELVET_BOW:
        # Oversized sweet crimson-lace hair ribbon bow with pearl center
        painter.translate(head_w * 0.16, head_top_y + 14.0 * s + bob)
        painter.scale(s, s)
        painter.rotate(14.0)
        painter.setPen(QPen(ink, 2.3))
        painter.setBrush(QColor(214, 34, 74))
        for sign in (-1, 1):
            wing = QPainterPath()
            wing.moveTo(0, 0)
            wing.cubicTo(sign * 16, -20, sign * 38, -14, sign * 32, 6)
            wing.cubicTo(sign * 22, 16, sign * 10, 8, 0, 3)
            painter.drawPath(wing)
        painter.setBrush(QColor(255, 240, 244))
        painter.setPen(QPen(ink, 2.0))
        painter.drawEllipse(QPointF(0, 1), 6.5, 6.5)

    elif accessory == AccessoryId.HEAD_BAT:
        # Adorable plump mochi-chibi plush vampire bat perched on Luna's crown (x=+7.0)
        flap = math.sin(t * 7.0) * 3.5
        painter.translate(7.0 * s, head_top_y + 1.0 * s + bob * 1.1)
        painter.scale(s, s)
        painter.rotate(-4.0)

        # Scalloped crimson-lined gothic bat wings
        for sign in (-1.0, 1.0):
            wing = QPainterPath()
            wing.moveTo(sign * 11.0, -1.0)
            wing.cubicTo(sign * 25.0, -17.0 + flap, sign * 35.0, -7.0 + flap, sign * 30.5, 5.5 + flap * 0.5)
            wing.quadTo(sign * 23.0, 3.0 + flap * 0.3, sign * 20.5, 7.5 + flap * 0.3)
            wing.quadTo(sign * 15.0, 4.0, sign * 11.0, 6.0)
            wing.closeSubpath()
            painter.setPen(QPen(ink, 2.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            painter.setBrush(QColor(54, 22, 44))
            painter.drawPath(wing)

            mem = QPainterPath()
            mem.moveTo(sign * 13.5, 0.5)
            mem.cubicTo(sign * 23.0, -11.5 + flap * 0.85, sign * 30.5, -4.5 + flap * 0.85, sign * 27.0, 3.8 + flap * 0.45)
            mem.quadTo(sign * 19.0, 2.0, sign * 13.5, 4.2)
            mem.closeSubpath()
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(186, 28, 66))
            painter.drawPath(mem)

        # Soft plush triangular ears with crimson inner ear lining
        painter.setPen(QPen(ink, 2.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        painter.setBrush(QColor(68, 28, 52))
        for sign in (-1.0, 1.0):
            ear = QPainterPath()
            ear.moveTo(sign * 13.0, -6.5)
            ear.quadTo(sign * 17.5, -18.0, sign * 15.5, -21.5)
            ear.quadTo(sign * 9.5, -16.5, sign * 5.0, -11.5)
            ear.closeSubpath()
            painter.drawPath(ear)
            inner_e = QPainterPath()
            inner_e.moveTo(sign * 12.2, -9.5)
            inner_e.lineTo(sign * 14.2, -18.0)
            inner_e.lineTo(sign * 7.2, -12.0)
            inner_e.closeSubpath()
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(232, 92, 126))
            painter.drawPath(inner_e)
            painter.setPen(QPen(ink, 2.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            painter.setBrush(QColor(68, 28, 52))

        # Plump round velvet-plum mochi body
        bgrad = QRadialGradient(-3.0, -5.0, 18.0)
        bgrad.setColorAt(0.0, QColor(94, 40, 76))
        bgrad.setColorAt(0.75, QColor(56, 22, 46))
        bgrad.setColorAt(1.0, QColor(36, 14, 30))
        painter.setPen(QPen(ink, 2.2))
        painter.setBrush(bgrad)
        painter.drawEllipse(QPointF(0.0, 0.0), 16.5, 13.5)

        # Rosy cheeks
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(255, 126, 156, 165))
        painter.drawEllipse(QPointF(-9.5, 3.0), 3.2, 1.8)
        painter.drawEllipse(QPointF(9.5, 3.0), 3.2, 1.8)

        # Big expressive shiny ruby eyes + periodic happy wink
        blink = (int(t * 1.8) % 7) == 0
        if blink:
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor(255, 152, 178), 1.9, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            for sx in (-6.0, 6.0):
                arc = QPainterPath()
                arc.moveTo(sx - 2.8, 0.5)
                arc.quadTo(sx, -2.5, sx + 2.8, 0.5)
                painter.drawPath(arc)
        else:
            for sx in (-5.8, 5.8):
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor(255, 62, 102))
                painter.drawEllipse(QPointF(sx, -0.5), 3.1, 3.5)
                painter.setBrush(QColor(156, 14, 46))
                painter.drawEllipse(QPointF(sx, -1.0), 1.7, 1.8)
                painter.setBrush(QColor(255, 248, 250))
                painter.drawEllipse(QPointF(sx - 1.1, -2.0), 1.25, 1.25)
                painter.drawEllipse(QPointF(sx + 0.9, 1.0), 0.65, 0.65)

        # Tiny :3 mouth + single micro vampire fang + tiny crimson bow at chin
        mouth = QPainterPath()
        mouth.moveTo(-3.0, 4.2)
        mouth.quadTo(-1.5, 6.0, 0.0, 4.2)
        mouth.quadTo(1.5, 6.0, 3.0, 4.2)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QColor(255, 188, 204), 1.3, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        painter.drawPath(mouth)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(255, 248, 250))
        fang = QPainterPath()
        fang.moveTo(1.0, 4.8)
        fang.lineTo(1.7, 6.5)
        fang.lineTo(2.4, 4.8)
        fang.closeSubpath()
        painter.drawPath(fang)

        # Tiny crimson ribbon bowtie
        painter.setPen(QPen(ink, 1.2))
        painter.setBrush(QColor(224, 38, 82))
        bow = QPainterPath()
        bow.moveTo(0.0, 10.5)
        bow.lineTo(-4.8, 8.2)
        bow.lineTo(-4.5, 12.6)
        bow.closeSubpath()
        bow.moveTo(0.0, 10.5)
        bow.lineTo(4.8, 8.2)
        bow.lineTo(4.5, 12.6)
        bow.closeSubpath()
        painter.drawPath(bow)
        painter.setBrush(QColor(246, 206, 132))
        painter.drawEllipse(QPointF(0.0, 10.5), 1.6, 1.6)

    elif accessory == AccessoryId.SUNGLASSES:
        # Glossy crimson-tinted oval sunglasses centered on exact eye midpoint (+8.6, head_top_y + 92.2, tilt +0.6 deg)
        painter.translate(8.6 * s, head_top_y + 92.2 * s + bob * 0.25)
        painter.scale(s, s)
        painter.rotate(0.6)
        painter.setPen(QPen(ink, 2.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        painter.drawLine(QPointF(-8.5, -1.8), QPointF(8.5, -1.8))
        painter.drawLine(QPointF(-51.5, -3.5), QPointF(-43.2, -1.5))
        painter.drawLine(QPointF(43.2, -1.5), QPointF(51.5, -3.5))
        painter.setPen(QPen(QColor(232, 188, 114), 1.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        painter.drawLine(QPointF(-7.5, -1.8), QPointF(7.5, -1.8))

        for cx in (-25.8, 25.8):
            lens = QPainterPath()
            lens.addRoundedRect(QRectF(cx - 17.5, -10.8, 35.0, 21.5), 8.5, 8.5)
            lgrad = QLinearGradient(cx, -10.8, cx, 10.7)
            lgrad.setColorAt(0.0, QColor(42, 14, 30, 232))
            lgrad.setColorAt(0.55, QColor(118, 18, 48, 215))
            lgrad.setColorAt(1.0, QColor(28, 10, 22, 235))
            painter.setPen(QPen(ink, 2.3))
            painter.setBrush(lgrad)
            painter.drawPath(lens)
            painter.save()
            painter.setClipPath(lens)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(255, 226, 238, 105))
            shine = QPainterPath()
            shine.moveTo(cx - 11.0, -10.8)
            shine.lineTo(cx - 4.0, -10.8)
            shine.lineTo(cx - 12.5, 10.7)
            shine.lineTo(cx - 18.8, 10.7)
            shine.closeSubpath()
            painter.drawPath(shine)
            painter.restore()

    elif accessory == AccessoryId.CAT_HEADPHONES:
        # Symmetrical gothic crimson-gold cat-ear headphones aligned to true crown (x=+7.0, top y=-46 -> crown -285.5)
        painter.translate(7.0 * s, head_top_y + 44.0 * s + bob * 0.35)
        painter.scale(s, s)
        band = QPainterPath()
        band.moveTo(-63.0, 44.0)
        band.cubicTo(-67.0, -76.0, 67.0, -76.0, 63.0, 44.0)
        painter.setPen(QPen(ink, 7.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(band)
        painter.setPen(QPen(QColor(68, 28, 48), 4.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        painter.drawPath(band)

        for sign in (-1.0, 1.0):
            ear = QPainterPath()
            ear.moveTo(sign * 24.0, -39.0)
            ear.lineTo(sign * 42.0, -64.0)
            ear.lineTo(sign * 48.0, -30.0)
            ear.closeSubpath()
            painter.setPen(QPen(ink, 2.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            painter.setBrush(QColor(52, 22, 38))
            painter.drawPath(ear)
            inner = QPainterPath()
            inner.moveTo(sign * 28.5, -39.0)
            inner.lineTo(sign * 40.5, -56.5)
            inner.lineTo(sign * 44.0, -33.0)
            inner.closeSubpath()
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(236, 62, 104))
            painter.drawPath(inner)

            cup = QRectF(sign * 64.0 - 8.5, 30.0, 17.0, 28.0)
            painter.setPen(QPen(ink, 2.1))
            painter.setBrush(QColor(46, 20, 36))
            painter.drawRoundedRect(cup, 6.5, 6.5)
            painter.setBrush(QColor(235, 58, 102))
            painter.setPen(QPen(QColor(246, 206, 132), 1.4))
            painter.drawEllipse(QPointF(sign * 64.0, 44.0), 4.2, 7.0)

    elif accessory == AccessoryId.CRIMSON_ROSE:
        # Signature crimson gothic velvet rose & antique-gold leaves hairpiece on Luna's left crown
        painter.translate(-head_w * 0.22, head_top_y + 22.0 * s + bob)
        painter.scale(s, s)
        painter.rotate(-18.0)
        # Antique-gold gothic leaves framing the rose
        gold_leaf = QLinearGradient(-24, -10, 24, 14)
        gold_leaf.setColorAt(0.0, QColor(246, 212, 138))
        gold_leaf.setColorAt(1.0, QColor(178, 128, 52))
        painter.setPen(QPen(ink, 2.1))
        painter.setBrush(gold_leaf)
        for lx, ly, ang in ((-16.0, 5.0, -32.0), (15.0, 7.0, 28.0), (0.0, 13.0, 0.0)):
            painter.save()
            painter.translate(lx, ly)
            painter.rotate(ang)
            leaf = QPainterPath()
            leaf.moveTo(0.0, -8.0)
            leaf.quadTo(9.0, 0.0, 0.0, 12.0)
            leaf.quadTo(-9.0, 0.0, 0.0, -8.0)
            painter.drawPath(leaf)
            painter.restore()

        # Layered crimson velvet outer petals
        petal_grad = QRadialGradient(-2.0, -4.0, 18.0)
        petal_grad.setColorAt(0.0, QColor(248, 86, 118))
        petal_grad.setColorAt(0.65, QColor(198, 22, 58))
        petal_grad.setColorAt(1.0, QColor(118, 10, 34))
        painter.setPen(QPen(ink, 2.2))
        painter.setBrush(petal_grad)
        for idx in range(5):
            painter.save()
            painter.rotate(idx * 72.0)
            painter.drawEllipse(QPointF(0.0, -7.5), 9.0, 7.2)
            painter.restore()

        # Inner curled rosebud core & diamond-gold dewdrop highlight
        painter.setBrush(QColor(156, 14, 46))
        painter.drawEllipse(QPointF(0.0, 0.0), 8.2, 8.0)
        painter.setPen(QPen(QColor(255, 206, 218, 200), 1.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        painter.drawArc(QRectF(-5.0, -4.5, 10.0, 9.0), 25 * 16, 195 * 16)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(255, 232, 168))
        painter.drawEllipse(QPointF(-2.5, -2.5), 1.9, 1.9)

    painter.restore()
