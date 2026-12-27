"""Zero-dependency Windows Core Audio WASAPI Loopback music rhythm & 8-band Goertzel analyzer."""

from __future__ import annotations

import array
import ctypes
import math
import threading
import time
import uuid
from ctypes import wintypes as wt
from dataclasses import dataclass
from typing import Callable, Optional, Sequence, Tuple

_BAND_FREQS = (65.0, 130.0, 260.0, 520.0, 1000.0, 2000.0, 4000.0, 7500.0)
_AUDCLNT_SHAREMODE_SHARED = 0
_AUDCLNT_STREAMFLAGS_LOOPBACK = 0x00020000
_AUDCLNT_BUFFERFLAGS_SILENT = 0x2
_CLSCTX_ALL = 23
_COINIT_MULTITHREADED = 0x0


class _GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", wt.DWORD),
        ("Data2", wt.WORD),
        ("Data3", wt.WORD),
        ("Data4", ctypes.c_ubyte * 8),
    ]

    @classmethod
    def from_str(cls, text: str) -> "_GUID":
        u = uuid.UUID(text)
        g = cls()
        ctypes.memmove(ctypes.byref(g), u.bytes_le, 16)
        return g


class _WAVEFORMATEX(ctypes.Structure):
    _fields_ = [
        ("wFormatTag", wt.WORD),
        ("nChannels", wt.WORD),
        ("nSamplesPerSec", wt.DWORD),
        ("nAvgBytesPerSec", wt.DWORD),
        ("nBlockAlign", wt.WORD),
        ("wBitsPerSample", wt.WORD),
        ("cbSize", wt.WORD),
    ]


_CLSID_MMDeviceEnumerator = _GUID.from_str("{BCDE0395-E52F-467C-8E3D-C4579291692E}")
_IID_IMMDeviceEnumerator = _GUID.from_str("{A95664D2-9614-4F35-A746-DE8DB63617E6}")
_IID_IAudioClient = _GUID.from_str("{1CB9AD4C-DBFA-4c32-B178-C2F568A703B2}")
_IID_IAudioCaptureClient = _GUID.from_str("{C8ADBD64-E71E-48a0-A4DE-185C395CD317}")


def _vcall(obj_ptr: ctypes.c_void_p, idx: int, restype: object, *argtypes: object):
    vtbl = ctypes.cast(obj_ptr, ctypes.POINTER(ctypes.c_void_p))[0]
    fn_ptr = ctypes.cast(vtbl, ctypes.POINTER(ctypes.c_void_p))[idx]
    return ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)(fn_ptr)


@dataclass(frozen=True)
class MusicReactSnapshot:
    """Thread-safe snapshot of live desktop music energy, bass, beat pulse & 8 spectrum bands."""

    active: bool = False
    rms: float = 0.0
    bass: float = 0.0
    beat_pulse: float = 0.0
    bands: Tuple[float, ...] = (0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0)


