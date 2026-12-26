"""High-DPI native expression QPixmap cache with O(1) lazy loading and Qt alpha hit masks."""

from __future__ import annotations

import json
import pathlib
from typing import Dict, Optional, Tuple

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QImage, QPixmap

from core.models import PetMood
from core.paths import RESOURCE_ROOT

SPRITES_DIR = RESOURCE_ROOT / "assets" / "sprites"

BASE_W = 280
BASE_H = 350

# Decode native 768x960 sprites once at 2x base (560x700) so scaling 50%..200% stays sharp with 0ms stutter!
CACHE_W = BASE_W * 2
CACHE_H = BASE_H * 2

_EXTRA_FILES: Dict[str, str] = {
    "blink": "blink.png",
    "talk": "talk.png",
}


class SpriteBank:
    """Loads full-character RGBA sprites lazily without cut-and-paste layer fragments."""

    def __init__(self, sprites_dir: Optional[pathlib.Path] = None) -> None:
        self._dir = sprites_dir or SPRITES_DIR
        self._masks: Dict[PetMood, Tuple[bytes, int, int]] = {}
        self._pixmaps: Dict[PetMood, QPixmap] = {}
        self._extra: Dict[str, QPixmap] = {}
        self._anchors: Dict[PetMood, Tuple[float, float]] = {}
        self._missing_mask: set[PetMood] = set()
        self._missing_pm: set[PetMood] = set()
        self._missing_extra: set[str] = set()
        self._scale_key: float = 1.0
        self.load_all()

    @staticmethod
    def _load_alpha_mask(path: pathlib.Path) -> Optional[Tuple[bytes, int, int]]:
        qimg = QImage(str(path))
        if qimg.isNull():
            return None
        mw = max(1, qimg.width() // 4)
        mh = max(1, qimg.height() // 4)
        thumb = qimg.scaled(
            mw,
            mh,
            Qt.AspectRatioMode.IgnoreAspectRatio,
            Qt.TransformationMode.FastTransformation,
        )
        alpha_img = thumb.convertToFormat(QImage.Format.Format_Alpha8)
        ptr = alpha_img.constBits()
        ptr.setsize(alpha_img.sizeInBytes())
        raw = memoryview(ptr)
        bpl = alpha_img.bytesPerLine()
        if bpl == mw:
            buf = bytes(raw[: mw * mh])
        else:
            buf = b"".join(bytes(raw[y * bpl : y * bpl + mw]) for y in range(mh))
        return (buf, mw, mh)

    @staticmethod
    def _load_pixmap(path: pathlib.Path) -> Optional[QPixmap]:
        qimg = QImage(str(path))
        if qimg.isNull():
            return None
        if qimg.width() != CACHE_W or qimg.height() != CACHE_H:
            qimg = qimg.scaled(
                CACHE_W,
                CACHE_H,
                Qt.AspectRatioMode.IgnoreAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
        pm = QPixmap.fromImage(qimg)
        return None if pm.isNull() else pm

    def _ensure_mask(self, mood: PetMood) -> None:
        if mood in self._masks or mood in self._missing_mask:
            return
        path = self._dir / f"{mood.value}.png"
        if path.exists():
            mask = self._load_alpha_mask(path)
            if mask is not None:
                self._masks[mood] = mask
                return
        self._missing_mask.add(mood)

    def _ensure_mood(self, mood: PetMood) -> None:
        if mood in self._pixmaps or mood in self._missing_pm:
            self._ensure_mask(mood)
            return
        path = self._dir / f"{mood.value}.png"
        if path.exists():
            pm = self._load_pixmap(path)
            if pm is not None:
                self._pixmaps[mood] = pm
                if mood not in self._masks:
                    self._ensure_mask(mood)
                return
        self._missing_pm.add(mood)

    def load_all(self) -> None:
        self._masks.clear()
        self._pixmaps.clear()
        self._extra.clear()
        self._anchors.clear()
        self._missing_mask.clear()
        self._missing_pm.clear()
        self._missing_extra.clear()

        anchors_path = self._dir / "pose_anchors.json"
        if anchors_path.exists():
            try:
                raw = json.loads(anchors_path.read_text(encoding="utf-8"))
                for mood in PetMood:
                    pair = raw.get(mood.value)
                    if isinstance(pair, (list, tuple)) and len(pair) == 2:
                        self._anchors[mood] = (float(pair[0]), float(pair[1]))
            except Exception:
                pass

        # Preload only the lightweight IDLE hit-test mask at startup; full pixmaps & extras load lazily on demand
        self._ensure_mask(PetMood.IDLE)

    def rebuild_cache(self, scale: float) -> None:
        """O(1) instant scale update; QPainter smooth-blits preloaded 2x native QPixmaps without stutter."""
        self._scale_key = max(0.50, min(2.00, float(scale)))

    @staticmethod
    def has_live_layers() -> bool:
        return False

    def pixmap(self, mood: PetMood) -> Optional[QPixmap]:
        self._ensure_mood(mood)
        if mood in self._pixmaps:
            return self._pixmaps[mood]
        if mood in (PetMood.EAT, PetMood.CHEER):
            self._ensure_mood(PetMood.HAPPY)
            if PetMood.HAPPY in self._pixmaps:
                return self._pixmaps[PetMood.HAPPY]
        self._ensure_mood(PetMood.IDLE)
        return self._pixmaps.get(PetMood.IDLE)

    def head_offset(self, mood: PetMood) -> Tuple[float, float]:
        """Return calibrated crown (dx, dy) offset in 280x350 display coordinates."""
        if mood in self._anchors:
            return self._anchors[mood]
        if mood == PetMood.CHEER and PetMood.HAPPY in self._anchors:
            return self._anchors[PetMood.HAPPY]
        return (0.0, 0.0)

    def extra_pixmap(self, name: str) -> Optional[QPixmap]:
        if name in self._extra:
            return self._extra[name]
        if name in self._missing_extra:
            return None
        fn = _EXTRA_FILES.get(name)
        if not fn:
            return None
        path = self._dir / fn
        if path.exists():
            pm = self._load_pixmap(path)
            if pm is not None:
                self._extra[name] = pm
                return pm
        self._missing_extra.add(name)
        return None

    def sprite_size(self) -> Tuple[int, int]:
        return int(round(BASE_W * self._scale_key)), int(round(BASE_H * self._scale_key))

    def is_opaque_at(self, mood: PetMood, norm_x: float, norm_y: float, threshold: int = 24) -> bool:
        """O(1) alpha hit-test given normalized [0..1] coordinates within sprite rect."""
        if not (0.0 <= norm_x <= 1.0 and 0.0 <= norm_y <= 1.0):
            return False
        self._ensure_mask(mood)
        mask = self._masks.get(mood)
        if mask is None and mood in (PetMood.EAT, PetMood.CHEER):
            self._ensure_mask(PetMood.HAPPY)
            mask = self._masks.get(PetMood.HAPPY)
        if mask is None:
            self._ensure_mask(PetMood.IDLE)
            mask = self._masks.get(PetMood.IDLE)
        if mask is None:
            return False
        buf, w, h = mask
        ix = min(w - 1, max(0, int(norm_x * w)))
        iy = min(h - 1, max(0, int(norm_y * h)))
        return buf[iy * w + ix] >= threshold
