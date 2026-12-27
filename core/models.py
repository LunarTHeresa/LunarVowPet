"""Strongly typed domain models for Lunar Vow Desktop Pet."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional


class PetMood(str, Enum):
    """Canonical sprite and emotional states."""

    IDLE = "idle"
    HAPPY = "happy"
    SHY = "shy"
    YANDERE = "yandere"
    POUT = "pout"
    SLEEPY = "sleepy"
    PAT = "pat"
    DRAG = "drag"
    EAT = "eat"
    SIT = "sit"
    CHEER = "cheer"

    @property
    def label_zh(self) -> str:
        return {
            PetMood.IDLE: "月下守望",
            PetMood.HAPPY: "心意雀跃",
            PetMood.SHY: "绯红微醺",
            PetMood.YANDERE: "血月誓约",
            PetMood.POUT: "小小醋意",
            PetMood.SLEEPY: "微倦依偎",
            PetMood.PAT: "温柔眷恋",
            PetMood.DRAG: "悬空惊呼",
            PetMood.EAT: "开心干饭",
            PetMood.SIT: "乖巧晃腿",
            PetMood.CHEER: "星耀欢呼",
        }[self]


class PerfMode(str, Enum):
    """Adaptive rendering performance presets."""

    AUTO = "auto"   # 60 FPS active -> 24 FPS idle -> 5 FPS away
    ECO = "eco"     # 30 FPS active -> 12 FPS idle -> 3 FPS away, 40% particles
    ULTRA = "ultra" # Locked 60 FPS active/idle, 100% particles


class AccessoryId(str, Enum):
    """Head-tracked cute vector accessories."""

    NONE = "none"
    MOON_HALO = "moon_halo"
    CROWN = "crown"
    VELVET_BOW = "velvet_bow"
    HEAD_BAT = "head_bat"
    SUNGLASSES = "sunglasses"
    CAT_HEADPHONES = "cat_headphones"
    CRIMSON_ROSE = "crimson_rose"
    HOMU_PLUSH = "homu_plush"

    @property
    def label_zh(self) -> str:
        return {
            AccessoryId.NONE: "无头饰",
            AccessoryId.MOON_HALO: "绯红新月星环",
            AccessoryId.CROWN: "绯红小皇冠",
            AccessoryId.VELVET_BOW: "蕾丝蝴蝶结",
            AccessoryId.HEAD_BAT: "头顶小蝙蝠",
            AccessoryId.SUNGLASSES: "酷炫红眸墨镜",
            AccessoryId.CAT_HEADPHONES: "绯红猫耳耳机",
            AccessoryId.CRIMSON_ROSE: "绯红蔷薇花饰",
            AccessoryId.HOMU_PLUSH: "吼姆玩偶",
        }[self]


@dataclass
class AppConfig:
    """User-configurable runtime preferences."""

    api_base_url: str = ""
    api_key: str = ""
    model: str = ""
    vision_model: str = ""
    tts_mode: str = "pack_only"   # "pack_only" (0 VRAM/network) | "edge" | "gpu" (live clone)
    perf_mode: str = PerfMode.AUTO.value
    volume: float = 0.85
    scale: float = 1.0
    always_on_top: bool = True
    app_spy_enabled: bool = True
    app_spy_interval_sec: int = 90
    patrol_enabled: bool = False
    window_perch_enabled: bool = True
    edge_peek_enabled: bool = True
    accessory: str = "auto"       # "auto" (none) | AccessoryId.value (legacy single field)
    accessories: List[str] = field(default_factory=list)
    muted: bool = False
    pos_x: Optional[int] = None
    pos_y: Optional[int] = None
    gravity_enabled: bool = True
    typing_react_enabled: bool = True
    click_through_lock: bool = False
    water_reminder_min: int = 0
    hourly_chime_enabled: bool = False
    voice_cooldown_sec: int = 60
    facing_left: bool = False
    custom_system_prompt: str = ""
    auto_check_updates: bool = True
    weather_mode: str = "auto"   # "auto" | "clear" | "rain" | "snow" | "off"
    weather_city: str = ""
    user_birthday: str = ""      # "MM-DD", e.g. "05-20"
    late_night_sleepy_enabled: bool = True
    pet_mode: str = "full"       # "full" | "desk"
    desk_show_counter: bool = True
    desk_show_props: bool = True
    music_react_enabled: bool = True
    has_api_key: bool = False


@dataclass
class BondState:
    """Persistent affection progression, care meters, and chat memory."""

    affection_xp: int = 20
    level: int = 1
    title: str = "初遇月影"
    level_floor_xp: int = 0
    next_level_xp: int = 80
    satiety: int = 85
    mood_score: int = 90
    last_care_ts: float = 0.0
    total_pats: int = 0
    total_chats: int = 0
    total_feeds: int = 0
    focus_completed: int = 0
    last_checkin_date: str = ""
    checkin_streak: int = 0
    ball_best_rally: int = 0
    badminton_best_rally: int = 0
    badminton_wins: int = 0
    badminton_losses: int = 0
    total_fortunes: int = 0
    last_festival_key: str = ""
    rps_wins: int = 0
    rps_losses: int = 0
    rps_draws: int = 0
    quiz_correct: int = 0
    quiz_total: int = 0
    desk_counter_date: str = ""
    desk_today_keys: int = 0
    desk_today_clicks: int = 0
    desk_total_inputs: int = 0
    unlocked_lines: List[str] = field(default_factory=lambda: ["official_memory", "greet_hello"])
    chat_history: List[Dict[str, Any]] = field(default_factory=list)


@dataclass(frozen=True)
class VoiceLine:
    """Single pre-synthesized character voice line entry."""

    id: str
    category: str
    mood: PetMood
    text: str
    file: str
    duration: float


@dataclass
class DesktopSnapshot:
    """Foreground app, resource telemetry, and user idle snapshot."""

    process: str = ""
    title: str = ""
    category: str = "other"
    cpu_percent: float = 0.0
    ram_percent: float = 0.0
    battery_percent: Optional[int] = None
    battery_plugged: Optional[bool] = None
    idle_seconds: float = 0.0
    hour: int = 12
    is_christmas_eve: bool = False


@dataclass
class FocusState:
    """Vampire Focus Guard Pomodoro timer state."""

    active: bool = False
    remaining_sec: int = 0
    duration_min: int = 25
    completed: bool = False


@dataclass
class ChatReply:
    """Structured AI or offline persona response."""

    mood: PetMood
    text: str
    matched_line_id: Optional[str] = None
    source: str = "offline"
    error: str = ""