def analyze_pcm_samples(
    samples: Sequence[float],
    sample_rate: int,
    avg_bass: float = 0.0,
    last_beat_ts: float = -10.0,
    now_ts: float = 0.0,
) -> Tuple[float, float, float, Tuple[float, ...], float, float]:
    """Pure-stdlib DSP: compute (rms, bass, beat_pulse, 8_bands, new_avg_bass, new_last_beat_ts)."""
    n_total = len(samples)
    if n_total == 0 or sample_rate <= 0:
        return (0.0, 0.0, 0.0, (0.0,) * 8, avg_bass * 0.90, last_beat_ts)

    stride = max(1, n_total // 256)
    sub = [samples[i] for i in range(0, n_total, stride)][:256]
    m = len(sub)
    if m == 0:
        return (0.0, 0.0, 0.0, (0.0,) * 8, avg_bass * 0.90, last_beat_ts)

    sq_sum = 0.0
    for x in sub:
        sq_sum += x * x
    rms = min(1.0, math.sqrt(sq_sum / m) * 2.8)
    if rms < 0.012:
        return (0.0, 0.0, 0.0, (0.0,) * 8, avg_bass * 0.90, last_beat_ts)

    eff_sr = float(sample_rate) / float(stride)
    inv_m = 2.0 / float(m)
    nyquist = eff_sr * 0.49
    bands = []
    for freq in _BAND_FREQS:
        if freq >= nyquist:
            bands.append(0.0)
            continue
        coeff = 2.0 * math.cos(2.0 * math.pi * freq / eff_sr)
        s1 = 0.0
        s2 = 0.0
        for x in sub:
            s0 = x + coeff * s1 - s2
            s2 = s1
            s1 = s0
        pwr = s1 * s1 + s2 * s2 - coeff * s1 * s2
        mag = math.sqrt(pwr if pwr > 0.0 else 0.0) * inv_m
        bands.append(min(1.0, math.log1p(mag * 12.0) * 0.56))

    bass = (bands[0] * 0.58 + bands[1] * 0.42)
    beat_pulse = 0.0
    new_last_beat = last_beat_ts
    if bass > max(0.11, avg_bass * 1.38 + 0.045) and (now_ts - last_beat_ts) >= 0.22:
        beat_pulse = min(1.0, 0.65 + (bass - avg_bass) * 1.6)
        new_last_beat = now_ts
    new_avg_bass = avg_bass * 0.88 + bass * 0.12
    return (rms, bass, beat_pulse, tuple(bands), new_avg_bass, new_last_beat)


class AudioReactService:
    """Background WASAPI Loopback listener driving real-time music beat dancing & spectrum bars."""

    def __init__(
        self,
        is_suppressed: Optional[Callable[[], bool]] = None,
    ) -> None:
        self._is_suppressed = is_suppressed
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._enabled = False

        self._rms = 0.0
        self._bass = 0.0
        self._beat_pulse = 0.0
        self._bands: Tuple[float, ...] = (0.0,) * 8
        self._active = False

        self._avg_bass = 0.0
        self._last_beat_ts = -10.0
        self._last_loud_ts = -10.0
        self._suppressed_until = 0.0

    @property
    def enabled(self) -> bool:
        return self._enabled

    def set_enabled(self, enabled: bool) -> None:
        target = bool(enabled)
        if target == self._enabled:
            return
        self._enabled = target
        if target:
            self.start()
        else:
            self.stop()

    def start(self) -> None:
        self._enabled = True
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._run_loop, name="LunarVowWASAPI", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread is not None:
            self._thread.join(timeout=1.2)
            self._thread = None
        with self._lock:
            self._active = False
            self._rms = 0.0
            self._bass = 0.0
            self._beat_pulse = 0.0
            self._bands = (0.0,) * 8

    def snapshot(self) -> MusicReactSnapshot:
        with self._lock:
            return MusicReactSnapshot(
                active=self._active,
                rms=self._rms,
                bass=self._bass,
                beat_pulse=self._beat_pulse,
                bands=self._bands,
            )

    def _decay_silent(self) -> None:
        if not self._active and self._rms == 0.0 and self._beat_pulse == 0.0:
            return
        with self._lock:
            self._rms *= 0.78
            self._bass *= 0.78
            self._beat_pulse *= 0.65
            self._bands = tuple(b * 0.76 for b in self._bands)
            if self._rms < 0.025 and max(self._bands) < 0.04:
                self._active = False
                self._rms = 0.0
                self._bass = 0.0
                self._beat_pulse = 0.0
                self._bands = (0.0,) * 8

    def _run_loop(self) -> None:
        ole32 = ctypes.windll.ole32
        co_hr = ole32.CoInitializeEx(None, _COINIT_MULTITHREADED)
        co_inited = co_hr in (0, 1)
        try:
            while not self._stop_event.is_set():
                if not self._capture_session(ole32):
                    self._decay_silent()
                    self._stop_event.wait(1.5)
        finally:
            if co_inited:
                try:
                    ole32.CoUninitialize()
                except Exception:
                    pass

    def _capture_session(self, ole32) -> bool:
        enum_ptr = ctypes.c_void_p()
        dev_ptr = ctypes.c_void_p()
        ac_ptr = ctypes.c_void_p()
        cap_ptr = ctypes.c_void_p()
        wf_ptr = ctypes.POINTER(_WAVEFORMATEX)()
        started = False

        try:
            hr = ole32.CoCreateInstance(
                ctypes.byref(_CLSID_MMDeviceEnumerator),
                None,
                _CLSCTX_ALL,
                ctypes.byref(_IID_IMMDeviceEnumerator),
                ctypes.byref(enum_ptr),
            )
            if hr != 0 or not enum_ptr.value:
                return False

            hr = _vcall(enum_ptr, 4, ctypes.HRESULT, ctypes.c_int, ctypes.c_int, ctypes.POINTER(ctypes.c_void_p))(
                enum_ptr, 0, 0, ctypes.byref(dev_ptr)
            )
            if hr != 0 or not dev_ptr.value:
                return False

            hr = _vcall(
                dev_ptr,
                3,
                ctypes.HRESULT,
                ctypes.POINTER(_GUID),
                wt.DWORD,
                ctypes.c_void_p,
                ctypes.POINTER(ctypes.c_void_p),
            )(dev_ptr, ctypes.byref(_IID_IAudioClient), _CLSCTX_ALL, None, ctypes.byref(ac_ptr))
            if hr != 0 or not ac_ptr.value:
                return False

            hr = _vcall(ac_ptr, 8, ctypes.HRESULT, ctypes.POINTER(ctypes.POINTER(_WAVEFORMATEX)))(
                ac_ptr, ctypes.byref(wf_ptr)
            )
            if hr != 0 or not wf_ptr:
                return False

            wf = wf_ptr.contents
            ch = max(1, int(wf.nChannels))
            sr = max(8000, int(wf.nSamplesPerSec))
            bits = int(wf.wBitsPerSample)

            hr = _vcall(
                ac_ptr,
                3,
                ctypes.HRESULT,
                ctypes.c_int,
                wt.DWORD,
                ctypes.c_longlong,
                ctypes.c_longlong,
                ctypes.POINTER(_WAVEFORMATEX),
                ctypes.c_void_p,
            )(ac_ptr, _AUDCLNT_SHAREMODE_SHARED, _AUDCLNT_STREAMFLAGS_LOOPBACK, 500000, 0, wf_ptr, None)
            if hr != 0:
                return False

            hr = _vcall(
                ac_ptr,
                14,
                ctypes.HRESULT,
                ctypes.POINTER(_GUID),
                ctypes.POINTER(ctypes.c_void_p),
            )(ac_ptr, ctypes.byref(_IID_IAudioCaptureClient), ctypes.byref(cap_ptr))
            if hr != 0 or not cap_ptr.value:
                return False

            hr = _vcall(ac_ptr, 10, ctypes.HRESULT)(ac_ptr)
            if hr != 0:
                return False
            started = True

            get_next = _vcall(cap_ptr, 5, ctypes.HRESULT, ctypes.POINTER(wt.UINT))
            get_buf = _vcall(
                cap_ptr,
                3,
                ctypes.HRESULT,
                ctypes.POINTER(ctypes.c_void_p),
                ctypes.POINTER(wt.UINT),
                ctypes.POINTER(wt.DWORD),
                ctypes.POINTER(ctypes.c_uint64),
                ctypes.POINTER(ctypes.c_uint64),
            )
            rel_buf = _vcall(cap_ptr, 4, ctypes.HRESULT, wt.UINT)

            while not self._stop_event.is_set():
                mono_latest: Optional[array.array] = None
                mono_sr = sr
                had_audio = False
                while True:
                    pkt = wt.UINT(0)
                    if get_next(cap_ptr, ctypes.byref(pkt)) != 0:
                        return False
                    if pkt.value == 0:
                        break
                    data_ptr = ctypes.c_void_p()
                    n_frames = wt.UINT(0)
                    flags = wt.DWORD(0)
                    hr_b = get_buf(cap_ptr, ctypes.byref(data_ptr), ctypes.byref(n_frames), ctypes.byref(flags), None, None)
                    if hr_b != 0:
                        return False
                    try:
                        nf = int(n_frames.value)
                        if nf > 0 and data_ptr.value and not (int(flags.value) & _AUDCLNT_BUFFERFLAGS_SILENT):
                            had_audio = True
                            if bits == 32:
                                raw = ctypes.string_at(data_ptr.value, nf * ch * 4)
                                vals = array.array("f")
                                vals.frombytes(raw)
                                step_f = max(1, nf // 512)
                                mono_sr = max(4000, sr // step_f)
                                if ch == 1:
                                    mono_latest = array.array("f", (vals[i] for i in range(0, nf, step_f)))
                                else:
                                    mono_latest = array.array(
                                        "f",
                                        ((vals[i * ch] + vals[i * ch + 1]) * 0.5 for i in range(0, nf, step_f)),
                                    )
                            elif bits == 16:
                                raw = ctypes.string_at(data_ptr.value, nf * ch * 2)
                                vals = array.array("h")
                                vals.frombytes(raw)
                                inv = 1.0 / 32768.0
                                step_f = max(1, nf // 512)
                                mono_sr = max(4000, sr // step_f)
                                if ch == 1:
                                    mono_latest = array.array("f", (vals[i] * inv for i in range(0, nf, step_f)))
                                else:
                                    mono_latest = array.array(
                                        "f",
                                        ((vals[i * ch] + vals[i * ch + 1]) * 0.5 * inv for i in range(0, nf, step_f)),
                                    )
                    finally:
                        rel_buf(cap_ptr, n_frames.value)

                now = time.monotonic()
                if self._is_suppressed is not None and self._is_suppressed():
                    self._suppressed_until = now + 0.6

                if now < self._suppressed_until:
                    self._decay_silent()
                elif had_audio and mono_latest is not None and len(mono_latest) >= 16:
                    rms, bass, beat, bands, self._avg_bass, self._last_beat_ts = analyze_pcm_samples(
                        mono_latest,
                        mono_sr,
                        avg_bass=self._avg_bass,
                        last_beat_ts=self._last_beat_ts,
                        now_ts=now,
                    )
                    if rms >= 0.04 or max(bands) >= 0.09:
                        self._last_loud_ts = now
                    is_active = (now - self._last_loud_ts) <= 1.2
                    with self._lock:
                        self._rms = self._rms * 0.48 + rms * 0.52
                        self._bass = self._bass * 0.45 + bass * 0.55
                        self._beat_pulse = max(self._beat_pulse * 0.65, beat)
                        self._bands = tuple(old * 0.40 + nb * 0.60 for old, nb in zip(self._bands, bands))
                        self._active = is_active
                else:
                    self._decay_silent()

                idle_sec = now - self._last_loud_ts
                self._stop_event.wait(0.160 if idle_sec > 2.0 else 0.035)
            return True
        except Exception:
            return False
        finally:
            if started and ac_ptr.value:
                try:
                    _vcall(ac_ptr, 11, ctypes.HRESULT)(ac_ptr)
                except Exception:
                    pass
            if wf_ptr:
                try:
                    ole32.CoTaskMemFree(wf_ptr)
                except Exception:
                    pass
            for ptr in (cap_ptr, ac_ptr, dev_ptr, enum_ptr):
                if ptr.value:
                    try:
                        _vcall(ptr, 2, wt.ULONG)(ptr)
                    except Exception:
                        pass
