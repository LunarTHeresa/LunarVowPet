"""Thread-safe atomic JSON store for AppConfig and BondState."""

from __future__ import annotations

import datetime
import json
import os
import pathlib
import threading
import time
from typing import Any, Dict, List, Optional, Sequence, Tuple

from core.models import AccessoryId, AppConfig, BondState
from core.paths import DATA_DIR

BOND_TIERS: List[Tuple[int, int, str]] = [
    (1, 0, "初遇月影"),
    (2, 80, "夜色同行"),
    (3, 200, "绯红凝视"),
    (4, 380, "心弦微颤"),
    (5, 620, "月下低语"),
    (6, 950, "蔷薇誓印"),
    (7, 1400, "永夜相伴"),
    (8, 2000, "血月同契"),
    (9, 2800, "偏执守护"),
    (10, 3800, "予爱以心"),
]


def compute_bond_tier(xp: int) -> Tuple[int, str, int, int]:
    """Compute (level, title, floor_xp, next_xp) from cumulative affection XP."""
    lvl, title, floor_xp = 1, BOND_TIERS[0][2], 0
    next_xp = BOND_TIERS[1][1]
    for idx, (tier_lvl, threshold, name) in enumerate(BOND_TIERS):
        if xp >= threshold:
            lvl, title, floor_xp = tier_lvl, name, threshold
            next_xp = BOND_TIERS[idx + 1][1] if idx + 1 < len(BOND_TIERS) else threshold
    return lvl, title, floor_xp, next_xp


ACCESSORY_DRAW_ORDER: Tuple[AccessoryId, ...] = (
    AccessoryId.MOON_HALO,
    AccessoryId.CAT_HEADPHONES,
    AccessoryId.CRIMSON_ROSE,
    AccessoryId.VELVET_BOW,
    AccessoryId.CROWN,
    AccessoryId.HEAD_BAT,
    AccessoryId.SUNGLASSES,
    AccessoryId.HOMU_PLUSH,
)
_ORDER_INDEX = {acc: i for i, acc in enumerate(ACCESSORY_DRAW_ORDER)}


def resolve_default_accessory(setting: str) -> AccessoryId:
    """Resolve configured accessory key cleanly, migrating legacy santa_hat to moon_halo."""
    if setting == "santa_hat":
        return AccessoryId.MOON_HALO
    if setting and setting != "auto":
        for acc in AccessoryId:
            if acc.value == setting:
                return acc
        return AccessoryId.NONE
    return AccessoryId.NONE


def resolve_accessories(raw_list: Optional[Sequence[str]], legacy_setting: str = "auto") -> List[AccessoryId]:
    """Resolve stackable accessories into deterministic draw order (migrating legacy single setting when None)."""
    items = [legacy_setting] if raw_list is None else list(raw_list)
    seen = set()
    for raw in items:
        s = str(raw).strip().lower()
        if not s or s in ("auto", "none"):
            continue
        acc = resolve_default_accessory(s)
        if acc != AccessoryId.NONE:
            seen.add(acc)
    return sorted(seen, key=lambda a: _ORDER_INDEX.get(a, 99))


