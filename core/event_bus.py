"""Application-wide Qt signal bus decoupling UI widgets from engines and services."""

from __future__ import annotations

from PyQt6.QtCore import QObject, pyqtSignal


class EventBus(QObject):
    """Typed Qt signals shared across UI, animator, audio, and background services."""

    mood_changed = pyqtSignal(str)                  # PetMood.value
    speech_started = pyqtSignal(str, str, float)    # text, mood, duration_sec
    speech_finished = pyqtSignal()
    bond_updated = pyqtSignal(object, bool)         # BondState, leveled_up
    blood_moon_triggered = pyqtSignal()
    focus_updated = pyqtSignal(object)              # FocusState
    config_changed = pyqtSignal(object)             # AppConfig
    toast_emitted = pyqtSignal(str)
    drawer_requested = pyqtSignal(str)              # tab key: chat|focus|gallery|settings
    chat_reply_ready = pyqtSignal(object)           # ChatReply
    api_test_finished = pyqtSignal(bool, str)       # ok, status message
    api_models_fetched = pyqtSignal(int, bool, object, str)  # seq, ok, models, status message
    update_check_finished = pyqtSignal(object, bool)         # UpdateInfo, is_manual
    weather_fetched = pyqtSignal(object)                     # WeatherSnapshot
    metrics_updated = pyqtSignal(float, float, int) # rss_mb, cpu_pct, fps
