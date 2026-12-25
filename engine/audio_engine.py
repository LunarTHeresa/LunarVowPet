"""Zero-bloat PortAudio mixer for cloned CV voice playback, procedural gothic SFX, and 60Hz RMS lip-sync."""

from __future__ import annotations

import math
import pathlib
import shutil
import subprocess
import threading
import wave
from collections import OrderedDict
from typing import Callable, List, Optional, Tuple

import numpy as np
import sounddevice as sd
import soundfile as sf

SAMPLE_RATE = 44100


def _pick_output_device() -> Optional[int]:
    """Select Windows DirectSound Primary Sound Driver (or Sound Mapper) so playback follows OS output switches."""
    try:
        apis = sd.query_hostapis()
        devs = sd.query_devices()
        for target_api in ("DirectSound",):
            for api in apis:
                if target_api.lower() in str(api.get("name", "")).lower():
                    idx = int(api.get("default_output_device", -1))
                    if 0 <= idx < len(devs) and int(devs[idx].get("max_output_channels", 0)) >= 2:
                        return idx
        for idx, dev in enumerate(devs):
            name = str(dev.get("name", ""))
            if int(dev.get("max_output_channels", 0)) >= 2 and (
                "声音映射器" in name or "Sound Mapper" in name
            ):
                return idx
    except Exception:
        pass
    return None


def _find_ffmpeg() -> str:
    return shutil.which("ffmpeg") or "ffmpeg"