def _atomic_write_json(path: pathlib.Path, payload: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


class ConfigStore:
    """Thread-safe configuration and bond state repository."""

    def __init__(self, data_dir: Optional[pathlib.Path] = None) -> None:
        self._lock = threading.RLock()
        self._dir = data_dir or DATA_DIR
        self._cfg_path = self._dir / "config.json"
        self._state_path = self._dir / "state.json"
        self._dir.mkdir(parents=True, exist_ok=True)

        self._config = self._load_config()
        self._state = self._load_state()
        self._recompute_bond()

    def _load_config(self) -> AppConfig:
        base = AppConfig()
        if self._cfg_path.exists():
            try:
                raw = json.loads(self._cfg_path.read_text(encoding="utf-8"))
                for key in vars(base):
                    if key in raw and key != "has_api_key":
                        setattr(base, key, raw[key])
                if "accessories" not in raw:
                    base.accessories = [a.value for a in resolve_accessories(None, base.accessory)]
                else:
                    base.accessories = [a.value for a in resolve_accessories(raw.get("accessories") or [])]
            except Exception:
                pass
        else:
            self._persist_config(base)
        return base

    def _load_state(self) -> BondState:
        base = BondState()
        if self._state_path.exists():
            try:
                raw = json.loads(self._state_path.read_text(encoding="utf-8"))
                for key in vars(base):
                    if key in raw:
                        setattr(base, key, raw[key])
            except Exception:
                pass
        else:
            self._persist_state(base)
        return base

    def _persist_config(self, cfg: AppConfig) -> None:
        data = {k: v for k, v in vars(cfg).items() if k != "has_api_key"}
        _atomic_write_json(self._cfg_path, data)

    def _persist_state(self, st: BondState) -> None:
        _atomic_write_json(self._state_path, vars(st))

    def _recompute_bond(self) -> None:
        xp = max(0, int(self._state.affection_xp))
        lvl, title, floor_xp, next_xp = compute_bond_tier(xp)
        self._state.affection_xp = xp
        self._state.level = lvl
        self._state.title = title
        self._state.level_floor_xp = floor_xp
        self._state.next_level_xp = next_xp
        if self._state.last_care_ts <= 0.0:
            self._state.last_care_ts = time.time()
        self._state.satiety = max(15, min(100, int(self._state.satiety)))
        self._state.mood_score = max(15, min(100, int(self._state.mood_score)))

    def effective_api_key(self) -> str:
        with self._lock:
            if not self._config.api_base_url.strip():
                return ""
            return (
                self._config.api_key.strip()
                or os.environ.get("LUNARVOW_API_KEY", "").strip()
            )

    def get_config(self) -> AppConfig:
        with self._lock:
            snap = AppConfig(
                **{
                    k: (list(v) if isinstance(v, list) else v)
                    for k, v in vars(self._config).items()
                }
            )
            snap.has_api_key = bool(self.effective_api_key())
            return snap

    def update_config(self, **patch: Any) -> AppConfig:
        with self._lock:
            if "accessories" in patch:
                resolved = resolve_accessories(patch["accessories"])
                patch["accessories"] = [a.value for a in resolved]
                if "accessory" not in patch:
                    patch["accessory"] = resolved[0].value if resolved else "none"
            elif "accessory" in patch:
                resolved = resolve_accessories(None, str(patch["accessory"]))
                patch["accessories"] = [a.value for a in resolved]
            for k, v in patch.items():
                if hasattr(self._config, k) and k != "has_api_key":
                    setattr(self._config, k, v)
            self._persist_config(self._config)
            return self.get_config()

    def get_state(self) -> BondState:
        with self._lock:
            self._recompute_bond()
            return BondState(
                affection_xp=self._state.affection_xp,
                level=self._state.level,
                title=self._state.title,
                level_floor_xp=self._state.level_floor_xp,
                next_level_xp=self._state.next_level_xp,
                satiety=self._state.satiety,
                mood_score=self._state.mood_score,
                last_care_ts=self._state.last_care_ts,
                total_pats=self._state.total_pats,
                total_chats=self._state.total_chats,
                total_feeds=self._state.total_feeds,
                focus_completed=self._state.focus_completed,
                last_checkin_date=self._state.last_checkin_date,
                checkin_streak=self._state.checkin_streak,
                ball_best_rally=self._state.ball_best_rally,
                badminton_best_rally=self._state.badminton_best_rally,
                badminton_wins=self._state.badminton_wins,
                badminton_losses=self._state.badminton_losses,
                total_fortunes=self._state.total_fortunes,
                last_festival_key=self._state.last_festival_key,
                rps_wins=self._state.rps_wins,
                rps_losses=self._state.rps_losses,
                rps_draws=self._state.rps_draws,
                quiz_correct=self._state.quiz_correct,
                quiz_total=self._state.quiz_total,
                desk_counter_date=self._state.desk_counter_date,
                desk_today_keys=self._state.desk_today_keys,
                desk_today_clicks=self._state.desk_today_clicks,
                desk_total_inputs=self._state.desk_total_inputs,
                unlocked_lines=list(self._state.unlocked_lines),
                chat_history=[dict(item) for item in self._state.chat_history],
            )

    def apply_care(self, satiety_delta: int = 0, mood_delta: int = 0) -> BondState:
        """Adjust virtual pet satiety and mood meters atomically."""
        with self._lock:
            self._state.satiety = max(15, min(100, int(self._state.satiety) + int(satiety_delta)))
            self._state.mood_score = max(15, min(100, int(self._state.mood_score) + int(mood_delta)))
            self._state.last_care_ts = time.time()
            self._persist_state(self._state)
            return self.get_state()

    def decay_care(self) -> BondState:
        """Apply gentle time-based satiety/mood decay."""
        with self._lock:
            now = time.time()
            elapsed_hr = max(0.0, (now - self._state.last_care_ts) / 3600.0)
            if elapsed_hr >= 0.35:
                s_drop = int(elapsed_hr * 3.0)
                m_drop = int(elapsed_hr * 2.0)
                if s_drop > 0 or m_drop > 0:
                    self._state.satiety = max(15, int(self._state.satiety) - s_drop)
                    self._state.mood_score = max(15, int(self._state.mood_score) - m_drop)
                    self._state.last_care_ts = now
                    self._persist_state(self._state)
            return self.get_state()

    def add_affection(self, delta: int, event: str = "", line_id: Optional[str] = None) -> Tuple[BondState, bool]:
        """Increment XP, update stats, and return (updated_state, leveled_up)."""
        with self._lock:
            old_lvl = self._state.level
            self._state.affection_xp = max(0, self._state.affection_xp + int(delta))
            if event == "pat":
                self._state.total_pats += 1
                self._state.mood_score = min(100, int(self._state.mood_score) + 4)
            elif event == "chat":
                self._state.total_chats += 1
                self._state.mood_score = min(100, int(self._state.mood_score) + 2)
            elif event == "feed":
                self._state.total_feeds += 1
                self._state.satiety = min(100, int(self._state.satiety) + 18)
                self._state.mood_score = min(100, int(self._state.mood_score) + 8)
            elif event == "focus":
                self._state.focus_completed += 1
                self._state.mood_score = min(100, int(self._state.mood_score) + 6)
            self._state.last_care_ts = time.time()
            if line_id and line_id not in self._state.unlocked_lines:
                self._state.unlocked_lines.append(line_id)
            self._recompute_bond()
            self._persist_state(self._state)
            st = self.get_state()
            return st, (st.level > old_lvl)

    def unlock_line(self, line_id: Optional[str]) -> None:
        if not line_id:
            return
        with self._lock:
            if line_id not in self._state.unlocked_lines:
                self._state.unlocked_lines.append(line_id)
                self._persist_state(self._state)

    def append_chat(self, user_text: str, assistant_text: str, mood: str) -> None:
        with self._lock:
            self._state.chat_history.append({"role": "user", "content": user_text})
            self._state.chat_history.append({"role": "assistant", "content": assistant_text, "mood": mood})
            self._state.chat_history = self._state.chat_history[-20:]
            self._persist_state(self._state)

    def clear_chat_history(self) -> BondState:
        """Clear persisted chat messages while keeping affection XP & unlocked voices intact."""
        with self._lock:
            self._state.chat_history.clear()
            self._persist_state(self._state)
            return self.get_state()

    def daily_checkin(self, today_str: Optional[str] = None) -> Tuple[BondState, bool, int]:
        """Perform once-daily check-in, updating streak & granting XP; returns (state, is_new_today, bonus_xp)."""
        with self._lock:
            today = today_str or datetime.date.today().isoformat()
            if self._state.last_checkin_date == today:
                return self.get_state(), False, 0

            yesterday = (datetime.date.fromisoformat(today) - datetime.timedelta(days=1)).isoformat()
            if self._state.last_checkin_date == yesterday:
                self._state.checkin_streak = max(1, int(self._state.checkin_streak) + 1)
            else:
                self._state.checkin_streak = 1
            self._state.last_checkin_date = today

            bonus_xp = min(60, 20 + min(max(0, self._state.checkin_streak - 1), 7) * 5)
            self._state.affection_xp = max(0, int(self._state.affection_xp) + bonus_xp)
            self._state.mood_score = min(100, int(self._state.mood_score) + 10)
            self._state.last_care_ts = time.time()
            self._recompute_bond()
            self._persist_state(self._state)
            return self.get_state(), True, bonus_xp

    def record_rally(self, count: int) -> Tuple[BondState, bool]:
        """Record Crimson Ball juggling rally; returns (state, is_new_record)."""
        with self._lock:
            rallies = max(0, int(count))
            is_record = rallies > int(self._state.ball_best_rally)
            if is_record:
                self._state.ball_best_rally = rallies
            if rallies > 0:
                self._state.mood_score = min(100, int(self._state.mood_score) + 4)
                self._state.last_care_ts = time.time()
            if is_record or rallies > 0:
                self._persist_state(self._state)
            return self.get_state(), is_record

    def record_badminton_rally(self, rally: int) -> Tuple[BondState, bool]:
        """Record desktop Badminton rally streak, awarding affection XP & care synergy."""
        with self._lock:
            old_lvl = self._state.level
            rallies = max(0, int(rally))
            is_record = rallies > int(self._state.badminton_best_rally)
            if is_record:
                self._state.badminton_best_rally = rallies
            if rallies > 0:
                xp = min(24, max(2, rallies * 2))
                self._state.affection_xp = max(0, int(self._state.affection_xp) + xp)
                self._state.mood_score = min(100, int(self._state.mood_score) + 4)
                if rallies >= 3:
                    self._state.satiety = max(15, int(self._state.satiety) - 1)
                self._state.last_care_ts = time.time()
                self._recompute_bond()
                self._persist_state(self._state)
            st = self.get_state()
            return st, (is_record or st.level > old_lvl)

    def record_badminton_match(self, player_won: bool, best_rally: int = 0) -> Tuple[BondState, bool]:
        """Record a completed first-to-7 Badminton set and award match bonus XP."""
        with self._lock:
            old_lvl = self._state.level
            if player_won:
                self._state.badminton_wins = int(self._state.badminton_wins) + 1
            else:
                self._state.badminton_losses = int(self._state.badminton_losses) + 1
            rallies = max(0, int(best_rally))
            if rallies > int(self._state.badminton_best_rally):
                self._state.badminton_best_rally = rallies
            self._state.affection_xp = max(0, int(self._state.affection_xp) + (25 if player_won else 15))
            self._state.mood_score = min(100, int(self._state.mood_score) + 8)
            self._state.last_care_ts = time.time()
            self._recompute_bond()
            self._persist_state(self._state)
            st = self.get_state()
            return st, (st.level > old_lvl)

    def record_fortune(self) -> BondState:
        """Increment drawn tarot fortunes counter & award small mood/affection lift."""
        with self._lock:
            self._state.total_fortunes = int(self._state.total_fortunes) + 1
            self._state.mood_score = min(100, int(self._state.mood_score) + 3)
            self._state.affection_xp = max(0, int(self._state.affection_xp) + 4)
            self._state.last_care_ts = time.time()
            self._recompute_bond()
            self._persist_state(self._state)
            return self.get_state()

    def mark_festival_celebrated(
        self,
        festival_key: str,
        xp_bonus: int = 25,
        mood_bonus: int = 15,
    ) -> Tuple[BondState, bool]:
        """Celebrate a special festival/birthday once per calendar key without farming duplicates."""
        clean_key = str(festival_key or "").strip()
        if not clean_key:
            return self.get_state(), False
        with self._lock:
            if self._state.last_festival_key == clean_key:
                return self.get_state(), False
            self._state.last_festival_key = clean_key
            self._state.affection_xp = max(0, int(self._state.affection_xp) + int(xp_bonus))
            self._state.mood_score = max(15, min(100, int(self._state.mood_score) + int(mood_bonus)))
            self._state.last_care_ts = time.time()
            self._recompute_bond()
            self._persist_state(self._state)
            return self.get_state(), True

    def record_minigame(
        self,
        kind: str,
        outcome: str,
        xp_delta: int = 0,
        mood_delta: int = 0,
        satiety_delta: int = 0,
    ) -> Tuple[BondState, bool]:
        """Record mini-game stats and adjust affection XP, mood score, and satiety."""
        with self._lock:
            old_lvl = self._state.level
            if kind == "rps":
                if outcome == "win":
                    self._state.rps_wins = int(self._state.rps_wins) + 1
                elif outcome == "lose":
                    self._state.rps_losses = int(self._state.rps_losses) + 1
                else:
                    self._state.rps_draws = int(self._state.rps_draws) + 1
            elif kind == "quiz":
                self._state.quiz_total = int(self._state.quiz_total) + 1
                if outcome == "win":
                    self._state.quiz_correct = int(self._state.quiz_correct) + 1

            self._state.affection_xp = max(0, int(self._state.affection_xp) + int(xp_delta))
            self._state.mood_score = max(15, min(100, int(self._state.mood_score) + int(mood_delta)))
            self._state.satiety = max(15, min(100, int(self._state.satiety) + int(satiety_delta)))
            self._state.last_care_ts = time.time()
            self._recompute_bond()
            self._persist_state(self._state)
            st = self.get_state()
            return st, (st.level > old_lvl)

    def record_desk_inputs(
        self,
        keys_delta: int,
        clicks_delta: int,
        today_str: Optional[str] = None,
    ) -> Tuple[BondState, bool]:
        """Persist privacy-safe desk mode input counts with daily reset and 500-input milestone XP."""
        kd = max(0, int(keys_delta))
        cd = max(0, int(clicks_delta))
        today = today_str or datetime.date.today().isoformat()
        with self._lock:
            changed = False
            if self._state.desk_counter_date != today:
                self._state.desk_counter_date = today
                self._state.desk_today_keys = 0
                self._state.desk_today_clicks = 0
                changed = True
            if kd == 0 and cd == 0:
                if changed:
                    self._persist_state(self._state)
                return self.get_state(), False

            old_today = int(self._state.desk_today_keys) + int(self._state.desk_today_clicks)
            self._state.desk_today_keys = int(self._state.desk_today_keys) + kd
            self._state.desk_today_clicks = int(self._state.desk_today_clicks) + cd
            self._state.desk_total_inputs = int(self._state.desk_total_inputs) + kd + cd
            new_today = old_today + kd + cd

            milestones = (new_today // 500) - (old_today // 500)
            if milestones > 0:
                self._state.affection_xp = max(0, int(self._state.affection_xp) + milestones * 3)
                self._state.mood_score = min(100, int(self._state.mood_score) + min(6, milestones * 2))
                self._state.last_care_ts = time.time()
                self._recompute_bond()
            self._persist_state(self._state)
            return self.get_state(), (milestones > 0)
