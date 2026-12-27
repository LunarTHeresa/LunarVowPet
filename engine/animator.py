"""60Hz spring-damper character animation, headpat, poke, eating, perching, and edge-peek engine."""

from __future__ import annotations

import math
import time
from dataclasses import dataclass
from typing import Callable, Optional, Sequence, Tuple

from core.models import PetMood


def _eval_cyclic(u: float, keys: Sequence[Tuple[float, float]]) -> float:
    """Cosine-smoothly interpolate periodic [(u_0..1, val)] keyframes wrapped over [0, 1)."""
    u = u % 1.0
    n = len(keys)
    for i in range(n):
        u0, v0 = keys[i]
        u1, v1 = keys[(i + 1) % n]
        if i == n - 1:
            u1 += 1.0
        if u0 <= u <= u1 or (i == n - 1 and u < keys[0][0]):
            uu = u + 1.0 if u < u0 else u
            span = max(1e-5, u1 - u0)
            t = max(0.0, min(1.0, (uu - u0) / span))
            s = 0.5 - 0.5 * math.cos(t * math.pi)
            return v0 + (v1 - v0) * s
    return keys[0][1]


_SIDE_HIP_F_KEYS: Tuple[Tuple[float, float], ...] = (
    (0.00, -28.0),
    (0.15, -14.0),
    (0.32, 4.0),
    (0.50, 26.0),
    (0.72, -8.0),
    (0.88, -30.0),
)
_SIDE_KNEE_F_KEYS: Tuple[Tuple[float, float], ...] = (
    (0.00, 4.0),
    (0.15, 16.0),
    (0.32, 4.0),
    (0.50, 25.0),
    (0.72, 54.0),
    (0.88, 12.0),
)
_SIDE_DY_F_KEYS: Tuple[Tuple[float, float], ...] = (
    (0.00, 0.0),
    (0.25, 0.0),
    (0.50, -2.5),
    (0.72, -11.5),
    (0.88, -4.5),
)
# Strictly opposite sign to _SIDE_HIP_F_KEYS wherever |hip| > 15° for natural counter-swing
_SIDE_ARM_F_KEYS: Tuple[Tuple[float, float], ...] = (
    (0.00, 28.0),
    (0.15, 16.0),
    (0.32, -6.0),
    (0.50, -29.0),
    (0.72, 8.0),
    (0.88, 29.0),
)
_SIDE_ELBOW_F_KEYS: Tuple[Tuple[float, float], ...] = (
    (0.00, -8.0),
    (0.25, -16.0),
    (0.50, -32.0),
    (0.75, -20.0),
)


@dataclass
class RenderPose:
    """Computed per-frame transform & cross-fade parameters."""

    curr_mood: PetMood
    prev_mood: PetMood
    blend: float         # 0..1 cross-fade toward curr_mood
    offset_x: float
    offset_y: float
    scale_x: float
    scale_y: float
    rotation_deg: float
    aura_energy: float   # 0..1 combined voice + Blood Moon glow
    time_sec: float
    lean_x: float = 0.0
    lean_y: float = 0.0
    voice_rms: float = 0.0
    is_blood_moon: bool = False
    head_rot_deg: float = 0.0
    head_dx: float = 0.0
    head_dy: float = 0.0
    tail_left_deg: float = 0.0
    tail_right_deg: float = 0.0
    leg_left_deg: float = 0.0
    leg_right_deg: float = 0.0
    arm_left_deg: float = 0.0
    arm_right_deg: float = 0.0
    leg_left_dy: float = 0.0
    leg_right_dy: float = 0.0
    leg_left_sy: float = 1.0
    leg_right_sy: float = 1.0
    body_dy: float = 0.0
    torso_rot_deg: float = 0.0
    skirt_rot_deg: float = 0.0
    twirl_scale_x: float = 1.0
    walk_side_blend: float = 0.0
    side_leg_front_deg: float = 0.0
    side_leg_back_deg: float = 0.0
    side_leg_front_dy: float = 0.0
    side_leg_back_dy: float = 0.0
    side_leg_front_sy: float = 1.0
    side_leg_back_sy: float = 1.0
    side_arm_front_deg: float = 0.0
    side_arm_back_deg: float = 0.0
    side_knee_front_deg: float = 0.0
    side_knee_back_deg: float = 0.0
    side_elbow_front_deg: float = 0.0
    side_torso_rot_deg: float = 0.0
    side_head_rot_deg: float = 0.0
    side_skirt_rot_deg: float = 0.0
    side_tail_near_deg: float = 0.0
    side_tail_far_deg: float = 0.0
    arm_left_dx: float = 0.0
    arm_left_dy: float = 0.0
    arm_right_dx: float = 0.0
    arm_right_dy: float = 0.0
    is_hugging_homu: bool = False
    allow_homu: bool = True
    homu_squish: float = 0.0
    homu_rot_deg: float = 0.0
    is_waltzing: bool = False
    shadow_scale: float = 1.0
    shadow_alpha: float = 0.34
    air_tilt_deg: float = 0.0
    holding_racket: bool = False
    racket_smash_glow: float = 0.0
    music_energy: float = 0.0
    music_beat: float = 0.0


