"""Zero-bloat PortAudio mixer for cloned CV voice playback, procedural gothic SFX, and 60Hz RMS lip-sync."""

from __future__ import annotations

import array
import math
import pathlib
import random
import shutil
import subprocess
import sys
import threading
import wave
from collections import OrderedDict
from typing import Any, Callable, Dict, List, Optional, Tuple

import sounddevice as sd

SAMPLE_RATE = 44100
_GOERTZEL_FREQS = (220.0, 480.0, 950.0, 1850.0, 3400.0)
_GOERTZEL_EFF_SR = SAMPLE_RATE / 4.0
_GOERTZEL_COEFFS = tuple(2.0 * math.cos(2.0 * math.pi * f / _GOERTZEL_EFF_SR) for f in _GOERTZEL_FREQS)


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


def _resample_mono(data: Any, src_sr: int, dst_sr: int = SAMPLE_RATE) -> array.array:
    """Resample mono/multi-channel PCM sequence cleanly to dst_sr float32 array without numpy/MKL."""
    if isinstance(data, array.array) and data.typecode == "f":
        mono = data
    else:
        if getattr(data, "ndim", 1) > 1:
            seq = data.mean(axis=1).tolist()
        elif hasattr(data, "tolist"):
            seq = data.tolist()
        else:
            seq = data
        mono = array.array("f", (float(x) if math.isfinite(x) else 0.0 for x in seq))

    n_in = len(mono)
    if src_sr == dst_sr or n_in == 0:
        return array.array("f", mono)
    n_out = max(1, int(round(n_in * dst_sr / float(src_sr))))
    if n_in == 1:
        return array.array("f", [mono[0]]) * n_out

    src = array.array("f", mono)
    src.append(src[-1])
    src.append(src[-1])
    ratio = (n_in - 1) / float(max(1, n_out - 1))
    out = array.array("f", [0.0]) * n_out
    _int = int
    for i in range(n_out):
        pos = i * ratio
        idx = _int(pos)
        v0 = src[idx]
        out[i] = v0 + (src[idx + 1] - v0) * (pos - idx)
    return out


def _decode_wav_mono(path: pathlib.Path) -> Tuple[array.array, int]:
    """Decode uncompressed PCM WAV via Python stdlib wave without loading soundfile or numpy."""
    with wave.open(str(path), "rb") as wf:
        ch = max(1, wf.getnchannels())
        sw = wf.getsampwidth()
        sr = max(1, wf.getframerate())
        raw = wf.readframes(wf.getnframes())

    if sw == 2:
        pcm_h = array.array("h")
        pcm_h.frombytes(raw)
        if sys.byteorder != "little":
            pcm_h.byteswap()
        scale = 1.0 / 32768.0
        if ch == 1:
            mono = array.array("f", (s * scale for s in pcm_h))
        else:
            n_frames = len(pcm_h) // ch
            inv_ch = scale / ch
            mono = array.array("f", [0.0]) * n_frames
            for i in range(n_frames):
                base = i * ch
                total = 0
                for c in range(ch):
                    total += pcm_h[base + c]
                mono[i] = total * inv_ch
        return mono, sr

    if sw == 1:
        scale = 1.0 / 128.0
        if ch == 1:
            mono = array.array("f", ((b - 128) * scale for b in raw))
        else:
            n_frames = len(raw) // ch
            inv_ch = scale / ch
            mono = array.array("f", [0.0]) * n_frames
            for i in range(n_frames):
                base = i * ch
                total = 0
                for c in range(ch):
                    total += raw[base + c] - 128
                mono[i] = total * inv_ch
        return mono, sr

    if sw == 4:
        pcm_i = array.array("i")
        pcm_i.frombytes(raw)
        if sys.byteorder != "little":
            pcm_i.byteswap()
        scale = 1.0 / 2147483648.0
        if ch == 1:
            mono = array.array("f", (s * scale for s in pcm_i))
        else:
            n_frames = len(pcm_i) // ch
            inv_ch = scale / ch
            mono = array.array("f", [0.0]) * n_frames
            for i in range(n_frames):
                base = i * ch
                total = 0
                for c in range(ch):
                    total += pcm_i[base + c]
                mono[i] = total * inv_ch
        return mono, sr

    # 24-bit signed PCM
    step = ch * 3
    n_frames = len(raw) // max(1, step)
    inv_ch = (1.0 / 8388608.0) / ch
    mono = array.array("f", [0.0]) * n_frames
    _from_bytes = int.from_bytes
    for i in range(n_frames):
        base = i * step
        total = 0
        for c in range(ch):
            off = base + c * 3
            total += _from_bytes(raw[off : off + 3], "little", signed=True)
        mono[i] = total * inv_ch
    return mono, sr


