"""Low-overhead primary desktop screenshot capture for multimodal Screen Peek."""

from __future__ import annotations

import base64
import io
from typing import Tuple

from core.models import DesktopSnapshot
from services.window_watcher import capture_desktop_snapshot


def capture_screen_jpeg(max_width: int = 1024) -> Tuple[str, DesktopSnapshot]:
    """Capture desktop screen, resize to max_width, and return (base64_jpeg, snapshot)."""
    from PIL import Image, ImageGrab

    snap = capture_desktop_snapshot()
    img = ImageGrab.grab()
    w, h = img.size
    if w > max_width:
        new_h = max(1, int(round(h * (max_width / w))))
        img = img.resize((max_width, new_h), Image.Resampling.LANCZOS)

    buf = io.BytesIO()
    img.convert("RGB").save(buf, format="JPEG", quality=78, optimize=True)
    b64 = base64.b64encode(buf.getvalue()).decode("ascii")
    return b64, snap
