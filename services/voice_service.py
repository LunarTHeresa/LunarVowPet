"""Voice orchestration: 0ms pre-baked cloned CV pack + zero-VRAM edge-tts + opt-in GPU worker."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import pathlib
import random
import subprocess
import sys
import time
from typing import Dict, List, Optional

from core.models import PetMood, VoiceLine
from core.paths import DATA_DIR, RESOURCE_ROOT

VOICE_DIR = RESOURCE_ROOT / "assets" / "voice"
LINES_DIR = VOICE_DIR / "lines"
MANIFEST_PATH = VOICE_DIR / "manifest.json"
CACHE_DIR = DATA_DIR / "tts_cache"
WORKER_SCRIPT = RESOURCE_ROOT / "services" / "gpu_tts_worker.py"
WORKER_URL = "http://127.0.0.1:19377"


def _resolve_gpu_python() -> Optional[pathlib.Path]:
    """Return user-configured GPU environment Python path if explicitly provided and present."""
    raw = os.environ.get("LUNARVOW_GPU_PYTHON", "").strip()
    if not raw:
        return None
    p = pathlib.Path(raw)
    return p if p.exists() else None


class VoiceService:
    """Resolves pre-baked CV lines and synthesizes dynamic speech with low resource cost."""

    def __init__(self) -> None:
        self._lines: List[VoiceLine] = []
        self._by_id: Dict[str, VoiceLine] = {}
        self._worker_proc: Optional[subprocess.Popen[str]] = None
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        self.reload_manifest()

    def reload_manifest(self) -> None:
        self._lines.clear()
        self._by_id.clear()
        if not MANIFEST_PATH.exists():
            return
        data = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
        for entry in data.get("lines", []):
            mood_val = str(entry.get("mood", "idle")).lower()
            mood = PetMood(mood_val) if mood_val in {m.value for m in PetMood} else PetMood.IDLE
            vl = VoiceLine(
                id=str(entry["id"]),
                category=str(entry.get("category", "general")),
                mood=mood,
                text=str(entry["text"]),
                file=str(entry["file"]),
                duration=float(entry.get("duration", 2.0)),
            )
            self._lines.append(vl)
            self._by_id[vl.id] = vl

    def all_lines(self) -> List[VoiceLine]:
        return list(self._lines)

    def get_line(self, line_id: str) -> Optional[VoiceLine]:
        return self._by_id.get(line_id)

    def find_by_text(self, text: str) -> Optional[VoiceLine]:
        """Find a pre-baked cloned line matching dialogue text so replay stays in Luna's real CV voice."""
        clean = text.strip()
        if not clean:
            return None
        for vl in self._lines:
            if vl.text.strip() == clean:
                return vl
        return None

    def line_path(self, line_id: str) -> Optional[pathlib.Path]:
        vl = self._by_id.get(line_id)
        if not vl:
            return None
        path = LINES_DIR / vl.file
        return path if path.exists() else None

    def pick_by_mood(self, mood: PetMood) -> Optional[VoiceLine]:
        matches = [l for l in self._lines if l.mood == mood]
        if matches:
            return random.choice(matches)
        return self._lines[0] if self._lines else None

    def pick_by_category(self, category: str) -> Optional[VoiceLine]:
        matches = [l for l in self._lines if l.category == category]
        if matches:
            return random.choice(matches)
        return self._lines[0] if self._lines else None

    def synthesize_dynamic(self, text: str, mood: PetMood, tts_mode: str) -> Optional[pathlib.Path]:
        """Resolve dynamic spoken text according to tts_mode ('edge' | 'gpu' | 'pack_only')."""
        clean = text.strip()
        if not clean:
            return None

        if tts_mode == "pack_only":
            vl = self.pick_by_mood(mood)
            return self.line_path(vl.id) if vl else None

        digest = hashlib.sha256(f"{tts_mode}:{clean}".encode("utf-8")).hexdigest()[:16]
        if tts_mode == "gpu":
            wav_path = CACHE_DIR / f"gpu_{digest}.wav"
            if wav_path.exists():
                return wav_path
            if self._try_gpu_synthesize(clean, wav_path):
                return wav_path

        # Default zero-VRAM edge-tts
        mp3_path = CACHE_DIR / f"edge_{digest}.mp3"
        if mp3_path.exists():
            return mp3_path
        if self._try_edge_synthesize(clean, mp3_path):
            return mp3_path

        vl = self.pick_by_mood(mood)
        return self.line_path(vl.id) if vl else None

    def _try_edge_synthesize(self, text: str, out_path: pathlib.Path) -> bool:
        try:
            import edge_tts

            async def _run() -> None:
                comm = edge_tts.Communicate(text, "zh-CN-XiaoyiNeural", rate="+4%", pitch="+6Hz")
                await comm.save(str(out_path))

            asyncio.run(_run())
            return out_path.exists() and out_path.stat().st_size > 256
        except Exception:
            return False

    def _ensure_gpu_worker(self) -> bool:
        import httpx

        try:
            r = httpx.get(f"{WORKER_URL}/health", timeout=0.6)
            if r.status_code == 200:
                return True
        except Exception:
            pass

        gpu_python = _resolve_gpu_python()
        if gpu_python is None or not WORKER_SCRIPT.exists():
            return False

        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        self._worker_proc = subprocess.Popen(
            [str(gpu_python), str(WORKER_SCRIPT), "--port", "19377"],
            cwd=str(RESOURCE_ROOT),
            creationflags=flags,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            text=True,
        )
        for _ in range(25):
            try:
                r = httpx.get(f"{WORKER_URL}/health", timeout=0.6)
                if r.status_code == 200:
                    return True
            except Exception:
                time.sleep(0.25)
        return False

    def _try_gpu_synthesize(self, text: str, out_path: pathlib.Path) -> bool:
        if not self._ensure_gpu_worker():
            return False
        try:
            import httpx

            r = httpx.post(
                f"{WORKER_URL}/synthesize",
                json={"text": text, "out_path": str(out_path)},
                timeout=45.0,
            )
            return r.status_code == 200 and out_path.exists()
        except Exception:
            return False

    def unload_gpu(self) -> None:
        if self._worker_proc is None:
            return
        try:
            import httpx

            httpx.post(f"{WORKER_URL}/unload", timeout=1.5)
        except Exception:
            pass

    def shutdown(self) -> None:
        self.unload_gpu()
        if self._worker_proc is not None:
            try:
                self._worker_proc.terminate()
            except Exception:
                pass
            self._worker_proc = None
