"""High-DPI native expression QPixmap cache with O(1) zero-stutter scaling and alpha hit masks."""

from __future__ import annotations

import json
import pathlib
from typing import Dict, Optional, Tuple

import numpy as np
from PIL import Image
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
    """Loads full-character RGBA sprites once cleanly without cut-and-paste layer fragments."""

    def __init__(self, sprites_dir: Optional[pathlib.Path] = None) -> None:
        self._dir = sprites_dir or SPRITES_DIR
        self._masks: Dict[PetMood, np.ndarray] = {}
        self._pixmaps: Dict[PetMood, QPixmap] = {}
        self._extra: Dict[str, QPixmap] = {}
        self._anchors: Dict[PetMood, Tuple[float, float]] = {}
        self._missing: set[PetMood] = set()
        self._scale_key: float = 1.0
        self.load_all()

    @staticmethod
    def _load_pixmap_and_mask(path: pathlib.Path) -> tuple[QPixmap, np.ndarray]:
        with Image.open(path) as src:
            pil_img = src.convert("RGBA")
            thumb = pil_img.resize((max(1, pil_img.width // 4), max(1, pil_img.height // 4)), Image.Resampling.BILINEAR)
            alpha = np.array(thumb, dtype=np.uint8)[:, :, 3]
            if pil_img.size != (CACHE_W, CACHE_H):
                cached = pil_img.resize((CACHE_W, CACHE_H), Image.Resampling.LANCZOS)
            else:
                cached = pil_img
            data = cached.tobytes("raw", "RGBA")
            qimg = QImage(data, cached.width, cached.height, QImage.Format.Format_RGBA8888).copy()
        return QPixmap.fromImage(qimg), alpha

    def _ensure_mood(self, mood: PetMood) -> None:
        if mood in self._pixmaps or mood in self._missing:
            return
        path = self._dir / f"{mood.value}.png"
        if path.exists():
            pm, alpha = self._load_pixmap_and_mask(path)
            self._pixmaps[mood] = pm
            self._masks[mood] = alpha
        else:
            self._missing.add(mood)

    def load_all(self) -> None:
        self._masks.clear()
        self._pixmaps.clear()
        self._extra.clear()
        self._anchors.clear()
        self._missing.clear()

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

        # Preload idle + blink/talk at startup; other expressions load lazily once on first use
        self._ensure_mood(PetMood.IDLE)

        for key, fn in _EXTRA_FILES.items():
            path = self._dir / fn
            if path.exists():
                pm, _ = self._load_pixmap_and_mask(path)
                self._extra[key] = pm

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
        return self._extra.get(name)

    def sprite_size(self) -> Tuple[int, int]:
        return int(round(BASE_W * self._scale_key)), int(round(BASE_H * self._scale_key))

    def is_opaque_at(self, mood: PetMood, norm_x: float, norm_y: float, threshold: int = 24) -> bool:
        """O(1) alpha hit-test given normalized [0..1] coordinates within sprite rect."""
        if not (0.0 <= norm_x <= 1.0 and 0.0 <= norm_y <= 1.0):
            return False
        self._ensure_mood(mood)
        mask = self._masks.get(mood)
        if mask is None and mood in (PetMood.EAT, PetMood.CHEER):
            self._ensure_mood(PetMood.HAPPY)
            mask = self._masks.get(PetMood.HAPPY)
        if mask is None:
            self._ensure_mood(PetMood.IDLE)
            mask = self._masks.get(PetMood.IDLE)
        if mask is None:
            return False
        h, w = mask.shape
        ix = min(w - 1, max(0, int(norm_x * w)))
        iy = min(h - 1, max(0, int(norm_y * h)))
        return int(mask[iy, ix]) >= threshold
