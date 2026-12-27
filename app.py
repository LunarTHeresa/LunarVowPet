"""Entry point wiring Lunar Vow Core, Engines, Services, and Custom Gothic UI."""

from __future__ import annotations

import datetime
import os
import pathlib
import random
import sys
import threading
import time
from dataclasses import replace
from typing import Dict, Optional

import psutil
from PyQt6.QtCore import QPointF, QRectF, QTimer, Qt
from PyQt6.QtGui import QGuiApplication, QIcon
from PyQt6.QtNetwork import QLocalServer, QLocalSocket
from PyQt6.QtWidgets import QApplication

from core.config_store import ConfigStore, resolve_accessories, resolve_default_accessory
from core.event_bus import EventBus
from core.models import AccessoryId, AppConfig, ChatReply, PerfMode, PetMood
from core.paths import EXE_DIR, IS_FROZEN, RESOURCE_ROOT
from core.version import APP_VERSION
from engine.animator import PetAnimator
from engine.audio_engine import AudioEngine
from engine.sprite_bank import SpriteBank
from engine.vfx import VfxEngine
from services.ambient_service import (
    FestivalEvent,
    WeatherSnapshot,
    check_special_day,
    compute_day_phase,
    fetch_weather,
)
from services.fortune_service import draw_fortune
from services.minigame_service import QuizQuestion, evaluate_quiz_answer, play_rps
from services.persona_brain import INCOMPLETE_MOOD_TAG_RE, PersonaBrain, infer_default_model, is_api_configured
from services.screen_peek import capture_screen_jpeg
from services.update_service import UpdateInfo, check_github_update
from services.voice_service import VoiceService
from services.win_autostart import GlobalHotkeyFilter, is_autostart_enabled, set_autostart_enabled
from services.window_watcher import WindowWatcher, is_foreground_fullscreen
from ui.pet_window import PetWindow
from ui.speech_bubble import SpeechBubble
from ui.tray import PetTray

if False:  # type-checking hint without eager Qt widget import overhead
    from ui.badminton_game import DesktopBadmintonSession
    from ui.ball_window import DesktopBallWindow, DesktopButterflyWindow, DesktopLaserWindow
    from ui.drawer import CompanionDrawer
    from ui.minigame_dialog import MiniGameDialog
    from ui.persona_dialog import PersonaEditorDialog
    from ui.radial_menu import RadialMenu

SINGLE_INSTANCE_KEY = "LunarVowCrimsonLoveDesktopPet_v1"


def check_action_cooldown(
    timestamps: Dict[str, float],
    bucket: str,
    cooldown_sec: int,
    now: Optional[float] = None,
) -> bool:
    """Return True and stamp bucket if action voice cooldown has elapsed (or is 0)."""
    cd = max(0, int(cooldown_sec))
    if cd <= 0:
        return True
    t = time.time() if now is None else float(now)
    last = timestamps.get(bucket, -1e9)
    if t - last >= cd:
        timestamps[bucket] = t
        return True
    return False