def _resample_mono(data: np.ndarray, src_sr: int, dst_sr: int = SAMPLE_RATE) -> np.ndarray:
    if data.ndim > 1:
        data = np.mean(data, axis=1)
    data = np.asarray(data, dtype=np.float32)
    n_in = len(data)
    if src_sr == dst_sr or n_in == 0:
        return data
    n_out_target = max(1, int(round(n_in * dst_sr / float(src_sr))))
    g = math.gcd(dst_sr, src_sr)
    src_step = src_sr // g
    dst_step = dst_sr // g
    pad_l = min(128, n_in)
    min_k = math.ceil((n_in + 2 * pad_l) / src_step)
    best_k = 1
    while best_k < min_k:
        best_k *= 2
    for p5 in (1, 5, 25):
        for p3 in (1, 3, 9, 27):
            base = p3 * p5
            if base >= best_k:
                continue
            cand = base
            while cand < min_k:
                cand *= 2
            if cand < best_k:
                best_k = cand
    n_fft_in = best_k * src_step
    n_fft_out = best_k * dst_step
    buf = np.zeros(n_fft_in, dtype=np.float32)
    buf[pad_l : pad_l + n_in] = data
    spec = np.fft.rfft(buf)
    n_bins_out = n_fft_out // 2 + 1
    out_spec = np.zeros(n_bins_out, dtype=np.complex64)
    keep = min(len(spec), n_bins_out)
    out_spec[:keep] = spec[:keep]
    roll = max(4, keep // 32)
    taper = 0.5 * (1.0 + np.cos(np.linspace(0.0, np.pi, roll, dtype=np.float32)))
    out_spec[keep - roll : keep] *= taper
    y_full = np.fft.irfft(out_spec, n=n_fft_out) * (n_fft_out / float(n_fft_in))
    start_out = int(round(pad_l * dst_sr / float(src_sr)))
    out = y_full[start_out : start_out + n_out_target]
    return np.nan_to_num(out, nan=0.0, posinf=0.0, neginf=0.0).astype(np.float32)


def load_audio_mono(path: pathlib.Path) -> tuple[np.ndarray, float]:
    """Load WAV/OGG/MP3 into 44.1kHz mono float32 PCM buffer and return (samples, duration_sec)."""
    ext = path.suffix.lower()
    if ext in (".wav", ".flac", ".ogg"):
        raw, sr = sf.read(str(path), dtype="float32")
        samples = _resample_mono(raw, int(sr), SAMPLE_RATE)
        return samples, len(samples) / SAMPLE_RATE

    # Decode MP3/M4A via ffmpeg stdout PCM pipe without temp files
    proc = subprocess.run(
        [
            _find_ffmpeg(),
            "-v",
            "error",
            "-i",
            str(path),
            "-f",
            "f32le",
            "-ac",
            "1",
            "-ar",
            str(SAMPLE_RATE),
            "pipe:1",
        ],
        capture_output=True,
        check=True,
    )
    samples = np.frombuffer(proc.stdout, dtype=np.float32).copy()
    return samples, len(samples) / SAMPLE_RATE


class AudioEngine:
    """Thread-safe native audio mixer with live RMS & 5-band visualizer feedback."""

    def __init__(self, on_voice_finished: Optional[Callable[[], None]] = None) -> None:
        self._lock = threading.Lock()
        self._stream_lock = threading.Lock()
        self._timer_lock = threading.Lock()
        self._on_voice_finished = on_voice_finished
        self._volume = 0.85
        self._muted = False

        self._voice_buf: Optional[np.ndarray] = None
        self._voice_pos = 0
        self._fadeout_buf: Optional[np.ndarray] = None
        self._fadeout_pos = 0
        self._play_seq = 0
        self._voice_cache: "OrderedDict[str, Tuple[np.ndarray, float]]" = OrderedDict()
        self._voice_cache_max = 10
        self._sfx_layers: List[tuple[np.ndarray, int]] = []
        self._idle_blocks = 0
        self._stream_needs_reopen = False
        self._suspend_timer: Optional[threading.Timer] = None

        self._rms = 0.0
        self._bands = [0.05] * 5
        self._stream: Optional[sd.OutputStream] = None
        self._available = False
        self._init_stream()

    def _close_stream_unlocked(self) -> None:
        if self._stream is not None:
            try:
                self._stream.stop()
                self._stream.close()
            except Exception:
                pass
            self._stream = None

    def _ensure_stream_active(self) -> bool:
        """Open (or transparently recover) the PortAudio output stream routed to Windows' live output."""
        with self._stream_lock:
            if self._stream is not None and not self._stream_needs_reopen:
                try:
                    if self._stream.active:
                        return True
                except Exception:
                    pass
            self._close_stream_unlocked()
            self._stream_needs_reopen = False
            for attempt in range(2):
                if attempt == 1:
                    try:
                        sd._terminate()
                        sd._initialize()
                    except Exception:
                        pass
                candidates = [_pick_output_device(), None]
                seen: set[Optional[int]] = set()
                for dev in candidates:
                    if dev in seen:
                        continue
                    seen.add(dev)
                    try:
                        st = sd.OutputStream(
                            device=dev,
                            samplerate=SAMPLE_RATE,
                            channels=2,
                            dtype="float32",
                            blocksize=1024,
                            callback=self._callback,
                        )
                        st.start()
                        self._stream = st
                        self._available = True
                        return True
                    except Exception:
                        pass
            self._available = False
            return False

    def _cancel_suspend_timer(self) -> None:
        with self._timer_lock:
            if self._suspend_timer is not None:
                self._suspend_timer.cancel()
                self._suspend_timer = None

    def _schedule_idle_suspend(self, delay_sec: float = 4.0) -> None:
        with self._timer_lock:
            if self._suspend_timer is not None:
                self._suspend_timer.cancel()
            t = threading.Timer(delay_sec, self._suspend_if_idle)
            t.daemon = True
            t.start()
            self._suspend_timer = t

    def _suspend_if_idle(self) -> None:
        with self._stream_lock:
            with self._lock:
                idle = (
                    self._voice_buf is None
                    and self._fadeout_buf is None
                    and not self._sfx_layers
                )
            if not idle:
                return
            self._close_stream_unlocked()

    def _init_stream(self) -> None:
        if self._ensure_stream_active():
            self._schedule_idle_suspend(2.5)

    def set_volume(self, volume: float) -> None:
        self._volume = max(0.0, min(1.0, float(volume)))

    def set_muted(self, muted: bool) -> None:
        self._muted = bool(muted)

    @property
    def rms_level(self) -> float:
        return self._rms

    @property
    def eq_bands(self) -> List[float]:
        return list(self._bands)

    @property
    def is_speaking(self) -> bool:
        with self._lock:
            return self._voice_buf is not None

    def _load_cached_voice(self, path: pathlib.Path) -> Tuple[np.ndarray, float]:
        key = str(path)
        with self._lock:
            cached = self._voice_cache.get(key)
            if cached is not None:
                self._voice_cache.move_to_end(key)
                return cached
        samples, duration = load_audio_mono(path)
        fade_len = min(len(samples) // 4, int(SAMPLE_RATE * 0.004))
        if fade_len > 1:
            ramp = np.linspace(0.0, 1.0, fade_len, dtype=np.float32)
            samples[:fade_len] *= ramp
            samples[-fade_len:] *= ramp[::-1]
        tail_pad = np.zeros(int(SAMPLE_RATE * 0.025), dtype=np.float32)
        samples = np.concatenate([samples, tail_pad]).astype(np.float32)
        entry = (samples, duration)
        with self._lock:
            self._voice_cache[key] = entry
            self._voice_cache.move_to_end(key)
            while len(self._voice_cache) > self._voice_cache_max:
                self._voice_cache.popitem(last=False)
        return entry

    def _capture_fadeout_locked(self) -> None:
        """Capture an 8ms decaying tail from the currently playing voice to avoid interruption clicks."""
        if self._voice_buf is None:
            return
        n = min(int(SAMPLE_RATE * 0.008), len(self._voice_buf) - self._voice_pos)
        if n > 1:
            tail = self._voice_buf[self._voice_pos : self._voice_pos + n].copy()
            tail *= np.linspace(1.0, 0.0, n, dtype=np.float32)
            self._fadeout_buf = tail
            self._fadeout_pos = 0

    def play_voice_file(self, path: pathlib.Path) -> float:
        """Load and play a voice file synchronously using LRU cache, replacing current voice smoothly."""
        samples, duration = self._load_cached_voice(path)
        self._cancel_suspend_timer()
        if not self._ensure_stream_active():
            return duration
        with self._lock:
            self._play_seq += 1
            self._capture_fadeout_locked()
            self._voice_buf = samples
            self._voice_pos = 0
            self._idle_blocks = 0
        return duration

    def play_voice_file_async(self, path: pathlib.Path) -> None:
        """Zero-stutter playback: starts immediately if cached, else decodes off the UI thread."""
        key = str(path)
        self._cancel_suspend_timer()
        with self._lock:
            self._play_seq += 1
            seq = self._play_seq
            cached = self._voice_cache.get(key)
        if cached is not None:
            if not self._ensure_stream_active():
                return
            with self._lock:
                if seq == self._play_seq:
                    self._voice_cache.move_to_end(key)
                    self._capture_fadeout_locked()
                    self._voice_buf = cached[0]
                    self._voice_pos = 0
                    self._idle_blocks = 0
            return

        def _decode_worker() -> None:
            try:
                samples, _dur = self._load_cached_voice(path)
            except Exception:
                return
            if not self._ensure_stream_active():
                return
            with self._lock:
                if seq == self._play_seq:
                    self._capture_fadeout_locked()
                    self._voice_buf = samples
                    self._voice_pos = 0
                    self._idle_blocks = 0

        threading.Thread(target=_decode_worker, daemon=True).start()

    def stop_voice(self) -> None:
        with self._lock:
            self._play_seq += 1
            self._capture_fadeout_locked()
            self._voice_buf = None
            self._voice_pos = 0
            self._rms = 0.0
            self._bands = [0.05] * 5

    def play_chime(self) -> None:
        """Crystalline gothic bell arpeggio for headpats and bond level-ups."""
        t = np.linspace(0.0, 0.55, int(SAMPLE_RATE * 0.55), endpoint=False, dtype=np.float32)
        notes = [(880.0, 0.0), (1108.73, 0.07), (1318.51, 0.14)]
        sig = np.zeros_like(t)
        for freq, start in notes:
            mask = t >= start
            lt = np.maximum(0.0, t - start)
            env = np.exp(-lt * 8.5) * mask
            sig += (np.sin(2 * np.pi * freq * lt) + 0.35 * np.sin(4 * np.pi * freq * lt)) * env
        self._enqueue_sfx((sig * 0.16).astype(np.float32))

    def play_heartbeat(self) -> None:
        """Warm deep double heartbeat pulse."""
        t = np.linspace(0.0, 0.65, int(SAMPLE_RATE * 0.65), endpoint=False, dtype=np.float32)
        sig = np.zeros_like(t)
        for offset, amp in ((0.0, 0.42), (0.19, 0.28)):
            lt = np.maximum(0.0, t - offset)
            mask = t >= offset
            env = np.exp(-lt * 19.0) * mask
            freq = 68.0 - 24.0 * np.minimum(1.0, lt * 6.0)
            sig += np.sin(2 * np.pi * freq * lt) * env * amp
        self._enqueue_sfx(sig.astype(np.float32))

    def play_chainsaw(self) -> None:
        """Procedural revving gothic chainsaw + crimson lightning crackle."""
        dur = 1.15
        t = np.linspace(0.0, dur, int(SAMPLE_RATE * dur), endpoint=False, dtype=np.float32)
        # Clamp sin >= 0 before fractional exponent so end-of-sweep never yields NaN
        freq = 58.0 + 72.0 * (np.maximum(0.0, np.sin(np.pi * np.minimum(1.0, t / 0.72))) ** 1.4)
        phase = np.cumsum(freq / SAMPLE_RATE) * 2.0 * np.pi
        saw = (2.0 * ((phase / (2.0 * np.pi)) % 1.0) - 1.0)
        distorted = np.tanh(saw * 2.8)
        rng = np.random.default_rng(42)
        crackle = rng.normal(0.0, 0.18, len(t)).astype(np.float32) * (np.exp(-t * 3.5))
        env = np.minimum(1.0, t * 18.0) * np.exp(-np.maximum(0.0, t - 0.55) * 4.2)
        sig = np.nan_to_num((distorted * 0.22 + crackle) * env, nan=0.0).astype(np.float32)
        self._enqueue_sfx(sig)

    def play_swoosh(self) -> None:
        """Soft velvet radial menu open/close chime."""
        t = np.linspace(0.0, 0.16, int(SAMPLE_RATE * 0.16), endpoint=False, dtype=np.float32)
        env = np.sin(np.pi * (t / 0.16)) ** 1.2
        sig = np.sin(2 * np.pi * (380.0 + 240.0 * (t / 0.16)) * t) * env * 0.09
        self._enqueue_sfx(sig.astype(np.float32))

    def _enqueue_sfx(self, samples: np.ndarray) -> None:
        if self._muted:
            return
        self._cancel_suspend_timer()
        if not self._ensure_stream_active():
            return
        with self._lock:
            self._sfx_layers.append((samples, 0))
            self._idle_blocks = 0

    def _callback(self, outdata: np.ndarray, frames: int, time_info: object, status: object) -> None:
        mix = np.zeros(frames, dtype=np.float32)
        voice_chunk = np.zeros(frames, dtype=np.float32)
        finished_now = False
        trigger_suspend = False

        with self._lock:
            if self._voice_buf is not None:
                rem = len(self._voice_buf) - self._voice_pos
                take = min(frames, rem)
                if take > 0:
                    voice_chunk[:take] = self._voice_buf[self._voice_pos : self._voice_pos + take]
                    self._voice_pos += take
                    mix[:take] += voice_chunk[:take]
                if self._voice_pos >= len(self._voice_buf):
                    self._voice_buf = None
                    self._voice_pos = 0
                    finished_now = True

            if self._fadeout_buf is not None:
                rem_f = len(self._fadeout_buf) - self._fadeout_pos
                take_f = min(frames, rem_f)
                if take_f > 0:
                    mix[:take_f] += self._fadeout_buf[self._fadeout_pos : self._fadeout_pos + take_f]
                    self._fadeout_pos += take_f
                if self._fadeout_pos >= len(self._fadeout_buf):
                    self._fadeout_buf = None
                    self._fadeout_pos = 0

            next_layers: List[tuple[np.ndarray, int]] = []
            for buf, pos in self._sfx_layers:
                rem = len(buf) - pos
                take = min(frames, rem)
                if take > 0:
                    mix[:take] += buf[pos : pos + take]
                    pos += take
                if pos < len(buf):
                    next_layers.append((buf, pos))
            self._sfx_layers = next_layers

            if self._voice_buf is None and self._fadeout_buf is None and not self._sfx_layers:
                self._idle_blocks += 1
                if self._idle_blocks == 1:
                    trigger_suspend = True
            else:
                self._idle_blocks = 0

        if self._muted:
            mix.fill(0.0)
            rms = 0.0
        else:
            mix *= self._volume
            np.clip(mix, -0.98, 0.98, out=mix)
            rms = float(np.sqrt(np.mean(voice_chunk * voice_chunk))) * 3.4
            rms = min(1.0, max(0.0, rms))

        # Smooth RMS & 5-band visualizer response
        self._rms = self._rms * 0.58 + rms * 0.42
        if np.any(voice_chunk):
            spec = np.abs(np.fft.rfft(voice_chunk))
            bins = np.array_split(spec[2:80], 5)
            new_bands = [min(1.0, float(np.log1p(float(np.mean(b)) * 1.8) * 0.48)) for b in bins]
            self._bands = [old * 0.45 + nb * 0.55 for old, nb in zip(self._bands, new_bands)]
        else:
            self._bands = [max(0.05, b * 0.72) for b in self._bands]

        outdata[:, 0] = mix
        outdata[:, 1] = mix

        if finished_now and self._on_voice_finished:
            threading.Thread(target=self._on_voice_finished, daemon=True).start()
        if trigger_suspend:
            self._schedule_idle_suspend(4.0)

    def close(self) -> None:
        self._cancel_suspend_timer()
        with self._stream_lock:
            self._close_stream_unlocked()