def load_audio_mono(path: pathlib.Path) -> tuple[array.array, float]:
    """Load WAV/OGG/MP3 into 44.1kHz mono float32 array and return (samples, duration_sec)."""
    ext = path.suffix.lower()
    if ext == ".wav":
        mono, sr = _decode_wav_mono(path)
        samples = _resample_mono(mono, int(sr), SAMPLE_RATE)
        return samples, len(samples) / SAMPLE_RATE

    # Decode MP3/M4A/OGG/FLAC via ffmpeg stdout PCM pipe without temp files or MKL
    try:
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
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
            creationflags=flags,
        )
        samples = array.array("f")
        samples.frombytes(proc.stdout)
        return samples, len(samples) / SAMPLE_RATE
    except Exception:
        if ext in (".ogg", ".flac"):
            import soundfile as sf

            raw, sr = sf.read(str(path), dtype="float32")
            samples = _resample_mono(raw, int(sr), SAMPLE_RATE)
            return samples, len(samples) / SAMPLE_RATE
        raise


class AudioEngine:
    """Zero-bloat native audio mixer with lazy stream startup, cached SFX, and live RMS feedback."""

    def __init__(self, on_voice_finished: Optional[Callable[[], None]] = None) -> None:
        self._lock = threading.Lock()
        self._stream_lock = threading.Lock()
        self._timer_lock = threading.Lock()
        self._on_voice_finished = on_voice_finished
        self._volume = 0.85
        self._muted = False

        self._voice_buf: Optional[array.array] = None
        self._voice_pos = 0
        self._fadeout_buf: Optional[array.array] = None
        self._fadeout_pos = 0
        self._play_seq = 0
        self._voice_cache: "OrderedDict[str, Tuple[array.array, float]]" = OrderedDict()
        self._voice_cache_max = 10
        self._sfx_cache: Dict[str, array.array] = {}
        self._sfx_layers: List[tuple[array.array, int]] = []
        self._idle_blocks = 0
        self._stream_needs_reopen = False
        self._keep_awake = False
        self._suspend_timer: Optional[threading.Timer] = None

        # Preallocated callback scratch buffers (zero per-block heap churn)
        self._buf_frames = 1024
        self._zero_f = array.array("f", [0.0]) * 1024
        self._zero_stereo = array.array("f", [0.0]) * 2048
        self._mix_buf = array.array("f", [0.0]) * 1024
        self._voice_chunk = array.array("f", [0.0]) * 1024
        self._stereo_out = array.array("f", [0.0]) * 2048

        self._rms = 0.0
        self._bands = [0.05] * 5
        self._stream: Optional[sd.RawOutputStream] = None
        self._available = True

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
                        st = sd.RawOutputStream(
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

    def set_keep_awake(self, active: bool) -> None:
        """Keep WASAPI output stream warm during real-time mini-games to avoid reopen stalls."""
        self._keep_awake = bool(active)
        if self._keep_awake:
            self._cancel_suspend_timer()
            return
        with self._lock:
            idle = (
                self._voice_buf is None
                and self._fadeout_buf is None
                and not self._sfx_layers
            )
        if idle and self._stream is not None:
            self._schedule_idle_suspend(2.0)

    def _schedule_idle_suspend(self, delay_sec: float = 2.0) -> None:
        if self._keep_awake:
            return
        with self._timer_lock:
            if self._suspend_timer is not None:
                self._suspend_timer.cancel()
            t = threading.Timer(delay_sec, self._suspend_if_idle)
            t.daemon = True
            t.start()
            self._suspend_timer = t

    def _suspend_if_idle(self) -> None:
        if self._keep_awake:
            return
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

    def _load_cached_voice(self, path: pathlib.Path) -> Tuple[array.array, float]:
        key = str(path)
        with self._lock:
            cached = self._voice_cache.get(key)
            if cached is not None:
                self._voice_cache.move_to_end(key)
                return cached
        samples, duration = load_audio_mono(path)
        n_samp = len(samples)
        fade_len = min(n_samp // 4, int(SAMPLE_RATE * 0.004))
        if fade_len > 1:
            inv_fade = 1.0 / (fade_len - 1)
            for i in range(fade_len):
                gain = i * inv_fade
                samples[i] *= gain
                samples[n_samp - 1 - i] *= gain
        tail_pad = int(SAMPLE_RATE * 0.025)
        if tail_pad > 0:
            samples.extend([0.0] * tail_pad)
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
            tail = array.array("f", self._voice_buf[self._voice_pos : self._voice_pos + n])
            inv = 1.0 / (n - 1)
            for i in range(n):
                tail[i] *= 1.0 - i * inv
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
        sig = self._sfx_cache.get("chime")
        if sig is None:
            n = int(SAMPLE_RATE * 0.55)
            sig = array.array("f", [0.0]) * n
            notes = ((880.0, 0.0), (1108.73, 0.07), (1318.51, 0.14))
            tau = 2.0 * math.pi
            for i in range(n):
                t = i / float(SAMPLE_RATE)
                val = 0.0
                for freq, start in notes:
                    if t >= start:
                        lt = t - start
                        env = math.exp(-lt * 8.5)
                        w = tau * freq * lt
                        val += (math.sin(w) + 0.35 * math.sin(2.0 * w)) * env
                sig[i] = val * 0.16
            self._sfx_cache["chime"] = sig
        self._enqueue_sfx(sig)

    def play_heartbeat(self) -> None:
        """Warm deep double heartbeat pulse."""
        sig = self._sfx_cache.get("heartbeat")
        if sig is None:
            n = int(SAMPLE_RATE * 0.65)
            sig = array.array("f", [0.0]) * n
            tau = 2.0 * math.pi
            for i in range(n):
                t = i / float(SAMPLE_RATE)
                val = 0.0
                for offset, amp in ((0.0, 0.42), (0.19, 0.28)):
                    if t >= offset:
                        lt = t - offset
                        env = math.exp(-lt * 19.0)
                        freq = 68.0 - 24.0 * min(1.0, lt * 6.0)
                        val += math.sin(tau * freq * lt) * env * amp
                sig[i] = val
            self._sfx_cache["heartbeat"] = sig
        self._enqueue_sfx(sig)

    def play_chainsaw(self) -> None:
        """Procedural revving gothic chainsaw + crimson lightning crackle."""
        sig = self._sfx_cache.get("chainsaw")
        if sig is None:
            dur = 1.15
            n = int(SAMPLE_RATE * dur)
            sig = array.array("f", [0.0]) * n
            rng = random.Random(42)
            tau = 2.0 * math.pi
            phase_cycles = 0.0
            for i in range(n):
                t = i / float(SAMPLE_RATE)
                freq = 58.0 + 72.0 * (max(0.0, math.sin(math.pi * min(1.0, t / 0.72))) ** 1.4)
                phase_cycles += freq / SAMPLE_RATE
                saw = 2.0 * (phase_cycles % 1.0) - 1.0
                distorted = math.tanh(saw * 2.8)
                crackle = rng.gauss(0.0, 0.18) * math.exp(-t * 3.5)
                env = min(1.0, t * 18.0) * math.exp(-max(0.0, t - 0.55) * 4.2)
                val = (distorted * 0.22 + crackle) * env
                sig[i] = val if math.isfinite(val) else 0.0
            self._sfx_cache["chainsaw"] = sig
        self._enqueue_sfx(sig)

    def play_swoosh(self) -> None:
        """Soft velvet radial menu open/close chime."""
        sig = self._sfx_cache.get("swoosh")
        if sig is None:
            n = int(SAMPLE_RATE * 0.16)
            sig = array.array("f", [0.0]) * n
            tau = 2.0 * math.pi
            for i in range(n):
                t = i / float(SAMPLE_RATE)
                u = t / 0.16
                env = math.sin(math.pi * u) ** 1.2
                sig[i] = math.sin(tau * (380.0 + 240.0 * u) * t) * env * 0.09
            self._sfx_cache["swoosh"] = sig
        self._enqueue_sfx(sig)

    def _build_racket_hit(self, smash: bool = False, ultimate: bool = False) -> array.array:
        key = f"racket_{int(bool(smash))}_{int(bool(ultimate))}"
        sig = self._sfx_cache.get(key)
        if sig is None:
            is_heavy = bool(smash or ultimate)
            dur = 0.22 if ultimate else (0.15 if smash else 0.11)
            n = int(SAMPLE_RATE * dur)
            sig = array.array("f", [0.0]) * n
            cork_f = 285.0 if ultimate else (240.0 if smash else 195.0)
            cork_gain = 0.50 if is_heavy else 0.32
            twang_f = 840.0 if ultimate else (780.0 if smash else 640.0)
            twang_decay = 26.0 if is_heavy else 36.0
            twang_gain = 0.30 if is_heavy else 0.20
            rng = random.Random(7) if is_heavy else None
            whip_sigma = 0.14 if ultimate else 0.12
            tau = 2.0 * math.pi
            for i in range(n):
                t = i / float(SAMPLE_RATE)
                cork = math.sin(tau * (cork_f * math.exp(-t * 32.0)) * t) * math.exp(-t * 92.0) * cork_gain
                twang = (
                    (math.sin(tau * twang_f * t) * 0.58 + math.sin(tau * (twang_f * 2.04) * t) * 0.28)
                    * math.exp(-t * twang_decay)
                    * twang_gain
                )
                whip = (rng.gauss(0.0, whip_sigma) * math.exp(-t * 46.0)) if rng is not None else 0.0
                chord = (
                    (math.sin(tau * 1046.5 * t) * 0.55 + math.sin(tau * 1568.0 * t) * 0.45) * math.exp(-t * 19.0) * 0.22
                    if ultimate
                    else 0.0
                )
                val = cork + twang + whip + chord
                sig[i] = val if math.isfinite(val) else 0.0
            self._sfx_cache[key] = sig
        return sig

    def _build_net_thud(self) -> array.array:
        sig = self._sfx_cache.get("net_thud")
        if sig is None:
            dur = 0.095
            n = int(SAMPLE_RATE * dur)
            sig = array.array("f", [0.0]) * n
            rng = random.Random(13)
            tau = 2.0 * math.pi
            phase = 0.0
            for i in range(n):
                t = i / float(SAMPLE_RATE)
                sweep_f = 150.0 - 68.0 * min(1.0, t / dur)
                phase += tau * sweep_f / SAMPLE_RATE
                body = math.sin(phase) * math.exp(-t * 36.0) * 0.34
                cord = rng.gauss(0.0, 0.10) * math.exp(-t * 58.0)
                val = body + cord
                sig[i] = val if math.isfinite(val) else 0.0
            self._sfx_cache["net_thud"] = sig
        return sig

    def _build_charge_ready(self) -> array.array:
        sig = self._sfx_cache.get("charge_ready")
        if sig is None:
            dur = 0.14
            n = int(SAMPLE_RATE * dur)
            sig = array.array("f", [0.0]) * n
            tau = 2.0 * math.pi
            for i in range(n):
                t = i / float(SAMPLE_RATE)
                env = min(1.0, t * 48.0) * math.exp(-t * 18.0)
                n1 = math.sin(tau * 880.0 * t) * env if t < 0.065 else 0.0
                if t >= 0.045:
                    lt = t - 0.045
                    n2 = math.sin(tau * 1318.51 * lt) * math.exp(-lt * 20.0)
                else:
                    n2 = 0.0
                val = (n1 + n2) * 0.14
                sig[i] = val if math.isfinite(val) else 0.0
            self._sfx_cache["charge_ready"] = sig
        return sig

    def prewarm_badminton_sfx(self) -> None:
        """Pre-synthesize all badminton SFX buffers & wake output stream before rally starts."""
        self._build_racket_hit(smash=False, ultimate=False)
        self._build_racket_hit(smash=True, ultimate=False)
        self._build_racket_hit(smash=True, ultimate=True)
        self._build_net_thud()
        self._build_charge_ready()
        if not self._muted:
            self._cancel_suspend_timer()
            self._ensure_stream_active()

    def play_racket_hit(self, smash: bool = False, ultimate: bool = False) -> None:
        """Procedural crisp badminton racket cork pop + string bed twang (with optional gold ultimate chord)."""
        self._enqueue_sfx(self._build_racket_hit(smash=smash, ultimate=ultimate))

    def play_net_thud(self) -> None:
        """Brief damped cord thump when shuttlecock clips or faults on the center net."""
        self._enqueue_sfx(self._build_net_thud())

    def play_charge_ready(self) -> None:
        """Brief rising bright crystal twin-tone signaling 100% full power charge."""
        self._enqueue_sfx(self._build_charge_ready())

    def _enqueue_sfx(self, samples: array.array) -> None:
        if self._muted:
            return
        self._cancel_suspend_timer()
        if not self._ensure_stream_active():
            return
        with self._lock:
            self._sfx_layers.append((samples, 0))
            self._idle_blocks = 0

    def _ensure_scratch(self, frames: int) -> None:
        if frames != self._buf_frames:
            self._buf_frames = frames
            self._zero_f = array.array("f", [0.0]) * frames
            self._zero_stereo = array.array("f", [0.0]) * (frames * 2)
            self._mix_buf = array.array("f", [0.0]) * frames
            self._voice_chunk = array.array("f", [0.0]) * frames
            self._stereo_out = array.array("f", [0.0]) * (frames * 2)

    def _callback(self, outdata: Any, frames: int, time_info: object, status: object) -> None:
        self._ensure_scratch(frames)
        mix = self._mix_buf
        voice_chunk = self._voice_chunk
        stereo = self._stereo_out
        mix[:] = self._zero_f
        voice_active = False
        finished_now = False
        trigger_suspend = False

        with self._lock:
            vbuf = self._voice_buf
            if vbuf is not None:
                rem = len(vbuf) - self._voice_pos
                take = frames if frames < rem else rem
                if take > 0:
                    voice_active = True
                    vpos = self._voice_pos
                    for i in range(take):
                        v = vbuf[vpos + i]
                        voice_chunk[i] = v
                        mix[i] += v
                    if take < frames:
                        for i in range(take, frames):
                            voice_chunk[i] = 0.0
                    self._voice_pos = vpos + take
                if self._voice_pos >= len(vbuf):
                    self._voice_buf = None
                    self._voice_pos = 0
                    finished_now = True

            fbuf = self._fadeout_buf
            if fbuf is not None:
                rem_f = len(fbuf) - self._fadeout_pos
                take_f = frames if frames < rem_f else rem_f
                fpos = self._fadeout_pos
                for i in range(take_f):
                    mix[i] += fbuf[fpos + i]
                self._fadeout_pos = fpos + take_f
                if self._fadeout_pos >= len(fbuf):
                    self._fadeout_buf = None
                    self._fadeout_pos = 0

            if self._sfx_layers:
                next_layers: List[tuple[array.array, int]] = []
                for buf, pos in self._sfx_layers:
                    rem = len(buf) - pos
                    take = frames if frames < rem else rem
                    for i in range(take):
                        mix[i] += buf[pos + i]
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
            stereo[:] = self._zero_stereo
            rms = 0.0
        else:
            vol = self._volume
            for i in range(frames):
                v = mix[i] * vol
                if v > 0.98:
                    v = 0.98
                elif v < -0.98:
                    v = -0.98
                j = i * 2
                stereo[j] = v
                stereo[j + 1] = v
            if voice_active:
                sq_sum = 0.0
                for i in range(frames):
                    vc = voice_chunk[i]
                    sq_sum += vc * vc
                rms = min(1.0, max(0.0, math.sqrt(sq_sum / frames) * 3.4))
            else:
                rms = 0.0

        self._rms = self._rms * 0.58 + rms * 0.42
        if voice_active:
            inv_m = 4.0 / max(4, frames)
            new_bands: List[float] = []
            for coeff in _GOERTZEL_COEFFS:
                s1 = 0.0
                s2 = 0.0
                for i in range(0, frames, 4):
                    s0 = voice_chunk[i] + coeff * s1 - s2
                    s2 = s1
                    s1 = s0
                pwr = s1 * s1 + s2 * s2 - coeff * s1 * s2
                mag = math.sqrt(pwr if pwr > 0.0 else 0.0) * inv_m
                new_bands.append(min(1.0, math.log1p(mag * 14.0) * 0.48))
            self._bands = [old * 0.45 + nb * 0.55 for old, nb in zip(self._bands, new_bands)]
        else:
            self._bands = [max(0.05, b * 0.72) for b in self._bands]

        outdata[:] = memoryview(stereo).cast("B")[: frames * 8]

        if finished_now and self._on_voice_finished:
            threading.Thread(target=self._on_voice_finished, daemon=True).start()
        if trigger_suspend:
            self._schedule_idle_suspend(2.0)

    def close(self) -> None:
        self._cancel_suspend_timer()
        with self._stream_lock:
            self._close_stream_unlocked()
