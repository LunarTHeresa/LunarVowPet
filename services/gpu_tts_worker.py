"""On-demand GPU Qwen3-TTS microservice (runs ONLY if user explicitly activates GPU live cloning)."""

from __future__ import annotations

import argparse
import json
import pathlib
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict

import librosa
import numpy as np
import soundfile as sf
import torch
from qwen_tts import Qwen3TTSModel

ROOT = pathlib.Path(__file__).resolve().parent.parent
REF_CLEAN_WAV = ROOT / "assets" / "voice" / "ref_lunar_vow_clean.wav"
REF_WAV = ROOT / "assets" / "voice" / "ref_lunar_vow.wav"
REF_TEXT = "我很喜欢这件衣服，它承载着我们珍贵的回忆。"


class GPUEngine:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.status = "unloaded"
        self.model_id = ""
        self.model: Qwen3TTSModel | None = None
        self.prompt: Any = None
        self.last_used = time.time()
        self.error = ""

    def ensure_loaded(self) -> None:
        with self._lock:
            self.last_used = time.time()
            if self.model is not None and self.prompt is not None:
                self.status = "ready"
                return
            self.status = "loading"
            self.error = ""
            if not torch.cuda.is_available():
                raise RuntimeError("CUDA not available")
            if not REF_WAV.exists():
                raise FileNotFoundError(f"Missing reference audio: {REF_WAV}")

            ms_snap = (
                pathlib.Path.home()
                / ".cache"
                / "modelscope"
                / "models"
                / "Qwen--Qwen3-TTS-12Hz-1.7B-Base"
                / "snapshots"
                / "master"
            )
            candidates: list[str] = []
            if ms_snap.exists():
                candidates.append(str(ms_snap))
            else:
                try:
                    from modelscope import snapshot_download as ms_download

                    candidates.append(str(ms_download("Qwen/Qwen3-TTS-12Hz-1.7B-Base")))
                except Exception:
                    pass
            candidates.extend(["Qwen/Qwen3-TTS-12Hz-1.7B-Base", "Qwen/Qwen3-TTS-12Hz-0.6B-Base"])

            for mid in candidates:
                try:
                    self.model = Qwen3TTSModel.from_pretrained(mid, device_map="cuda:0", dtype=torch.bfloat16)
                    self.model_id = mid
                    break
                except torch.cuda.OutOfMemoryError:
                    torch.cuda.empty_cache()
                except Exception:
                    continue
            if self.model is None:
                raise RuntimeError("Unable to load Qwen3-TTS model on CUDA")

            ref_path = REF_CLEAN_WAV if REF_CLEAN_WAV.exists() else REF_WAV
            self.prompt = self.model.create_voice_clone_prompt(
                ref_audio=str(ref_path),
                ref_text=REF_TEXT,
                x_vector_only_mode=False,
            )
            self.status = "ready"

    def synthesize(self, text: str, out_path: pathlib.Path) -> Dict[str, Any]:
        self.ensure_loaded()
        assert self.model is not None and self.prompt is not None
        t0 = time.time()
        max_tokens = max(95, min(250, int(len(text) * 6.0 + 45)))
        with self._lock:
            self.last_used = time.time()
            wavs, sr = self.model.generate_voice_clone(
                text=text,
                language="Chinese",
                voice_clone_prompt=self.prompt,
                non_streaming_mode=True,
                do_sample=True,
                top_k=40,
                top_p=0.88,
                temperature=0.68,
                repetition_penalty=1.08,
                subtalker_dosample=True,
                subtalker_top_k=40,
                subtalker_top_p=0.88,
                subtalker_temperature=0.68,
                max_new_tokens=max_tokens,
            )
        w = np.nan_to_num(wavs[0].astype(np.float32), nan=0.0, posinf=0.0, neginf=0.0)
        w = w - float(np.mean(w))
        _, idx = librosa.effects.trim(w, top_db=50, frame_length=1024, hop_length=256)
        start = max(0, int(idx[0]) - int(sr * 0.025))
        end = min(len(w), int(idx[1]) + int(sr * 0.120))
        trimmed = w[start:end].copy()
        trailing = max(0, end - int(idx[1]))
        if len(trimmed) < int(sr * 0.35):
            trimmed = w.copy()
            trailing = max(0, len(w) - int(idx[1]))
        min_tail = int(sr * 0.070)
        if trailing < min_tail:
            trimmed = np.concatenate([trimmed, np.zeros(min_tail - trailing, dtype=np.float32)])
        fi = min(int(sr * 0.008), len(trimmed) // 10)
        fo = min(int(sr * 0.035), len(trimmed) // 8)
        if fi > 1:
            trimmed[:fi] *= 0.5 * (1.0 - np.cos(np.linspace(0.0, np.pi, fi, dtype=np.float32)))
        if fo > 1:
            trimmed[-fo:] *= 0.5 * (1.0 + np.cos(np.linspace(0.0, np.pi, fo, dtype=np.float32)))

        win = max(1, int(sr * 0.02))
        n = (len(trimmed) // win) * win
        if n >= win:
            frm = np.sqrt(np.mean(trimmed[:n].reshape(-1, win) ** 2, axis=1))
            p90 = float(np.percentile(frm, 90))
            act = frm[frm > max(0.010, 0.18 * p90)]
            if len(act) > 0:
                speech_rms = float(np.sqrt(np.mean(act ** 2)))
                trimmed = trimmed * min(6.0, 0.168 / max(speech_rms, 1e-4))
        abs_t = np.abs(trimmed)
        over = abs_t > 0.80
        if np.any(over):
            trimmed[over] = np.sign(trimmed[over]) * (0.80 + 0.09 * np.tanh((abs_t[over] - 0.80) / 0.09))
        trimmed = trimmed.astype(np.float32)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        sf.write(str(out_path), trimmed, sr)
        return {
            "ok": True,
            "duration": round(len(trimmed) / sr, 2),
            "elapsed": round(time.time() - t0, 2),
            "path": str(out_path),
            "model": self.model_id,
        }

    def unload(self) -> None:
        with self._lock:
            self.prompt = None
            self.model = None
            self.status = "unloaded"
            if torch.cuda.is_available():
                torch.cuda.empty_cache()


ENGINE = GPUEngine()


def _idle_watchdog(timeout_sec: int = 180) -> None:
    while True:
        time.sleep(15)
        if ENGINE.status == "ready" and (time.time() - ENGINE.last_used) > timeout_sec:
            ENGINE.unload()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args: Any) -> None:
        return

    def _send_json(self, code: int, payload: Dict[str, Any]) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        if self.path == "/health":
            self._send_json(
                200,
                {
                    "status": ENGINE.status,
                    "model": ENGINE.model_id,
                    "device": "cuda:0" if torch.cuda.is_available() else "cpu",
                    "error": ENGINE.error,
                },
            )
            return
        self._send_json(404, {"error": "not_found"})

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length) if length > 0 else b"{}"
        try:
            body = json.loads(raw.decode("utf-8"))
        except Exception:
            self._send_json(400, {"ok": False, "error": "invalid_json"})
            return

        if self.path == "/synthesize":
            text = str(body.get("text", "")).strip()
            out_path = pathlib.Path(str(body.get("out_path", ""))).resolve()
            if not text or not out_path:
                self._send_json(400, {"ok": False, "error": "missing_params"})
                return
            try:
                self._send_json(200, ENGINE.synthesize(text, out_path))
            except Exception as exc:
                ENGINE.error = str(exc)
                self._send_json(500, {"ok": False, "error": str(exc)})
            return

        if self.path == "/unload":
            ENGINE.unload()
            self._send_json(200, {"ok": True, "status": ENGINE.status})
            return

        self._send_json(404, {"error": "not_found"})


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=19377)
    args = parser.parse_args()
    threading.Thread(target=_idle_watchdog, daemon=True).start()
    server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