class LunarVowController:
    """Coordinates desktop pet behavior, voice playback, AI threads, and resource monitoring."""

    def __init__(self, app: QApplication) -> None:
        self.app = app
        self.store = ConfigStore()
        self.bus = EventBus()
        self.cfg: AppConfig = self.store.get_config()

        self.sprites = SpriteBank()
        self.vfx = VfxEngine()
        self.audio = AudioEngine(on_voice_finished=lambda: self.bus.speech_finished.emit())
        self.animator = PetAnimator(
            on_mood=lambda m: self.bus.mood_changed.emit(m.value),
        )
        self.voices = VoiceService()
        self.brain = PersonaBrain()
        self.watcher = WindowWatcher()

        self._last_spoken_text = ""
        self._last_spoken_mood = PetMood.IDLE
        self._last_spoken_line_id: Optional[str] = None
        self._action_voice_ts: Dict[str, float] = {}
        self._fortune_drawn_date = ""
        self._last_fortune_title = ""
        self._was_afk_sleepy = False
        self._mood_locked = False
        self._alarm_at: Optional[float] = None
        self._alarm_label = ""
        self._next_water_ts: Optional[float] = None
        self._last_chime_hour = datetime.datetime.now().hour
        self._pending_scale: Optional[float] = None
        self._models_fetch_seq = 0
        self._last_weather_fetch_ts = 0.0
        self._live_weather_snap: Optional[WeatherSnapshot] = None
        self._effective_weather = "clear"
        self._weather_fetching = False
        self._last_midnight_nudge_ts = 0.0
        self._rps_streak = 0
        self._quiz_streak = 0
        self._before_rain_mode = "clear"
        self._latest_update_info: Optional[UpdateInfo] = None
        self._update_checking = False
        self._proc = psutil.Process(os.getpid())
        self._proc.cpu_percent(interval=None)

        self._scale_save_timer = QTimer()
        self._scale_save_timer.setSingleShot(True)
        self._scale_save_timer.setInterval(320)
        self._scale_save_timer.timeout.connect(self._flush_scale_save)

        self.bubble = SpeechBubble(
            get_bands=lambda: self.audio.eq_bands,
            on_replay=self._replay_last_speech,
        )
        self.pet = PetWindow(
            sprites=self.sprites,
            animator=self.animator,
            vfx=self.vfx,
            audio=self.audio,
            on_headpat=self._handle_headpat,
            on_poke=self._handle_poke,
            on_drag_start=self._handle_drag_start,
            on_drag_end=self._handle_drag_end,
            on_right_click=self._handle_right_click,
            on_open_bond=lambda: self._open_drawer("gallery"),
            on_anchor_moved=self._handle_anchor_moved,
            on_peek_return=self._handle_peek_return,
            on_perched=self._handle_drag_perched,
            on_scale_changed=self._handle_scale_changed,
            on_toy_caught=self._handle_toy_caught,
            on_double_click=lambda: self._open_drawer("cute"),
            on_edge_peeked=self._handle_edge_peeked,
            on_ball_juggled=self._handle_ball_juggled,
            on_ball_dropped=self._handle_ball_dropped,
            on_laser_pounced=self._handle_laser_pounced,
            on_laser_stopped=self._sync_drawer_modes,
            on_badminton_stopped=self._sync_drawer_modes,
            on_desk_inputs_flush=self._handle_desk_inputs_flush,
        )
        self._input_monitor = None
        self._audio_react = None
        self._ball: Optional["DesktopBallWindow"] = None
        self._butterfly: Optional["DesktopButterflyWindow"] = None
        self._laser: Optional["DesktopLaserWindow"] = None
        self._badminton: Optional["DesktopBadmintonSession"] = None
        self._radial: Optional["RadialMenu"] = None
        self._drawer: Optional["CompanionDrawer"] = None
        self._persona_dialog: Optional["PersonaEditorDialog"] = None
        self._minigame_dialog: Optional["MiniGameDialog"] = None
        self.tray = PetTray(
            on_toggle_visible=self._toggle_visible,
            on_summon_center=self.pet.summon_to_center,
            on_open_chat=lambda: self._open_drawer("chat"),
            on_blood_moon=self._trigger_blood_moon,
            on_peek=self._handle_screen_peek,
            on_toggle_mute=self._toggle_mute,
            on_quit=self.shutdown,
            on_set_scale=self._handle_quick_scale,
            on_toggle_click_through=self._handle_toggle_click_through_lock,
            on_toggle_toy=self._handle_toggle_toy,
            on_toggle_ball=self._handle_toggle_ball,
            on_toggle_dance=self._handle_toggle_dance,
            on_draw_fortune=self._handle_draw_fortune,
            on_wave=lambda: self._handle_cute_action("wave"),
            on_twirl=lambda: self._handle_cute_action("twirl"),
            on_toggle_laser=self._handle_toggle_laser,
            on_open_minigame=self._open_minigame_dialog,
            on_check_update=lambda: self._check_update_async(manual=True),
            on_set_weather_mode=self._handle_set_weather_mode,
            on_toggle_badminton=self._handle_toggle_badminton,
            on_toggle_desk_mode=self._handle_toggle_desk_mode,
            on_toggle_music_react=self._handle_toggle_music_react,
        )

        self._wire_signals()
        self._apply_config(self.cfg)
        self._refresh_bond_ui()

        # Poll active window & Focus Guard every 4s (3s during Focus Guard)
        self._watch_timer = QTimer()
        self._watch_timer.setInterval(4000)
        self._watch_timer.timeout.connect(self._poll_desktop)
        self._watch_timer.start()

        # Live 1s countdown timer (active ONLY while focus or alarm countdown runs)
        self._countdown_timer = QTimer()
        self._countdown_timer.setInterval(1000)
        self._countdown_timer.timeout.connect(self._on_countdown_tick)

        # Sample lightweight RAM/CPU HUD every 2s (runs ONLY while drawer is open)
        self._metrics_timer = QTimer()
        self._metrics_timer.setInterval(2000)
        self._metrics_timer.timeout.connect(self._sample_metrics)

        # Win32 global hotkeys: Ctrl+Alt+L (toggle visible), Ctrl+Alt+G (ghost lock), Ctrl+Alt+B (desk mode)
        self._hotkeys = GlobalHotkeyFilter(
            on_toggle_visible=self._toggle_visible,
            on_toggle_lock=lambda: self._handle_toggle_click_through_lock(not self.cfg.click_through_lock),
            on_toggle_desk_mode=self._handle_toggle_desk_mode,
        )
        self._hotkeys.register()
        self.app.installNativeEventFilter(self._hotkeys)

    def _wire_signals(self) -> None:
        self.bus.speech_started.connect(self._on_speech_started)
        self.bus.chat_reply_ready.connect(self._on_chat_reply_ready)
        self.bus.api_test_finished.connect(self._on_api_test_finished)
        self.bus.api_models_fetched.connect(self._on_api_models_fetched)
        self.bus.update_check_finished.connect(self._on_update_check_finished)
        self.bus.weather_fetched.connect(self._on_weather_fetched)
        self.bus.mood_changed.connect(self._on_mood_changed)

    def _on_mood_changed(self, mood_val: str) -> None:
        if self._drawer is not None:
            self._drawer.highlight_mood(mood_val)

    def _handle_anchor_moved(self, cx: int, ty: int) -> None:
        bottom_y = self.pet.anchor_bottom_global() if hasattr(self, "pet") else None
        self.bubble.set_anchor(cx, ty, bottom_y)

    def start(self) -> None:
        self.tray.show()
        self.pet.show()
        if self.cfg.pos_x is not None and self.cfg.pos_y is not None:
            self.pet.move(self.cfg.pos_x, self.cfg.pos_y)
            self.pet._clamp_to_screen()
        self.pet._emit_anchor()

        QTimer.singleShot(450, self._startup_greeting)
        QTimer.singleShot(2200, lambda: self._refresh_weather_async(force=False))
        QTimer.singleShot(8000, lambda: self._check_update_async(manual=False))

    def _startup_greeting(self) -> None:
        now = datetime.datetime.now()
        ev = check_special_day(now.date(), self.cfg.user_birthday)
        if ev is not None:
            is_new = self.store.get_state().last_festival_key != ev.key
            if is_new or ev.voice_line_id is None:
                self._present_festival_event(ev, award_xp=is_new, play_wave=True)
                return
        if now.month == 12 and now.day == 24:
            line_id = "greet_christmas"
        elif now.hour >= 23 or now.hour < 5:
            line_id = "greet_midnight"
        elif now.hour < 11:
            line_id = "greet_morning"
        elif now.hour >= 19:
            line_id = "greet_night"
        else:
            line_id = "greet_hello"
        self.pet.trigger_wave(3.0)
        self._play_prebaked_line(line_id)

    def _ensure_ball(self) -> "DesktopBallWindow":
        if self._ball is None:
            from ui.ball_window import DesktopBallWindow

            self._ball = DesktopBallWindow(
                on_bounce=lambda _speed: self.audio.play_chime(),
                on_dismissed=self._handle_ball_dismissed,
            )
            self.pet.set_ball_window(self._ball)
        return self._ball

    def _ensure_butterfly(self) -> "DesktopButterflyWindow":
        if self._butterfly is None:
            from ui.ball_window import DesktopButterflyWindow

            self._butterfly = DesktopButterflyWindow()
            self.pet.set_butterfly_window(self._butterfly)
        return self._butterfly

    def _ensure_laser(self) -> "DesktopLaserWindow":
        if self._laser is None:
            from ui.ball_window import DesktopLaserWindow

            self._laser = DesktopLaserWindow()
            self.pet.set_laser_window(self._laser)
        return self._laser

    def _ensure_badminton(self) -> "DesktopBadmintonSession":
        if self._badminton is None:
            from ui.badminton_game import DesktopBadmintonSession

            self._badminton = DesktopBadmintonSession(
                on_player_hit=self._handle_badminton_player_hit,
                on_luna_hit=self._handle_badminton_luna_hit,
                on_point_scored=self._handle_badminton_point,
                on_stopped=self._handle_badminton_stopped,
                on_net_touch=self._handle_badminton_net_touch,
                on_match_finished=self._handle_badminton_match_finished,
                on_charge_max=self.audio.play_charge_ready,
                on_raise_pet=self.pet.raise_,
                on_difficulty_changed=self._sync_badminton_difficulty_ui,
            )
            self.pet.set_badminton_session(self._badminton)
        return self._badminton

    def _ensure_radial(self) -> "RadialMenu":
        if self._radial is None:
            from ui.radial_menu import RadialMenu

            self._radial = RadialMenu(on_action=self._handle_radial_action)
        return self._radial

    def _ensure_drawer(self) -> "CompanionDrawer":
        if self._drawer is None:
            from ui.drawer import CompanionDrawer

            self._drawer = CompanionDrawer(
                on_send_chat=self._handle_user_chat,
                on_peek=self._handle_screen_peek,
                on_replay_line=self._handle_replay_chat_text,
                on_play_gallery=self._play_prebaked_line,
                on_feed_snack=self._handle_feed_snack,
                on_set_accessory=self._handle_set_accessory,
                on_cute_action=self._handle_cute_action,
                on_start_focus=self._start_focus,
                on_stop_focus=self._stop_focus,
                on_save_config=self._save_config,
                on_scale_preview=self._handle_scale_changed,
                on_preview_mood=self._handle_preview_mood,
                on_test_api=self._handle_test_api,
                on_set_alarm=self._handle_set_alarm,
                on_cancel_alarm=self._handle_cancel_alarm,
                on_toggle_mood_lock=self._handle_toggle_mood_lock,
                on_set_water_reminder=self._handle_set_water_reminder,
                on_volume_preview=self._handle_volume_preview,
                on_volume_release=self.audio.play_chime,
                on_clear_chat=self._handle_clear_chat,
                on_stop_voice=self.audio.stop_voice,
                on_set_autostart=self._handle_set_autostart,
                on_daily_checkin=self._handle_daily_checkin,
                on_fetch_models=self._handle_fetch_models,
                on_open_persona=self._open_persona_editor,
                on_check_update=lambda: self._check_update_async(manual=True),
                on_refresh_weather=lambda c: self._refresh_weather_async(force=True, city_override=c),
                on_trigger_festival_preview=self._handle_festival_preview,
                on_set_weather_mode=self._handle_set_weather_mode,
                on_patch_env_config=self._handle_patch_env_config,
                on_set_badminton_difficulty=self._handle_set_badminton_difficulty,
            )
            self._drawer.populate_gallery(self.voices.all_lines())
            for turn in self.store.get_state().chat_history[-6:]:
                content = str(turn.get("content", "")).strip()
                if turn.get("role") == "assistant" and INCOMPLETE_MOOD_TAG_RE.match(content):
                    continue
                self._drawer.append_chat_message(turn.get("role", "user"), content)
            self._drawer.load_config(self.cfg)
            self._drawer.set_autostart_state(is_autostart_enabled())
            self._drawer.set_ai_mode(
                is_api_configured(self.cfg.api_base_url, self.store.effective_api_key()),
                infer_default_model(self.cfg.api_base_url, self.cfg.model),
            )
            accs = resolve_accessories(self.cfg.accessories, self.cfg.accessory)
            self._drawer.highlight_accessories([a.value for a in accs])
            self._drawer.highlight_mood(self.animator.mood.value)
            self._drawer.set_mood_lock(self._mood_locked)
            st = self.store.get_state()
            self._drawer.update_bond(st)
            self._drawer.update_focus(self.watcher.focus_state())
            if self._alarm_at is not None:
                rem = max(0, int(round(self._alarm_at - time.time())))
                m, s = divmod(rem, 60)
                self._drawer.set_alarm_status(f"⏰ {m:02d}:{s:02d} 后提醒：{self._alarm_label}", active=True)
            if self._latest_update_info is not None:
                self._drawer.set_update_result(self._latest_update_info)
            self._sync_weather_ui()
            self._sync_drawer_modes()
            self._sync_badminton_difficulty_ui(self._badminton.difficulty if self._badminton is not None else "normal")
        return self._drawer

    def _apply_config(self, cfg: AppConfig) -> None:
        prev_cfg = getattr(self, "cfg", cfg)
        prev_w_mode = getattr(prev_cfg, "weather_mode", "auto")
        prev_w_city = getattr(prev_cfg, "weather_city", "")
        prev_bday = getattr(prev_cfg, "user_birthday", "")

        self.cfg = cfg
        self.audio.set_volume(cfg.volume)
        self.audio.set_muted(cfg.muted)
        self.pet.set_scale(cfg.scale)
        self.pet.set_always_on_top(cfg.always_on_top)
        self.pet.set_patrol_enabled(cfg.patrol_enabled)
        self.pet.set_gravity_enabled(cfg.gravity_enabled)
        self.pet.set_typing_react_enabled(cfg.typing_react_enabled)
        self.pet.set_edge_peek_enabled(cfg.edge_peek_enabled)
        self.pet.set_window_perch_enabled(cfg.window_perch_enabled)
        self.pet.set_click_through_lock(cfg.click_through_lock)
        self.pet.set_facing_left(cfg.facing_left)
        self.tray.sync_click_through_lock(cfg.click_through_lock)
        self.tray.sync_muted(cfg.muted)
        self.tray.sync_weather_mode(cfg.weather_mode)
        self.tray.sync_desk_mode(cfg.pet_mode == "desk")
        self.tray.sync_music_react(bool(getattr(cfg, "music_react_enabled", True)))
        self.pet.set_desk_options(
            bool(getattr(cfg, "desk_show_counter", True)),
            bool(getattr(cfg, "desk_show_props", True)),
        )
        st_desk = self.store.get_state()
        today_iso = datetime.date.today().isoformat()
        desk_today = (st_desk.desk_today_keys + st_desk.desk_today_clicks) if st_desk.desk_counter_date == today_iso else 0
        self.pet.set_desk_today_total(desk_today)
        if cfg.pet_mode == "desk":
            self._ensure_input_monitor()
            self.pet.set_pet_mode("desk")
        else:
            self.pet.set_pet_mode("full")
        if bool(getattr(cfg, "music_react_enabled", True)):
            self._ensure_audio_react().start()
        elif self._audio_react is not None:
            self._audio_react.stop()
            self.pet.set_audio_react(None)
        if cfg.water_reminder_min > 0:
            if self._next_water_ts is None:
                self._next_water_ts = time.time() + cfg.water_reminder_min * 60
        else:
            self._next_water_ts = None
        accs = resolve_accessories(cfg.accessories, cfg.accessory)
        self.pet.set_accessories(accs)
        try:
            self.pet.set_perf_mode(PerfMode(cfg.perf_mode))
        except ValueError:
            self.pet.set_perf_mode(PerfMode.AUTO)

        self._apply_effective_weather()
        if cfg.weather_mode == "auto" and (
            prev_w_mode != "auto" or cfg.weather_city != prev_w_city
        ):
            self._refresh_weather_async(force=True)
        if cfg.user_birthday and cfg.user_birthday != prev_bday:
            QTimer.singleShot(120, self._trigger_festival_if_due)

        if self._drawer is not None:
            self._drawer.highlight_accessories([a.value for a in accs])
            self._drawer.load_config(cfg)
            self._drawer.set_ai_mode(
                is_api_configured(cfg.api_base_url, self.store.effective_api_key()),
                infer_default_model(cfg.api_base_url, cfg.model),
            )
            self._sync_weather_ui()
            self._sync_drawer_modes()

    def _handle_scale_changed(self, scale: float) -> None:
        scale = round(max(0.50, min(2.00, float(scale))), 2)
        if abs(self.pet._scale - scale) >= 1e-3:
            self.pet.set_scale(scale)
        if self._drawer is not None:
            self._drawer.sync_scale(scale)
        self._pending_scale = scale
        self._scale_save_timer.start()

    def _handle_quick_scale(self, scale: float) -> None:
        self._handle_scale_changed(scale)
        self.audio.play_chime()
        self.pet._scale_hud_until = time.time() + 1.2
        self.pet.update()

    def _flush_scale_save(self) -> None:
        if self._pending_scale is not None:
            self.cfg = self.store.update_config(scale=self._pending_scale)
            self._pending_scale = None

    def _handle_toggle_click_through_lock(self, locked: bool) -> None:
        cfg = self.store.update_config(click_through_lock=bool(locked))
        self._apply_config(cfg)
        self.audio.play_swoosh()
        msg = "先藏起来，不打扰人类啦~" if cfg.click_through_lock else "回来啦，人类~"
        dur = 2.2 if cfg.click_through_lock else 2.0
        self._speak_text_bubble(msg, PetMood.HAPPY if not cfg.click_through_lock else PetMood.IDLE, dur)

    def _handle_clear_chat(self) -> None:
        self.store.clear_chat_history()
        self.audio.play_swoosh()
        self._refresh_bond_ui()

    def _handle_set_autostart(self, enabled: bool) -> None:
        set_autostart_enabled(enabled)

    def _handle_volume_preview(self, volume: float) -> None:
        self.audio.set_volume(volume)

    def _play_event_line(
        self,
        line_id: str,
        fallback_text: str,
        mood: PetMood,
        hold: float = 3.2,
        custom_bubble_text: Optional[str] = None,
    ) -> None:
        """Play pre-baked cloned Luna CV line if present, else show silent bubble without jarring Edge TTS."""
        if self.voices.get_line(line_id) is not None:
            self._play_prebaked_line(line_id, custom_bubble_text=custom_bubble_text)
        else:
            self.animator.set_mood(mood, hold_sec=hold, force=True)
            self._speak_text_bubble(custom_bubble_text or fallback_text, mood, hold)

    def _handle_replay_chat_text(self, text: str) -> None:
        vl = self.voices.find_by_text(text)
        if vl is not None:
            self._play_prebaked_line(vl.id)
        else:
            self._speak_dynamic_async(text, self.animator.mood)

    def _handle_set_water_reminder(self, minutes: int) -> None:
        mins = max(0, int(minutes))
        cfg = self.store.update_config(water_reminder_min=mins)
        self._apply_config(cfg)
        self.audio.play_chime() if mins > 0 else self.audio.play_swoosh()

    def can_speak_action(self, bucket: str, now: Optional[float] = None) -> bool:
        """Gate passive/repetitive action voices against configurable voice_cooldown_sec."""
        return check_action_cooldown(self._action_voice_ts, bucket, self.cfg.voice_cooldown_sec, now)

    def _ensure_input_monitor(self):
        if self._input_monitor is None:
            from services.input_monitor import DeskInputMonitor

            self._input_monitor = DeskInputMonitor()
        self.pet.set_input_monitor(self._input_monitor)
        return self._input_monitor

    def _ensure_audio_react(self):
        if self._audio_react is None:
            from services.audio_react_service import AudioReactService

            self._audio_react = AudioReactService(
                is_suppressed=lambda: self.audio.is_speaking,
            )
        self.pet.set_audio_react(self._audio_react)
        return self._audio_react

    def _ensure_full_mode_for_spatial(self) -> None:
        if self.pet.is_desk_mode:
            cfg = self.store.update_config(pet_mode="full")
            self._apply_config(cfg)

    def _handle_desk_inputs_flush(self, keys_delta: int, clicks_delta: int) -> None:
        st, milestone = self.store.record_desk_inputs(keys_delta, clicks_delta)
        self.pet.set_desk_today_total(st.desk_today_keys + st.desk_today_clicks)
        if milestone:
            self.pet.spawn_celebration_hearts()
            self._refresh_bond_ui()

    def _handle_toggle_desk_mode(self) -> None:
        new_mode = "full" if self.pet.is_desk_mode else "desk"
        if new_mode == "desk":
            self._stop_active_modes()
        cfg = self.store.update_config(pet_mode=new_mode)
        self._apply_config(cfg)
        self.audio.play_chime() if new_mode == "desk" else self.audio.play_swoosh()
        msg = "进入桌案伴打模式啦，陪人类一起敲键盘~ (Ctrl+Alt+B)" if new_mode == "desk" else "回到全身自由模式喽~"
        self._speak_text_bubble(msg, PetMood.HAPPY, 2.6)

    def _handle_toggle_music_react(self) -> None:
        new_val = not bool(getattr(self.cfg, "music_react_enabled", True))
        cfg = self.store.update_config(music_react_enabled=new_val)
        self._apply_config(cfg)
        self.audio.play_chime() if new_val else self.audio.play_swoosh()
        msg = "听歌律动已开启！放音乐我就会跟着点头打节拍~" if new_val else "听歌律动已关闭~"
        self._speak_text_bubble(msg, PetMood.HAPPY if new_val else PetMood.IDLE, 2.4)

    def _sync_drawer_modes(self) -> None:
        if self._drawer is not None:
            self._drawer.sync_mode_states(
                patrol=self.cfg.patrol_enabled,
                dance=self.pet.is_dancing,
                ball=bool(self._ball is not None and self._ball.isVisible()),
                toy=self.pet.is_toy_mode,
                laser=self.pet.is_laser_mode,
                rain=(self._effective_weather == "rain"),
                badminton=self.pet.is_badminton_mode,
                desk_mode=self.pet.is_desk_mode,
                music_react=bool(getattr(self.cfg, "music_react_enabled", True)),
            )

    def _stop_active_modes(self, keep: str = "") -> None:
        if keep != "toy" and self.pet.is_toy_mode:
            self.pet.set_toy_mode(False)
        if keep != "laser" and self.pet.is_laser_mode:
            self.pet.set_laser_mode(False)
        if keep != "badminton" and self.pet.is_badminton_mode:
            self.pet.set_badminton_mode(False)
            if self._badminton is not None:
                self._badminton.stop()
        if keep != "ball" and self._ball is not None and self._ball.isVisible():
            self._ball.dismiss()
        if keep != "dance" and self.pet.is_dancing:
            self.pet.set_dance_mode(False)
        if keep != "perch" and self.animator.is_perching:
            self.pet._perch_hwnd = None
            self.animator.set_perching(False)
        if keep != "edge_peek" and self.animator.is_edge_peeking:
            self.pet._pop_out_from_edge()
        self.vfx.clear_blood_moon()
        self.vfx.clear_snack()
        self.vfx.clear_action_fx()

    def _handle_toggle_toy(self) -> None:
        new_state = not self.pet.is_toy_mode
        if new_state:
            self._ensure_full_mode_for_spatial()
            self._stop_active_modes(keep="toy")
            self._ensure_butterfly()
        self.pet.set_toy_mode(new_state)
        self._sync_drawer_modes()
        self.audio.play_chime() if new_state else self.audio.play_swoosh()
        if new_state:
            if self.can_speak_action("toy"):
                self._play_prebaked_line("toy_start")
            else:
                self.pet.spawn_emote("♪")

    def _handle_toggle_laser(self) -> None:
        new_state = not self.pet.is_laser_mode
        if new_state:
            self._ensure_full_mode_for_spatial()
            self._stop_active_modes(keep="laser")
            self._ensure_laser()
        self.pet.set_laser_mode(new_state)
        self._sync_drawer_modes()
        self.audio.play_chime() if new_state else self.audio.play_swoosh()
        if new_state:
            self.pet.spawn_emote("✨")
            self._speak_text_bubble("小红点在哪呀…抓住它就不会让人类跑掉喽！（Esc 收起）", PetMood.HAPPY, 2.8)

    def _handle_laser_pounced(self, count: int) -> None:
        self.audio.play_chime()
        self.store.add_affection(2)
        self._refresh_bond_ui()
        if count in (1, 5, 10) and self.can_speak_action("laser"):
            msg = "抓到小红点啦！" if count == 1 else f"扑中 {count} 次啦，人类手速好快~"
            self._speak_text_bubble(msg, PetMood.CHEER, 2.0)

    def _handle_toggle_badminton(self) -> None:
        if self.pet.is_badminton_mode or (self._badminton is not None and self._badminton.is_active):
            self.pet.set_badminton_mode(False)
            if self._badminton is not None:
                self._badminton.stop()
            self.audio.set_keep_awake(False)
            self.bubble.set_click_through(False)
            self._refresh_bond_ui()
            self._sync_drawer_modes()
            self.audio.play_swoosh()
            return
        self._ensure_full_mode_for_spatial()
        self._stop_active_modes(keep="badminton")
        if self._drawer is not None and self._drawer.isVisible():
            self._drawer.hide()
        self.animator.clear_special_states()
        screen = QGuiApplication.screenAt(self.pet.geometry().center()) or QGuiApplication.primaryScreen()
        geo = screen.availableGeometry() if screen else self.pet.geometry()
        sr = self.pet._sprite_rect()
        cur_cx = self.pet.x() + sr.center().x()
        # Ensure Luna begins cleanly inside her right half-court across the net
        if cur_cx < geo.center().x() + 90.0:
            home_cx = geo.center().x() + (geo.right() - 72 - geo.center().x()) * 0.54
            min_x, max_x = self.pet._walk_bounds(geo)
            tx = max(float(min_x), min(float(max_x), home_cx - sr.center().x()))
            ty = float(geo.bottom() - self.pet.height() - 4)
            self.pet._move_f(tx, ty)
            self.pet._emit_anchor()
        self.pet.set_facing_left(True)
        st = self.store.get_state()
        bd = self._ensure_badminton()
        self.audio.set_keep_awake(True)
        self.audio.prewarm_badminton_sfx()
        self.bubble.set_click_through(True)
        self.pet.set_badminton_mode(True)
        bd.start(
            geo,
            self.pet.x() + sr.center().x(),
            self.pet.y() + sr.center().y(),
            best_rally=st.badminton_best_rally,
        )
        self._sync_drawer_modes()
        self.audio.play_chime()
        self.pet.spawn_emote("🏸")
        self._speak_text_bubble(
            "开打啦！A/D 移动、W 跳杀、空格/J 长按蓄力配合方向控球路，K 轻吊、Shift 冲刺，Esc 退出~",
            PetMood.HAPPY,
            3.6,
        )

    def _handle_set_badminton_difficulty(self, diff: str) -> None:
        bd = self._ensure_badminton()
        bd.set_difficulty(diff)
        self._sync_badminton_difficulty_ui(bd.difficulty)

    def _sync_badminton_difficulty_ui(self, diff: str) -> None:
        if self._drawer is not None:
            self._drawer.sync_badminton_difficulty(diff)

    def _handle_badminton_player_hit(self, rally: int, is_smash: bool, is_ultimate: bool = False) -> None:
        self.audio.play_racket_hit(smash=is_smash, ultimate=is_ultimate)

    def _handle_badminton_luna_hit(self, rally: int, is_smash: bool) -> None:
        self.audio.play_racket_hit(smash=is_smash)
        if rally in (5, 10, 15, 20) or (rally >= 10 and rally % 10 == 0):
            self.pet.spawn_celebration_hearts()
            self._speak_text_bubble(f"厉害！已经连打 {rally} 拍了，看招~", PetMood.CHEER, 1.8)

    def _handle_badminton_net_touch(self, is_fault: bool) -> None:
        self.audio.play_net_thud()

    def _handle_badminton_point(self, player_won: bool, rally: int, p_score: int, l_score: int) -> None:
        _st, is_record = self.store.record_badminton_rally(rally)
        if self._drawer is not None and self._drawer.isVisible():
            self._refresh_bond_ui()
        if player_won:
            self.audio.play_swoosh()
            self.animator.set_mood(PetMood.POUT, hold_sec=2.6, force=True)
            msg = f"唔…居然被人类拿下这分了（{p_score}:{l_score}），再来！"
            if is_record and rally >= 4:
                msg = f"新纪录 {rally} 拍！这球算人类赢（{p_score}:{l_score}）~"
            self._speak_text_bubble(msg, PetMood.POUT, 2.2)
        else:
            self.audio.play_chime()
            self.animator.trigger_cheer(2.0)
            self.pet.spawn_celebration_hearts()
            msg = f"嘻嘻，这球我得分啦（{p_score}:{l_score}）~"
            if is_record and rally >= 4:
                msg = f"新纪录 {rally} 拍！我拿下这分喽（{p_score}:{l_score}）~"
            self._speak_text_bubble(msg, PetMood.CHEER, 2.2)

    def _handle_badminton_match_finished(self, player_won: bool, p_score: int, l_score: int, best_rally: int) -> None:
        self.store.record_badminton_match(player_won, best_rally)
        if self._drawer is not None and self._drawer.isVisible():
            self._refresh_bond_ui()
        self.audio.play_chime()
        if player_won:
            self.animator.set_mood(PetMood.POUT, hold_sec=4.0, force=True)
            self.pet.spawn_emote("💢")
            self._speak_text_bubble(
                f"唔…竟然被人类 {p_score}:{l_score} 赢下本局了！点「再来一局」，我要扳回来！",
                PetMood.POUT,
                4.0,
            )
        else:
            self.animator.trigger_cheer(3.6)
            self.pet.spawn_celebration_hearts()
            self._speak_text_bubble(
                f"耶！{p_score}:{l_score} 我赢下这局啦~ 人类还要再来一局吗？",
                PetMood.CHEER,
                3.8,
            )

    def _handle_badminton_stopped(self) -> None:
        self.pet.set_badminton_mode(False)
        self.audio.set_keep_awake(False)
        self.bubble.set_click_through(False)
        self._refresh_bond_ui()
        self._sync_drawer_modes()
        self.audio.play_swoosh()

    def _open_minigame_dialog(self) -> None:
        self.audio.play_swoosh()
        if self._minigame_dialog is None:
            from ui.minigame_dialog import MiniGameDialog

            self._minigame_dialog = MiniGameDialog(
                on_rps_choice=self._handle_rps_choice,
                on_quiz_answer=self._handle_quiz_answer,
            )
        st = self.store.get_state()
        self._minigame_dialog.sync_bond(st)
        anchor = (
            QRectF(self._drawer.geometry())
            if self._drawer is not None and self._drawer.isVisible()
            else QRectF(self.pet.geometry())
        )
        scr = QGuiApplication.screenAt(anchor.center().toPoint()) or self.pet.screen() or QGuiApplication.primaryScreen()
        screen = scr.availableGeometry() if scr else QRectF(0, 0, 1920, 1080)
        self._minigame_dialog.show_beside(anchor, QRectF(screen))

    def _handle_rps_choice(self, choice: str) -> None:
        st_before = self.store.get_state()
        res = play_rps(choice, satiety=st_before.satiety)
        if res.outcome == "win":
            self._rps_streak += 1
        elif res.outcome == "lose":
            self._rps_streak = 0
        st, leveled = self.store.record_minigame(
            kind="rps",
            outcome=res.outcome,
            xp_delta=res.xp_delta,
            mood_delta=res.mood_delta,
            satiety_delta=res.satiety_delta,
        )
        self.audio.play_chime()
        self.animator.set_mood(res.mood, hold_sec=3.6, force=True)
        if res.outcome == "lose":
            self.pet.spawn_celebration_hearts()
        elif res.outcome == "win":
            self.pet.spawn_emote("💢")
        else:
            self.pet.spawn_emote("♥")
        self._speak_text_bubble(res.reply, res.mood, 3.2)
        if leveled:
            self.pet.spawn_celebration_hearts()
        if self._minigame_dialog is not None:
            self._minigame_dialog.show_rps_result(res, st, self._rps_streak)
        self._refresh_bond_ui()

    def _handle_quiz_answer(self, q: QuizQuestion, chosen_idx: int) -> None:
        st_before = self.store.get_state()
        res = evaluate_quiz_answer(q, chosen_idx, satiety=st_before.satiety)
        self._quiz_streak = (self._quiz_streak + 1) if res.correct else 0
        st, leveled = self.store.record_minigame(
            kind="quiz",
            outcome="win" if res.correct else "lose",
            xp_delta=res.xp_delta,
            mood_delta=res.mood_delta,
            satiety_delta=res.satiety_delta,
        )
        self.audio.play_chime() if res.correct else self.audio.play_heartbeat()
        self.animator.set_mood(res.mood, hold_sec=3.6, force=True)
        if res.correct:
            self.pet.spawn_celebration_hearts()
        else:
            self.pet.spawn_emote("💢")
        self._speak_text_bubble(res.reply, res.mood, 3.4)
        if leveled:
            self.pet.spawn_celebration_hearts()
        if self._minigame_dialog is not None:
            self._minigame_dialog.show_quiz_result(q, chosen_idx, res, st, self._quiz_streak)
        self._refresh_bond_ui()

    def _handle_toggle_ball(self) -> None:
        if self._ball is not None and self._ball.isVisible():
            self._ball.dismiss()
            self._sync_drawer_modes()
            self.audio.play_swoosh()
            return
        self._ensure_full_mode_for_spatial()
        self._stop_active_modes(keep="ball")
        self.animator.clear_special_states()
        cx = self.pet.x() + self.pet.width() * 0.5
        cy = self.pet.y() + self.pet.height() * 0.5
        ball = self._ensure_ball()
        ball.spawn_near(cx, cy)
        self._sync_drawer_modes()
        self.audio.play_chime()
        self.animator.set_mood(PetMood.HAPPY, hold_sec=4.0, force=True)
        self._speak_text_bubble("来接球呀~", PetMood.HAPPY, 2.0)

    def _handle_ball_dismissed(self) -> None:
        if self.pet._ball_rally > 0 and not self.pet._ball_rest_handled:
            self.pet._ball_rest_handled = True
            ended_rally = self.pet._ball_rally
            self.pet._ball_rally = 0
            self._handle_ball_dropped(ended_rally)
        self.pet.set_ball_window(self._ball)
        self._sync_drawer_modes()

    def _handle_ball_juggled(self, rally: int) -> None:
        self.audio.play_chime()
        self.store.add_affection(2)
        if rally in (3, 5, 10, 20) or (rally >= 4 and rally % 5 == 0):
            _st, is_record = self.store.record_rally(rally)
            self.animator.trigger_cheer(2.4)
            self.pet.spawn_celebration_hearts()
            if is_record and rally >= 3:
                self._speak_text_bubble(f"新纪录，{rally} 连击！", PetMood.CHEER, 2.0)
            elif rally in (5, 10, 20):
                self._speak_text_bubble(f"{rally} 连击！", PetMood.CHEER, 2.0)
            self._refresh_bond_ui()

    def _handle_ball_dropped(self, rally: int) -> None:
        if rally > 0:
            self.store.record_rally(rally)
            self._refresh_bond_ui()

    def _handle_toggle_dance(self) -> None:
        active = not self.pet.is_dancing
        if active:
            self._ensure_full_mode_for_spatial()
            self._stop_active_modes(keep="dance")
            self.animator.clear_special_states()
        self.pet.set_dance_mode(active)
        self._sync_drawer_modes()
        self.audio.play_chime() if active else self.audio.play_swoosh()
        if active:
            self.pet.spawn_celebration_hearts()
            self.pet.spawn_emote("♪")

    def _handle_draw_fortune(self) -> None:
        today = datetime.date.today().isoformat()
        first_today = self._fortune_drawn_date != today
        card = draw_fortune(daily=first_today, date_str=today)
        if not first_today and card.title == self._last_fortune_title:
            for _ in range(6):
                cand = draw_fortune(daily=False)
                if cand.title != self._last_fortune_title:
                    card = cand
                    break
        self._fortune_drawn_date = today
        self._last_fortune_title = card.title
        self.store.record_fortune()
        self.audio.play_chime()
        self.pet.spawn_celebration_hearts()
        self.animator.set_mood(card.mood, hold_sec=6.0, force=True)
        msg = f"【{card.title} · {card.luck_level}】\n{card.luna_quote}"
        self._speak_text_bubble(msg, card.mood, 5.5)
        self._refresh_bond_ui()

    def _handle_daily_checkin(self) -> None:
        st, is_new, _bonus_xp = self.store.daily_checkin()
        self.audio.play_chime()
        if is_new:
            self.animator.trigger_cheer(3.2)
            self.pet.spawn_celebration_hearts()
            self._speak_text_bubble(f"第 {st.checkin_streak} 天陪在你身边啦~", PetMood.CHEER, 3.2)
        else:
            self._speak_text_bubble("今天已经约好啦，明天也要来哦~", PetMood.SHY, 2.6)
        self._refresh_bond_ui()

    def _handle_toy_caught(self) -> None:
        self._sync_drawer_modes()
        self.audio.play_chime()
        self.store.add_affection(6, event="pat")
        self._refresh_bond_ui()
        self._play_event_line("toy_catch", "抓到蝴蝶啦，人类快夸夸我，我的反应很快吧？", PetMood.HAPPY, 3.4)

    def _handle_set_alarm(self, label: str, minutes: int) -> None:
        self.audio.play_chime()
        self._alarm_label = label
        self._alarm_at = time.time() + minutes * 60
        if not self._countdown_timer.isActive():
            self._countdown_timer.start()
        if self._drawer is not None:
            self._drawer.set_alarm_status(f"⏰ {minutes} 分钟后提醒：{label}", active=True)
        self._speak_text_bubble(f"记好啦，{minutes} 分钟后喊你~", PetMood.HAPPY, 2.4)

    def _handle_cancel_alarm(self) -> None:
        self._alarm_at = None
        self._alarm_label = ""
        self.audio.play_swoosh()
        if self._drawer is not None:
            self._drawer.set_alarm_status("已取消倒计时闹钟", active=False)

    def _handle_toggle_mood_lock(self, locked: bool) -> None:
        self._mood_locked = bool(locked)
        if locked:
            self.animator.set_locked_mood(self.animator.mood)
        else:
            self.animator.set_locked_mood(None)

    def _save_config(self, patch: dict) -> None:
        clean_patch = dict(patch)
        raw_url = str(clean_patch.get("api_base_url", self.cfg.api_base_url) or "").strip()
        if raw_url:
            raw_model = str(clean_patch.get("model", "") or "").strip()
            inferred = infer_default_model(raw_url, raw_model)
            if inferred:
                clean_patch["model"] = inferred
                clean_patch["vision_model"] = inferred
        cfg = self.store.update_config(**clean_patch)
        self._apply_config(cfg)
        if self._drawer is not None:
            self._drawer.load_config(cfg, force_api=True)
        if cfg.tts_mode != "gpu":
            self.voices.unload_gpu()
        self.audio.play_chime()
        self.pet.spawn_emote("✨")

    def _refresh_bond_ui(self) -> None:
        st = self.store.get_state()
        focus = self.watcher.focus_state()
        self.pet.set_hud_info(st.level, st.title, st.affection_xp, focus)
        if self._drawer is not None:
            self._drawer.update_bond(st)
            self._drawer.update_focus(focus)
        if self._minigame_dialog is not None:
            self._minigame_dialog.sync_bond(st)

    def _play_prebaked_line(
        self,
        line_id: str,
        custom_bubble_text: Optional[str] = None,
        override_mood: bool = True,
    ) -> None:
        vl = self.voices.get_line(line_id)
        if not vl:
            return
        self.store.unlock_line(vl.id)
        if override_mood:
            self.animator.set_mood(vl.mood, hold_sec=max(4.0, vl.duration + 1.5))
            bubble_mood = vl.mood
        else:
            bubble_mood = self.animator.mood
        path = self.voices.line_path(vl.id)
        dur = vl.duration
        if path is not None:
            try:
                self.audio.play_voice_file_async(path)
            except Exception:
                pass
        shown = custom_bubble_text or vl.text
        self._last_spoken_text = shown
        self._last_spoken_mood = bubble_mood
        self._last_spoken_line_id = vl.id
        if self._drawer is not None:
            self._drawer.set_active_voice_id(vl.id)
        self._speak_text_bubble(shown, bubble_mood, dur)
        self._refresh_bond_ui()

    def _speak_text_bubble(self, text: str, mood: PetMood, dur: float) -> None:
        cx, ty = self.pet.anchor_point_global()
        self.bubble.set_anchor(cx, ty, self.pet.anchor_bottom_global())
        self.bubble.show_speech(text, mood, dur)

    def _on_speech_started(self, text: str, mood_val: str, dur: float) -> None:
        mood = PetMood(mood_val) if mood_val in {m.value for m in PetMood} else PetMood.IDLE
        self._last_spoken_text = text
        self._last_spoken_mood = mood
        self.animator.set_mood(mood, hold_sec=max(4.2, dur + 1.5))
        self._speak_text_bubble(text, mood, dur)

    def _speak_dynamic_async(self, text: str, mood: PetMood, matched_line_id: Optional[str] = None) -> None:
        self._last_spoken_line_id = matched_line_id
        def _worker() -> None:
            path: Optional[pathlib.Path] = None
            if matched_line_id:
                path = self.voices.line_path(matched_line_id)
            if path is None:
                path = self.voices.synthesize_dynamic(text, mood, self.cfg.tts_mode)
            dur = max(2.2, len(text) * 0.16)
            if path is not None:
                try:
                    dur = self.audio.play_voice_file(path)
                except Exception:
                    pass
            self.bus.speech_started.emit(text, mood.value, dur)

        threading.Thread(target=_worker, daemon=True).start()

    def _replay_last_speech(self) -> None:
        if self._last_spoken_line_id:
            self._play_prebaked_line(self._last_spoken_line_id)
        elif self._last_spoken_text:
            self._speak_dynamic_async(self._last_spoken_text, self._last_spoken_mood)

    def _handle_headpat(self) -> None:
        self.audio.play_chime()
        st, leveled = self.store.add_affection(5, event="pat")
        self._refresh_bond_ui()
        if leveled:
            self.pet.spawn_celebration_hearts()
            self._play_event_line(
                "level_up",
                f"「{st.title}」……我们又更近一步啦~",
                PetMood.HAPPY,
                3.2,
            )
            return
        if self.can_speak_action("pat"):
            vl = self.voices.pick_by_category("pat")
            if vl:
                self._play_prebaked_line(vl.id)

    def _handle_poke(self, stage: int) -> None:
        if stage == 4:
            self._trigger_blood_moon()
            return
        self.audio.play_heartbeat()
        self.store.add_affection(2)
        self._refresh_bond_ui()
        if self.can_speak_action("poke"):
            self._play_prebaked_line(f"poke_{stage}")

    def _trigger_blood_moon(self) -> None:
        self._stop_active_modes()
        self._sync_drawer_modes()
        self.audio.play_chainsaw()
        self.pet.trigger_blood_moon_fx()
        vl = self.voices.pick_by_category("yandere")
        if vl:
            self._play_prebaked_line(vl.id)

    def _handle_drag_start(self) -> None:
        self._sync_drawer_modes()
        self.audio.play_swoosh()
        now = time.time()
        if self.can_speak_action("drag", now):
            self._play_prebaked_line("drag_1" if int(now) % 2 == 0 else "drag_2")
        else:
            sr = self.pet._sprite_rect()
            self.pet.spawn_emote("！？")

    def _handle_drag_end(self) -> None:
        self.store.update_config(pos_x=self.pet.x(), pos_y=self.pet.y())
        now = time.time()
        recent_drag_voice = (now - self._action_voice_ts.get("drag", -1e9)) < 8.0
        if not self.audio.is_speaking and not recent_drag_voice and self.can_speak_action("drop", now):
            self._play_prebaked_line("drop_1")

    def _handle_right_click(self, global_pos: QPointF) -> None:
        self.audio.play_swoosh()
        self._ensure_radial().popup_at(global_pos)

    def _handle_radial_action(self, key: str) -> None:
        if key == "peek":
            self._handle_screen_peek()
        elif key == "blood_moon":
            self._trigger_blood_moon()
        elif key == "feed":
            self._handle_feed_snack(random.choice(("cake", "macaron", "tomato", "tea")))
        else:
            self._open_drawer(key)

    def _handle_feed_snack(self, kind: str) -> None:
        self._stop_active_modes()
        self._sync_drawer_modes()
        self.audio.play_chime()
        self.pet.trigger_eat(kind)
        st, leveled = self.store.add_affection(8, event="feed")
        self._refresh_bond_ui()
        if leveled:
            self.pet.spawn_celebration_hearts()
            self._play_event_line(
                "level_up",
                f"「{st.title}」……我们又更近一步啦~",
                PetMood.EAT,
                3.2,
            )
            return
        snack_voice = {
            "cake": "feed_cake",
            "macaron": "feed_macaron",
            "tomato": "feed_tomato",
            "tea": "feed_tea",
        }.get(kind, "feed_cake")
        if self.voices.get_line(snack_voice) is not None:
            self._play_prebaked_line(snack_voice)
        else:
            self._speak_text_bubble("热乎乎的绯红玫瑰红茶，喝完心里暖暖的，谢谢人类。", PetMood.EAT, 3.2)

    def _handle_set_accessory(self, aid: str) -> None:
        clicked = resolve_default_accessory(aid)
        if clicked == AccessoryId.NONE:
            new_accs = []
            cfg = self.store.update_config(accessories=[], accessory="none")
            self._apply_config(cfg)
            self.audio.play_swoosh()
            self._play_prebaked_line("acc_remove")
            return

        cur = resolve_accessories(self.cfg.accessories, self.cfg.accessory)
        if clicked in cur:
            new_accs = [a for a in cur if a != clicked]
            cfg = self.store.update_config(
                accessories=[a.value for a in new_accs],
                accessory=new_accs[0].value if new_accs else "none",
            )
            self._apply_config(cfg)
            if not new_accs:
                self.audio.play_swoosh()
                self._play_prebaked_line("acc_remove")
            else:
                self.audio.play_swoosh()
            return

        new_accs = resolve_accessories([*(a.value for a in cur), clicked.value])
        cfg = self.store.update_config(
            accessories=[a.value for a in new_accs],
            accessory=new_accs[0].value if new_accs else "none",
        )
        self._apply_config(cfg)
        self.audio.play_chime()
        self.pet.spawn_celebration_hearts()
        if clicked == AccessoryId.MOON_HALO:
            self._play_prebaked_line("acc_santa")
        else:
            self._play_prebaked_line("acc_wear")

    def _handle_cute_action(self, action: str) -> None:
        if action == "desk_mode":
            self._handle_toggle_desk_mode()
        elif action == "desk_mode_on":
            if not self.pet.is_desk_mode:
                self._handle_toggle_desk_mode()
        elif action == "full_mode":
            if self.pet.is_desk_mode:
                self._handle_toggle_desk_mode()
        elif action == "music_react":
            self._handle_toggle_music_react()
        elif action == "perch":
            self._ensure_full_mode_for_spatial()
            if self.pet.perch_on_foreground_window():
                self._stop_active_modes(keep="perch")
                self._sync_drawer_modes()
                self.audio.play_chime()
                self._play_prebaked_line("action_perch")
            else:
                self._speak_text_bubble("没有能坐的小窗口呢…", PetMood.POUT, 2.2)
        elif action == "edge_peek":
            self._ensure_full_mode_for_spatial()
            self._stop_active_modes(keep="edge_peek")
            self.audio.play_swoosh()
            self.pet.trigger_edge_peek()
            self._sync_drawer_modes()
            self._play_prebaked_line("action_peek")
        elif action == "toy":
            self._handle_toggle_toy()
        elif action == "laser":
            self._handle_toggle_laser()
        elif action == "badminton":
            self._handle_toggle_badminton()
        elif action == "toggle_rain":
            self._handle_toggle_rain()
        elif action == "minigame":
            self._open_minigame_dialog()
        elif action == "waltz":
            self._ensure_full_mode_for_spatial()
            self._stop_active_modes()
            self._sync_drawer_modes()
            self.audio.play_chime()
            self.pet.trigger_waltz(6.5)
            if self.can_speak_action("waltz"):
                self._play_prebaked_line("action_patrol")
        elif action == "hug_homu":
            self._ensure_full_mode_for_spatial()
            self._stop_active_modes()
            self._sync_drawer_modes()
            self.audio.play_chime()
            self.pet.trigger_hug_homu(5.5)
            if self.can_speak_action("hug_homu"):
                self._play_prebaked_line("pat_2" if int(time.time()) % 2 == 0 else "pat_1", override_mood=False)
        elif action == "wave":
            self._stop_active_modes()
            self._sync_drawer_modes()
            self.audio.play_chime()
            self.pet.trigger_wave(3.0)
        elif action == "twirl":
            self._stop_active_modes()
            self._sync_drawer_modes()
            self.audio.play_swoosh()
            self.pet.trigger_twirl(1.5)
            self.pet.spawn_celebration_hearts()
        elif action == "stretch":
            self._stop_active_modes()
            self._sync_drawer_modes()
            self.audio.play_chime()
            self.pet.trigger_stretch(2.6)
        elif action == "ball":
            self._handle_toggle_ball()
        elif action == "dance":
            self._handle_toggle_dance()
        elif action == "fortune":
            self._handle_draw_fortune()
        elif action == "checkin":
            self._handle_daily_checkin()
        elif action == "mirror":
            cfg = self.store.update_config(facing_left=not self.cfg.facing_left)
            self._apply_config(cfg)
            self.audio.play_swoosh()
            self.pet.spawn_emote("✨")
        elif action == "toggle_patrol":
            if not self.cfg.patrol_enabled:
                self._ensure_full_mode_for_spatial()
            cfg = self.store.update_config(patrol_enabled=not self.cfg.patrol_enabled)
            self._apply_config(cfg)
            if cfg.patrol_enabled:
                self.audio.play_chime()
                self.pet.spawn_emote("♪")
            else:
                self.audio.play_swoosh()
        elif action == "blood_moon":
            self._trigger_blood_moon()

    def _handle_drag_perched(self) -> None:
        self.audio.play_chime()
        self.store.update_config(pos_x=self.pet.x(), pos_y=self.pet.y())
        if self.can_speak_action("perch"):
            self._play_prebaked_line("action_perch")

    def _handle_edge_peeked(self) -> None:
        self.audio.play_swoosh()
        self.store.update_config(pos_x=self.pet.x(), pos_y=self.pet.y())
        if self.can_speak_action("peek"):
            self._play_prebaked_line("action_peek")

    def _handle_peek_return(self) -> None:
        self.audio.play_chime()
        if self.can_speak_action("peek"):
            self._play_prebaked_line("action_peek_found")

    def _handle_preview_mood(self, mood_val: str) -> None:
        try:
            mood = PetMood(mood_val)
        except ValueError:
            return
        # Reset transient overlays & active play modes first so ANY mood transition works cleanly!
        self._stop_active_modes()
        self.animator.clear_special_states()
        self._sync_drawer_modes()

        if mood == PetMood.YANDERE:
            self.audio.play_chainsaw()
            self.pet.trigger_blood_moon_fx()
        elif mood == PetMood.EAT:
            self.pet.trigger_eat("cake")
        elif mood == PetMood.SIT:
            self.animator.set_mood(PetMood.SIT, hold_sec=8.5, force=True)
            self.pet.spawn_emote("♪")
        elif mood == PetMood.DRAG:
            self.animator.set_mood(PetMood.DRAG, hold_sec=9.0, force=True)
            self.pet.spawn_emote("！？")
        elif mood == PetMood.CHEER:
            self.animator.trigger_cheer(6.5)
            self.pet.spawn_celebration_hearts()
        else:
            self.animator.set_mood(mood, hold_sec=8.5, force=True)
            self.pet.spawn_emote("✨")

        if self._mood_locked:
            self.animator.set_locked_mood(mood)
        if self._drawer is not None:
            self._drawer.highlight_mood(mood.value)

    def _handle_test_api(self, url: str, key: str, model: str) -> None:
        clean_url = url.strip()
        clean_key = key.strip()
        clean_model = model.strip()
        if not clean_key and clean_url and clean_url == self.cfg.api_base_url.strip():
            clean_key = self.store.effective_api_key()
        temp_cfg = replace(
            self.cfg,
            api_base_url=clean_url,
            api_key=clean_key,
            model=clean_model,
        )

        def _worker() -> None:
            ok, msg = self.brain.test_connection(temp_cfg, clean_key)
            self.bus.api_test_finished.emit(ok, msg)

        threading.Thread(target=_worker, daemon=True).start()

    def _on_api_test_finished(self, ok: bool, msg: str) -> None:
        if self._drawer is not None:
            self._drawer.set_api_test_result(ok, msg)

    def _handle_fetch_models(self, url: str, key: str) -> None:
        clean_url = url.strip()
        clean_key = key.strip()
        if not clean_key and clean_url and clean_url == self.cfg.api_base_url.strip():
            clean_key = self.store.effective_api_key()
        self._models_fetch_seq += 1
        seq = self._models_fetch_seq

        def _worker() -> None:
            ok, models, msg = self.brain.list_models(clean_url, clean_key)
            self.bus.api_models_fetched.emit(seq, ok, models, msg)

        threading.Thread(target=_worker, daemon=True).start()

    def _on_api_models_fetched(self, seq: int, ok: bool, models: object, msg: str) -> None:
        if seq != self._models_fetch_seq:
            return
        if self._drawer is not None:
            self._drawer.set_fetched_models(ok, list(models) if isinstance(models, list) else [], msg)

    def _apply_effective_weather(self) -> None:
        mode = str(getattr(self.cfg, "weather_mode", "auto") or "auto").strip().lower()
        if mode == "auto":
            visual = self._live_weather_snap.condition if (self._live_weather_snap and self._live_weather_snap.ok) else "clear"
            if visual == "cloudy":
                visual = "clear"
        elif mode in ("clear", "rain", "snow", "off"):
            visual = mode
        else:
            visual = "clear"
        self._effective_weather = visual
        self.pet.set_weather_effect(visual)
        phase = compute_day_phase(datetime.datetime.now().hour)
        self.pet.set_night_ambient(phase in ("evening", "late_night", "midnight"))
        self._sync_weather_ui()

    def _sync_weather_ui(self) -> None:
        if self._drawer is None:
            return
        mode = str(getattr(self.cfg, "weather_mode", "auto") or "auto").strip().lower()
        if mode != "auto":
            labels = {
                "clear": "已手动锁定：☀️ 晴朗微风",
                "rain": "已手动切换：🌧 下雨（绯红小伞 + 雨丝）",
                "snow": "已手动切换：❄️ 下雪（微雪特效）",
                "off": "已关闭额外天气特效",
            }
            self._drawer.set_weather_status(labels.get(mode, "晴朗"), ok=True)
            return
        snap = self._live_weather_snap
        if snap is None:
            self._drawer.set_weather_status("自动模式：等待获取实况天气…", ok=True)
        elif snap.ok:
            temp_part = f" {snap.temp_c:.0f}°C" if snap.temp_c is not None else ""
            city_part = f"{snap.city} · " if snap.city else ""
            self._drawer.set_weather_status(f"实况：{city_part}{snap.description_zh}{temp_part} ({snap.source})", ok=True)
        else:
            self._drawer.set_weather_status(snap.error or "实况获取失败，暂按晴朗微风展示", ok=False)

    def _refresh_weather_async(self, force: bool = False, city_override: Optional[str] = None) -> None:
        city = (self.cfg.weather_city if city_override is None else city_override).strip()
        if not force and self.cfg.weather_mode != "auto":
            return
        if self._weather_fetching:
            return
        now = time.time()
        if not force and (now - self._last_weather_fetch_ts) < 1700.0:
            return
        self._weather_fetching = True
        self._last_weather_fetch_ts = now
        if self._drawer is not None:
            self._drawer.set_weather_status("⏳ 正在刷新实时天气…", ok=True)

        def _worker() -> None:
            snap = fetch_weather(city=city)
            self.bus.weather_fetched.emit(snap)

        threading.Thread(target=_worker, daemon=True).start()

    def _on_weather_fetched(self, snap: object) -> None:
        self._weather_fetching = False
        if isinstance(snap, WeatherSnapshot):
            self._live_weather_snap = snap
        self._apply_effective_weather()

    def _check_update_async(self, manual: bool = False) -> None:
        if not manual and not getattr(self.cfg, "auto_check_updates", True):
            return
        if self._update_checking:
            return
        self._update_checking = True
        if self._drawer is not None:
            self._drawer.set_update_checking()

        def _worker() -> None:
            info = check_github_update(current_version=APP_VERSION)
            self.bus.update_check_finished.emit(info, manual)

        threading.Thread(target=_worker, daemon=True).start()

    def _on_update_check_finished(self, info: object, manual: bool) -> None:
        self._update_checking = False
        if not isinstance(info, UpdateInfo):
            return
        self._latest_update_info = info
        if self._drawer is not None:
            self._drawer.set_update_result(info)
        if info.ok and info.has_update:
            self.pet.spawn_celebration_hearts()
            self._speak_text_bubble(
                f"发现新版本 {info.latest_version} 啦！打开「调律」里的更新按钮就能去下载~",
                PetMood.HAPPY,
                4.5,
            )
        elif manual:
            if info.ok:
                self._speak_text_bubble(f"当前已是最新版本 {info.latest_version} 啦~", PetMood.HAPPY, 2.8)
            else:
                self._speak_text_bubble(info.error or "暂时连不上 GitHub，稍后再试试吧~", PetMood.POUT, 3.0)

    def _present_festival_event(self, ev: FestivalEvent, award_xp: bool, play_wave: bool) -> None:
        if award_xp:
            self.store.mark_festival_celebrated(ev.key)
        if play_wave:
            self.pet.trigger_wave(2.8)
        self.audio.play_chime()
        self.pet.spawn_festival_celebration(ev.emote)
        bubble_msg = f"【{ev.title}】\n{ev.message}"
        if ev.voice_line_id:
            self._play_event_line(ev.voice_line_id, bubble_msg, ev.mood, 5.2, custom_bubble_text=bubble_msg)
        else:
            self.animator.set_mood(ev.mood, hold_sec=5.5, force=True)
            self._speak_text_bubble(bubble_msg, ev.mood, 5.2)
        self._refresh_bond_ui()

    def _trigger_festival_if_due(self) -> None:
        ev = check_special_day(datetime.date.today(), self.cfg.user_birthday)
        if ev is None:
            return
        if self.store.get_state().last_festival_key == ev.key:
            return
        self._present_festival_event(ev, award_xp=True, play_wave=True)

    def _handle_set_weather_mode(self, mode: str) -> None:
        clean = str(mode or "auto").strip().lower()
        if clean not in ("auto", "clear", "rain", "snow", "off"):
            clean = "auto"
        cfg = self.store.update_config(weather_mode=clean)
        self._apply_config(cfg)
        self.audio.play_swoosh() if clean == "off" else self.audio.play_chime()

    def _handle_patch_env_config(self, patch: dict) -> None:
        if not patch:
            return
        cfg = self.store.update_config(**patch)
        self._apply_config(cfg)

    def _handle_toggle_rain(self) -> None:
        cur_mode = str(getattr(self.cfg, "weather_mode", "auto") or "auto").strip().lower()
        if self._effective_weather == "rain":
            restore = self._before_rain_mode if self._before_rain_mode in ("clear", "off") else "off"
            cfg = self.store.update_config(weather_mode=restore)
            self._apply_config(cfg)
            self.audio.play_swoosh()
            self._speak_text_bubble("雨停了，把小伞先收好啦~", PetMood.HAPPY, 2.2)
        else:
            self._before_rain_mode = cur_mode if cur_mode in ("clear", "off") else "clear"
            cfg = self.store.update_config(weather_mode="rain")
            self._apply_config(cfg)
            self.audio.play_chime()
            self._speak_text_bubble("撑起哥特小伞陪你听雨~", PetMood.HAPPY, 2.4)

    def _handle_festival_preview(self) -> None:
        ev = check_special_day(datetime.date.today(), self.cfg.user_birthday)
        if ev is not None:
            is_first = self.store.get_state().last_festival_key != ev.key
            self._present_festival_event(ev, award_xp=is_first, play_wave=True)
            return
        preview = FestivalEvent(
            key="preview",
            title="🎂 生日与节日彩蛋预览",
            mood=PetMood.CHEER,
            message="在「调律」填上你的生日 (MM-DD) 并保存，生日和节日当天一睁眼就能收到我的专属惊喜哦~",
            emote="🎉",
        )
        self._present_festival_event(preview, award_xp=False, play_wave=True)

    def _open_persona_editor(self) -> None:
        self.audio.play_swoosh()
        if self._persona_dialog is None:
            from ui.persona_dialog import PersonaEditorDialog

            self._persona_dialog = PersonaEditorDialog(on_save_persona=self._handle_save_persona)
        self._persona_dialog.load_prompt(self.cfg.custom_system_prompt)
        anchor = (
            QRectF(self._drawer.geometry())
            if self._drawer is not None and self._drawer.isVisible()
            else QRectF(self.pet.geometry())
        )
        scr = QGuiApplication.screenAt(anchor.center().toPoint()) or self.pet.screen() or QGuiApplication.primaryScreen()
        screen = scr.availableGeometry() if scr else QRectF(0, 0, 1920, 1080)
        self._persona_dialog.show_beside(anchor, QRectF(screen))

    def _handle_save_persona(self, custom_prompt: str) -> None:
        cfg = self.store.update_config(custom_system_prompt=custom_prompt.strip())
        self._apply_config(cfg)
        self.audio.play_chime()
        self.pet.spawn_emote("✨")
        msg = "新的人设记住啦，人类~" if custom_prompt.strip() else "恢复原本的月下啦，人类~"
        self._speak_text_bubble(msg, PetMood.HAPPY, 2.4)

    def _open_drawer(self, tab_key: str) -> None:
        self.audio.play_swoosh()
        drawer = self._ensure_drawer()
        self._refresh_bond_ui()
        sr = self.pet.geometry()
        scr = QGuiApplication.screenAt(sr.center()) or self.pet.screen() or QGuiApplication.primaryScreen()
        screen = scr.availableGeometry() if scr else QRectF(0, 0, 1920, 1080)
        drawer.show_beside(QRectF(sr), QRectF(screen), tab_key=tab_key)
        if not self._metrics_timer.isActive():
            self._metrics_timer.start()
        self._sample_metrics()

    def _handle_user_chat(self, user_text: str) -> None:
        if self._drawer is not None:
            self._drawer.append_chat_message("user", user_text)
        cfg = self.store.get_config()
        api_key = self.store.effective_api_key()
        state = self.store.get_state()

        def _worker() -> None:
            reply = self.brain.chat(user_text, cfg, api_key, state)
            self.store.append_chat(user_text, reply.text, reply.mood.value)
            self.store.add_affection(6, event="chat", line_id=reply.matched_line_id)
            self.bus.chat_reply_ready.emit(reply)

        threading.Thread(target=_worker, daemon=True).start()

    def _on_chat_reply_ready(self, reply: ChatReply) -> None:
        if self._drawer is not None:
            self._drawer.append_chat_message("assistant", reply.text)
            effective_model = infer_default_model(self.cfg.api_base_url, self.cfg.model)
            configured = is_api_configured(self.cfg.api_base_url, self.store.effective_api_key())
            if reply.error:
                self._drawer.set_ai_mode(configured, effective_model, error_hint=reply.error)
                self._drawer.set_api_test_result(False, f"最近一次调用失败：{reply.error}")
            elif reply.source in ("llm", "vision"):
                self._drawer.set_ai_mode(True, effective_model)
        self._refresh_bond_ui()
        self._speak_dynamic_async(reply.text, reply.mood, reply.matched_line_id)

    def _handle_screen_peek(self) -> None:
        self.audio.play_heartbeat()
        cfg = self.store.get_config()
        api_key = self.store.effective_api_key()

        def _worker() -> None:
            b64, snap = capture_screen_jpeg()
            reply = self.brain.peek_screen(b64, snap, cfg, api_key)
            self.bus.chat_reply_ready.emit(reply)

        threading.Thread(target=_worker, daemon=True).start()

    def _start_focus(self, minutes: int) -> None:
        self.watcher.start_focus(minutes)
        self._watch_timer.setInterval(3000)
        if not self._countdown_timer.isActive():
            self._countdown_timer.start()
        self._refresh_bond_ui()
        self._play_prebaked_line("focus_start")

    def _stop_focus(self) -> None:
        self.watcher.stop_focus()
        self._watch_timer.setInterval(4000)
        if self._alarm_at is None:
            self._countdown_timer.stop()
        self._refresh_bond_ui()
        self._speak_text_bubble("歇一会儿吧，人类~", PetMood.IDLE, 2.2)

    def _trigger_alarm_due(self) -> None:
        msg = self._alarm_label or "时间到啦"
        self._alarm_at = None
        self._alarm_label = ""
        self.audio.play_chime()
        self.pet.spawn_celebration_hearts()
        if self._drawer is not None:
            self._drawer.set_alarm_status("闹钟已触发，可以设定下一个提醒~", active=False)
        if self.cfg.tts_mode == "pack_only" or self.voices.get_line("alarm_ring") is not None:
            self._play_event_line(
                "alarm_ring",
                f"人类！你让我提醒你的「{msg}」时间到啦，快去处理吧！",
                PetMood.HAPPY,
                4.0,
                custom_bubble_text=f"人类！你让我提醒你的「{msg}」时间到啦！",
            )
        else:
            self._speak_dynamic_async(f"人类！你让我提醒你的「{msg}」时间到啦，快去处理吧！", PetMood.HAPPY)

    def _on_countdown_tick(self) -> None:
        focus = self.watcher.focus_state()
        st = self.store.get_state()
        self.pet.set_hud_info(st.level, st.title, st.affection_xp, focus)
        if focus.active:
            self.pet.update()
        if self._drawer is not None:
            self._drawer.update_focus(focus)
            if self._alarm_at is not None:
                rem = max(0, int(round(self._alarm_at - time.time())))
                m, s = divmod(rem, 60)
                self._drawer.set_alarm_status(f"⏰ {m:02d}:{s:02d} 后提醒：{self._alarm_label}", active=True)

        if self._alarm_at is not None and time.time() >= self._alarm_at:
            self._trigger_alarm_due()
        if focus.completed:
            self._poll_desktop()
            return
        if not focus.active and self._alarm_at is None:
            self._countdown_timer.stop()

    def _poll_desktop(self) -> None:
        if (
            self.pet.is_badminton_mode
            and not self.watcher.focus_state().active
            and (self._alarm_at is None or time.time() < self._alarm_at)
        ):
            return
        snap, focus, line_id = self.watcher.poll(self.cfg.app_spy_enabled, self.cfg.app_spy_interval_sec)
        st = self.store.decay_care()
        self.pet.set_hud_info(st.level, st.title, st.affection_xp, focus)
        if self._drawer is not None:
            self._drawer.update_focus(focus)
            self._drawer.update_bond(st)
            if self._alarm_at is not None:
                rem = max(0, int(round(self._alarm_at - time.time())))
                m, s = divmod(rem, 60)
                self._drawer.set_alarm_status(f"⏰ {m:02d}:{s:02d} 后提醒：{self._alarm_label}", active=True)

        # Focus Guard events ALWAYS take priority and are never dropped by timers below
        if line_id == "focus_done":
            self._watch_timer.setInterval(4000)
            self.store.add_affection(35, event="focus", line_id=line_id)
            self.pet.spawn_celebration_hearts()
            self._play_prebaked_line(line_id)
            return
        if line_id == "focus_catch":
            self._stop_active_modes()
            self._sync_drawer_modes()
            self.pet.trigger_blood_moon_fx()
            self.audio.play_chainsaw()
            self._play_prebaked_line(line_id)
            return

        now = time.time()
        if self._alarm_at is not None and now >= self._alarm_at:
            self._trigger_alarm_due()
            return

        if self._next_water_ts is not None and now >= self._next_water_ts:
            self._next_water_ts = now + max(1, self.cfg.water_reminder_min) * 60
            self.audio.play_chime()
            self.pet.spawn_celebration_hearts()
            self._play_event_line("water_remind", "人类，坐太久了记得喝口水，起来活动一下肩膀哦。", PetMood.PAT, 4.0)
            return

        now_dt = datetime.datetime.now()
        if now_dt.hour != self._last_chime_hour:
            self._last_chime_hour = now_dt.hour
            if self.cfg.hourly_chime_enabled and now_dt.minute <= 1:
                self.audio.play_chime()
                if self.cfg.tts_mode == "pack_only":
                    self._play_event_line(
                        "hourly_chime",
                        f"现在是 {now_dt.hour} 点整啦，人类辛苦啦，记得休息一下眼睛哦。",
                        PetMood.IDLE,
                        4.0,
                        custom_bubble_text=f"现在是 {now_dt.hour} 点整啦，人类辛苦了，记得休息一下眼睛哦。",
                    )
                else:
                    self._speak_dynamic_async(f"现在是 {now_dt.hour} 点整啦，人类辛苦啦，记得适度休息哦。", PetMood.HAPPY)
                return

        playing_mode = (
            (self._ball is not None and self._ball.isVisible())
            or self.pet.is_toy_mode
            or self.pet.is_laser_mode
            or self.pet.is_badminton_mode
            or self.pet.is_dancing
            or self.pet._drag_active
            or self.animator.is_blood_moon
        )
        self.pet.set_fullscreen_throttled(False if playing_mode else is_foreground_fullscreen())

        phase = compute_day_phase(now_dt.hour)
        self.pet.set_night_ambient(phase in ("evening", "late_night", "midnight"))
        if self.cfg.weather_mode == "auto" and (now - self._last_weather_fetch_ts) >= 1800.0:
            self._refresh_weather_async(force=False)
        self._trigger_festival_if_due()

        if line_id:
            if line_id == "idle_sleepy":
                self._was_afk_sleepy = True
                if not playing_mode and not self.audio.is_speaking and self.can_speak_action("ambient"):
                    self._play_prebaked_line(line_id)
            elif not playing_mode and not self.audio.is_speaking and self.can_speak_action("ambient"):
                self._play_prebaked_line(line_id)
        elif snap.idle_seconds >= 180.0 and self._was_afk_sleepy:
            if not playing_mode and not self._mood_locked and not self.audio.is_speaking and self.animator.mood != PetMood.SLEEPY:
                self.animator.set_mood(PetMood.SLEEPY, hold_sec=10.0)
        elif snap.idle_seconds < 30.0 and self._was_afk_sleepy:
            self._was_afk_sleepy = False
            if self.animator.mood == PetMood.SLEEPY and not self._mood_locked and phase != "midnight":
                self.animator.set_mood(PetMood.IDLE, hold_sec=4.0, force=True)

        # Late-night (00:00–05:00) gentle sleepy companionship & caring sleep nudge
        if (
            getattr(self.cfg, "late_night_sleepy_enabled", True)
            and phase == "midnight"
            and not playing_mode
            and not self._mood_locked
            and not self.audio.is_speaking
        ):
            if self.animator.mood != PetMood.SLEEPY and not self.animator.has_timed_action and not self.pet._hovered:
                self.animator.set_mood(PetMood.SLEEPY, hold_sec=12.0)
            if (now - self._last_midnight_nudge_ts) >= 1500.0 and not self.pet._drag_active:
                self._last_midnight_nudge_ts = now
                if self.can_speak_action("midnight", now) and self.voices.get_line("greet_midnight") is not None:
                    self._play_prebaked_line("greet_midnight")
                else:
                    self._speak_text_bubble(
                        f"都已经凌晨 {now_dt.hour} 点啦…人类快去休息吧，月下会在梦里陪着你的~",
                        PetMood.SLEEPY,
                        4.2,
                    )

    def _sample_metrics(self) -> None:
        if self._drawer is None or not self._drawer.isVisible():
            self._metrics_timer.stop()
            return
        rss_mb = self._proc.memory_info().rss / (1024 * 1024)
        cpu_pct = self._proc.cpu_percent(interval=None) / max(1, psutil.cpu_count() or 1)
        self._drawer.update_metrics(rss_mb, cpu_pct, self.pet.current_fps, self.cfg.tts_mode == "gpu")

    def _toggle_visible(self) -> None:
        if self.pet.isVisible():
            self.pet.hide()
            self.bubble.hide()
            if self._butterfly is not None:
                self._butterfly.stop()
            if self._laser is not None:
                self._laser.stop()
            if self._badminton is not None:
                self._badminton.stop()
            if self._ball is not None:
                self._ball.dismiss()
            if self._drawer is not None:
                self._drawer.hide()
            self._metrics_timer.stop()
            if self._persona_dialog is not None:
                self._persona_dialog.hide()
            if self._minigame_dialog is not None:
                self._minigame_dialog.hide()
            if self._radial is not None:
                self._radial.hide()
        else:
            self.pet.show()
            self.pet.raise_()

    def _toggle_mute(self) -> None:
        cfg = self.store.update_config(muted=not self.cfg.muted)
        self._apply_config(cfg)

    def shutdown(self) -> None:
        self.pet.flush_pending_desk_inputs()
        self.store.update_config(pos_x=self.pet.x(), pos_y=self.pet.y())
        try:
            if self._audio_react is not None:
                self._audio_react.stop()
        except Exception:
            pass
        try:
            self._countdown_timer.stop()
        except Exception:
            pass
        try:
            self._metrics_timer.stop()
        except Exception:
            pass
        try:
            if self._butterfly is not None:
                self._butterfly.stop()
        except Exception:
            pass
        try:
            if self._laser is not None:
                self._laser.stop()
        except Exception:
            pass
        try:
            self.audio.set_keep_awake(False)
        except Exception:
            pass
        try:
            if self._badminton is not None:
                self._badminton.stop()
        except Exception:
            pass
        try:
            if self._ball is not None:
                self._ball.dismiss()
        except Exception:
            pass
        try:
            if self._persona_dialog is not None:
                self._persona_dialog.close()
        except Exception:
            pass
        try:
            if self._minigame_dialog is not None:
                self._minigame_dialog.close()
        except Exception:
            pass
        try:
            self._hotkeys.unregister()
        except Exception:
            pass
        self.audio.close()
        self.voices.shutdown()
        self.tray.hide()
        self.app.quit()


