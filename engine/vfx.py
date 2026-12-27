"""60 FPS native QPainter VFX engine: gothic petals, Blood Moon, comic emotes, and snack props."""

from __future__ import annotations

import math
import random
import time
from dataclasses import dataclass
from typing import List, Optional, Sequence, Tuple

from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import QColor, QFont, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap, QRadialGradient

from core.models import PerfMode


@dataclass
class Particle:
    kind: str       # "petal" | "bat" | "heart" | "spark"
    layer: int      # 0 = behind Luna, 1 = front
    x: float
    y: float
    vx: float
    vy: float
    size: float
    angle: float
    spin: float
    phase: float
    age: float
    life: float


@dataclass
class LightningArc:
    points: List[QPointF]
    age: float
    life: float


@dataclass
class ComicEmote:
    symbol: str     # "♪" | "♥" | "💢" | "Zzz" | "✨" | "！？"
    x: float
    y: float
    age: float
    life: float


@dataclass
class SnackProp:
    kind: str       # "cake" | "macaron" | "tomato"
    x: float
    y: float
    age: float
    life: float


def _bake_petal_stamp() -> QPixmap:
    pm = QPixmap(32, 32)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    path = QPainterPath()
    path.moveTo(16, 3)
    path.cubicTo(27, 8, 28, 23, 16, 29)
    path.cubicTo(4, 23, 5, 8, 16, 3)
    grad = QRadialGradient(14, 12, 16)
    grad.setColorAt(0.0, QColor(255, 148, 174, 240))
    grad.setColorAt(0.6, QColor(216, 38, 78, 230))
    grad.setColorAt(1.0, QColor(118, 12, 42, 200))
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(grad)
    p.drawPath(path)
    p.end()
    return pm


def _bake_heart_stamp() -> QPixmap:
    pm = QPixmap(32, 32)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    path = QPainterPath()
    path.moveTo(16, 27)
    path.cubicTo(4, 19, 3, 9, 10, 6)
    path.cubicTo(14, 4, 16, 8, 16, 10)
    path.cubicTo(16, 8, 18, 4, 22, 6)
    path.cubicTo(29, 9, 28, 19, 16, 27)
    grad = QRadialGradient(13, 11, 15)
    grad.setColorAt(0.0, QColor(255, 178, 198, 250))
    grad.setColorAt(0.7, QColor(232, 48, 92, 240))
    grad.setColorAt(1.0, QColor(148, 14, 48, 215))
    p.setPen(QPen(QColor(255, 228, 210, 170), 1.0))
    p.setBrush(grad)
    p.drawPath(path)
    p.end()
    return pm


def _bake_spark_stamp() -> QPixmap:
    pm = QPixmap(24, 24)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    grad = QRadialGradient(12, 12, 11)
    grad.setColorAt(0.0, QColor(255, 248, 214, 255))
    grad.setColorAt(0.35, QColor(246, 202, 122, 205))
    grad.setColorAt(1.0, QColor(235, 68, 108, 0))
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(grad)
    p.drawEllipse(1, 1, 22, 22)
    p.end()
    return pm


def _bake_snow_stamp() -> QPixmap:
    pm = QPixmap(20, 20)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    grad = QRadialGradient(10, 10, 9)
    grad.setColorAt(0.0, QColor(255, 255, 255, 245))
    grad.setColorAt(0.45, QColor(222, 240, 255, 195))
    grad.setColorAt(1.0, QColor(200, 228, 255, 0))
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(grad)
    p.drawEllipse(1, 1, 18, 18)
    p.end()
    return pm


def _bake_radial_glow(size: int, stops: Sequence[Tuple[float, QColor]]) -> QPixmap:
    pm = QPixmap(size, size)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    half = size * 0.5
    grad = QRadialGradient(half, half, half)
    for pos, col in stops:
        grad.setColorAt(pos, col)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(grad)
    p.drawEllipse(QPointF(half, half), half, half)
    p.end()
    return pm