class PetAnimator:
    """Procedural Live2D-style physics and cute behavior state machine."""

    def __init__(
        self,
        on_mood: Optional[Callable[[PetMood], None]] = None,
        on_pat_trigger: Optional[Callable[[], None]] = None,
        on_poke_stage: Optional[Callable[[int], None]] = None,
    ) -> None:
        self._on_mood = on_mood
        self._on_pat_trigger = on_pat_trigger
        self._on_poke_stage = on_poke_stage

        self._curr_mood = PetMood.IDLE
        self._prev_mood = PetMood.IDLE
        self._blend = 1.0
        self._mood_lock_until = 0.0
        self._locked_mood: Optional[PetMood] = None

        self._time = 0.0
        self._squash = 0.0
        self._squash_vel = 0.0
        self._tilt = 0.0
        self._tilt_vel = 0.0
        self._target_tilt = 0.0

        self._lean_x = 0.0
        self._lean_y = 0.0
        self._target_lean_x = 0.0
        self._target_lean_y = 0.0
        self._drag_inertia = 0.0

        self._dragging = False
        self._airborne = False
        self._air_vx = 0.0
        self._air_vy = 0.0
        self._perching = False
        self._edge_peeking = False
        self._edge_peek_dir = -1
        self._eating_until = 0.0
        self._blood_moon_until = 0.0
        self._cheer_until = 0.0
        self._dancing = False
        self._dance_until = 0.0
        self._action_kind = ""
        self._action_elapsed = 0.0
        self._action_dur = 0.0
        self._kick_side = 1
        self._holding_homu = False
        self._weather_effect = "clear"
        self._laser_tilt_deg = 0.0
        self._badminton_mode = False
        self._badminton_smash = False
        self._music_active = False
        self._music_energy = 0.0
        self._music_beat = 0.0
        self._music_beat_side = 1
        self._last_music_beat_in = 0.0

        # Smoothed articulated bone state
        self._arm_l = 2.0
        self._arm_r = -2.0
        self._arm_l_dx = 0.0
        self._arm_l_dy = 0.0
        self._arm_r_dx = 0.0
        self._arm_r_dy = 0.0
        self._leg_l = 0.0
        self._leg_r = 0.0
        self._leg_l_dy = 0.0
        self._leg_r_dy = 0.0
        self._leg_l_sy = 1.0
        self._leg_r_sy = 1.0
        self._body_dy = 0.0
        self._tail_l = 3.0
        self._tail_r = -3.0
        self._torso_rot = 0.0
        self._skirt_rot = 0.0
        self._twirl_sx = 1.0
        self._homu_squish = 0.0
        self._homu_rot = 0.0

        # 90° side-profile locomotion & turn blend state
        self._walk_blend = 0.0
        self._walk_phase = 0.0
        self._s_leg_f = 0.0
        self._s_leg_b = 0.0
        self._s_leg_f_dy = 0.0
        self._s_leg_b_dy = 0.0
        self._s_leg_f_sy = 1.0
        self._s_leg_b_sy = 1.0
        self._s_knee_f = 0.0
        self._s_knee_b = 0.0
        self._s_arm_f = 0.0
        self._s_arm_b = 0.0
        self._s_elbow_f = 0.0
        self._s_torso_rot = 0.0
        self._s_head_rot = 0.0
        self._s_skirt_rot = 0.0
        self._s_tail_near = 6.0
        self._s_tail_far = 4.0

        # Headpat horizontal rub detector
        self._pat_score = 0.0
        self._last_pat_x: Optional[float] = None
        self._last_pat_dir = 0
        self._last_pat_emit_ts = 0.0

        # Escalating poke detector
        self._poke_count = 0
        self._last_poke_ts = 0.0

    @property
    def mood(self) -> PetMood:
        return self._curr_mood

    @property
    def is_blood_moon(self) -> bool:
        return time.time() < self._blood_moon_until

    @property
    def is_eating(self) -> bool:
        return time.time() < self._eating_until

    @property
    def is_perching(self) -> bool:
        return self._perching

    @property
    def is_edge_peeking(self) -> bool:
        return self._edge_peeking

    @property
    def is_cheering(self) -> bool:
        return time.time() < self._cheer_until

    @property
    def is_dancing(self) -> bool:
        return self._dancing and time.time() < self._dance_until

    @property
    def has_timed_action(self) -> bool:
        return bool(self._action_kind) and self._action_elapsed < self._action_dur

    @property
    def is_airborne(self) -> bool:
        return self._airborne

    @property
    def is_active_motion(self) -> bool:
        return (
            self._dragging
            or self._airborne
            or self._blend < 0.99
            or abs(self._squash) > 0.004
            or abs(self._tilt) > 0.25
            or self.is_blood_moon
            or self.is_eating
            or self.is_cheering
            or self.is_dancing
            or self.has_timed_action
            or self._music_active
            or (0.01 < self._walk_blend < 0.99)
            or self._curr_mood in (PetMood.PAT, PetMood.DRAG, PetMood.YANDERE, PetMood.EAT, PetMood.CHEER)
        )

    def set_music_state(self, active: bool, energy: float, beat_pulse: float) -> None:
        """Feed live WASAPI music rhythm metrics into Luna's procedural head-nod & tail groove."""
        self._music_active = bool(active)
        self._music_energy = max(0.0, min(1.0, float(energy))) if active else 0.0
        bp = max(0.0, min(1.0, float(beat_pulse))) if active else 0.0
        if bp > 0.55 and self._last_music_beat_in <= 0.35:
            self._music_beat_side = -self._music_beat_side
        self._last_music_beat_in = bp
        self._music_beat = bp if bp > self._music_beat else self._music_beat

    def set_mood(self, mood: PetMood, hold_sec: float = 4.5, force: bool = False) -> None:
        now = time.time()
        if not force and self._locked_mood is not None and mood != self._locked_mood:
            return
        if not force and self._dragging and mood != PetMood.DRAG:
            return
        if mood != self._curr_mood:
            self._prev_mood = self._curr_mood
            self._curr_mood = mood
            self._blend = 0.0
            if self._on_mood:
                self._on_mood(mood)
        self._mood_lock_until = max(self._mood_lock_until if not force else 0.0, now + hold_sec)

    def _clear_timed_action(self) -> None:
        self._action_kind = ""
        self._action_elapsed = 0.0
        self._action_dur = 0.0

    def clear_special_states(self) -> None:
        """Reset transient Blood Moon / eating / perching / edge-peek / airborne / lock flags for clean switching."""
        self._blood_moon_until = 0.0
        self._eating_until = 0.0
        self._cheer_until = 0.0
        self._dancing = False
        self._dance_until = 0.0
        self._clear_timed_action()
        self._perching = False
        self._edge_peeking = False
        self._dragging = False
        self._airborne = False
        self._air_vx = 0.0
        self._air_vy = 0.0
        self._target_tilt = 0.0
        self._locked_mood = None
        self._badminton_mode = False
        self._badminton_smash = False

    def set_locked_mood(self, mood: Optional[PetMood]) -> None:
        """Lock a preview mood persistently until unlocked or cleared."""
        self._locked_mood = mood
        if mood is not None:
            self.set_mood(mood, hold_sec=9999.0, force=True)

    @property
    def locked_mood(self) -> Optional[PetMood]:
        return self._locked_mood

    def land_impact(self) -> None:
        """Clear airborne flight state and trigger juicy squash-and-stretch bounce upon physics landing."""
        self._airborne = False
        self._air_vx = 0.0
        self._air_vy = 0.0
        self._target_tilt = 0.0
        self._squash_vel = 2.05
        if self._curr_mood == PetMood.DRAG:
            self.set_mood(PetMood.HAPPY, hold_sec=2.6, force=True)

    def trigger_typing_pulse(self) -> None:
        """Subtle joyful head-bob pulse while user types."""
        if abs(self._squash_vel) < 0.65:
            self._squash_vel = 0.48

    def set_cursor_parallax(self, rel_x: float, rel_y: float) -> None:
        self._target_lean_x = max(-1.0, min(1.0, float(rel_x)))
        self._target_lean_y = max(-1.0, min(1.0, float(rel_y)))

    def begin_drag(self) -> None:
        self._dragging = True
        self._airborne = False
        self._air_vx = 0.0
        self._air_vy = 0.0
        self._perching = False
        self._edge_peeking = False
        self._dancing = False
        self._dance_until = 0.0
        self._eating_until = 0.0
        self._cheer_until = 0.0
        self._blood_moon_until = 0.0
        self._clear_timed_action()
        self._squash_vel = -0.35
        self.set_mood(PetMood.DRAG, hold_sec=60.0, force=True)

    def update_drag_velocity(self, dx: float) -> None:
        self._target_tilt = max(-18.0, min(18.0, dx * 0.65))
        self._drag_inertia = max(-18.0, min(18.0, self._drag_inertia + dx * 0.45))

    def begin_throw(self, vx: float = 0.0, vy: float = 0.0) -> None:
        """Enter dynamic mid-air flight pose with center-of-mass banking and DRAG expression until landing."""
        self._airborne = True
        self._dragging = False
        self._air_vx = float(vx)
        self._air_vy = float(vy)
        self._target_tilt = max(-26.0, min(26.0, self._air_vx * 0.042))
        self._squash_vel = -0.95
        self.set_mood(PetMood.DRAG, hold_sec=12.0, force=True)

    def update_airborne_velocity(self, vx: float, vy: float) -> None:
        """Update center-of-mass bank angle continuously along the parabolic flight arc."""
        if not self._airborne:
            return
        self._air_vx = float(vx)
        self._air_vy = float(vy)
        bank = self._air_vx * 0.042 + (self._air_vy * 0.008 if self._air_vx >= 0 else -self._air_vy * 0.008)
        self._target_tilt = max(-26.0, min(26.0, bank))

    def bounce_impact(self, wall: bool = False) -> None:
        """Trigger elastic bounce squash and tilt kick on wall/ceiling/floor rebound."""
        self._squash_vel = -1.35 if wall else 1.75
        if wall:
            self._tilt_vel += -180.0 if self._air_vx < 0 else 180.0

    def end_drag(self) -> None:
        self._dragging = False
        self._airborne = False
        self._air_vx = 0.0
        self._air_vy = 0.0
        self._target_tilt = 0.0
        self._squash_vel = 1.45
        self.set_mood(PetMood.SHY, hold_sec=3.2, force=True)

    def set_perching(self, active: bool) -> None:
        self._perching = bool(active)
        if active:
            self._clear_timed_action()
            self._edge_peeking = False
            self._squash_vel = 0.75
            self.set_mood(PetMood.SIT, hold_sec=9999.0, force=True)
        else:
            self.set_mood(PetMood.IDLE, hold_sec=9999.0, force=True)

    def set_edge_peeking(self, active: bool, side: str = "right") -> None:
        self._edge_peeking = bool(active)
        if active:
            self._clear_timed_action()
            self._edge_peek_dir = 1 if side == "left" else -1
            self._perching = False
            self.set_mood(PetMood.SHY, hold_sec=9999.0, force=True)
        else:
            self._squash_vel = 0.85
            self.set_mood(PetMood.HAPPY, hold_sec=2.6, force=True)

    def trigger_eat(self, duration_sec: float = 3.2) -> None:
        self._clear_timed_action()
        self._eating_until = time.time() + duration_sec
        self._squash_vel = 0.6
        self.set_mood(PetMood.EAT, hold_sec=duration_sec, force=True)

    def trigger_blood_moon(self, duration_sec: float = 6.5) -> None:
        self._clear_timed_action()
        self._perching = False
        self._edge_peeking = False
        self._dancing = False
        self._blood_moon_until = time.time() + duration_sec
        self._squash_vel = -0.8
        self.set_mood(PetMood.YANDERE, hold_sec=duration_sec, force=True)

    def trigger_cheer(self, duration_sec: float = 2.6) -> None:
        """Play energetic victory hop & sparkle cheer reaction."""
        self._cheer_until = time.time() + duration_sec
        self._squash_vel = 1.65
        self.set_mood(PetMood.CHEER, hold_sec=duration_sec, force=True)

    def set_holding_homu(self, holding: bool) -> None:
        """Enable cradling posture whenever the HOMU plush accessory is worn."""
        self._holding_homu = bool(holding)

    def set_weather_effect(self, effect: str) -> None:
        """Sync active ambient weather ('clear' | 'cloudy' | 'rain' | 'snow' | 'off')."""
        self._weather_effect = str(effect or "clear")

    def set_laser_tilt(self, deg: float) -> None:
        """Set subtle head-tilt bias when locking onto the red laser dot."""
        self._laser_tilt_deg = max(-14.0, min(14.0, float(deg)))

    def trigger_waltz(self, duration_sec: float = 6.5) -> None:
        """Joyful open-mouth front ballet/waltz sway with outstretched arms & alternating kicks."""
        if self._dragging:
            return
        self._perching = False
        self._edge_peeking = False
        self._dancing = False
        self._dance_until = 0.0
        self._eating_until = 0.0
        self._blood_moon_until = 0.0
        self._cheer_until = 0.0
        self._action_kind = "waltz"
        self._action_elapsed = 0.0
        self._action_dur = max(0.8, float(duration_sec))
        self._squash_vel = 1.25
        if self._locked_mood is None:
            self.set_mood(PetMood.HAPPY, hold_sec=duration_sec, force=True)

    def trigger_hug_homu(self, duration_sec: float = 5.5) -> None:
        """Affectionate抱抱吼姆 sequence cradling the plush HOMU against Luna's chest & cheek."""
        if self._dragging:
            return
        self._perching = False
        self._edge_peeking = False
        self._dancing = False
        self._dance_until = 0.0
        self._eating_until = 0.0
        self._blood_moon_until = 0.0
        self._cheer_until = 0.0
        self._action_kind = "hug_homu"
        self._action_elapsed = 0.0
        self._action_dur = max(0.8, float(duration_sec))
        self._squash_vel = 0.70
        if self._locked_mood is None:
            self.set_mood(PetMood.IDLE, hold_sec=duration_sec, force=True)

    def trigger_wave(self, duration_sec: float = 2.8) -> None:
        """Raise right arm high overhead in a cheerful waving greeting."""
        if self._dragging:
            return
        self._perching = False
        self._edge_peeking = False
        self._dancing = False
        self._dance_until = 0.0
        self._eating_until = 0.0
        self._blood_moon_until = 0.0
        self._cheer_until = 0.0
        self._action_kind = "wave"
        self._action_elapsed = 0.0
        self._action_dur = max(0.3, float(duration_sec))
        self._squash_vel = 0.85
        if self._locked_mood is None:
            self.set_mood(PetMood.HAPPY, hold_sec=duration_sec)

    def trigger_twirl(self, duration_sec: float = 1.5) -> None:
        """Perform a 360-degree celebratory stage spin with flared arms & twin-tails."""
        if self._dragging:
            return
        self._perching = False
        self._edge_peeking = False
        self._dancing = False
        self._dance_until = 0.0
        self._eating_until = 0.0
        self._blood_moon_until = 0.0
        self._cheer_until = 0.0
        self._action_kind = "twirl"
        self._action_elapsed = 0.0
        self._action_dur = max(0.4, float(duration_sec))
        self._squash_vel = 1.15
        if self._locked_mood is None:
            self.set_mood(PetMood.CHEER, hold_sec=duration_sec)

    def trigger_stretch(self, duration_sec: float = 2.6) -> None:
        """Raise both arms slowly overhead in an organic morning/idle stretch."""
        if self._locked_mood is not None or self._dragging:
            return
        self._perching = False
        self._edge_peeking = False
        self._dancing = False
        self._dance_until = 0.0
        self._eating_until = 0.0
        self._blood_moon_until = 0.0
        self._cheer_until = 0.0
        self._action_kind = "stretch"
        self._action_elapsed = 0.0
        self._action_dur = max(0.4, float(duration_sec))
        self._squash_vel = -1.25
        self.set_mood(PetMood.HAPPY, hold_sec=duration_sec)

    def trigger_ball_kick(self, side: int = 1, duration_sec: float = 0.30) -> None:
        """Quick high kick and volley arm fling when juggling the Crimson Ball."""
        if self._dragging:
            return
        self._action_kind = "kick"
        self._action_elapsed = 0.0
        self._action_dur = max(0.2, float(duration_sec))
        self._kick_side = 1 if side >= 0 else -1
        self._squash_vel = 1.35

    def set_badminton_mode(self, active: bool) -> None:
        """Equip/holster Luna's chibi crimson-gold badminton racket."""
        self._badminton_mode = bool(active)
        if not active:
            self._badminton_smash = False
            if self._action_kind == "badminton_swing":
                self._clear_timed_action()

    def trigger_badminton_swing(self, smash: bool = False, duration_sec: float = 0.36) -> None:
        """Trigger crisp forehand upward clear or overhead smash whip swing."""
        if self._dragging:
            return
        self._badminton_mode = True
        self._badminton_smash = bool(smash)
        self._action_kind = "badminton_swing"
        self._action_elapsed = 0.0
        self._action_dur = max(0.22, float(duration_sec))
        self._squash_vel = 1.55 if smash else 1.15
        if self._locked_mood is None:
            self.set_mood(PetMood.CHEER if smash else PetMood.HAPPY, hold_sec=1.6, force=True)

    def set_dance_mode(self, active: bool, duration_sec: float = 25.0) -> None:
        """Toggle rhythmic idol-hop dance motion around 128 BPM."""
        self._dancing = bool(active)
        if active:
            self._clear_timed_action()
            self._perching = False
            self._edge_peeking = False
            self._dance_until = time.time() + duration_sec
            self._squash_vel = 1.25
            self.set_mood(PetMood.CHEER, hold_sec=duration_sec, force=True)
        else:
            self._dance_until = 0.0
            self._target_tilt = 0.0
            if self._curr_mood == PetMood.CHEER and self._locked_mood is None:
                self.set_mood(PetMood.HAPPY, hold_sec=2.0, force=True)

    def handle_head_motion(self, local_x: float, in_head_zone: bool) -> bool:
        now = time.time()
        if not in_head_zone or self._dragging:
            self._last_pat_x = None
            return False

        triggered = False
        if self._last_pat_x is not None:
            dx = local_x - self._last_pat_x
            if abs(dx) >= 4.0:
                direction = 1 if dx > 0 else -1
                if self._last_pat_dir != 0 and direction != self._last_pat_dir:
                    self._pat_score = min(3.2, self._pat_score + 1.0)
                    if self._pat_score >= 2.2:
                        if self._locked_mood is None:
                            self.set_mood(PetMood.PAT, hold_sec=2.6)
                        if now - self._last_pat_emit_ts >= 0.85:
                            self._last_pat_emit_ts = now
                            self._pat_score = max(0.0, self._pat_score - 2.0)
                            triggered = True
                            if self._on_pat_trigger:
                                self._on_pat_trigger()
                self._last_pat_dir = direction
        self._last_pat_x = local_x
        return triggered

    def handle_poke(self) -> int:
        now = time.time()
        if now - self._last_poke_ts > 4.5:
            self._poke_count = 0
        self._last_poke_ts = now
        self._poke_count += 1
        self._squash_vel = 0.95

        stage = ((self._poke_count - 1) % 4) + 1
        if stage == 1:
            self.set_mood(PetMood.HAPPY, hold_sec=3.8, force=True)
        elif stage == 2:
            self.set_mood(PetMood.SHY, hold_sec=4.2, force=True)
        elif stage == 3:
            self.set_mood(PetMood.POUT, hold_sec=4.5, force=True)
        else:
            self.trigger_blood_moon(6.0)

        if self._on_poke_stage:
            self._on_poke_stage(stage)
        return stage

    def step(self, dt: float, voice_rms: float = 0.0, patrol_active: bool = False, walk_speed: float = 1.0) -> RenderPose:
        dt = max(0.001, min(0.08, float(dt)))
        self._time += dt
        self._pat_score = max(0.0, self._pat_score - dt * 1.4)

        now = time.time()
        if self._dancing and now >= self._dance_until:
            self.set_dance_mode(False)
        if self._action_kind:
            self._action_elapsed += dt
            if self._action_elapsed >= self._action_dur:
                self._action_kind = ""

        if (
            not self._dragging
            and not self._airborne
            and not self._perching
            and not self._edge_peeking
            and not self.is_blood_moon
            and not self.is_eating
            and not self.is_cheering
            and not self.is_dancing
            and not self.has_timed_action
            and now >= self._mood_lock_until
        ):
            if self._locked_mood is not None and self._curr_mood != self._locked_mood:
                self.set_mood(self._locked_mood, hold_sec=9999.0, force=True)
            elif self._locked_mood is None and self._curr_mood != PetMood.IDLE:
                self.set_mood(PetMood.IDLE, hold_sec=9999.0, force=True)

        if self._blend < 1.0:
            self._blend = min(1.0, self._blend + dt / 0.18)

        # Spring-damper squash & stretch
        k_sq, d_sq = 190.0, 14.0
        sq_acc = -k_sq * self._squash - d_sq * self._squash_vel
        self._squash_vel += sq_acc * dt
        self._squash += self._squash_vel * dt
        self._squash = max(-0.14, min(0.14, self._squash))

        # Spring-damper pendulum tilt (kept at 0.0 on ground so feet stay flat; torso/head handle cursor look-at!)
        if self._edge_peeking:
            self._target_tilt = 24.0 * self._edge_peek_dir
        elif self.is_dancing:
            self._target_tilt = math.sin(self._time * 3.35) * 6.5
        elif self._perching:
            self._target_tilt = math.sin(self._time * 2.6) * 2.8
        elif not self._dragging and not self._airborne:
            self._target_tilt = 0.0

        k_tl, d_tl = 140.0, 13.0
        tl_acc = k_tl * (self._target_tilt - self._tilt) - d_tl * self._tilt_vel
        self._tilt_vel += tl_acc * dt
        self._tilt += self._tilt_vel * dt

        alpha_lean = 1.0 - math.exp(-7.5 * dt)
        self._lean_x += (self._target_lean_x - self._lean_x) * alpha_lean
        self._lean_y += (self._target_lean_y - self._lean_y) * alpha_lean
        self._drag_inertia *= math.exp(-7.5 * dt)

        breathe = math.sin(self._time * 2.3)
        if self._curr_mood == PetMood.SLEEPY:
            breathe = math.sin(self._time * 1.45) * 1.25

        voice_bounce = min(1.0, max(0.0, voice_rms))
        side_walk_active = (
            bool(patrol_active)
            and not self._dragging
            and not self._perching
            and not self._edge_peeking
            and not self.is_dancing
            and not self.is_blood_moon
            and not self.is_eating
            and not self.has_timed_action
        )
        target_walk_blend = 1.0 if side_walk_active else 0.0
        self._walk_blend += (target_walk_blend - self._walk_blend) * min(1.0, dt * 12.0)
        if self._walk_blend < 0.005 and not side_walk_active:
            self._walk_blend = 0.0
        elif self._walk_blend > 0.995 and side_walk_active:
            self._walk_blend = 1.0

        if side_walk_active or self._walk_blend > 0.05:
            self._walk_phase += dt * (6.8 * max(0.7, min(1.8, float(walk_speed))))
        else:
            self._walk_phase = 0.0

        # Synchronized walk hop (springy double-frequency stride bounce), waltz hop & dance bounce
        walk_phase = self._time * 8.5
        if self._walk_blend > 0.05:
            hop_arc = max(0.0, 1.0 - math.cos(self._walk_phase * 2.0 + 0.35)) * 4.4 * self._walk_blend
        else:
            hop_arc = (abs(math.sin(walk_phase)) ** 0.85) * 7.5 if patrol_active else 0.0
        is_drag_state = self._dragging or self._airborne or self._curr_mood == PetMood.DRAG
        waltz_active = (not is_drag_state) and self._action_kind == "waltz" and self._action_elapsed < self._action_dur
        hug_homu_active = (not is_drag_state) and self._action_kind == "hug_homu" and self._action_elapsed < self._action_dur
        homu_blocked = (
            is_drag_state
            or self._badminton_mode
            or self.is_blood_moon
            or self._curr_mood in (PetMood.YANDERE, PetMood.EAT, PetMood.CHEER)
            or self.is_eating
            or self.is_cheering
            or waltz_active
            or self.is_dancing
            or self._action_kind in ("wave", "twirl", "stretch", "kick", "badminton_swing")
        )
        allow_homu = hug_homu_active or (not homu_blocked)
        waltz_hop = (abs(math.cos(self._time * 4.2)) ** 0.85) * 8.5 if waltz_active else 0.0
        dance_hop = (abs(math.sin(self._time * 6.7)) ** 0.8) * 12.5 if self.is_dancing else 0.0
        twirl_jump = 0.0
        if self._action_kind == "twirl" and self._action_elapsed < self._action_dur:
            u_tw = max(0.0, min(1.0, self._action_elapsed / max(0.2, self._action_dur)))
            twirl_jump = math.sin(u_tw * math.pi) * 26.0
        walk_squash = math.cos(self._walk_phase * 2.0 - 0.5) * 0.026 * self._walk_blend
        dance_squash = math.cos(self._time * 13.4) * 0.025 if self.is_dancing else 0.0
        chomp = abs(math.sin(self._time * 14.0)) * 0.022 if self.is_eating else 0.0

        sx = max(0.86, min(1.14, 1.0 + self._squash * 0.40 - breathe * 0.005 + voice_bounce * 0.012 + chomp + dance_squash + walk_squash))
        sy = max(0.86, min(1.14, 1.0 - self._squash * 0.50 + breathe * 0.008 + voice_bounce * 0.018 - chomp * 0.7 - dance_squash - walk_squash))
        # Keep boots planted vertically & horizontally on floor when standing! Move breathing/look into upper body_dy!
        self._music_beat *= math.exp(-10.5 * dt)
        music_groove_ok = (
            self._music_active
            and not is_drag_state
            and not self._badminton_mode
            and not self.is_blood_moon
            and not self.has_timed_action
            and self._curr_mood != PetMood.SLEEPY
        )
        m_energy = self._music_energy if music_groove_ok else 0.0
        m_beat = self._music_beat if music_groove_ok else 0.0
        m_sway = (math.sin(self._time * 5.2) * (0.55 + 0.45 * m_energy) + self._music_beat_side * m_beat * 0.45) if music_groove_ok else 0.0

        offset_x = math.sin(self._time * 38.0) * 1.8 if self.is_blood_moon else 0.0
        offset_y = -hop_arc - dance_hop - twirl_jump - waltz_hop
        t_body_dy = (
            -breathe * 1.5
            + self._lean_y * 1.8
            - voice_bounce * 3.4
            - (abs(math.sin(self._walk_phase * 2.0)) * 2.4 * self._walk_blend)
            + m_beat * 3.2
        )

        if (self._curr_mood == PetMood.DRAG or self._dragging) and not self._airborne:
            offset_y += math.sin(self._time * 7.5) * 3.5

        snow_shiver = 0.0
        if (
            self._weather_effect == "snow"
            and not is_drag_state
            and not patrol_active
            and not self.is_blood_moon
            and not self.has_timed_action
            and (self._time % 9.0) < 0.42
        ):
            snow_shiver = math.sin(self._time * 34.0) * 1.4
            offset_x += snow_shiver

        aura = min(1.0, voice_bounce * 0.85 + (0.75 if self.is_blood_moon else 0.14))

        # Articulated skeletal bone angles & head offsets
        t = self._time
        mood_head_bias = 0.0
        mood_head_dx_bias = 0.0
        if self._action_kind == "wave":
            mood_head_bias = 7.5 + math.sin(t * 4.5) * 2.2
        elif waltz_active:
            mood_head_bias = math.sin(t * 4.2) * 5.2 + math.sin(t * 8.4) * 1.8
        elif hug_homu_active:
            mood_head_bias = 6.8 + math.sin(t * 3.8) * 2.8
            mood_head_dx_bias = 3.6
        elif self._holding_homu and allow_homu:
            mood_head_bias = 2.6 + math.sin(t * 2.4) * 1.4
            mood_head_dx_bias = 1.8
        elif self._curr_mood in (PetMood.HAPPY, PetMood.EAT):
            mood_head_bias = math.sin(t * 4.8) * 2.2
        elif self._curr_mood == PetMood.CHEER:
            mood_head_bias = math.sin(t * 6.7) * 4.6
        elif self._curr_mood == PetMood.SHY:
            mood_head_bias = -3.2
        elif self._curr_mood == PetMood.PAT:
            mood_head_bias = math.sin(t * 5.8) * 4.2
        elif self._curr_mood == PetMood.DRAG:
            mood_head_bias = -3.5 + math.sin(t * 13.0) * 2.8
        elif self._curr_mood == PetMood.SLEEPY:
            mood_head_bias = 3.2 + math.sin(t * 1.2) * 1.8
        elif self._curr_mood == PetMood.YANDERE:
            mood_head_bias = 3.4
        elif self._curr_mood == PetMood.POUT:
            mood_head_bias = -2.6

        head_rot_deg = max(
            -14.0,
            min(
                14.0,
                self._lean_x * 4.5
                + math.sin(t * 1.65) * 1.4
                + mood_head_bias
                + self._laser_tilt_deg
                + m_sway * (4.6 * min(1.0, 0.45 + m_energy * 0.85)),
            ),
        )
        head_dx = self._lean_x * 3.2 + mood_head_dx_bias + m_sway * 1.6
        head_dy = (
            -breathe * 1.0
            - voice_bounce * 2.2
            + m_beat * 2.4
            + (math.sin(t * 14.0) * 1.8 if self.is_eating else 0.0)
            + (2.2 if self._curr_mood == PetMood.SLEEPY else 0.0)
        )

        # Target 9-bone limb choreography: grounded feet, natural non-crossing gait & opposite arm swing
        t_arm_l = 2.0 + math.sin(t * 1.9) * 3.5
        t_arm_r = -2.0 - math.sin(t * 1.9 + 0.4) * 3.5
        t_arm_l_dx = 0.0
        t_arm_l_dy = 0.0
        t_arm_r_dx = 0.0
        t_arm_r_dy = 0.0
        t_leg_l = 0.0
        t_leg_r = 0.0
        t_leg_l_dy = 0.0
        t_leg_r_dy = 0.0
        t_leg_l_sy = 1.0
        t_leg_r_sy = 1.0
        t_torso_rot = math.sin(t * 1.7) * 1.4 + self._lean_x * 3.4 + snow_shiver * 0.8 + m_sway * 2.2
        t_skirt_rot = math.sin(t * 2.0 - 0.3) * 2.0
        t_tail_sway = 3.5 + math.sin(t * 2.2 - 0.55) * 4.2 + voice_bounce * 5.0 + m_energy * 5.5 + m_beat * 4.5
        t_tail_l = t_tail_sway - self._tilt * 0.35 - self._drag_inertia * 0.4 - m_sway * 4.0
        t_tail_r = -t_tail_sway - self._tilt * 0.35 - self._drag_inertia * 0.4 - m_sway * 4.0
        t_twirl_sx = 1.0
        t_homu_squish = 0.0
        t_homu_rot = 0.0

        if self._airborne:
            k_l = 0.5 + 0.5 * math.sin(t * 17.0)
            k_r = 1.0 - k_l
            t_arm_l = 64.0 + math.sin(t * 17.0) * 16.0
            t_arm_r = -64.0 - math.cos(t * 17.0) * 16.0
            t_arm_l_dx = -4.0
            t_arm_r_dx = 4.0
            t_leg_l = 10.0 + k_l * 22.0
            t_leg_r = -10.0 - k_r * 22.0
            t_leg_l_dy = -k_l * 8.0
            t_leg_r_dy = -k_r * 8.0
            t_leg_l_sy = 1.0 - k_l * 0.12
            t_leg_r_sy = 1.0 - k_r * 0.12
            t_tail_l = 18.0 + abs(math.sin(t * 13.0)) * 9.0
            t_tail_r = -18.0 - abs(math.cos(t * 13.0)) * 9.0
            t_torso_rot = max(-10.0, min(10.0, self._tilt * 0.25))
            t_skirt_rot = max(-14.0, min(14.0, -self._tilt * 0.25 + self._air_vy * 0.012))
        elif is_drag_state:
            k_l = 0.5 + 0.5 * math.sin(t * 15.0)
            k_r = 1.0 - k_l
            t_arm_l = 52.0 + math.sin(t * 14.0) * 10.0
            t_arm_r = -52.0 - math.sin(t * 14.0 + 0.7) * 10.0
            t_leg_l = 2.0 + k_l * 11.0
            t_leg_r = -2.0 - k_r * 11.0
            t_leg_l_dy = -k_l * 4.5
            t_leg_r_dy = -k_r * 4.5
            t_leg_l_sy = 1.0 - k_l * 0.09
            t_leg_r_sy = 1.0 - k_r * 0.09
            t_tail_l = 12.0 + math.sin(t * 11.0) * 7.0 - self._drag_inertia * 0.45
            t_tail_r = -12.0 - math.sin(t * 11.0) * 7.0 - self._drag_inertia * 0.45
            t_skirt_rot = -self._tilt * 0.35
        elif waltz_active:
            sw = math.sin(t * 4.2)
            kl = max(0.0, sw) ** 0.80
            kr = max(0.0, -sw) ** 0.80
            # Wide joyous ballet sway matching Image 1: both pale hands clear the twin-tails cleanly!
            w_t = 0.5 + 0.5 * sw
            t_arm_l = 42.0 + (1.0 - w_t) * 32.0 + math.sin(t * 8.4) * 5.0
            t_arm_r = -74.0 + (1.0 - w_t) * 32.0 - math.sin(t * 8.4) * 5.0
            t_arm_l_dx = -10.0
            t_arm_r_dx = 10.0
            t_arm_l_dy = 5.0
            t_arm_r_dy = 5.0
            t_leg_l = kl * 38.0 - kr * 3.0
            t_leg_r = -kr * 38.0 + kl * 3.0
            t_leg_l_dy = -kl * 10.0
            t_leg_r_dy = -kr * 10.0
            t_leg_l_sy = 1.0 - kl * 0.08
            t_leg_r_sy = 1.0 - kr * 0.08
            t_torso_rot = sw * 8.5
            t_skirt_rot = sw * 13.5
            t_tail_l = 16.0 + abs(sw) * 10.0 + sw * 4.5
            t_tail_r = -16.0 - abs(sw) * 10.0 + sw * 4.5
        elif hug_homu_active:
            pulse = 0.5 + 0.5 * math.sin(t * 5.2)
            sway = math.sin(t * 2.6)
            t_arm_l = -48.0 - pulse * 5.0
            t_arm_l_dx = 4.0
            t_arm_l_dy = 3.0
            t_arm_r = 24.0 + pulse * 4.0
            t_arm_r_dx = 1.0
            t_arm_r_dy = 4.0
            t_torso_rot = 2.8 + sway * 2.4
            t_skirt_rot = -sway * 2.8
            t_leg_l = 2.5
            t_leg_r = -2.5
            t_tail_l = 6.5 + sway * 4.5
            t_tail_r = -6.5 + sway * 4.5
            t_homu_squish = pulse
            t_homu_rot = -4.5 + sway * 2.6
        elif self._action_kind == "wave" and self._action_elapsed < self._action_dur:
            t_arm_r = -58.0 + math.sin(t * 9.5) * 10.0
            t_arm_l = 12.0 + math.sin(t * 4.0) * 4.0
            t_torso_rot = -3.2 + self._lean_x * 2.0
            t_leg_l = 3.5
            t_leg_r = -3.5
            t_tail_l = 8.0 + math.sin(t * 5.0) * 4.5
            t_tail_r = -10.0 - math.sin(t * 5.0) * 4.5
        elif self._action_kind == "twirl" and self._action_elapsed < self._action_dur:
            u = max(0.0, min(1.0, self._action_elapsed / max(0.2, self._action_dur)))
            spin_u = max(0.0, min(1.0, (u - 0.14) / 0.72))
            t_twirl_sx = math.cos(spin_u * math.tau)
            env = math.sin(u * math.pi)
            t_arm_l = 14.0 + 48.0 * env
            t_arm_r = -14.0 - 48.0 * env
            t_leg_l = 10.0 * env
            t_leg_r = -10.0 * env
            t_leg_l_dy = -5.0 * env
            t_leg_r_dy = -5.0 * env
            t_skirt_rot = math.sin(spin_u * math.tau) * 7.5
            t_tail_l = 14.0 * env + 4.0
            t_tail_r = -14.0 * env - 4.0
        elif self._action_kind == "stretch" and self._action_elapsed < self._action_dur:
            u = max(0.0, min(1.0, self._action_elapsed / max(0.2, self._action_dur)))
            env = math.sin(u * math.pi)
            t_arm_l = 6.0 + 58.0 * env
            t_arm_r = -6.0 - 58.0 * env
            t_body_dy -= 3.5 * env
            t_torso_rot = math.sin(u * math.tau) * 2.5
            t_tail_l = 6.0 + 6.0 * env
            t_tail_r = -6.0 - 6.0 * env
            sy += 0.042 * env
            sx -= 0.022 * env
        elif self._action_kind == "kick" and self._action_elapsed < self._action_dur:
            t_arm_l = 58.0
            t_arm_r = -58.0
            if self._kick_side >= 0:
                t_leg_r = -28.0
                t_leg_r_dy = -9.0
                t_leg_r_sy = 0.90
                t_leg_l = 8.0
            else:
                t_leg_l = 28.0
                t_leg_l_dy = -9.0
                t_leg_l_sy = 0.90
                t_leg_r = -8.0
            t_skirt_rot = -5.5 * self._kick_side
        elif self._action_kind == "badminton_swing" and self._action_elapsed < self._action_dur:
            u = max(0.0, min(1.0, self._action_elapsed / max(0.18, self._action_dur)))
            if self._badminton_smash:
                t_arm_r = -124.0 + (u ** 0.72) * 148.0
                t_torso_rot = -10.0 + u * 18.0
            else:
                t_arm_r = -92.0 + math.sin(u * math.pi * 0.85) * 96.0
                t_torso_rot = -6.0 + u * 12.0
            t_arm_l = 36.0
            t_leg_l = 9.0
            t_leg_r = -9.0
            t_skirt_rot = t_torso_rot * 1.15
            t_tail_l = 12.0
            t_tail_r = -12.0
        elif self.is_dancing:
            bar = int(t / 1.88) % 4
            s_ph = math.sin(t * 6.7)
            step_l = max(0.0, s_ph)
            step_r = max(0.0, -s_ph)
            t_leg_l = step_l * 18.0
            t_leg_r = -step_r * 18.0
            t_leg_l_dy = -step_l * 7.5
            t_leg_r_dy = -step_r * 7.5
            t_leg_l_sy = 1.0 - step_l * 0.08
            t_leg_r_sy = 1.0 - step_r * 0.08
            t_torso_rot = math.sin(t * 3.35) * 5.2
            t_skirt_rot = s_ph * 6.5
            t_tail_l = 10.0 + abs(s_ph) * 8.0
            t_tail_r = -10.0 - abs(s_ph) * 8.0
            if bar == 0:
                t_arm_l = 74.0 + s_ph * 14.0
                t_arm_r = -28.0 - s_ph * 10.0
            elif bar == 1:
                t_arm_l = 28.0 + s_ph * 10.0
                t_arm_r = -74.0 - s_ph * 14.0
            elif bar == 2:
                t_arm_l = 72.0 + math.sin(t * 13.4) * 14.0
                t_arm_r = -72.0 - math.sin(t * 13.4) * 14.0
            else:
                phase = (t % 1.88) / 1.88
                t_twirl_sx = math.cos(phase * math.tau)
                t_arm_l = 58.0
                t_arm_r = -58.0
        elif patrol_active:
            w_sin = math.sin(walk_phase)
            step_l = max(0.0, w_sin)
            step_r = max(0.0, -w_sin)
            t_leg_l = step_l * 16.0 - step_r * 4.0
            t_leg_r = -step_r * 16.0 + step_l * 4.0
            t_leg_l_dy = -step_l * 8.0
            t_leg_r_dy = -step_r * 8.0
            t_leg_l_sy = 1.0 - step_l * 0.08
            t_leg_r_sy = 1.0 - step_r * 0.08
            # Opposite natural arm swing: when left leg lifts, right arm swings forward-outward & left swings gently
            t_arm_l = 4.0 + step_r * 24.0 - step_l * 6.0
            t_arm_r = -4.0 - step_l * 24.0 + step_r * 6.0
            t_torso_rot = w_sin * 3.2
            t_skirt_rot = -w_sin * 4.5
            t_tail_l = 8.0 + abs(w_sin) * 7.5
            t_tail_r = -8.0 - abs(w_sin) * 7.5
        elif self._perching or self._curr_mood == PetMood.SIT:
            sw = math.sin(t * 3.8)
            t_leg_l = 4.0 + sw * 9.0
            t_leg_r = -4.0 + sw * 9.0
            t_leg_l_dy = -max(0.0, sw) * 4.5
            t_leg_r_dy = -max(0.0, -sw) * 4.5
            t_arm_l = 14.0 + math.sin(t * 2.4) * 4.0
            t_arm_r = -14.0 - math.sin(t * 2.4) * 4.0
        elif self.is_cheering or self._curr_mood == PetMood.CHEER:
            s_ch = math.sin(t * 9.5)
            step_l = max(0.0, s_ch)
            step_r = max(0.0, -s_ch)
            t_arm_l = 58.0 + s_ch * 10.0
            t_arm_r = -58.0 - math.cos(t * 9.5) * 10.0
            t_leg_l = step_l * 12.0
            t_leg_r = -step_r * 12.0
            t_leg_l_dy = -step_l * 5.0
            t_leg_r_dy = -step_r * 5.0
            t_tail_l = 11.0 + abs(s_ch) * 6.0
            t_tail_r = -11.0 - abs(s_ch) * 6.0
        elif self.is_eating or self._curr_mood == PetMood.EAT:
            t_arm_r = -54.0 + math.sin(t * 10.0) * 12.0
            t_arm_l = 14.0 + math.sin(t * 5.0) * 5.0
            tap = max(0.0, math.sin(t * 6.0))
            t_leg_r = -tap * 6.0
            t_leg_r_dy = -tap * 3.0
        elif self._curr_mood in (PetMood.PAT, PetMood.SHY):
            t_arm_l = -14.0 + math.sin(t * 4.0) * 4.0
            t_arm_r = 14.0 - math.sin(t * 4.0) * 4.0
            t_leg_l = -2.0
            t_leg_r = 2.0
        elif self._curr_mood == PetMood.POUT:
            t_arm_l = -12.0 + math.sin(t * 8.5) * 3.5
            t_arm_r = 12.0 - math.sin(t * 8.5) * 3.5
            stomp = abs(math.sin(t * 9.0))
            t_leg_l = stomp * 10.0
            t_leg_l_dy = -stomp * 4.5
            t_leg_l_sy = 1.0 - stomp * 0.05
        elif self.is_blood_moon or self._curr_mood == PetMood.YANDERE:
            t_arm_l = 58.0 + math.sin(t * 5.0) * 8.0
            t_arm_r = -58.0 - math.sin(t * 5.0) * 8.0
            t_torso_rot = math.sin(t * 3.8) * 2.5
        elif self._curr_mood == PetMood.SLEEPY:
            t_arm_l = 2.0 + math.sin(t * 1.3) * 2.0
            t_arm_r = -2.0 - math.sin(t * 1.3) * 2.0
        elif self._curr_mood == PetMood.HAPPY:
            s_hp = math.sin(t * 5.2)
            t_arm_l = 16.0 + s_hp * 10.0
            t_arm_r = -16.0 - s_hp * 10.0
            t_leg_l = max(0.0, s_hp) * 6.0
            t_leg_r = -max(0.0, -s_hp) * 6.0

        # When HOMU plushie is worn and not blocked by open-arm actions, naturally cradle HOMU
        if self._holding_homu and allow_homu and not hug_homu_active:
            gentle = 0.5 + 0.5 * math.sin(t * 2.4)
            t_arm_l = -45.0 - gentle * 3.5
            t_arm_l_dx = 3.5
            t_arm_l_dy = 3.0
            t_arm_r = 22.0 + gentle * 2.5
            t_arm_r_dx = 1.0
            t_arm_r_dy = 3.5
            t_homu_squish = gentle * 0.35
            t_homu_rot = -4.2 + math.sin(t * 1.9) * 2.0
        elif (
            self._badminton_mode
            and not is_drag_state
            and not patrol_active
            and not self._perching
            and not self.is_blood_moon
            and not self.has_timed_action
        ):
            t_arm_r = -34.0 + math.sin(t * 5.0) * 4.5
            t_arm_l = 18.0 + math.sin(t * 5.0) * 3.0
        elif (
            self._weather_effect == "rain"
            and not is_drag_state
            and not patrol_active
            and not self._perching
            and not self.is_dancing
            and not self.is_blood_moon
            and not self.is_eating
            and not self.is_cheering
            and not self.has_timed_action
            and not waltz_active
            and not hug_homu_active
            and self._curr_mood in (PetMood.IDLE, PetMood.HAPPY, PetMood.SHY, PetMood.SLEEPY, PetMood.PAT)
        ):
            t_arm_r = -28.0 + math.sin(t * 2.2) * 2.0

        alpha_limb = 1.0 - math.exp(-18.0 * dt)
        self._arm_l += (t_arm_l - self._arm_l) * alpha_limb
        self._arm_r += (t_arm_r - self._arm_r) * alpha_limb
        self._arm_l_dx += (t_arm_l_dx - self._arm_l_dx) * alpha_limb
        self._arm_l_dy += (t_arm_l_dy - self._arm_l_dy) * alpha_limb
        self._arm_r_dx += (t_arm_r_dx - self._arm_r_dx) * alpha_limb
        self._arm_r_dy += (t_arm_r_dy - self._arm_r_dy) * alpha_limb
        self._homu_squish += (t_homu_squish - self._homu_squish) * alpha_limb
        self._homu_rot += (t_homu_rot - self._homu_rot) * alpha_limb
        self._leg_l += (t_leg_l - self._leg_l) * alpha_limb
        self._leg_r += (t_leg_r - self._leg_r) * alpha_limb
        self._leg_l_dy += (t_leg_l_dy - self._leg_l_dy) * alpha_limb
        self._leg_r_dy += (t_leg_r_dy - self._leg_r_dy) * alpha_limb
        self._leg_l_sy += (t_leg_l_sy - self._leg_l_sy) * alpha_limb
        self._leg_r_sy += (t_leg_r_sy - self._leg_r_sy) * alpha_limb
        self._body_dy += (t_body_dy - self._body_dy) * alpha_limb
        self._tail_l += (t_tail_l - self._tail_l) * alpha_limb
        self._tail_r += (t_tail_r - self._tail_r) * alpha_limb
        self._torso_rot += (t_torso_rot - self._torso_rot) * alpha_limb
        self._skirt_rot += (t_skirt_rot - self._skirt_rot) * alpha_limb
        self._twirl_sx += (t_twirl_sx - self._twirl_sx) * min(1.0, dt * 24.0)

        # Fluid articulated 90° side-profile cyclic walk keyframes (hip+knee bend + elbow swing)
        if side_walk_active:
            u_f = (self._walk_phase / math.tau) % 1.0
            u_b = (u_f + 0.5) % 1.0
            ts_leg_f = _eval_cyclic(u_f, _SIDE_HIP_F_KEYS)
            ts_leg_b = _eval_cyclic(u_b, _SIDE_HIP_F_KEYS)
            ts_knee_f = _eval_cyclic(u_f, _SIDE_KNEE_F_KEYS)
            ts_knee_b = _eval_cyclic(u_b, _SIDE_KNEE_F_KEYS)
            ts_leg_f_dy = _eval_cyclic(u_f, _SIDE_DY_F_KEYS)
            ts_leg_b_dy = _eval_cyclic(u_b, _SIDE_DY_F_KEYS)
            ts_leg_f_sy = 1.0 - max(0.0, -ts_leg_f_dy / 160.0)
            ts_leg_b_sy = 1.0 - max(0.0, -ts_leg_b_dy / 160.0)
            if self._action_kind == "badminton_swing" and self._action_elapsed < self._action_dur:
                u_sw = max(0.0, min(1.0, self._action_elapsed / max(0.18, self._action_dur)))
                ts_arm_f = -96.0 + u_sw * 124.0
                ts_elbow_f = -24.0
            elif self._badminton_mode:
                ts_arm_f = -28.0 + math.sin(self._walk_phase * 2.0) * 8.0
                ts_elbow_f = -36.0
                ts_arm_b = 20.0 + math.sin(self._walk_phase * 2.0) * 4.0
            elif self._holding_homu and allow_homu:
                ts_arm_f = -24.0 + math.sin(self._walk_phase * 2.0) * 3.5
                ts_elbow_f = -30.0 + math.sin(self._walk_phase * 2.0) * 3.0
                ts_arm_b = 18.0 + math.sin(self._walk_phase * 2.0) * 3.0
            else:
                ts_arm_f = _eval_cyclic(u_f, _SIDE_ARM_F_KEYS)
                ts_elbow_f = _eval_cyclic(u_f, _SIDE_ELBOW_F_KEYS)
                ts_arm_b = -ts_arm_f * 0.92
            ts_torso_rot = 4.6 + math.sin(self._walk_phase * 2.0 - 0.3) * 2.8
            ts_head_rot = -1.8 + math.sin(self._walk_phase * 2.0 - 0.9) * 3.8 + self._lean_y * 1.8 + self._laser_tilt_deg * 0.45
            ts_skirt_rot = 4.5 + math.sin(self._walk_phase * 2.0 - 0.7) * 5.8
            ts_tail_near = 12.0 + math.sin(self._walk_phase * 2.0 - 1.0) * 9.5
            ts_tail_far = 9.5 + math.sin(self._walk_phase * 2.0 - 1.1) * 8.0
        else:
            ts_leg_f = 0.0
            ts_leg_b = 0.0
            ts_knee_f = 0.0
            ts_knee_b = 0.0
            ts_leg_f_dy = 0.0
            ts_leg_b_dy = 0.0
            ts_leg_f_sy = 1.0
            ts_leg_b_sy = 1.0
            ts_arm_f = 0.0
            ts_arm_b = 0.0
            ts_elbow_f = 0.0
            ts_torso_rot = 0.0
            ts_head_rot = 0.0
            ts_skirt_rot = 0.0
            ts_tail_near = 4.0
            ts_tail_far = 4.0

        self._s_leg_f += (ts_leg_f - self._s_leg_f) * alpha_limb
        self._s_leg_b += (ts_leg_b - self._s_leg_b) * alpha_limb
        self._s_knee_f += (ts_knee_f - self._s_knee_f) * alpha_limb
        self._s_knee_b += (ts_knee_b - self._s_knee_b) * alpha_limb
        self._s_leg_f_dy += (ts_leg_f_dy - self._s_leg_f_dy) * alpha_limb
        self._s_leg_b_dy += (ts_leg_b_dy - self._s_leg_b_dy) * alpha_limb
        self._s_leg_f_sy += (ts_leg_f_sy - self._s_leg_f_sy) * alpha_limb
        self._s_leg_b_sy += (ts_leg_b_sy - self._s_leg_b_sy) * alpha_limb
        self._s_arm_f += (ts_arm_f - self._s_arm_f) * alpha_limb
        self._s_arm_b += (ts_arm_b - self._s_arm_b) * alpha_limb
        self._s_elbow_f += (ts_elbow_f - self._s_elbow_f) * alpha_limb
        self._s_torso_rot += (ts_torso_rot - self._s_torso_rot) * alpha_limb
        self._s_head_rot += (ts_head_rot - self._s_head_rot) * alpha_limb
        self._s_skirt_rot += (ts_skirt_rot - self._s_skirt_rot) * alpha_limb
        self._s_tail_near += (ts_tail_near - self._s_tail_near) * alpha_limb
        self._s_tail_far += (ts_tail_far - self._s_tail_far) * alpha_limb

        tail_left_deg = max(-28.0, min(28.0, self._tail_l))
        tail_right_deg = max(-28.0, min(28.0, self._tail_r))
        leg_left_deg = self._leg_l
        leg_right_deg = self._leg_r

        if self._edge_peeking or self._airborne:
            shadow_scale = 0.0
            shadow_alpha = 0.0
        elif self._dragging:
            shadow_scale = 0.58
            shadow_alpha = 0.12
        else:
            hop_ratio = min(1.0, (hop_arc + dance_hop + twirl_jump + waltz_hop) / 18.0)
            shadow_scale = max(0.68, 1.0 - hop_ratio * 0.24 - breathe * 0.02)
            shadow_alpha = max(0.14, 0.34 - hop_ratio * 0.16)

        return RenderPose(
            curr_mood=self._curr_mood,
            prev_mood=self._prev_mood,
            blend=self._blend,
            offset_x=offset_x,
            offset_y=offset_y,
            scale_x=sx,
            scale_y=sy,
            rotation_deg=0.0 if self._airborne else self._tilt,
            air_tilt_deg=self._tilt if self._airborne else 0.0,
            aura_energy=aura,
            time_sec=self._time,
            lean_x=self._lean_x,
            lean_y=self._lean_y,
            voice_rms=voice_bounce,
            is_blood_moon=self.is_blood_moon,
            head_rot_deg=head_rot_deg,
            head_dx=head_dx,
            head_dy=head_dy,
            tail_left_deg=tail_left_deg,
            tail_right_deg=tail_right_deg,
            leg_left_deg=leg_left_deg,
            leg_right_deg=leg_right_deg,
            arm_left_deg=self._arm_l,
            arm_right_deg=self._arm_r,
            leg_left_dy=self._leg_l_dy,
            leg_right_dy=self._leg_r_dy,
            leg_left_sy=self._leg_l_sy,
            leg_right_sy=self._leg_r_sy,
            body_dy=self._body_dy,
            torso_rot_deg=self._torso_rot,
            skirt_rot_deg=self._skirt_rot,
            twirl_scale_x=self._twirl_sx,
            walk_side_blend=self._walk_blend,
            side_leg_front_deg=self._s_leg_f,
            side_leg_back_deg=self._s_leg_b,
            side_leg_front_dy=self._s_leg_f_dy,
            side_leg_back_dy=self._s_leg_b_dy,
            side_leg_front_sy=self._s_leg_f_sy,
            side_leg_back_sy=self._s_leg_b_sy,
            side_arm_front_deg=self._s_arm_f,
            side_arm_back_deg=self._s_arm_b,
            side_knee_front_deg=self._s_knee_f,
            side_knee_back_deg=self._s_knee_b,
            side_elbow_front_deg=self._s_elbow_f,
            side_torso_rot_deg=self._s_torso_rot,
            side_head_rot_deg=self._s_head_rot,
            side_skirt_rot_deg=self._s_skirt_rot,
            side_tail_near_deg=self._s_tail_near,
            side_tail_far_deg=self._s_tail_far,
            arm_left_dx=self._arm_l_dx,
            arm_left_dy=self._arm_l_dy,
            arm_right_dx=self._arm_r_dx,
            arm_right_dy=self._arm_r_dy,
            is_hugging_homu=hug_homu_active,
            allow_homu=allow_homu,
            homu_squish=self._homu_squish,
            homu_rot_deg=self._homu_rot,
            is_waltzing=waltz_active,
            shadow_scale=shadow_scale,
            shadow_alpha=shadow_alpha,
            holding_racket=self._badminton_mode and not is_drag_state,
            racket_smash_glow=(
                (1.0 if self._badminton_smash else 0.35)
                * math.sin(max(0.0, min(1.0, self._action_elapsed / max(0.18, self._action_dur))) * math.pi)
                if (self._action_kind == "badminton_swing" and self._action_elapsed < self._action_dur)
                else 0.0
            ),
            music_energy=m_energy,
            music_beat=m_beat,
        )