def _check_single_instance() -> Optional[QLocalServer]:
    probe = QLocalSocket()
    probe.connectToServer(SINGLE_INSTANCE_KEY)
    if probe.waitForConnected(250):
        probe.write(b"SHOW")
        probe.waitForBytesWritten(250)
        probe.close()
        return None
    QLocalServer.removeServer(SINGLE_INSTANCE_KEY)
    server = QLocalServer()
    server.listen(SINGLE_INSTANCE_KEY)
    return server


def main() -> int:
    os.chdir(EXE_DIR if IS_FROZEN else RESOURCE_ROOT)
    if sys.platform == "win32":
        os.environ.setdefault("QT_QPA_PLATFORM", "windows:fontengine=gdi")
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    app.setApplicationName("LunarVowDesktopPet")
    ico_path = RESOURCE_ROOT / "assets" / "lunar_vow.ico"
    if ico_path.exists():
        app.setWindowIcon(QIcon(str(ico_path)))

    server = _check_single_instance()
    if server is None:
        return 0

    ctrl = LunarVowController(app)

    def _on_new_conn() -> None:
        sock = server.nextPendingConnection()
        if sock:
            sock.close()
        ctrl.pet.summon_to_center()

    server.newConnection.connect(_on_new_conn)
    ctrl.start()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