class VfxEngine:
    """Manages ambient petals/bats, Blood Moon eclipse, comic emotes, and snack props."""

    def __init__(self, width: int = 410, height: int = 470) -> None:
        self._w = width
        self._h = height
        self._particles: List[Particle] = []
        self._arcs: List[LightningArc] = []
        self._emotes: List[ComicEmote] = []
        self._snack: Optional[SnackProp] = None
        self._time = 0.0
        self._blood_moon_alpha = 0.0
        self._blood_moon_until = 0.0
        self._summon_until = time.time() + 1.8
        self._perf_mode = PerfMode.AUTO
        self._scale = 1.0
        self._toy_active = False
        self._toy_x = 0.0
        self._toy_y = 0.0
        self._dance_mode = False
        self._dance_until = 0.0
        self._homu_crescent_until = 0.0
        self._homu_crescent_alpha = 0.0
        self._waltz_until = 0.0
        self._weather_effect = "clear"
        self._night_ambient = False

        self._petal_stamp = _bake_petal_stamp()
        self._heart_stamp = _bake_heart_stamp()
        self._spark_stamp = _bake_spark_stamp()
        self._snow_stamp = _bake_snow_stamp()
        self._aura_stamp = _bake_radial_glow(
            128,
            (
                (0.0, QColor(235, 42, 88, 92)),
                (0.55, QColor(150, 18, 50, 41)),
                (1.0, QColor(40, 0, 16, 0)),
            ),
        )
        self._night_stamp = _bake_radial_glow(
            128,
            (
                (0.0, QColor(255, 224, 152, 46)),
                (0.55, QColor(210, 128, 178, 22)),
                (1.0, QColor(210, 128, 178, 0)),
            ),
        )
        self._frost_stamp = _bake_radial_glow(
            128,
            (
                (0.0, QColor(208, 232, 255, 48)),
                (0.65, QColor(180, 218, 255, 22)),
                (1.0, QColor(180, 218, 255, 0)),
            ),
        )
        self._glow_src = QRectF(0.0, 0.0, 128.0, 128.0)
        self._emote_font = QFont("Microsoft YaHei UI", 11, QFont.Weight.Bold)
        self._emote_bg = QColor(255, 244, 247, 242)
        self._emote_border_pen = QPen(QColor(226, 62, 102, 230), 1.6)
        self._emote_text_pen = QColor(196, 26, 68)

        self._seed_ambient()

    def resize(self, width: int, height: int) -> None:
        self._w = max(200, width)
        self._h = max(200, height)

    def set_scale(self, scale: float) -> None:
        self._scale = max(0.50, min(2.00, float(scale)))

    def set_perf_mode(self, mode: PerfMode) -> None:
        self._perf_mode = mode

    def set_weather_effect(self, effect: str) -> None:
        clean = str(effect or "clear").strip().lower()
        if clean != self._weather_effect:
            self._weather_effect = clean
            self._particles = [p for p in self._particles if p.kind not in ("rain", "snow")]

    def set_night_ambient(self, active: bool) -> None:
        self._night_ambient = bool(active)

    def spawn_festival_burst(self, cx: float, cy: float, emote: str = "🎉") -> None:
        """Spawn celebratory festival/birthday sparks, hearts & petals."""
        cap = max(6, int(14 * self._budget_scale()))
        for i in range(cap):
            ang = (i / cap) * math.tau + random.uniform(-0.18, 0.18)
            spd = random.uniform(65.0, 155.0)
            kind = ("spark", "heart", "petal")[i % 3]
            self._particles.append(
                Particle(
                    kind=kind,
                    layer=1 if i % 2 == 0 else 0,
                    x=cx + random.uniform(-14.0, 14.0) * self._scale,
                    y=cy + random.uniform(-24.0, 10.0) * self._scale,
                    vx=math.cos(ang) * spd,
                    vy=math.sin(ang) * spd - 35.0,
                    size=random.uniform(0.60, 1.05),
                    angle=random.uniform(0, 360),
                    spin=random.uniform(-130, 130),
                    phase=random.uniform(0, math.tau),
                    age=0.0,
                    life=random.uniform(1.1, 2.2),
                )
            )
        s = self._scale
        self.spawn_emote(emote or "🎉", min(self._w - 28.0 * s, cx + 68.0 * s), max(38.0 * s, cy - 102.0 * s), life=2.6)

    def _budget_scale(self) -> float:
        return 0.42 if self._perf_mode == PerfMode.ECO else 1.0

    def _seed_ambient(self) -> None:
        for _ in range(9):
            self._particles.append(
                Particle(
                    kind="petal",
                    layer=random.choice((0, 1)),
                    x=random.uniform(30, self._w - 30),
                    y=random.uniform(20, self._h - 30),
                    vx=random.uniform(-14, 14),
                    vy=random.uniform(18, 34),
                    size=random.uniform(0.45, 0.8),
                    angle=random.uniform(0, 360),
                    spin=random.uniform(-65, 65),
                    phase=random.uniform(0, math.tau),
                    age=0.0,
                    life=random.uniform(6.0, 11.0),
                )
            )

    def spawn_emote(self, symbol: str, cx: float, cy: float, life: float = 2.1) -> None:
        self._emotes.append(ComicEmote(symbol=symbol, x=cx, y=cy, age=0.0, life=life))
        self._emotes = self._emotes[-4:]

    def spawn_throw_trail(self, cx: float, cy: float, vx: float, vy: float) -> None:
        """Spawn soft rose-petal & gold sparkle ribbon behind an airborne throw."""
        s = self._scale
        trail_x = cx - max(-36.0, min(36.0, vx * 0.04)) * s
        trail_y = cy - max(-36.0, min(36.0, vy * 0.04)) * s
        for kind in ("petal", "spark"):
            self._particles.append(
                Particle(
                    kind=kind,
                    layer=0,
                    x=trail_x + random.uniform(-16.0, 16.0) * s,
                    y=trail_y + random.uniform(-16.0, 16.0) * s,
                    vx=-vx * 0.08 + random.uniform(-24.0, 24.0),
                    vy=-vy * 0.08 + random.uniform(-18.0, 18.0),
                    size=random.uniform(0.50, 0.86),
                    angle=random.uniform(0, 360),
                    spin=random.uniform(-110, 110),
                    phase=random.uniform(0, math.tau),
                    age=0.0,
                    life=random.uniform(0.45, 0.85),
                )
            )
        if len(self._particles) > 64:
            self._particles = self._particles[-64:]

    def spawn_bounce_burst(self, cx: float, cy: float, wall: bool = False) -> None:
        """Spawn crisp sparkle ring & comic emote upon airborne launch or rebound."""
        cap = max(4, int(8 * self._budget_scale()))
        for i in range(cap):
            ang = (i / cap) * math.tau + random.uniform(-0.2, 0.2)
            spd = random.uniform(45.0, 115.0)
            self._particles.append(
                Particle(
                    kind="spark" if i % 2 == 0 else "petal",
                    layer=1,
                    x=cx,
                    y=cy,
                    vx=math.cos(ang) * spd,
                    vy=math.sin(ang) * spd,
                    size=random.uniform(0.55, 0.92),
                    angle=random.uniform(0, 360),
                    spin=random.uniform(-120, 120),
                    phase=random.uniform(0, math.tau),
                    age=0.0,
                    life=random.uniform(0.50, 0.95),
                )
            )
        s = self._scale
        emote_x = min(self._w - 30.0 * s, self._w * 0.5 + 70.0 * s)
        emote_y = min(max(38.0 * s, cy - 72.0 * s), self._h * 0.24)
        self.spawn_emote("！？" if wall else "✨", emote_x, emote_y, life=1.35)

    def spawn_snack(self, kind: str, cx: float, cy: float, life: float = 3.2) -> None:
        self._snack = SnackProp(kind=kind, x=cx, y=cy, age=0.0, life=life)
        self.spawn_headpat_burst(cx, cy - 6.0 * self._scale)
        side = 1.0 if cx >= self._w * 0.5 else -1.0
        self.spawn_emote("♥", cx + side * 66.0 * self._scale, cy - 106.0 * self._scale)

    def spawn_headpat_burst(self, cx: float, cy: float) -> None:
        cap = int(9 * self._budget_scale()) + 2
        for i in range(cap):
            kind = "heart" if i % 2 == 0 else "spark"
            self._particles.append(
                Particle(
                    kind=kind,
                    layer=1,
                    x=cx + random.uniform(-24, 24),
                    y=cy + random.uniform(-10, 10),
                    vx=random.uniform(-42, 42),
                    vy=random.uniform(-95, -45),
                    size=random.uniform(0.55, 0.95),
                    angle=random.uniform(-20, 20),
                    spin=random.uniform(-40, 40),
                    phase=random.uniform(0, math.tau),
                    age=0.0,
                    life=random.uniform(0.9, 1.55),
                )
            )

    def trigger_blood_moon(self, cx: float, cy: float, duration_sec: float = 6.5) -> None:
        self._blood_moon_until = time.time() + duration_sec
        self.spawn_emote("💢", cx + 48, cy - 85, life=2.4)
        bat_count = int(18 * self._budget_scale()) + 4
        for _ in range(bat_count):
            ang = random.uniform(0, math.tau)
            spd = random.uniform(85, 205)
            self._particles.append(
                Particle(
                    kind="bat",
                    layer=random.choice((0, 1)),
                    x=cx + random.uniform(-28, 28),
                    y=cy + random.uniform(-38, 18),
                    vx=math.cos(ang) * spd,
                    vy=math.sin(ang) * spd - 40.0,
                    size=random.uniform(0.75, 1.25),
                    angle=0.0,
                    spin=0.0,
                    phase=random.uniform(0, math.tau),
                    age=0.0,
                    life=random.uniform(1.4, 2.5),
                )
            )
        for _ in range(int(14 * self._budget_scale()) + 4):
            self._spawn_lightning_arc(cx, cy)

    def _spawn_lightning_arc(self, cx: float, cy: float) -> None:
        s = self._scale
        ang = random.uniform(0, math.tau)
        r0 = random.uniform(28, 65) * s
        r1 = random.uniform(120, 205) * s
        pts: List[QPointF] = []
        steps = 7
        for i in range(steps + 1):
            t = i / steps
            r = r0 + (r1 - r0) * t
            jitter = random.uniform(-16, 16) * (1.0 - abs(t - 0.5))
            a = ang + jitter * 0.012
            pts.append(QPointF(cx + math.cos(a) * r, cy + math.sin(a) * r))
        self._arcs.append(LightningArc(points=pts, age=0.0, life=random.uniform(0.14, 0.28)))

    def clear_blood_moon(self) -> None:
        self._blood_moon_until = 0.0
        self._blood_moon_alpha = 0.0
        self._arcs.clear()

    def clear_snack(self) -> None:
        self._snack = None

    def clear_action_fx(self) -> None:
        """Clear transient hug-HOMU crescent and waltz petal timers cleanly on interruption."""
        self._homu_crescent_until = 0.0
        self._homu_crescent_alpha = 0.0
        self._waltz_until = 0.0

    def set_butterfly_toy(self, active: bool, local_x: float = 0.0, local_y: float = 0.0) -> None:
        self._toy_active = bool(active)
        self._toy_x = local_x
        self._toy_y = local_y

    def trigger_homu_crescent(self, cx: float, cy: float, duration_sec: float = 5.5) -> None:
        """Summon Image-2 glowing crimson-rose crescent moon halo & side-perimeter hearts behind Luna."""
        self._homu_crescent_until = time.time() + duration_sec
        self.spawn_headpat_burst(cx + 105.0 * self._scale, cy + 8.0 * self._scale)
        self.spawn_emote("♥", cx + 88.0 * self._scale, cy - 112.0 * self._scale, life=2.4)

    def trigger_waltz_petals(self, cx: float, cy: float, duration_sec: float = 6.5) -> None:
        """Shower dancing crimson rose petals & sparkles for 月下圆舞."""
        self._waltz_until = time.time() + duration_sec
        self.spawn_emote("♪", cx + 58.0 * self._scale, cy - 96.0 * self._scale, life=2.2)
        for _ in range(int(10 * self._budget_scale()) + 3):
            self._particles.append(
                Particle(
                    kind="petal",
                    layer=random.choice((0, 1)),
                    x=cx + random.uniform(-95.0, 95.0) * self._scale,
                    y=cy + random.uniform(-110.0, 30.0) * self._scale,
                    vx=random.uniform(-34.0, 34.0),
                    vy=random.uniform(22.0, 48.0),
                    size=random.uniform(0.55, 0.90),
                    angle=random.uniform(0, 360),
                    spin=random.uniform(-95, 95),
                    phase=random.uniform(0, math.tau),
                    age=0.0,
                    life=random.uniform(2.5, 4.5),
                )
            )

    @property
    def is_homu_crescent(self) -> bool:
        return time.time() < self._homu_crescent_until

    @property
    def is_waltzing(self) -> bool:
        return time.time() < self._waltz_until
    def set_dance_mode(self, active: bool, duration_sec: float = 25.0) -> None:
        self._dance_mode = bool(active)
        self._dance_until = (time.time() + duration_sec) if active else 0.0

    @property
    def is_dancing(self) -> bool:
        return self._dance_mode and time.time() < self._dance_until

    @property
    def is_blood_moon(self) -> bool:
        return time.time() < self._blood_moon_until

    @property
    def has_burst(self) -> bool:
        return (
            self.is_blood_moon
            or self.is_dancing
            or self.is_homu_crescent
            or self.is_waltzing
            or self._toy_active
            or time.time() < self._summon_until
            or len(self._arcs) > 0
            or any(e.symbol != "Zzz" for e in self._emotes)
            or self._snack is not None
        )

    def step(self, dt: float, cx: float, cy: float) -> None:
        dt = max(0.001, min(0.08, float(dt)))
        self._time += dt

        target_bm = 1.0 if self.is_blood_moon else 0.0
        self._blood_moon_alpha += (target_bm - self._blood_moon_alpha) * min(1.0, dt * 4.5)

        target_hc = 1.0 if self.is_homu_crescent else 0.0
        self._homu_crescent_alpha += (target_hc - self._homu_crescent_alpha) * min(1.0, dt * 5.0)

        if self.is_homu_crescent and random.random() < dt * 4.5 * self._budget_scale():
            side = 1.0 if random.random() < 0.7 else -1.0
            self._particles.append(
                Particle(
                    kind="heart" if random.random() < 0.72 else "spark",
                    layer=1,
                    x=cx + side * random.uniform(92.0, 128.0) * self._scale,
                    y=cy + random.uniform(-20.0, 68.0) * self._scale,
                    vx=side * random.uniform(8, 22),
                    vy=random.uniform(-62, -26),
                    size=random.uniform(0.48, 0.80),
                    angle=random.uniform(-20, 20),
                    spin=random.uniform(-45, 45),
                    phase=random.uniform(0, math.tau),
                    age=0.0,
                    life=random.uniform(0.95, 1.55),
                )
            )
        if self.is_waltzing and random.random() < dt * 5.5 * self._budget_scale():
            self._particles.append(
                Particle(
                    kind="petal",
                    layer=random.choice((0, 1)),
                    x=cx + random.uniform(-90.0, 90.0) * self._scale,
                    y=cy - 95.0 * self._scale,
                    vx=random.uniform(-26, 26),
                    vy=random.uniform(26, 52),
                    size=random.uniform(0.45, 0.82),
                    angle=random.uniform(0, 360),
                    spin=random.uniform(-90, 90),
                    phase=random.uniform(0, math.tau),
                    age=0.0,
                    life=random.uniform(2.5, 4.2),
                )
            )

        if self._dance_mode and time.time() >= self._dance_until:
            self._dance_mode = False
        if self.is_dancing and random.random() < dt * 5.2 * self._budget_scale():
            kind = "heart" if random.random() < 0.35 else "spark"
            self._particles.append(
                Particle(
                    kind=kind,
                    layer=random.choice((0, 1)),
                    x=cx + random.uniform(-85.0, 85.0) * self._scale,
                    y=cy + random.uniform(-90.0, 60.0) * self._scale,
                    vx=random.uniform(-28, 28),
                    vy=random.uniform(-65, -24),
                    size=random.uniform(0.45, 0.85),
                    angle=random.uniform(0, 360),
                    spin=random.uniform(-120, 120),
                    phase=random.uniform(0, math.tau),
                    age=0.0,
                    life=random.uniform(0.9, 1.6),
                )
            )

        if self.is_blood_moon and random.random() < dt * 7.0 * self._budget_scale():
            self._spawn_lightning_arc(cx, cy - 25)

        if self._snack is not None:
            self._snack.age += dt
            if self._snack.age >= self._snack.life:
                self._snack = None

        self._emotes = [ComicEmote(e.symbol, e.x, e.y - dt * 11.0, e.age + dt, e.life) for e in self._emotes if e.age + dt < e.life]

        target_petals = 2 if self._weather_effect == "off" else (int(10 * self._budget_scale()) + 3)
        active_petals = sum(1 for p in self._particles if p.kind == "petal")
        if active_petals < target_petals and random.random() < dt * 2.4:
            self._particles.append(
                Particle(
                    kind="petal",
                    layer=random.choice((0, 1)),
                    x=random.uniform(22, self._w - 22),
                    y=-14.0,
                    vx=random.uniform(-14, 14),
                    vy=random.uniform(18, 34),
                    size=random.uniform(0.45, 0.8),
                    angle=random.uniform(0, 360),
                    spin=random.uniform(-70, 70),
                    phase=random.uniform(0, math.tau),
                    age=0.0,
                    life=random.uniform(7.0, 12.0),
                )
            )
        if self._weather_effect == "rain":
            target_rain = max(7, int(18 * self._budget_scale()))
            active_rain = sum(1 for p in self._particles if p.kind == "rain")
            if active_rain < target_rain:
                for _ in range(min(3, target_rain - active_rain)):
                    if random.random() < dt * 22.0 or active_rain < target_rain // 2:
                        self._particles.append(
                            Particle(
                                kind="rain",
                                layer=0 if random.random() < 0.65 else 1,
                                x=random.uniform(16, self._w - 16),
                                y=random.uniform(-18, self._h * 0.28),
                                vx=random.uniform(-28.0, -16.0),
                                vy=random.uniform(260.0, 345.0),
                                size=random.uniform(0.75, 1.15),
                                angle=0.0,
                                spin=0.0,
                                phase=0.0,
                                age=0.0,
                                life=1.8,
                            )
                        )
        elif self._weather_effect == "snow":
            target_snow = max(6, int(16 * self._budget_scale()))
            active_snow = sum(1 for p in self._particles if p.kind == "snow")
            if active_snow < target_snow and random.random() < dt * 8.5:
                self._particles.append(
                    Particle(
                        kind="snow",
                        layer=random.choice((0, 1)),
                        x=random.uniform(18, self._w - 18),
                        y=-12.0,
                        vx=random.uniform(-14.0, 14.0),
                        vy=random.uniform(26.0, 46.0),
                        size=random.uniform(0.45, 0.95),
                        angle=0.0,
                        spin=0.0,
                        phase=random.uniform(0, math.tau),
                        age=0.0,
                        life=random.uniform(7.5, 11.5),
                    )
                )
        if random.random() < dt * 0.25 * self._budget_scale():
            left_side = random.random() < 0.5
            self._particles.append(
                Particle(
                    kind="bat",
                    layer=0,
                    x=-18.0 if left_side else self._w + 18.0,
                    y=random.uniform(70, self._h * 0.55),
                    vx=random.uniform(55, 85) if left_side else -random.uniform(55, 85),
                    vy=random.uniform(-16, 12),
                    size=random.uniform(0.6, 0.95),
                    angle=0.0,
                    spin=0.0,
                    phase=random.uniform(0, math.tau),
                    age=0.0,
                    life=6.5,
                )
            )

        alive: List[Particle] = []
        for p in self._particles:
            p.age += dt
            if p.age >= p.life:
                continue
            if p.kind == "petal":
                sway = math.sin(self._time * 2.1 + p.phase) * 16.0
                p.x += (p.vx + sway) * dt
                p.y += p.vy * dt
                p.angle += p.spin * dt
            elif p.kind == "snow":
                sway = math.sin(self._time * 1.9 + p.phase) * 18.0
                p.x += (p.vx + sway) * dt
                p.y += p.vy * dt
            elif p.kind == "rain":
                p.x += p.vx * dt
                p.y += p.vy * dt
            elif p.kind == "bat":
                p.x += p.vx * dt
                p.y += (p.vy + math.sin(self._time * 9.0 + p.phase) * 26.0) * dt
            else:
                p.x += p.vx * dt
                p.y += p.vy * dt
                p.vx *= 0.97
                p.vy += 28.0 * dt if p.kind == "spark" else -8.0 * dt
                p.angle += p.spin * dt
            if -60 <= p.x <= self._w + 60 and -60 <= p.y <= self._h + 60:
                alive.append(p)
        self._particles = alive
        self._arcs = [LightningArc(a.points, a.age + dt, a.life) for a in self._arcs if a.age + dt < a.life]

    def paint_back(self, painter: QPainter, cx: float, cy: float, aura_energy: float) -> None:
        painter.save()
        s = self._scale
        if self._weather_effect == "snow":
            fr = 132.0 * s
            painter.drawPixmap(QRectF(cx - fr, cy - fr, fr * 2.0, fr * 2.0), self._frost_stamp, self._glow_src)
        if self._night_ambient:
            pulse = 0.55 + 0.45 * math.sin(self._time * 1.8)
            nr = 118.0 * s
            nx = cx - 28.0 * s
            ny = cy - 68.0 * s
            painter.setOpacity(pulse)
            painter.drawPixmap(QRectF(nx - nr, ny - nr, nr * 2.0, nr * 2.0), self._night_stamp, self._glow_src)
            painter.setOpacity(1.0)

        radius = (105.0 + aura_energy * 48.0) * s
        ay = cy - 8.0 * s
        painter.setOpacity(min(1.0, (32.0 + aura_energy * 60.0) / 92.0))
        painter.drawPixmap(QRectF(cx - radius, ay - radius, radius * 2.0, radius * 2.0), self._aura_stamp, self._glow_src)
        painter.setOpacity(1.0)
        painter.setPen(Qt.PenStyle.NoPen)

        if self.is_dancing:
            pulse = 0.72 + 0.28 * math.sin(self._time * 6.7)
            spot = QRadialGradient(cx, cy + 122.0 * s, 95.0 * s)
            spot.setColorAt(0.0, QColor(255, 224, 152, int(115 * pulse)))
            spot.setColorAt(0.55, QColor(246, 86, 134, int(72 * pulse)))
            spot.setColorAt(1.0, QColor(246, 86, 134, 0))
            painter.setBrush(spot)
            painter.drawEllipse(QPointF(cx, cy + 122.0 * s), 92.0 * s, 32.0 * s)

        if self._homu_crescent_alpha > 0.02:
            hc = self._homu_crescent_alpha
            moon_cx = cx + 2.0 * s
            moon_cy = cy - 10.0 * s
            outer_r = 128.0 * s
            outer = QPainterPath()
            outer.addEllipse(QPointF(moon_cx, moon_cy), outer_r, outer_r)
            inner = QPainterPath()
            inner.addEllipse(QPointF(moon_cx + 16.0 * s, moon_cy - 26.0 * s), outer_r * 0.83, outer_r * 0.83)
            crescent = outer.subtracted(inner)
            glow_bg = QRadialGradient(moon_cx - 10.0 * s, moon_cy + 14.0 * s, outer_r * 1.25)
            glow_bg.setColorAt(0.0, QColor(255, 68, 118, int(115 * hc)))
            glow_bg.setColorAt(0.7, QColor(196, 18, 62, int(65 * hc)))
            glow_bg.setColorAt(1.0, QColor(120, 10, 38, 0))
            painter.setBrush(glow_bg)
            painter.drawEllipse(QPointF(moon_cx, moon_cy), outer_r * 1.25, outer_r * 1.25)

            cgrad = QRadialGradient(moon_cx - 28.0 * s, moon_cy + 20.0 * s, outer_r * 1.25)
            cgrad.setColorAt(0.0, QColor(255, 92, 138, int(225 * hc)))
            cgrad.setColorAt(0.65, QColor(220, 34, 82, int(205 * hc)))
            cgrad.setColorAt(1.0, QColor(148, 12, 46, int(175 * hc)))
            painter.setPen(QPen(QColor(255, 212, 224, int(190 * hc)), 2.2))
            painter.setBrush(cgrad)
            painter.drawPath(crescent)

        if self._blood_moon_alpha > 0.02:
            bm = self._blood_moon_alpha
            moon_r = 108.0 * s
            moon_cy = cy - 32.0 * s
            glow = QRadialGradient(cx, moon_cy, moon_r * 1.45)
            glow.setColorAt(0.0, QColor(255, 42, 78, int(190 * bm)))
            glow.setColorAt(0.58, QColor(175, 10, 40, int(145 * bm)))
            glow.setColorAt(0.75, QColor(90, 0, 20, int(75 * bm)))
            glow.setColorAt(1.0, QColor(20, 0, 8, 0))
            painter.setBrush(glow)
            painter.drawEllipse(QPointF(cx, moon_cy), moon_r * 1.45, moon_r * 1.45)

            painter.save()
            painter.translate(cx, moon_cy)
            painter.rotate(self._time * 24.0)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor(246, 202, 126, int(185 * bm)), 1.6))
            painter.drawEllipse(QPointF(0, 0), moon_r * 1.12, moon_r * 1.12)
            painter.setPen(QPen(QColor(255, 76, 110, int(160 * bm)), 1.1, Qt.PenStyle.DashLine))
            painter.drawEllipse(QPointF(0, 0), moon_r * 0.94, moon_r * 0.94)
            painter.restore()

        now = time.time()
        if now < self._summon_until:
            t = 1.0 - (self._summon_until - now) / 1.8
            portal_a = int(max(0.0, math.sin(t * math.pi)) * 185)
            pr = (62.0 + t * 110.0) * s
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor(242, 78, 116, portal_a), 2.5))
            painter.drawEllipse(QPointF(cx, cy + 100.0 * s), pr, pr * 0.28)

        self._paint_layer(painter, layer=0)
        painter.restore()

    def paint_front(self, painter: QPainter) -> None:
        painter.save()
        self._paint_layer(painter, layer=1)

        # Render Blood Moon crimson lightning
        for arc in self._arcs:
            fade = 1.0 - (arc.age / arc.life)
            path = QPainterPath()
            if not arc.points:
                continue
            path.moveTo(arc.points[0])
            for pt in arc.points[1:]:
                path.lineTo(pt)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor(255, 42, 92, int(140 * fade)), 5.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            painter.drawPath(path)
            painter.setPen(QPen(QColor(255, 224, 236, int(235 * fade)), 1.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            painter.drawPath(path)

        # Render cute comic emote bubbles (♪ ♥ 💢 Zzz ✨)
        for em in self._emotes:
            t = em.age / em.life
            pop = min(1.0, em.age * 7.0)
            scale = ((1.18 - 0.18 * pop) if em.age < 0.22 else 1.0) * self._scale
            fade = min(1.0, em.age * 6.0) * (1.0 - max(0.0, (t - 0.65) / 0.35))
            if fade <= 0.02:
                continue
            painter.save()
            painter.setOpacity(fade)
            painter.translate(em.x, em.y)
            painter.scale(scale, scale)
            pill = QRectF(-20, -15, 40, 28)
            painter.setBrush(self._emote_bg)
            painter.setPen(self._emote_border_pen)
            painter.drawRoundedRect(pill, 12.0, 12.0)
            painter.setPen(self._emote_text_pen)
            painter.setFont(self._emote_font)
            painter.drawText(pill, Qt.AlignmentFlag.AlignCenter, em.symbol)
            painter.restore()

        # Render cute animated snack prop when feeding
        if self._snack is not None:
            self._paint_snack(painter, self._snack)

        # Render glowing interactive crimson-gold butterfly toy around cursor
        if self._toy_active:
            self._paint_butterfly_toy(painter)

        painter.restore()

    def _paint_butterfly_toy(self, painter: QPainter) -> None:
        s = self._scale
        bx = max(24.0 * s, min(self._w - 24.0 * s, self._toy_x))
        by = max(24.0 * s, min(self._h - 24.0 * s, self._toy_y)) + math.sin(self._time * 8.0) * 6.0 * s
        flap = 0.45 + 0.55 * abs(math.cos(self._time * 16.0))
        painter.save()
        painter.translate(bx, by)
        painter.scale(s, s)
        glow = QRadialGradient(0.0, 0.0, 20.0)
        glow.setColorAt(0.0, QColor(255, 224, 150, 190))
        glow.setColorAt(0.6, QColor(238, 66, 108, 120))
        glow.setColorAt(1.0, QColor(238, 66, 108, 0))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(glow)
        painter.drawEllipse(QPointF(0.0, 0.0), 20.0, 20.0)
        painter.setPen(QPen(QColor(255, 232, 175), 1.4))
        for sign in (-1.0, 1.0):
            wing = QPainterPath()
            wing.moveTo(0.0, 0.0)
            wing.cubicTo(sign * 14.0 * flap, -14.0, sign * 18.0 * flap, 2.0, 0.0, 5.0)
            wing.cubicTo(sign * 13.0 * flap, 9.0, sign * 9.0 * flap, 14.0, 0.0, 6.0)
            painter.setBrush(QColor(236, 48, 96, 230))
            painter.drawPath(wing)
        painter.restore()

    def _paint_snack(self, painter: QPainter, snack: SnackProp) -> None:
        t = snack.age / snack.life
        bite_scale = max(0.15, 1.0 - t * 0.72) * self._scale
        bob = -abs(math.sin(self._time * 7.5)) * 5.0 * self._scale
        painter.save()
        painter.translate(snack.x, snack.y + bob)
        painter.scale(bite_scale, bite_scale)

        # Tiny porcelain gold-rimmed plate
        painter.setBrush(QColor(255, 248, 250))
        painter.setPen(QPen(QColor(235, 195, 122), 1.6))
        painter.drawEllipse(QPointF(0, 12), 26, 9)

        if snack.kind == "cake":
            # Strawberry cream shortcake
            painter.setBrush(QColor(255, 238, 224))
            painter.setPen(QPen(QColor(192, 120, 104), 1.3))
            painter.drawRoundedRect(QRectF(-16, -10, 32, 20), 5, 5)
            painter.setBrush(QColor(255, 122, 152))
            painter.drawRoundedRect(QRectF(-16, -2, 32, 5), 2, 2)
            # Strawberry on top
            painter.setBrush(QColor(232, 32, 68))
            painter.setPen(QPen(QColor(142, 16, 42), 1.2))
            painter.drawEllipse(QPointF(0, -14), 7, 8)
        elif snack.kind == "macaron":
            # Crimson-rose cream macaron
            painter.setPen(QPen(QColor(146, 28, 62), 1.3))
            painter.setBrush(QColor(236, 78, 118))
            painter.drawRoundedRect(QRectF(-16, -12, 32, 10), 6, 6)
            painter.setBrush(QColor(255, 238, 242))
            painter.drawRoundedRect(QRectF(-15, -3, 30, 6), 3, 3)
            painter.setBrush(QColor(236, 78, 118))
            painter.drawRoundedRect(QRectF(-16, 2, 32, 10), 6, 6)
        elif snack.kind == "tea":
            # Graceful gothic porcelain cup of steaming crimson rose tea
            painter.setPen(QPen(QColor(235, 195, 122), 1.6))
            painter.setBrush(QColor(255, 244, 248))
            cup = QPainterPath()
            cup.moveTo(-14, -8)
            cup.lineTo(14, -8)
            cup.cubicTo(13, 10, -13, 10, -14, -8)
            painter.drawPath(cup)
            painter.setBrush(QColor(186, 28, 64))
            painter.drawEllipse(QPointF(0, -8), 12.5, 4.2)
            painter.setPen(QPen(QColor(255, 240, 246, 175), 1.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            for sx in (-4.0, 4.0):
                painter.drawLine(QPointF(sx, -14), QPointF(sx + math.sin(self._time * 5.0 + sx) * 3.0, -23))
        else:
            # Chilled glass of crimson tomato juice + cute straw
            painter.setPen(QPen(QColor(255, 240, 244), 1.6))
            painter.setBrush(QColor(220, 38, 62, 220))
            painter.drawRoundedRect(QRectF(-11, -14, 22, 26), 4, 4)
            painter.setPen(QPen(QColor(246, 206, 120), 2.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            painter.drawLine(QPointF(4, -10), QPointF(12, -24))

        painter.restore()

    def _paint_layer(self, painter: QPainter, layer: int) -> None:
        for p in self._particles:
            if p.layer != layer:
                continue
            t = p.age / p.life
            fade = min(1.0, p.age * 4.0) * (1.0 - max(0.0, (t - 0.65) / 0.35))
            if fade <= 0.01:
                continue
            painter.save()
            painter.setOpacity(fade)
            painter.translate(p.x, p.y)

            if p.kind == "bat":
                flap = math.sin(self._time * 16.0 + p.phase)
                self._draw_bat(painter, 10.0 * p.size, flap)
            elif p.kind == "rain":
                dx_r = p.vx * 0.045 * p.size * self._scale
                dy_r = p.vy * 0.045 * p.size * self._scale
                painter.setPen(QPen(QColor(206, 232, 255, int(195 * fade)), 1.4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
                painter.drawLine(QPointF(0.0, 0.0), QPointF(dx_r, dy_r))
            elif p.kind == "snow":
                painter.scale(p.size * self._scale, p.size * self._scale)
                painter.drawPixmap(-10, -10, self._snow_stamp)
            else:
                painter.rotate(p.angle)
                if p.kind == "petal":
                    tumble = 0.55 + 0.45 * abs(math.cos(self._time * 3.0 + p.phase))
                    painter.scale(p.size, p.size * tumble)
                    painter.drawPixmap(-16, -16, self._petal_stamp)
                elif p.kind == "heart":
                    painter.scale(p.size, p.size)
                    painter.drawPixmap(-16, -16, self._heart_stamp)
                else:
                    painter.scale(p.size, p.size)
                    painter.drawPixmap(-12, -12, self._spark_stamp)
            painter.restore()

    @staticmethod
    def _draw_bat(painter: QPainter, span: float, flap: float) -> None:
        wing_y = flap * span * 0.55
        path = QPainterPath()
        path.moveTo(0, -span * 0.18)
        path.cubicTo(-span * 0.45, -span * 0.5 + wing_y, -span * 0.95, wing_y, -span, span * 0.15 + wing_y)
        path.quadTo(-span * 0.5, span * 0.05, 0, span * 0.32)
        path.quadTo(span * 0.5, span * 0.05, span, span * 0.15 + wing_y)
        path.cubicTo(span * 0.95, wing_y, span * 0.45, -span * 0.5 + wing_y, 0, -span * 0.18)
        painter.setPen(QPen(QColor(215, 36, 76, 175), 0.9))
        painter.setBrush(QColor(28, 10, 20, 235))
        painter.drawPath(path)

    def paint_music_spectrum(
        self,
        painter: QPainter,
        cx: float,
        cy: float,
        bands: Sequence[float],
        energy: float,
        desk_mode: bool = False,
        desk_top_y: float = 0.0,
    ) -> None:
        """Render glowing crimson-gold crystal equalizer bars synced to live WASAPI system audio."""
        if energy <= 0.02 or not bands:
            return
        vals = list(bands[:8])
        while len(vals) < 8:
            vals.append(0.0)
        peak = max(vals)
        if peak <= 0.02:
            return

        s = self._scale
        # Mirror 8 bands -> 16 balanced bars (bass strong in center/inner flanks)
        mirrored = list(reversed(vals)) + vals
        n_bars = len(mirrored)
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(Qt.PenStyle.NoPen)

        if desk_mode:
            # Split into two glowing flanking equalizer wings clear of Luna's head & shoulders
            bar_w = 5.6 * s
            gap = 3.5 * s
            inner_offset = 106.0 * s
            max_h = 78.0 * s
            base_y = desk_top_y + 3.0 * s
            alpha_boost = min(1.0, 0.48 + energy)
            left_bands = list(reversed(vals))  # treble outer-left -> bass inner-left
            right_bands = list(vals)           # bass inner-right -> treble outer-right
            for side, wing_vals in ((-1.0, left_bands), (1.0, right_bands)):
                for i, v in enumerate(wing_vals):
                    amp = max(0.08, min(1.0, float(v)))
                    bh = max(5.0 * s, amp * max_h)
                    if side < 0.0:
                        bx = cx - inner_offset - (len(wing_vals) - i) * bar_w - (len(wing_vals) - 1 - i) * gap
                    else:
                        bx = cx + inner_offset + i * (bar_w + gap)
                    by = base_y - bh
                    grad = QLinearGradient(bx, by, bx, base_y)
                    grad.setColorAt(0.0, QColor(255, 226, 152, int(232 * alpha_boost)))
                    grad.setColorAt(0.52, QColor(238, 62, 108, int(212 * alpha_boost)))
                    grad.setColorAt(1.0, QColor(124, 16, 48, 70))
                    painter.setBrush(grad)
                    painter.drawRoundedRect(QRectF(bx, by, bar_w, bh), 2.5 * s, 2.5 * s)
                    # Subtle bright crystal cap pip
                    painter.setBrush(QColor(255, 242, 200, int(235 * alpha_boost)))
                    painter.drawRoundedRect(QRectF(bx, by, bar_w, 2.8 * s), 1.4 * s, 1.4 * s)
        else:
            # Subtle radial crystal halo bars behind Luna's upper silhouette
            inner_r = 98.0 * s
            max_len = 36.0 * s
            bar_w = 5.4 * s
            span_deg = 166.0
            start_deg = 180.0 + (180.0 - span_deg) * 0.5
            for i, v in enumerate(mirrored):
                amp = max(0.05, min(1.0, float(v)))
                blen = max(4.0 * s, amp * max_len)
                ang_deg = start_deg + (i / max(1, n_bars - 1)) * span_deg
                painter.save()
                painter.translate(cx, cy - 22.0 * s)
                painter.rotate(ang_deg + 90.0)
                grad = QLinearGradient(0.0, -inner_r - blen, 0.0, -inner_r)
                grad.setColorAt(0.0, QColor(255, 226, 156, int(210 * min(1.0, 0.4 + energy))))
                grad.setColorAt(0.6, QColor(236, 52, 98, int(185 * min(1.0, 0.4 + energy))))
                grad.setColorAt(1.0, QColor(128, 16, 48, 55))
                painter.setBrush(grad)
                painter.drawRoundedRect(QRectF(-bar_w * 0.5, -inner_r - blen, bar_w, blen), 2.6 * s, 2.6 * s)
                painter.restore()
        painter.restore()
