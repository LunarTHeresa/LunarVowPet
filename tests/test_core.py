"""Automated unit & asset integrity tests for Lunar Vow Desktop Pet."""

from __future__ import annotations

import json
import os
import pathlib
import tempfile
import time
import unittest
from unittest.mock import patch

import numpy as np
import soundfile as sf
from PIL import Image
from PyQt6.QtWidgets import QApplication

from app import check_action_cooldown
from core.config_store import ConfigStore, compute_bond_tier, resolve_accessories, resolve_default_accessory
from core.models import AccessoryId, AppConfig, DesktopSnapshot, PetMood
from engine.accessories import paint_head_accessory
from engine.animator import PetAnimator
from engine.audio_engine import AudioEngine, _resample_mono
from engine.rig_renderer import ChibiRigRenderer
from engine.sprite_bank import BASE_H, BASE_W, SpriteBank
from engine.vfx import VfxEngine
from services.fortune_service import FORTUNES, draw_fortune
from services.persona_brain import PersonaBrain, parse_mood_reply
from services.voice_service import VoiceService
from services.win_autostart import is_autostart_enabled
from services.window_watcher import WindowWatcher, classify_window
from ui.radial_menu import RadialMenu

ROOT = pathlib.Path(__file__).resolve().parent.parent
_QT_APP = QApplication.instance() or QApplication([])


class CoreTests(unittest.TestCase):
    def test_bond_tiers_progression(self) -> None:
        self.assertEqual(compute_bond_tier(0)[:2], (1, "初遇月影"))
        self.assertEqual(compute_bond_tier(200)[:2], (3, "绯红凝视"))
        self.assertEqual(compute_bond_tier(4000)[:2], (10, "予爱以心"))

    def test_config_store_persistence(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = ConfigStore(pathlib.Path(tmp))
            cfg = store.update_config(volume=0.55, scale=1.15)
            self.assertAlmostEqual(cfg.volume, 0.55)
            self.assertAlmostEqual(cfg.scale, 1.15)
            st, leveled = store.add_affection(100, event="pat", line_id="pat_1")
            self.assertTrue(leveled)
            self.assertEqual(st.level, 2)
            self.assertEqual(st.total_pats, 1)

    def test_persona_brain_offline_chat_and_peek(self) -> None:
        brain = PersonaBrain()
        cfg = ConfigStore().get_config()
        st = ConfigStore().get_state()
        r1 = brain._offline_chat("今天好累呀")
        self.assertEqual(r1.mood, PetMood.PAT)
        self.assertTrue(len(r1.text) > 5)

        r2 = brain._offline_peek(DesktopSnapshot(category="game", hour=15, cpu_percent=40.0))
        self.assertEqual(r2.mood, PetMood.YANDERE)
        mood, body = parse_mood_reply("[MOOD:shy] 讨厌啦，人类！")
        self.assertEqual(mood, PetMood.SHY)
        self.assertEqual(body, "讨厌啦，人类！")

    def test_window_classifier(self) -> None:
        self.assertEqual(classify_window("Code.exe", "main.py"), "code")
        self.assertEqual(classify_window("chrome.exe", "Bilibili - 番剧"), "video")
        self.assertEqual(classify_window("BH3.exe", "Honkai Impact 3rd"), "game")

    def test_animator_and_vfx_stability(self) -> None:
        anim = PetAnimator()
        vfx = VfxEngine(410, 470)
        anim.trigger_blood_moon(2.0)
        vfx.trigger_blood_moon(205.0, 235.0)
        vfx.spawn_emote("♥", 240.0, 120.0)
        vfx.spawn_snack("cake", 240.0, 260.0)
        anim.trigger_eat(1.2)
        for i in range(200):
            pose = anim.step(0.016, voice_rms=(i % 10) / 10.0, patrol_active=(i < 50))
            vfx.step(0.016, 205.0, 235.0)
            self.assertTrue(np.isfinite(pose.offset_x))
            self.assertTrue(np.isfinite(pose.offset_y))
            self.assertTrue(0.8 <= pose.scale_x <= 1.2)
            self.assertTrue(0.8 <= pose.scale_y <= 1.2)
        self.assertEqual(resolve_default_accessory("crown"), AccessoryId.CROWN)

    def test_sprites_rgba_integrity(self) -> None:
        sprites_dir = ROOT / "assets" / "sprites"
        for mood in PetMood:
            p = sprites_dir / f"{mood.value}.png"
            self.assertTrue(p.exists(), f"Missing sprite: {p}")
            im = Image.open(p)
            self.assertEqual(im.mode, "RGBA")
            self.assertEqual(im.size, (768, 960))
            arr = np.array(im)
            # Corners must be completely transparent
            self.assertEqual(int(arr[0, 0, 3]), 0)
            self.assertEqual(int(arr[0, -1, 3]), 0)
            self.assertGreater(int((arr[:, :, 3] > 200).sum()), 20000)

    def test_voice_pack_manifest_and_wavs(self) -> None:
        manifest_path = ROOT / "assets" / "voice" / "manifest.json"
        self.assertTrue(manifest_path.exists(), "Missing assets/voice/manifest.json")
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        lines = manifest.get("lines", [])
        self.assertGreaterEqual(len(lines), 52)
        active_rms_dbs = []
        for entry in lines:
            wav_p = ROOT / "assets" / "voice" / "lines" / entry["file"]
            self.assertTrue(wav_p.exists(), f"Missing WAV: {wav_p}")
            self.assertGreater(wav_p.stat().st_size, 1024, f"WAV too small: {wav_p}")
            data, sr = sf.read(str(wav_p), dtype="float32")
            self.assertTrue(np.all(np.isfinite(data)), f"Non-finite samples in {wav_p.name}")
            dur = len(data) / sr
            pk = float(np.max(np.abs(data)))
            self.assertGreaterEqual(dur, 0.7)
            self.assertGreaterEqual(pk, 0.1)
            self.assertLessEqual(pk, 0.95, f"Peak clipping risk in {wav_p.name}: {pk:.3f}")

            end_win = min(len(data), int(sr * 0.04))
            end_rms = float(np.sqrt(np.mean(data[-end_win:] ** 2)))
            self.assertLess(end_rms, 0.025, f"Clipped tail in {wav_p.name}: end_rms={end_rms:.4f}")

            win = max(1, int(sr * 0.02))
            n = (len(data) // win) * win
            frm = np.sqrt(np.mean(data[:n].reshape(-1, win) ** 2, axis=1))
            p90 = float(np.percentile(frm, 90))
            act = frm[frm > max(0.010, 0.18 * p90)]
            act_rms = float(np.sqrt(np.mean(act ** 2)))
            active_rms_dbs.append(20.0 * float(np.log10(max(act_rms, 1e-5))))

        loudness_spread = max(active_rms_dbs) - min(active_rms_dbs)
        self.assertLess(loudness_spread, 3.5, f"Excessive loudness spread across voice lines: {loudness_spread:.2f} dB")

        # Verify polyphase resampling returns clean finite 44100 Hz samples
        sample_path = ROOT / "assets" / "voice" / "lines" / "official_memory.wav"
        raw, src_sr = sf.read(str(sample_path), dtype="float32")
        res = _resample_mono(raw, int(src_sr), 44100)
        self.assertTrue(np.all(np.isfinite(res)))
        self.assertGreater(len(res), 20000)

    def test_offline_chat_voice_text_parity_and_antirepeat(self) -> None:
        brain = PersonaBrain()
        voices = VoiceService()
        queries = [
            "夸夸我嘛",
            "今天好累呀",
            "我喜欢你",
            "不许乱吃醋",
            "该睡觉啦",
            "早上好",
            "？",
            "你在说什么",
        ]
        for q in queries:
            reply = brain._offline_chat(q)
            self.assertIsNotNone(reply.matched_line_id, f"Missing matched_line_id for query: {q}")
            vl = voices.get_line(reply.matched_line_id or "")
            self.assertIsNotNone(vl, f"Line missing in manifest: {reply.matched_line_id}")
            assert vl is not None
            self.assertEqual(reply.text, vl.text, f"Text mismatch for query {q}: {reply.text} != {vl.text}")

        # Consecutive generic unknown inputs must not lock onto the same line 3 times in a row
        fresh_brain = PersonaBrain()
        ids = [fresh_brain._offline_chat(q).matched_line_id for q in ("？", "你在说什么", "啊这")]
        self.assertGreaterEqual(len(set(ids)), 2, f"Consecutive unknown chats repeated identically: {ids}")

    def test_articulated_animator_bones(self) -> None:
        anim = PetAnimator()
        anim.set_perching(True)
        sit_pose = anim.step(0.18, voice_rms=0.0, patrol_active=False)
        self.assertTrue(-15.0 <= sit_pose.head_rot_deg <= 15.0)
        self.assertNotAlmostEqual(sit_pose.leg_left_deg, 0.0, places=3)
        self.assertGreater(sit_pose.shadow_alpha, 0.0)

        anim.set_perching(False)
        anim.begin_drag()
        anim.update_drag_velocity(12.0)
        drag_pose = anim.step(0.05, voice_rms=0.0, patrol_active=False)
        self.assertLess(drag_pose.shadow_scale, 0.7)
        self.assertNotAlmostEqual(drag_pose.leg_left_deg, 0.0, places=3)

        anim.end_drag()
        patrol_pose = anim.step(0.09, voice_rms=0.2, patrol_active=True)
        self.assertNotAlmostEqual(patrol_pose.leg_left_deg, 0.0, places=3)
        self.assertNotAlmostEqual(patrol_pose.tail_left_deg, 0.0, places=3)

        anim.set_edge_peeking(True)
        peek_pose = anim.step(0.05, voice_rms=0.0, patrol_active=False)
        self.assertEqual(peek_pose.shadow_alpha, 0.0)
        self.assertEqual(peek_pose.shadow_scale, 0.0)

    def test_native_expression_sprites_and_blink_talk(self) -> None:
        sprites_dir = ROOT / "assets" / "sprites"
        for fn in ("blink.png", "talk.png", *(f"{m.value}.png" for m in PetMood)):
            p = sprites_dir / fn
            self.assertTrue(p.exists(), f"Missing native sprite: {fn}")
            im = Image.open(p)
            self.assertEqual(im.mode, "RGBA")
            self.assertEqual(im.size, (768, 960))
            arr = np.array(im)
            self.assertEqual(int(arr[0, 0, 3]), 0)
            self.assertGreater(int((arr[:, :, 3] > 200).sum()), 20000)

        bank = SpriteBank()
        self.assertFalse(bank.has_live_layers())
        self.assertIsNotNone(bank.extra_pixmap("blink"))
        self.assertIsNotNone(bank.extra_pixmap("talk"))
        self.assertIsNone(bank.extra_pixmap("nonexistent"))

    def test_v2_scaling_mood_isolation_privacy_and_radial(self) -> None:
        bank = SpriteBank()
        bank.rebuild_cache(0.50)
        self.assertEqual(bank.sprite_size(), (int(round(BASE_W * 0.50)), int(round(BASE_H * 0.50))))
        bank.rebuild_cache(2.00)
        self.assertEqual(bank.sprite_size(), (int(round(BASE_W * 2.00)), int(round(BASE_H * 2.00))))

        # Default config must NEVER point at personal reverse-proxy API
        default_cfg = AppConfig()
        self.assertEqual(default_cfg.api_base_url, "")
        self.assertEqual(default_cfg.tts_mode, "pack_only")

        # RadialMenu must initialize timers properly and remain visible on popup_at
        radial = RadialMenu(on_action=lambda _k: None)
        self.assertEqual((radial.width(), radial.height()), (360, 360))
        self.assertTrue(hasattr(radial, "_anim"))
        from PyQt6.QtCore import QPointF, Qt
        radial.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
        radial.popup_at(QPointF(500.0, 500.0))
        self.assertTrue(radial.isVisible())
        radial.hide()

        # Switching out of Blood Moon / eating must never fight target preview mood
        anim = PetAnimator()
        anim.trigger_blood_moon(10.0)
        self.assertTrue(anim.is_blood_moon)
        anim.clear_special_states()
        anim.set_mood(PetMood.HAPPY, hold_sec=5.0, force=True)
        pose = anim.step(0.05)
        self.assertFalse(anim.is_blood_moon)
        self.assertEqual(pose.curr_mood, PetMood.HAPPY)

        anim.set_locked_mood(PetMood.POUT)
        anim.set_mood(PetMood.IDLE, hold_sec=5.0, force=False)
        self.assertEqual(anim.mood, PetMood.POUT)

        self.assertEqual(resolve_default_accessory("sunglasses"), AccessoryId.SUNGLASSES)
        self.assertEqual(resolve_default_accessory("cat_headphones"), AccessoryId.CAT_HEADPHONES)

    def test_v2_config_care_meters(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = ConfigStore(pathlib.Path(tmp))
            cfg = store.update_config(
                gravity_enabled=False,
                typing_react_enabled=False,
                water_reminder_min=45,
                hourly_chime_enabled=True,
                scale=1.65,
            )
            self.assertFalse(cfg.gravity_enabled)
            self.assertFalse(cfg.typing_react_enabled)
            self.assertEqual(cfg.water_reminder_min, 45)
            self.assertTrue(cfg.hourly_chime_enabled)
            self.assertAlmostEqual(cfg.scale, 1.65)
            st = store.apply_care(-30, -25)
            self.assertEqual(st.satiety, 55)
            self.assertEqual(st.mood_score, 65)
            st2, _ = store.add_affection(8, event="feed")
            self.assertEqual(st2.satiety, 73)
            self.assertEqual(st2.mood_score, 73)

    def test_flagship_polish_regressions(self) -> None:
        # 1. WindowWatcher emits idle_sleepy only once per idle session, resetting on user return
        watcher = WindowWatcher()
        with patch("services.window_watcher.capture_desktop_snapshot") as mock_snap:
            mock_snap.return_value = DesktopSnapshot(idle_seconds=200.0)
            _, _, l1 = watcher.poll(spy_enabled=False, spy_interval_sec=90)
            _, _, l2 = watcher.poll(spy_enabled=False, spy_interval_sec=90)
            self.assertEqual(l1, "idle_sleepy")
            self.assertIsNone(l2)

            mock_snap.return_value = DesktopSnapshot(idle_seconds=5.0)
            _, _, l3 = watcher.poll(spy_enabled=False, spy_interval_sec=90)
            self.assertIsNone(l3)

            mock_snap.return_value = DesktopSnapshot(idle_seconds=210.0)
            _, _, l4 = watcher.poll(spy_enabled=False, spy_interval_sec=90)
            self.assertEqual(l4, "idle_sleepy")

        # 2. VfxEngine scaling stability across 0.5x..2.0x
        vfx = VfxEngine(410, 470)
        for s in (0.5, 2.0):
            vfx.set_scale(s)
            vfx.resize(int(round(410 * s)), int(round(470 * s)))
            vfx.trigger_blood_moon(205.0 * s, 235.0 * s)
            vfx.step(0.016, 205.0 * s, 235.0 * s)
            self.assertAlmostEqual(vfx._scale, s)

        # 3. Airborne throw keeps DRAG mood and transitions to HAPPY on land_impact
        anim = PetAnimator()
        anim.begin_drag()
        anim.begin_throw()
        self.assertEqual(anim.mood, PetMood.DRAG)
        anim.land_impact()
        self.assertEqual(anim.mood, PetMood.HAPPY)

        # 4. Signature accessories & legacy santa_hat -> moon_halo migration resolve cleanly & paint without errors
        self.assertEqual(resolve_default_accessory("moon_halo"), AccessoryId.MOON_HALO)
        self.assertEqual(resolve_default_accessory("santa_hat"), AccessoryId.MOON_HALO)
        self.assertEqual(resolve_default_accessory("auto"), AccessoryId.NONE)
        self.assertEqual(resolve_default_accessory("crimson_rose"), AccessoryId.CRIMSON_ROSE)
        from PyQt6.QtGui import QImage, QPainter
        canvas = QImage(320, 380, QImage.Format.Format_ARGB32)
        p = QPainter(canvas)
        for acc in AccessoryId:
            paint_head_accessory(p, acc, head_top_y=70.0, head_w=280.0, t=0.4)
        p.end()

    def test_ux_polish_chat_cache_clear_and_autostart(self) -> None:
        # 1. Jealousy phrase must never match cooking rule ("吃")
        brain = PersonaBrain()
        jealous = brain._offline_chat("不许乱吃醋哦")
        self.assertIn(jealous.mood, (PetMood.POUT, PetMood.YANDERE))
        self.assertNotEqual(jealous.matched_line_id, "idle_cook")

        # Non-greeting phrase containing single char "早" must not falsely fire greet_morning
        coding_late = brain._offline_chat("这么早还在写bug")
        self.assertNotEqual(coding_late.matched_line_id, "greet_morning")

        # 2. AudioEngine LRU cache + async playback path works cleanly without crash
        audio = AudioEngine()
        wav_p = ROOT / "assets" / "voice" / "lines" / "official_memory.wav"
        try:
            dur1 = audio.play_voice_file(wav_p)
            self.assertGreater(dur1, 1.0)
            self.assertIn(str(wav_p), audio._voice_cache)
            audio.play_voice_file_async(wav_p)
            audio.stop_voice()
        finally:
            audio.close()

        # 3. ConfigStore.clear_chat_history preserves XP & unlocked lines
        with tempfile.TemporaryDirectory() as tmp:
            store = ConfigStore(pathlib.Path(tmp))
            store.add_affection(50, event="pat", line_id="pat_1")
            store.append_chat("你好", "找到你了，人类", "idle")
            st_before = store.get_state()
            self.assertGreater(len(st_before.chat_history), 0)
            st_after = store.clear_chat_history()
            self.assertEqual(st_after.chat_history, [])
            self.assertEqual(st_after.affection_xp, st_before.affection_xp)
            self.assertIn("pat_1", st_after.unlocked_lines)

        # 4. Windows registry autostart reader returns bool safely without side effects
        self.assertIsInstance(is_autostart_enabled(), bool)

    def test_flagship_gameplay_cooldowns_fortune_anchors_and_dance(self) -> None:
        # 1. PetMood.CHEER label & SpriteBank pose_anchors.json offsets
        self.assertEqual(PetMood.CHEER.label_zh, "星耀欢呼")
        bank = SpriteBank()
        self.assertIsNotNone(bank.pixmap(PetMood.CHEER))
        self.assertIsNotNone(bank.pixmap(PetMood.DRAG))
        self.assertIsNotNone(bank.pixmap(PetMood.SIT))
        self.assertEqual(bank.head_offset(PetMood.IDLE), (0.0, 0.0))
        dx_d, dy_d = bank.head_offset(PetMood.DRAG)
        self.assertAlmostEqual(dx_d, 0.0, delta=4.0)
        self.assertLess(dy_d, -5.0)

        # 2. Configurable 60s anti-spam voice cooldown gating
        self.assertEqual(AppConfig().voice_cooldown_sec, 60)
        buckets: dict[str, float] = {}
        self.assertTrue(check_action_cooldown(buckets, "drag", 60, now=100.0))
        self.assertFalse(check_action_cooldown(buckets, "drag", 60, now=130.0))
        self.assertFalse(check_action_cooldown(buckets, "drag", 60, now=159.9))
        self.assertTrue(check_action_cooldown(buckets, "drag", 60, now=160.1))
        self.assertTrue(check_action_cooldown(buckets, "pat", 60, now=130.0))
        self.assertTrue(check_action_cooldown(buckets, "drag", 0, now=100.5))

        # 3. Zero-token tarot fortune readings
        self.assertGreaterEqual(len(FORTUNES), 12)
        f1 = draw_fortune(daily=True, date_str="2026-12-25")
        f2 = draw_fortune(daily=True, date_str="2026-12-25")
        self.assertEqual(f1, f2)
        f3 = draw_fortune(daily=False)
        self.assertTrue(f3.title and f3.luck_level and f3.advice and f3.luna_quote)

        # 4. Daily check-in streaks, ball best rally, and fortune counter persistence
        with tempfile.TemporaryDirectory() as tmp:
            store = ConfigStore(pathlib.Path(tmp))
            st1, ok1, xp1 = store.daily_checkin(today_str="2026-12-24")
            self.assertTrue(ok1)
            self.assertEqual(st1.checkin_streak, 1)
            self.assertEqual(xp1, 20)
            st2, ok2, xp2 = store.daily_checkin(today_str="2026-12-24")
            self.assertFalse(ok2)
            self.assertEqual(xp2, 0)
            self.assertEqual(st2.checkin_streak, 1)
            st3, ok3, xp3 = store.daily_checkin(today_str="2026-12-25")
            self.assertTrue(ok3)
            self.assertEqual(st3.checkin_streak, 2)
            self.assertEqual(xp3, 25)
            st4, ok4, _xp4 = store.daily_checkin(today_str="2026-12-28")
            self.assertTrue(ok4)
            self.assertEqual(st4.checkin_streak, 1)

            st_r1, rec1 = store.record_rally(5)
            self.assertTrue(rec1)
            self.assertEqual(st_r1.ball_best_rally, 5)
            st_r2, rec2 = store.record_rally(3)
            self.assertFalse(rec2)
            self.assertEqual(st_r2.ball_best_rally, 5)

            st_f = store.record_fortune()
            self.assertEqual(st_f.total_fortunes, 1)

        # 5. Beat dance & cheer animator stability
        anim = PetAnimator()
        anim.trigger_cheer(2.5)
        self.assertEqual(anim.mood, PetMood.CHEER)
        self.assertTrue(anim.is_cheering)
        anim.set_dance_mode(True, duration_sec=10.0)
        self.assertTrue(anim.is_dancing)
        pose = anim.step(0.016, voice_rms=0.0)
        self.assertTrue(-30.0 <= pose.rotation_deg <= 30.0)
        self.assertTrue(0.5 <= pose.scale_x <= 1.5)
        anim.set_dance_mode(False)
        self.assertFalse(anim.is_dancing)

    def test_9bone_rig_assets_renderer_and_fullbody_actions(self) -> None:
        from PyQt6.QtCore import QRectF
        from PyQt6.QtGui import QImage, QPainter

        rig_dir = ROOT / "assets" / "rig"
        meta_path = rig_dir / "rig_meta.json"
        self.assertTrue(meta_path.exists())
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        for part in ("torso", "skirt_back", "arm_left", "arm_right", "leg_left", "leg_right", "tail_left", "tail_right"):
            self.assertIn(part, meta["parts"])
            self.assertTrue((rig_dir / f"{part}.png").exists())
        for mood in PetMood:
            self.assertTrue((rig_dir / f"head_{mood.value}.png").exists())
        for extra in ("blink", "talk"):
            self.assertTrue((rig_dir / f"head_{extra}.png").exists())

        rig = ChibiRigRenderer()
        self.assertTrue(rig.ready)

        def _render_check(anim: PetAnimator, steps: int, patrol: bool, acc: AccessoryId) -> None:
            pose = anim.step(0.016, patrol_active=patrol)
            for _ in range(steps):
                pose = anim.step(0.016, patrol_active=patrol)
            img = QImage(320, 400, QImage.Format.Format_ARGB32)
            img.fill(0)
            p = QPainter(img)
            rig.paint_rig(p, pose, QRectF(20.0, 25.0, 280.0, 350.0), accessory=acc)
            p.end()
            raw = img.bits().asstring(img.sizeInBytes())
            arr = np.frombuffer(raw, dtype=np.uint8).reshape((400, 320, 4))
            self.assertGreater(int(arr[:, :, 3].sum()), 50000)

        a_wave = PetAnimator()
        a_wave.trigger_wave(2.8)
        for _ in range(20):
            p_wave = a_wave.step(0.016)
        self.assertGreater(abs(p_wave.arm_right_deg), 45.0)
        _render_check(a_wave, 4, False, AccessoryId.MOON_HALO)

        a_stretch = PetAnimator()
        a_stretch.trigger_stretch(1.2)
        for _ in range(32):
            p_st = a_stretch.step(0.016)
        self.assertGreater(p_st.arm_left_deg, 50.0)
        self.assertLess(p_st.arm_right_deg, -50.0)

        a_twirl = PetAnimator()
        a_twirl.trigger_twirl(1.2)
        min_twirl_sx = 1.0
        for _ in range(36):
            p_tw = a_twirl.step(0.016)
            min_twirl_sx = min(min_twirl_sx, abs(p_tw.twirl_scale_x))
        self.assertLess(min_twirl_sx, 0.7)

        a_walk = PetAnimator()
        max_leg = 0.0
        max_arm = 0.0
        for _ in range(45):
            pw = a_walk.step(0.016, patrol_active=True)
            self.assertGreaterEqual(pw.leg_left_deg, -8.0)
            self.assertLessEqual(pw.leg_right_deg, 8.0)
            max_leg = max(max_leg, abs(pw.leg_left_deg))
            max_arm = max(max_arm, abs(pw.arm_left_deg))
        self.assertGreater(max_leg, 10.0)
        self.assertGreater(max_arm, 15.0)

        a_drag = PetAnimator()
        a_drag.begin_drag()
        max_drag_leg = 0.0
        for _ in range(35):
            pd = a_drag.step(0.016)
            self.assertGreaterEqual(pd.leg_left_deg, -8.0)
            self.assertLessEqual(pd.leg_right_deg, 8.0)
            max_drag_leg = max(max_drag_leg, abs(pd.leg_left_deg))
        self.assertGreater(abs(pd.arm_left_deg), 40.0)
        self.assertGreater(max_drag_leg, 10.0)
        _render_check(a_drag, 2, False, AccessoryId.SUNGLASSES)

        a_sit = PetAnimator()
        a_sit.set_perching(True)
        _render_check(a_sit, 12, False, AccessoryId.NONE)

        a_dance = PetAnimator()
        a_dance.set_dance_mode(True, duration_sec=10.0)
        for _ in range(35):
            pdance = a_dance.step(0.016)
            self.assertGreaterEqual(pdance.leg_left_deg, -8.0)
            self.assertLessEqual(pdance.leg_right_deg, 8.0)
        _render_check(a_dance, 4, False, AccessoryId.MOON_HALO)

        # IDLE cursor parallax rotates upper torso & head while keeping planted feet completely stationary
        a_idle = PetAnimator()
        a_idle.set_cursor_parallax(1.0, -0.5)
        for _ in range(30):
            pi = a_idle.step(0.016)
        self.assertEqual(pi.offset_x, 0.0)
        self.assertEqual(pi.rotation_deg, 0.0)
        self.assertGreater(abs(pi.head_rot_deg), 3.0)
        self.assertGreater(abs(pi.torso_rot_deg), 2.0)

    def test_side_profile_walk_rig_and_gait(self) -> None:
        from PyQt6.QtCore import QRectF
        from PyQt6.QtGui import QImage, QPainter

        rig_dir = ROOT / "assets" / "rig"
        meta = json.loads((rig_dir / "rig_meta.json").read_text(encoding="utf-8"))
        side_parts = meta.get("side_parts", {})
        for part in (
            "torso_side",
            "skirt_back_side",
            "arm_front_side",
            "arm_back_side",
            "leg_front_side",
            "leg_back_side",
            "tail_near_side",
            "tail_far_side",
        ):
            self.assertIn(part, side_parts)
            self.assertTrue((rig_dir / f"{part}.png").exists())
        for mood in PetMood:
            self.assertTrue((rig_dir / f"head_side_{mood.value}.png").exists())
        for extra in ("blink", "talk"):
            self.assertTrue((rig_dir / f"head_side_{extra}.png").exists())

        rig = ChibiRigRenderer()
        self.assertTrue(rig.ready)
        self.assertTrue(rig.has_side_rig)

        anim = PetAnimator()
        max_leg_f = -999.0
        min_leg_f = 999.0
        max_leg_b = -999.0
        min_leg_b = 999.0
        opposite_arm_checked = False
        for _ in range(60):
            pose = anim.step(0.016, patrol_active=True, walk_speed=1.0)
            max_leg_f = max(max_leg_f, pose.side_leg_front_deg)
            min_leg_f = min(min_leg_f, pose.side_leg_front_deg)
            max_leg_b = max(max_leg_b, pose.side_leg_back_deg)
            min_leg_b = min(min_leg_b, pose.side_leg_back_deg)
            if abs(pose.side_leg_front_deg) > 15.0:
                self.assertLess(pose.side_leg_front_deg * pose.side_arm_front_deg, 0.0)
                opposite_arm_checked = True
        self.assertGreater(pose.walk_side_blend, 0.85)
        self.assertGreater(max_leg_f, 15.0)
        self.assertLess(min_leg_f, -15.0)
        self.assertGreater(max_leg_b, 15.0)
        self.assertLess(min_leg_b, -15.0)
        self.assertTrue(opposite_arm_checked)

        # Render both walking RIGHT and walking LEFT with accessories
        for facing_left, acc in ((False, AccessoryId.MOON_HALO), (True, AccessoryId.SUNGLASSES)):
            img = QImage(320, 400, QImage.Format.Format_ARGB32)
            img.fill(0)
            p = QPainter(img)
            rig.paint_rig(p, pose, QRectF(20.0, 25.0, 280.0, 350.0), accessory=acc, facing_left=facing_left)
            p.end()
            raw = img.bits().asstring(img.sizeInBytes())
            arr = np.frombuffer(raw, dtype=np.uint8).reshape((400, 320, 4))
            self.assertGreater(int(arr[:, :, 3].sum()), 50000)

        # Returning to idle decays walk_side_blend back near 0.0
        for _ in range(45):
            pose_idle = anim.step(0.016, patrol_active=False)
        self.assertLess(pose_idle.walk_side_blend, 0.1)

        # Dancing stays front-facing (walk_side_blend < 0.05) even if patrol_active=True
        anim_d = PetAnimator()
        anim_d.set_dance_mode(True, duration_sec=8.0)
        for _ in range(25):
            pose_d = anim_d.step(0.016, patrol_active=True)
        self.assertLess(pose_d.walk_side_blend, 0.05)

    def test_gameplay_bugfixes_regression(self) -> None:
        import time
        from PyQt6.QtCore import QPointF, QRect, Qt
        from PyQt6.QtGui import QMouseEvent
        from ui.ball_window import DesktopBallWindow
        from ui.pet_window import PetWindow
        from ui.speech_bubble import SpeechBubble

        # 1. DesktopBallWindow ignores resting/kick while dragged and disables DWM drop shadow
        ball = DesktopBallWindow()
        self.assertTrue(bool(ball.windowFlags() & Qt.WindowType.NoDropShadowWindowHint))
        ball.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
        ball.show()
        try:
            rect = ball._screen_bounds()
            ball._gy = rect.bottom() - ball.RADIUS - 1.0
            ball._vx = 0.0
            ball._vy = 0.0
            self.assertTrue(ball.is_resting())
            ball._dragging = True
            self.assertFalse(ball.is_resting())
            ball.kick_by_pet(320.0, -520.0)
            self.assertEqual(ball._vx, 0.0)
            self.assertEqual(ball._vy, 0.0)
        finally:
            ball.dismiss()

        # 2. WindowWatcher.focus_state() never consumes focus_done before poll()
        watcher = WindowWatcher()
        watcher.start_focus(1)
        watcher._focus_end_ts = time.time() - 1.0
        f1 = watcher.focus_state()
        f2 = watcher.focus_state()
        self.assertTrue(f1.completed)
        self.assertTrue(f2.completed)
        self.assertTrue(watcher._focus_active)
        with patch("services.window_watcher.capture_desktop_snapshot") as mock_snap:
            mock_snap.return_value = DesktopSnapshot(idle_seconds=1.0)
            _snap, f3, lid = watcher.poll(spy_enabled=False, spy_interval_sec=90)
        self.assertEqual(lid, "focus_done")
        self.assertTrue(f3.completed)
        self.assertFalse(f3.active)
        self.assertFalse(watcher._focus_active)

        # 3. PetAnimator headpat anti-spam cap/cooldown, locked-mood restore, drag stops dance
        anim = PetAnimator()
        fake_now = [1000.0]
        with patch("engine.animator.time.time", side_effect=lambda: fake_now[0]):
            triggers = 0
            for i in range(12):
                fake_now[0] += 0.02
                x = 120.0 if (i % 2 == 0) else 150.0
                if anim.handle_head_motion(x, True):
                    triggers += 1
            self.assertEqual(triggers, 1)
            self.assertLessEqual(anim._pat_score, 3.2)
            fake_now[0] += 0.90
            next_trig = any(
                anim.handle_head_motion(120.0 if (k % 2 == 0) else 150.0, True)
                for k in range(4)
            )
            self.assertTrue(next_trig)

            anim.set_locked_mood(PetMood.SHY)
            anim.trigger_eat(0.4)
            self.assertEqual(anim.mood, PetMood.EAT)
            fake_now[0] += 1.0
            pose_restored = anim.step(0.05)
            self.assertEqual(pose_restored.curr_mood, PetMood.SHY)

        anim.set_dance_mode(True, duration_sec=8.0)
        self.assertTrue(anim.is_dancing)
        anim.begin_drag()
        self.assertFalse(anim.is_dancing)

        # 4. SpeechBubble resets _hover_paused on show_speech and close
        bubble = SpeechBubble(get_bands=lambda: [0.1] * 5)
        bubble.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
        bubble.show_speech("第一句话", PetMood.IDLE, 2.0)
        bubble._hover_paused = True
        bubble.show_speech("第二句话", PetMood.HAPPY, 2.0)
        self.assertFalse(bubble._hover_paused)
        bubble._hover_paused = True
        r_click = QMouseEvent(
            QMouseEvent.Type.MouseButtonPress,
            QPointF(10.0, 10.0),
            QPointF(10.0, 10.0),
            Qt.MouseButton.RightButton,
            Qt.MouseButton.RightButton,
            Qt.KeyboardModifier.NoModifier,
        )
        bubble.mousePressEvent(r_click)
        self.assertFalse(bubble._hover_paused)
        self.assertFalse(bubble.isVisible())

        # 5. PetWindow._walk_bounds, perch min top Y & sub-pixel right-walk at scale=0.6
        from PyQt6.QtGui import QGuiApplication

        audio = AudioEngine()
        try:
            pet = PetWindow(
                sprites=SpriteBank(),
                animator=PetAnimator(),
                vfx=VfxEngine(),
                audio=audio,
                on_headpat=lambda: None,
                on_poke=lambda _s: None,
                on_drag_start=lambda: None,
                on_drag_end=lambda: None,
                on_right_click=lambda _p: None,
                on_open_bond=lambda: None,
                on_anchor_moved=lambda _x, _y: None,
            )
            geo = QRect(0, 0, 1920, 1040)
            min_x, max_x = pet._walk_bounds(geo)
            sr = pet._sprite_rect()
            self.assertLess(min_x, 0)
            self.assertEqual(min_x, int(geo.left() - sr.left() + 8))
            self.assertEqual(max_x, int(geo.right() - sr.right() - 8))
            mt_10 = pet._perch_min_top_y(geo)
            self.assertGreater(mt_10, 0)
            self.assertLess(mt_10, 320)

            pet.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
            pet.set_scale(0.6)
            mt_06 = pet._perch_min_top_y(geo)
            self.assertGreater(mt_06, 0)
            self.assertLess(mt_06, 200)

            real_geo = QGuiApplication.primaryScreen().availableGeometry()
            pet.move(real_geo.left() + 120, real_geo.bottom() - pet.height() - 4)
            pet._sync_pos_f()
            start_x = pet.x()
            pet._patrol_enabled = True
            pet._patrol_dir = 1
            pet._patrol_next_ts = 0.0
            pet._patrol_until = time.time() + 10.0
            pet._hovered = False
            pet.show()
            fake_perf = [5000.0]
            pet._last_frame_ts = fake_perf[0]
            with patch("ui.pet_window.time.perf_counter", side_effect=lambda: fake_perf[0]):
                for _ in range(30):
                    fake_perf[0] += 0.016
                    pet._on_frame()
            self.assertGreaterEqual(pet.x(), start_x + 15)
            pet.close()
        finally:
            audio.close()

    def test_waltz_hug_homu_stackable_accessories_and_articulated_walk(self) -> None:
        from PyQt6.QtCore import QRectF
        from PyQt6.QtGui import QImage, QPainter

        # 1. HOMU plushie asset RGBA integrity
        homu_path = ROOT / "assets" / "accessories" / "homu_plush.png"
        self.assertTrue(homu_path.exists(), f"Missing HOMU asset: {homu_path}")
        homu_im = Image.open(homu_path)
        self.assertEqual(homu_im.mode, "RGBA")
        homu_arr = np.array(homu_im)
        self.assertEqual(int(homu_arr[0, 0, 3]), 0)
        self.assertGreater(int((homu_arr[:, :, 3] > 200).sum()), 10000)

        # 2. Multi-accessory stacking & ConfigStore migration
        with tempfile.TemporaryDirectory() as tmp:
            tmp_p = pathlib.Path(tmp)
            # Legacy single-accessory config migrates automatically into stackable accessories list
            (tmp_p / "config.json").write_text(json.dumps({"accessory": "crown"}), encoding="utf-8")
            store = ConfigStore(tmp_p)
            self.assertEqual(store.get_config().accessories, ["crown"])
            cfg = store.update_config(accessories=["crown", "head_bat", "moon_halo", "homu_plush", "sunglasses"])
            resolved = resolve_accessories(cfg.accessories, cfg.accessory)
            self.assertEqual(
                set(resolved),
                {AccessoryId.CROWN, AccessoryId.HEAD_BAT, AccessoryId.MOON_HALO, AccessoryId.HOMU_PLUSH, AccessoryId.SUNGLASSES},
            )

        # 3. Articulated 2-segment side-walk sub-parts + knee/elbow flexion + clean multi-accessory render
        rig_dir = ROOT / "assets" / "rig"
        meta = json.loads((rig_dir / "rig_meta.json").read_text(encoding="utf-8"))
        side_parts = meta.get("side_parts", {})
        for sub_k in (
            "leg_front_upper_side",
            "leg_front_lower_side",
            "leg_back_upper_side",
            "leg_back_lower_side",
            "arm_front_upper_side",
            "arm_front_lower_side",
        ):
            self.assertIn(sub_k, side_parts)
            self.assertTrue((rig_dir / f"{sub_k}.png").exists())

        anim = PetAnimator()
        max_knee = 0.0
        min_elbow = 999.0
        for _ in range(70):
            pose = anim.step(0.016, patrol_active=True, walk_speed=1.0)
            max_knee = max(max_knee, pose.side_knee_front_deg)
            min_elbow = min(min_elbow, pose.side_elbow_front_deg)
            if abs(pose.side_leg_front_deg) > 15.0:
                self.assertLess(pose.side_leg_front_deg * pose.side_arm_front_deg, 0.0)
        self.assertGreater(max_knee, 30.0)
        self.assertLess(min_elbow, -12.0)

        rig = ChibiRigRenderer()
        all_accs = [a for a in AccessoryId if a != AccessoryId.NONE]
        for is_side in (False, True):
            a_r = PetAnimator()
            p_r = a_r.step(0.016, patrol_active=is_side)
            if is_side:
                for _ in range(25):
                    p_r = a_r.step(0.016, patrol_active=True)
            img = QImage(320, 400, QImage.Format.Format_ARGB32)
            img.fill(0)
            pt = QPainter(img)
            rig.paint_rig(pt, p_r, QRectF(20.0, 25.0, 280.0, 350.0), accessories=all_accs, facing_left=False)
            pt.end()
            raw = img.bits().asstring(img.sizeInBytes())
            arr = np.frombuffer(raw, dtype=np.uint8).reshape((400, 320, 4))
            self.assertGreater(int(arr[:, :, 3].sum()), 50000)

        # 4. Waltz & Hug-HOMU choreography + crescent moon VFX
        a_w = PetAnimator()
        a_w.trigger_waltz(6.5)
        max_out_l, min_out_r = 0.0, 0.0
        for _ in range(85):
            pw = a_w.step(0.016)
            self.assertTrue(pw.is_waltzing)
            self.assertEqual(pw.curr_mood, PetMood.HAPPY)
            max_out_l = max(max_out_l, pw.leg_left_deg)
            min_out_r = min(min_out_r, pw.leg_right_deg)
        self.assertGreater(max_out_l, 22.0)
        self.assertLess(min_out_r, -22.0)

        a_h = PetAnimator()
        a_h.trigger_hug_homu(5.5)
        vfx = VfxEngine(410, 470)
        vfx.trigger_homu_crescent(205.0, 235.0, 5.5)
        for _ in range(30):
            ph = a_h.step(0.016)
            vfx.step(0.016, 205.0, 235.0)
        self.assertTrue(ph.is_hugging_homu)
        self.assertLess(ph.arm_left_deg, -30.0)
        self.assertGreater(ph.arm_right_deg, 25.0)
        self.assertTrue(vfx.is_homu_crescent)

    def test_bugfix_dpi_guard_homu_drag_vfx_and_edge_peek(self) -> None:
        from PyQt6.QtCore import QSize, Qt
        from PyQt6.QtGui import QResizeEvent
        from services.voice_service import VoiceService
        from ui.ball_window import DesktopButterflyWindow
        from ui.drawer import CompanionDrawer
        from ui.pet_window import PetWindow

        # 1. Dragging interrupts waltz & hug_homu cleanly, yielding DRAG pose & hiding HOMU
        for trigger_fn in (lambda a: a.trigger_waltz(6.5), lambda a: a.trigger_hug_homu(5.5)):
            anim = PetAnimator()
            anim.set_holding_homu(True)
            trigger_fn(anim)
            anim.begin_drag()
            pose = anim.step(0.03)
            self.assertEqual(pose.curr_mood, PetMood.DRAG)
            self.assertFalse(pose.is_waltzing)
            self.assertFalse(pose.is_hugging_homu)
            self.assertFalse(pose.allow_homu)
            self.assertGreater(pose.arm_left_deg, 20.0)

        # 2. allow_homu is False during all open-arm actions & True during serene/hugging states
        for act_fn in (
            lambda a: a.trigger_wave(2.5),
            lambda a: a.trigger_twirl(1.5),
            lambda a: a.trigger_stretch(2.5),
            lambda a: a.trigger_ball_kick(1, 0.5),
            lambda a: a.set_dance_mode(True, 6.0),
            lambda a: a.trigger_eat(2.5),
            lambda a: a.trigger_cheer(2.5),
            lambda a: a.trigger_blood_moon(2.5),
            lambda a: a.trigger_waltz(4.0),
        ):
            a = PetAnimator()
            a.set_holding_homu(True)
            act_fn(a)
            p = a.step(0.03)
            self.assertFalse(p.allow_homu)

        for ok_fn in (
            lambda a: None,
            lambda a: a.set_perching(True),
            lambda a: a.trigger_hug_homu(4.0),
        ):
            a = PetAnimator()
            a.set_holding_homu(True)
            ok_fn(a)
            for _ in range(25):
                p = a.step(0.03)
            self.assertTrue(p.allow_homu)
            self.assertLessEqual(p.arm_left_dx, 6.0)

        # Side walk keeps HOMU allowed & stationary arms anchored
        a_sw = PetAnimator()
        a_sw.set_holding_homu(True)
        for _ in range(30):
            p_sw = a_sw.step(0.03, patrol_active=True)
        self.assertTrue(p_sw.allow_homu)
        self.assertGreater(p_sw.walk_side_blend, 0.9)

        # 3. Left vs Right edge-peek tilt direction + VFX clear_action_fx
        a_ep = PetAnimator()
        a_ep.set_edge_peeking(True, side="left")
        self.assertEqual(a_ep._edge_peek_dir, 1)
        p_ep = a_ep.step(0.05)
        self.assertGreater(p_ep.rotation_deg, 0.0)
        a_ep.set_edge_peeking(True, side="right")
        self.assertEqual(a_ep._edge_peek_dir, -1)

        vfx = VfxEngine(410, 470)
        vfx.trigger_homu_crescent(205.0, 235.0, 5.5)
        vfx.trigger_waltz_petals(205.0, 235.0, 6.5)
        self.assertTrue(vfx.is_homu_crescent)
        self.assertTrue(vfx.is_waltzing)
        vfx.clear_action_fx()
        self.assertFalse(vfx.is_homu_crescent)
        self.assertEqual(vfx._homu_crescent_alpha, 0.0)
        self.assertFalse(vfx.is_waltzing)

        # 4. DesktopButterflyWindow has single working showEvent & fixed size guard
        btf = DesktopButterflyWindow()
        self.assertEqual((btf.width(), btf.height()), (btf.SIZE, btf.SIZE))
        btf.stop()

        # 5. PetWindow size guard restores (205, 235) at scale=0.5 after simulated DPI shrink
        audio = AudioEngine()
        try:
            pet = PetWindow(
                sprites=SpriteBank(),
                animator=PetAnimator(),
                vfx=VfxEngine(),
                audio=audio,
                on_headpat=lambda: None,
                on_poke=lambda _s: None,
                on_drag_start=lambda: None,
                on_drag_end=lambda: None,
                on_right_click=lambda _p: None,
                on_open_bond=lambda: None,
                on_anchor_moved=lambda _x, _y: None,
            )
            pet.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
            pet.set_scale(0.5)
            self.assertEqual((pet.width(), pet.height()), (205, 235))
            pet.resize(91, 105)
            pet.resizeEvent(QResizeEvent(QSize(91, 105), QSize(205, 235)))
            self.assertEqual((pet.width(), pet.height()), (205, 235))
            pet.close()
        finally:
            audio.close()

        # 6. CompanionDrawer stays fixed at width 482 even with populated 52-line voice gallery
        drawer = CompanionDrawer(
            on_send_chat=lambda _t: None,
            on_peek=lambda: None,
            on_replay_line=lambda _t: None,
            on_play_gallery=lambda _lid: None,
            on_feed_snack=lambda _k: None,
            on_set_accessory=lambda _a: None,
            on_cute_action=lambda _a: None,
            on_start_focus=lambda _m: None,
            on_stop_focus=lambda: None,
            on_save_config=lambda _d: None,
            on_scale_preview=lambda _s: None,
        )
        drawer.populate_gallery(VoiceService().all_lines())
        drawer.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
        drawer.show()
        _QT_APP.processEvents()
        self.assertEqual((drawer.width(), drawer.height()), (518, 602))
        drawer.close()

    def test_frozen_paths_and_autostart_command(self) -> None:
        import sys
        from core import paths
        from services import win_autostart

        with tempfile.TemporaryDirectory() as tmp:
            root_p = pathlib.Path(tmp)
            exe_dir = root_p / "bundle"
            meipass_dir = root_p / "mei"
            local_app = root_p / "localappdata"
            exe_dir.mkdir(parents=True, exist_ok=True)
            meipass_dir.mkdir(parents=True, exist_ok=True)
            fake_exe = exe_dir / "LunarVowPet.exe"
            fake_exe.write_bytes(b"MZ")

            with (
                patch.object(sys, "frozen", True, create=True),
                patch.object(sys, "_MEIPASS", str(meipass_dir), create=True),
                patch.object(sys, "executable", str(fake_exe)),
                patch.dict(os.environ, {"LOCALAPPDATA": str(local_app)}, clear=False),
            ):
                self.assertTrue(paths.is_frozen())
                self.assertEqual(paths.get_resource_root(), meipass_dir.resolve())
                self.assertEqual(paths.get_exe_dir(), exe_dir.resolve())
                self.assertEqual(paths.get_data_dir(), local_app / paths.APP_DATA_FOLDER_NAME)
                self.assertEqual(win_autostart._launch_command(), f'"{fake_exe.resolve()}"')

                marker = exe_dir / ".portable"
                marker.write_text("1", encoding="utf-8")
                self.assertEqual(paths.get_data_dir(), exe_dir.resolve() / "data")

    def test_audio_engine_dynamic_routing_and_idle_suspend(self) -> None:
        from engine.audio_engine import _pick_output_device

        dev_idx = _pick_output_device()
        self.assertTrue(dev_idx is None or isinstance(dev_idx, int))

        audio = AudioEngine()
        wav_p = ROOT / "assets" / "voice" / "lines" / "official_memory.wav"
        try:
            dur = audio.play_voice_file(wav_p)
            self.assertGreater(dur, 1.0)
            audio.stop_voice()
            with audio._lock:
                audio._fadeout_buf = None
                audio._sfx_layers.clear()
            audio._suspend_if_idle()
            self.assertIsNone(audio._stream)
            self.assertTrue(audio._available)

            # Next playback after idle suspend transparently reopens output stream
            audio.play_chime()
            self.assertTrue(audio._ensure_stream_active())
        finally:
            audio.close()

    def test_deepseek_and_openai_api_compatibility(self) -> None:
        import httpx
        from core.models import BondState
        from services.persona_brain import (
            infer_default_model,
            normalize_chat_completions_url,
        )
        from ui.drawer import CompanionDrawer

        # 1. URL normalization across all common DeepSeek / OpenAI / Gemini / local forms
        self.assertEqual(
            normalize_chat_completions_url("https://api.deepseek.com"),
            "https://api.deepseek.com/v1/chat/completions",
        )
        self.assertEqual(
            normalize_chat_completions_url("https://api.deepseek.com/"),
            "https://api.deepseek.com/v1/chat/completions",
        )
        self.assertEqual(
            normalize_chat_completions_url("https://api.deepseek.com/v1"),
            "https://api.deepseek.com/v1/chat/completions",
        )
        self.assertEqual(
            normalize_chat_completions_url("https://api.deepseek.com/chat/completions"),
            "https://api.deepseek.com/chat/completions",
        )
        self.assertEqual(
            normalize_chat_completions_url("https://api.deepseek.com/v1/chat/completions"),
            "https://api.deepseek.com/v1/chat/completions",
        )
        self.assertEqual(
            normalize_chat_completions_url("api.deepseek.com"),
            "https://api.deepseek.com/v1/chat/completions",
        )
        self.assertEqual(
            normalize_chat_completions_url("https://generativelanguage.googleapis.com/v1beta/openai"),
            "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions",
        )
        self.assertEqual(
            normalize_chat_completions_url("localhost:11434/v1"),
            "http://localhost:11434/v1/chat/completions",
        )

        # 2. Default model inference (updated to 2026 DeepSeek V4 lineup)
        self.assertEqual(infer_default_model("https://api.deepseek.com", ""), "deepseek-flash")
        self.assertEqual(
            infer_default_model("https://api.deepseek.com", "deepseek-v4-pro"),
            "deepseek-v4-pro",
        )
        self.assertEqual(infer_default_model("https://example.com/v1", ""), "")

        # 3. Mocked httpx.Client flows (deepseek-chat, deepseek-reasoner, 402, ProxyError fallback, peek fallback)
        recorded_calls: list[dict] = []

        class _FakeResp:
            def __init__(self, status_code: int, payload: dict | None = None, text: str = "") -> None:
                self.status_code = status_code
                self._payload = payload
                self.text = text or (json.dumps(payload, ensure_ascii=False) if payload is not None else "")

            def json(self):
                if self._payload is None:
                    raise ValueError("invalid json")
                return self._payload

        def _make_fake_client_cls(handler):
            class _FakeClient:
                def __init__(self, *args, **kwargs) -> None:
                    self.trust_env = kwargs.get("trust_env", True)

                def __enter__(self):
                    return self

                def __exit__(self, *_args):
                    return False

                def post(self, url, headers=None, json=None):
                    recorded_calls.append({"url": url, "trust_env": self.trust_env, "json": json})
                    return handler(url, self.trust_env, json)

            return _FakeClient

        brain = PersonaBrain()
        ds_cfg = AppConfig(api_base_url="https://api.deepseek.com/chat/completions", api_key="sk-ds-test", model="")
        st = BondState()

        # 3a. deepseek-flash (V4.1-Flash inferred by default, disables thinking for snappy chat & supports thinking-400 retry)
        with patch.object(
            httpx,
            "Client",
            _make_fake_client_cls(
                lambda _u, _te, _j: _FakeResp(
                    200,
                    {"choices": [{"message": {"content": "[MOOD:happy] 终于连上啦，人类！"}}]},
                )
            ),
        ):
            ok, msg = brain.test_connection(ds_cfg, "sk-ds-test")
            self.assertTrue(ok)
            self.assertIn("deepseek-flash", msg)
            reply = brain.chat("你好呀", ds_cfg, "sk-ds-test", st)
            self.assertEqual(reply.source, "llm")
            self.assertEqual(reply.error, "")
            self.assertEqual(reply.mood, PetMood.HAPPY)
            self.assertEqual(reply.text, "终于连上啦，人类！")
            self.assertEqual(recorded_calls[-1]["url"], "https://api.deepseek.com/chat/completions")
            self.assertEqual(recorded_calls[-1]["json"]["model"], "deepseek-flash")
            self.assertEqual(recorded_calls[-1]["json"].get("thinking"), {"type": "disabled"})

        # 3a2. Relay that rejects 'thinking' field with 400 automatically retries without it
        recorded_calls.clear()

        def _thinking_reject_handler(_u, _te, j):
            if "thinking" in j:
                return _FakeResp(400, {"error": {"message": "unknown field: thinking"}})
            return _FakeResp(200, {"choices": [{"message": {"content": "[MOOD:happy] 自动兼容中转站啦！"}}]})

        with patch.object(httpx, "Client", _make_fake_client_cls(_thinking_reject_handler)):
            reply = brain.chat("中转测试", ds_cfg, "sk-ds-test", st)
            self.assertEqual(reply.source, "llm")
            self.assertEqual(len(recorded_calls), 2)
            self.assertNotIn("thinking", recorded_calls[-1]["json"])
            self.assertGreaterEqual(recorded_calls[-1]["json"]["max_tokens"], 1024)

        # 3b. deepseek-reasoner (no temperature, larger max_tokens, strips <think> blocks)
        recorded_calls.clear()
        r1_cfg = AppConfig(api_base_url="https://api.deepseek.com", api_key="sk-ds-test", model="deepseek-reasoner")
        with patch.object(
            httpx,
            "Client",
            _make_fake_client_cls(
                lambda _u, _te, _j: _FakeResp(
                    200,
                    {
                        "choices": [
                            {
                                "message": {
                                    "reasoning_content": "先想想怎么用月下的口吻回复。",
                                    "content": "<think>内心独白</think>[MOOD:shy] 哼，才没有偷偷想你呢。",
                                }
                            }
                        ]
                    },
                )
            ),
        ):
            ok, _msg = brain.test_connection(r1_cfg, "sk-ds-test")
            self.assertTrue(ok)
            self.assertGreaterEqual(recorded_calls[-1]["json"]["max_tokens"], 256)
            reply = brain.chat("想你了", r1_cfg, "sk-ds-test", st)
            self.assertEqual(reply.source, "llm")
            self.assertEqual(reply.mood, PetMood.SHY)
            self.assertEqual(reply.text, "哼，才没有偷偷想你呢。")
            chat_payload = recorded_calls[-1]["json"]
            self.assertGreaterEqual(chat_payload["max_tokens"], 1024)
            self.assertNotIn("temperature", chat_payload)

        # 3c. 402 Insufficient Balance surfaces cleanly in test_connection & offline fallback reply.error
        with patch.object(
            httpx,
            "Client",
            _make_fake_client_cls(
                lambda _u, _te, _j: _FakeResp(402, {"error": {"message": "Insufficient Balance"}})
            ),
        ):
            ok, msg = brain.test_connection(r1_cfg, "sk-ds-test")
            self.assertFalse(ok)
            self.assertIn("402", msg)
            reply = brain.chat("你好", r1_cfg, "sk-ds-test", st)
            self.assertEqual(reply.source, "offline")
            self.assertIn("402", reply.error)
            self.assertIn("402", brain.last_error)

        # 3d. ProxyError automatically falls back to direct trust_env=False and succeeds
        recorded_calls.clear()

        def _proxy_fallback_handler(_u, trust_env, _j):
            if trust_env:
                raise httpx.ProxyError("dead local proxy")
            return _FakeResp(200, {"choices": [{"message": {"content": "[MOOD:idle] 绕开坏代理连上啦，人类。"}}]})

        with patch.object(httpx, "Client", _make_fake_client_cls(_proxy_fallback_handler)):
            reply = brain.chat("测试代理", ds_cfg, "sk-ds-test", st)
            self.assertEqual(reply.source, "llm")
            self.assertEqual(reply.error, "")
            self.assertEqual([c["trust_env"] for c in recorded_calls], [True, False])

        # 3e. peek_screen uses native vision on deepseek-flash (V4.1-Flash), text-only on deepseek-v4-pro, and falls back on vision 400
        recorded_calls.clear()
        snap = DesktopSnapshot(process="Code.exe", title="app.py", category="code", cpu_percent=22.0, hour=21)
        with patch.object(
            httpx,
            "Client",
            _make_fake_client_cls(
                lambda _u, _te, j: _FakeResp(
                    200, {"choices": [{"message": {"content": "[MOOD:happy] 人类又在认真写代码呀。"}}]}
                )
            ),
        ):
            peek_flash = brain.peek_screen("ZmFrZQ==", snap, ds_cfg, "sk-ds-test")
            self.assertEqual(peek_flash.source, "vision")
            self.assertIsInstance(recorded_calls[-1]["json"]["messages"][-1]["content"], list)

            pro_cfg = AppConfig(api_base_url="https://api.deepseek.com", api_key="sk-ds-test", model="deepseek-v4-pro")
            peek_pro = brain.peek_screen("ZmFrZQ==", snap, pro_cfg, "sk-ds-test")
            self.assertEqual(peek_pro.source, "llm")
            self.assertEqual(peek_pro.mood, PetMood.HAPPY)
            # DeepSeek-V4-Pro is text-only and skips image_url directly
            self.assertIsInstance(recorded_calls[-1]["json"]["messages"][-1]["content"], str)

        recorded_calls.clear()
        generic_cfg = AppConfig(api_base_url="https://api.example.com/v1", api_key="sk-gen", model="text-only-m")

        def _vision_400_handler(_u, _te, j):
            user_msg = j["messages"][-1]["content"]
            if isinstance(user_msg, list):
                return _FakeResp(400, {"error": {"message": "image_url not supported"}})
            return _FakeResp(200, {"choices": [{"message": {"content": "[MOOD:pout] 虽然看不清图，但我知道你在看屏幕哦。"}}]})

        with patch.object(httpx, "Client", _make_fake_client_cls(_vision_400_handler)):
            peek_gen = brain.peek_screen("ZmFrZQ==", snap, generic_cfg, "sk-gen")
            self.assertEqual(peek_gen.source, "llm")
            self.assertEqual(peek_gen.mood, PetMood.POUT)
            self.assertEqual(len(recorded_calls), 2)

        # 4. CompanionDrawer keeps unsaved API inputs across unrelated load_config & supports Provider dropdown
        drawer = CompanionDrawer(
            on_send_chat=lambda _t: None,
            on_peek=lambda: None,
            on_replay_line=lambda _t: None,
            on_play_gallery=lambda _lid: None,
            on_feed_snack=lambda _k: None,
            on_set_accessory=lambda _a: None,
            on_cute_action=lambda _a: None,
            on_start_focus=lambda _m: None,
            on_stop_focus=lambda: None,
            on_save_config=lambda _d: None,
            on_scale_preview=lambda _s: None,
        )
        drawer.load_config(AppConfig())
        drawer._api_url.setText("https://api.deepseek.com")
        drawer._api_key.setText("sk-unsaved-secret")
        drawer._api_model.setEditText("deepseek-chat")
        # Simulate scale/patrol config reload with unchanged saved API values (empty)
        drawer.load_config(AppConfig(scale=1.25, patrol_enabled=True))
        self.assertEqual(drawer._api_url.text(), "https://api.deepseek.com")
        self.assertEqual(drawer._api_key.text(), "sk-unsaved-secret")
        self.assertEqual(drawer._api_model.currentText(), "deepseek-chat")

        # Selecting provider fills URL without wiping existing API Key and does NOT fake-prefill hardcoded models
        drawer._api_url.setText("")
        drawer._api_model.setEditText("")
        ds_idx = drawer._provider_combo.findData("deepseek")
        self.assertGreater(ds_idx, 0)
        drawer._provider_combo.setCurrentIndex(ds_idx)
        self.assertEqual(drawer._api_url.text(), "https://api.deepseek.com")
        self.assertEqual(drawer._api_model.currentText(), "")
        self.assertEqual(drawer._api_key.text(), "sk-unsaved-secret")
        # Live fetched V4 models replace stale text cleanly
        drawer._api_model.setEditText("deepseek-chat")
        drawer.set_fetched_models(True, ["deepseek-flash", "deepseek-v4-pro"], "已从接口实时拉取 2 个模型")
        self.assertEqual(drawer._api_model.currentText(), "deepseek-flash")
        self.assertEqual([drawer._api_model.itemText(i) for i in range(drawer._api_model.count())], ["deepseek-flash", "deepseek-v4-pro"])
        drawer.close()

    def test_mainstream_providers_and_auto_model_discovery(self) -> None:
        import httpx
        from core.models import BondState
        from services.persona_brain import (
            PROVIDER_PRESETS,
            detect_api_protocol,
            filter_and_sort_models,
            is_api_configured,
            normalize_models_url,
        )
        from ui.drawer import CompanionDrawer

        # 1. Protocol detection & models URL normalization across all mainstream providers
        self.assertGreaterEqual(len(PROVIDER_PRESETS), 13)
        self.assertEqual(detect_api_protocol("https://api.deepseek.com"), "openai")
        self.assertEqual(detect_api_protocol("https://api.anthropic.com"), "anthropic")
        self.assertEqual(detect_api_protocol("https://generativelanguage.googleapis.com"), "gemini")
        self.assertEqual(detect_api_protocol("https://generativelanguage.googleapis.com/v1beta/openai"), "openai")

        expected_model_urls = {
            "https://api.deepseek.com": "https://api.deepseek.com/v1/models",
            "https://api.deepseek.com/chat/completions": "https://api.deepseek.com/v1/models",
            "https://api.deepseek.com/v1/chat/completions": "https://api.deepseek.com/v1/models",
            "https://api.openai.com/v1": "https://api.openai.com/v1/models",
            "https://api.anthropic.com": "https://api.anthropic.com/v1/models",
            "https://generativelanguage.googleapis.com": "https://generativelanguage.googleapis.com/v1beta/models",
            "https://generativelanguage.googleapis.com/v1beta/openai": "https://generativelanguage.googleapis.com/v1beta/openai/models",
            "https://dashscope.aliyuncs.com/compatible-mode/v1": "https://dashscope.aliyuncs.com/compatible-mode/v1/models",
            "https://api.moonshot.cn/v1": "https://api.moonshot.cn/v1/models",
            "https://open.bigmodel.cn/api/paas/v4": "https://open.bigmodel.cn/api/paas/v4/models",
            "https://api.siliconflow.cn/v1": "https://api.siliconflow.cn/v1/models",
            "https://ark.cn-beijing.volces.com/api/v3": "https://ark.cn-beijing.volces.com/api/v3/models",
            "https://openrouter.ai/api/v1": "https://openrouter.ai/api/v1/models",
            "https://api.x.ai/v1": "https://api.x.ai/v1/models",
            "http://localhost:11434/v1": "http://localhost:11434/v1/models",
        }
        for raw, expected in expected_model_urls.items():
            self.assertEqual(normalize_models_url(raw), expected, raw)

        # 2. filter_and_sort_models strips noise & keeps chat models sorted cleanly
        filtered = filter_and_sort_models([
            "text-embedding-3-small",
            "whisper-1",
            "tts-1",
            "dall-e-3",
            "models/gemini-2.0-flash",
            "gpt-4o-mini",
            "deepseek-reasoner",
            "deepseek-chat",
            "deepseek-chat",
            "bge-m3-rerank",
            "imagen-3.0-generate-002",
        ])
        self.assertEqual(filtered, ["deepseek-chat", "deepseek-reasoner", "gpt-4o-mini", "gemini-2.0-flash"])
        # Keep non-chat if ONLY embeddings returned
        self.assertEqual(filter_and_sort_models(["text-embedding-3-small"]), ["text-embedding-3-small"])

        # 3. Mocked list_models + multi-protocol chat & vision
        calls: list[dict] = []

        class _FakeResp:
            def __init__(self, status_code: int, payload: dict | None = None, text: str = "") -> None:
                self.status_code = status_code
                self._payload = payload
                self.text = text or (json.dumps(payload, ensure_ascii=False) if payload is not None else "")

            def json(self):
                if self._payload is None:
                    raise ValueError("invalid json")
                return self._payload

        def _make_client_cls(handler):
            class _Client:
                def __init__(self, *args, **kwargs) -> None:
                    self.trust_env = kwargs.get("trust_env", True)

                def __enter__(self):
                    return self

                def __exit__(self, *_args):
                    return False

                def get(self, url, headers=None):
                    calls.append({"method": "GET", "url": url, "headers": headers or {}, "trust_env": self.trust_env})
                    return handler("GET", url, headers or {}, None, self.trust_env)

                def post(self, url, headers=None, json=None):
                    calls.append({"method": "POST", "url": url, "headers": headers or {}, "json": json, "trust_env": self.trust_env})
                    return handler("POST", url, headers or {}, json, self.trust_env)

            return _Client

        brain = PersonaBrain()
        st = BondState()

        # 3a. OpenAI-compatible GET /v1/models + o4-mini max_completion_tokens
        calls.clear()
        with patch.object(
            httpx,
            "Client",
            _make_client_cls(
                lambda m, u, h, j, te: (
                    _FakeResp(200, {"data": [{"id": "whisper-1"}, {"id": "o4-mini"}, {"id": "gpt-4o-mini"}]})
                    if m == "GET"
                    else _FakeResp(200, {"choices": [{"message": {"content": "[MOOD:happy] 人类，我在呢！"}}]})
                )
            ),
        ):
            ok, models, _msg = brain.list_models("https://api.openai.com/v1", "sk-openai-test")
            self.assertTrue(ok)
            self.assertEqual(models, ["gpt-4o-mini", "o4-mini"])
            self.assertEqual(calls[0]["headers"].get("Authorization"), "Bearer sk-openai-test")

            o4_cfg = AppConfig(api_base_url="https://api.openai.com/v1", api_key="sk-openai-test", model="o4-mini")
            reply = brain.chat("嗨", o4_cfg, "sk-openai-test", st)
            self.assertEqual(reply.source, "llm")
            o4_body = calls[-1]["json"]
            self.assertIn("max_completion_tokens", o4_body)
            self.assertNotIn("max_tokens", o4_body)
            self.assertNotIn("temperature", o4_body)

        # 3b. Anthropic native GET /v1/models + POST /v1/messages (chat + vision)
        calls.clear()
        ant_cfg = AppConfig(
            api_base_url="https://api.anthropic.com",
            api_key="sk-ant-test",
            model="claude-sonnet-4-20250514",
        )
        with patch.object(
            httpx,
            "Client",
            _make_client_cls(
                lambda m, u, h, j, te: (
                    _FakeResp(200, {"data": [{"id": "claude-sonnet-4-20250514"}, {"id": "claude-3-5-haiku-latest"}]})
                    if m == "GET"
                    else _FakeResp(200, {"content": [{"type": "text", "text": "[MOOD:shy] 干嘛突然看人家…"}]})
                )
            ),
        ):
            ok, models, _ = brain.list_models("https://api.anthropic.com", "sk-ant-test")
            self.assertTrue(ok)
            self.assertEqual(models[0], "claude-sonnet-4-20250514")
            self.assertEqual(calls[0]["headers"].get("x-api-key"), "sk-ant-test")
            self.assertEqual(calls[0]["headers"].get("anthropic-version"), "2023-06-01")

            r_chat = brain.chat("抱抱", ant_cfg, "sk-ant-test", st)
            self.assertEqual(r_chat.source, "llm")
            self.assertEqual(r_chat.mood, PetMood.SHY)
            self.assertEqual(calls[-1]["url"], "https://api.anthropic.com/v1/messages")

            snap = DesktopSnapshot(process="Code.exe", title="app.py", category="code", cpu_percent=18.0, hour=22)
            r_vis = brain.peek_screen("ZmFrZQ==", snap, ant_cfg, "sk-ant-test")
            self.assertEqual(r_vis.source, "vision")
            vis_content = calls[-1]["json"]["messages"][0]["content"]
            self.assertEqual(vis_content[1]["type"], "image")

        # 3c. Gemini native GET /v1beta/models + POST :generateContent (skips thought:true + vision inlineData)
        calls.clear()
        gem_cfg = AppConfig(
            api_base_url="https://generativelanguage.googleapis.com",
            api_key="AIza-test-key",
            model="gemini-2.5-flash",
        )
        with patch.object(
            httpx,
            "Client",
            _make_client_cls(
                lambda m, u, h, j, te: (
                    _FakeResp(
                        200,
                        {
                            "models": [
                                {"name": "models/gemini-2.5-flash", "supportedGenerationMethods": ["generateContent"]},
                                {"name": "models/text-embedding-004", "supportedGenerationMethods": ["embedContent"]},
                            ]
                        },
                    )
                    if m == "GET"
                    else _FakeResp(
                        200,
                        {
                            "candidates": [
                                {
                                    "content": {
                                        "parts": [
                                            {"text": "内心思考过程", "thought": True},
                                            {"text": "[MOOD:happy] 捕捉到人类啦！"},
                                        ]
                                    }
                                }
                            ]
                        },
                    )
                )
            ),
        ):
            ok, models, _ = brain.list_models("https://generativelanguage.googleapis.com", "AIza-test-key")
            self.assertTrue(ok)
            self.assertEqual(models, ["gemini-2.5-flash"])
            self.assertEqual(calls[0]["headers"].get("x-goog-api-key"), "AIza-test-key")

            r_gem = brain.chat("在吗", gem_cfg, "AIza-test-key", st)
            self.assertEqual(r_gem.source, "llm")
            self.assertEqual(r_gem.text, "捕捉到人类啦！")
            self.assertIn(":generateContent", calls[-1]["url"])

            r_gvis = brain.peek_screen("ZmFrZQ==", snap, gem_cfg, "AIza-test-key")
            self.assertEqual(r_gvis.source, "vision")
            parts = calls[-1]["json"]["contents"][-1]["parts"]
            self.assertEqual(parts[1]["inlineData"]["mimeType"], "image/jpeg")

        # 3d. Ollama local endpoint works without API key & skips Authorization header
        calls.clear()
        ol_cfg = AppConfig(api_base_url="http://localhost:11434/v1", api_key="", model="qwen2.5:7b")
        self.assertTrue(is_api_configured(ol_cfg.api_base_url, ol_cfg.api_key))
        with patch.object(
            httpx,
            "Client",
            _make_client_cls(
                lambda m, u, h, j, te: (
                    _FakeResp(200, {"data": [{"id": "qwen2.5:7b"}, {"id": "llama3.2"}]})
                    if m == "GET"
                    else _FakeResp(200, {"choices": [{"message": {"content": "[MOOD:idle] 本地模型就绪~"}}]})
                )
            ),
        ):
            ok, models, _ = brain.list_models("http://localhost:11434/v1", "")
            self.assertTrue(ok)
            self.assertIn("qwen2.5:7b", models)
            self.assertNotIn("Authorization", calls[0]["headers"])
            r_ol = brain.chat("测试本地", ol_cfg, "", st)
            self.assertEqual(r_ol.source, "llm")
            self.assertNotIn("Authorization", calls[-1]["headers"])

        # 3e. 404 on /models returns curated 2026 fallback models, /v1/models->/models retry, & ProxyError retry on GET
        calls.clear()
        with patch.object(
            httpx,
            "Client",
            _make_client_cls(lambda m, u, h, j, te: _FakeResp(404, {"error": {"message": "Not Found"}})),
        ):
            ok, models, msg = brain.list_models("https://open.bigmodel.cn/api/paas/v4", "sk-zhipu")
            self.assertFalse(ok)
            self.assertIn("glm-5.3-flash", models)
            self.assertIn("参考模型", msg)

        calls.clear()

        def _v1_fallback_handler(m, u, h, j, te):
            if u.endswith("/v1/models"):
                return _FakeResp(404, {"error": {"message": "Not Found"}})
            return _FakeResp(200, {"data": [{"id": "deepseek-v4-pro"}, {"id": "deepseek-flash"}]})

        with patch.object(httpx, "Client", _make_client_cls(_v1_fallback_handler)):
            ok, models, msg = brain.list_models("https://api.deepseek.com", "sk-ds")
            self.assertTrue(ok)
            self.assertEqual(models, ["deepseek-flash", "deepseek-v4-pro"])
            self.assertIn("V4.1-Flash", msg)
            self.assertIn("V4-Pro", msg)
            self.assertEqual([c["url"] for c in calls], ["https://api.deepseek.com/v1/models", "https://api.deepseek.com/models"])

        calls.clear()

        def _get_proxy_fallback(m, u, h, j, te):
            if te:
                raise httpx.ProxyError("proxy down")
            return _FakeResp(200, {"data": [{"id": "deepseek-flash"}, {"id": "deepseek-v4-pro"}]})

        with patch.object(httpx, "Client", _make_client_cls(_get_proxy_fallback)):
            ok, models, _ = brain.list_models("https://api.deepseek.com", "sk-ds")
            self.assertTrue(ok)
            self.assertEqual(models, ["deepseek-flash", "deepseek-v4-pro"])
            self.assertEqual([c["trust_env"] for c in calls], [True, False])

        # 4. CompanionDrawer UI: provider switch, live fetched models, auto-fetch trigger & unsaved protection
        fetch_requests: list[tuple[str, str]] = []
        drawer = CompanionDrawer(
            on_send_chat=lambda _t: None,
            on_peek=lambda: None,
            on_replay_line=lambda _t: None,
            on_play_gallery=lambda _lid: None,
            on_feed_snack=lambda _k: None,
            on_set_accessory=lambda _a: None,
            on_cute_action=lambda _a: None,
            on_start_focus=lambda _m: None,
            on_stop_focus=lambda: None,
            on_save_config=lambda _d: None,
            on_scale_preview=lambda _s: None,
            on_fetch_models=lambda u, k: fetch_requests.append((u, k)),
        )
        drawer.load_config(AppConfig())

        # Select Anthropic -> fills URL without wiping key; then populate fetched list
        drawer._api_key.setText("sk-ant-unsaved-123456")
        ant_idx = drawer._provider_combo.findData("anthropic")
        drawer._provider_combo.setCurrentIndex(ant_idx)
        self.assertEqual(drawer._api_url.text(), "https://api.anthropic.com")
        self.assertEqual(drawer._api_key.text(), "sk-ant-unsaved-123456")

        drawer.set_fetched_models(True, ["claude-sonnet-5-6", "claude-haiku-5-5"], "已从接口实时拉取 2 个模型")
        self.assertEqual(drawer._api_model.count(), 2)
        self.assertEqual(drawer._api_model.currentText(), "claude-sonnet-5-6")

        # Unrelated config reload does NOT wipe unsaved URL / Key / Model
        drawer.load_config(AppConfig(patrol_enabled=True, scale=1.15))
        self.assertEqual(drawer._api_url.text(), "https://api.anthropic.com")
        self.assertEqual(drawer._api_key.text(), "sk-ant-unsaved-123456")
        self.assertEqual(drawer._api_model.currentText(), "claude-sonnet-5-6")

        # Switching to DeepSeek & pasting Key triggers auto-fetch debounce cleanly via textChanged
        fetch_requests.clear()
        ds_idx = drawer._provider_combo.findData("deepseek")
        drawer._provider_combo.setCurrentIndex(ds_idx)
        drawer._api_key.setText("sk-ds-valid-key-9999")
        self.assertTrue(drawer._auto_fetch_timer.isActive())
        drawer._auto_fetch_timer.stop()
        drawer._on_auto_fetch_timeout()
        self.assertEqual(fetch_requests, [("https://api.deepseek.com", "sk-ds-valid-key-9999")])
        drawer.close()

    def test_chat_no_truncation_and_custom_persona(self) -> None:
        import httpx
        from PyQt6.QtCore import Qt
        from core.models import BondState
        from services.persona_brain import (
            DEFAULT_PERSONA_PROMPT,
            PERSONA_TEMPLATES,
            build_system_prompt,
        )
        from ui.persona_dialog import PersonaEditorDialog
        from ui.speech_bubble import SpeechBubble

        # 1. Incomplete tag guard & ConfigStore persistence of custom_system_prompt
        mood_m, text_m = parse_mood_reply("[M")
        self.assertEqual(mood_m, PetMood.IDLE)
        self.assertNotIn("[M", text_m)
        self.assertGreater(len(text_m), 5)

        with tempfile.TemporaryDirectory() as tmp:
            store = ConfigStore(pathlib.Path(tmp))
            cfg_saved = store.update_config(custom_system_prompt="我是温柔学姐人设，称呼用户为学弟。")
            self.assertEqual(cfg_saved.custom_system_prompt, "我是温柔学姐人设，称呼用户为学弟。")
            store2 = ConfigStore(pathlib.Path(tmp))
            self.assertEqual(store2.get_config().custom_system_prompt, "我是温柔学姐人设，称呼用户为学弟。")

        # 2. build_system_prompt separates persona body & injects hidden [MOOD:...] protocol
        default_built = build_system_prompt("")
        self.assertIn(DEFAULT_PERSONA_PROMPT.strip(), default_built)
        self.assertIn("[MOOD:happy]", default_built)

        custom_built = build_system_prompt("我是猫咪女仆，句尾加喵。")
        self.assertIn("猫咪女仆", custom_built)
        self.assertNotIn("吸血鬼形态", custom_built)
        self.assertIn("[MOOD:happy]", custom_built)

        # 3. Anti-truncation token budgets, finish_reason='length' retry (8192), & corrupt '[M' history scrub
        calls: list[dict] = []

        class _FakeResp:
            def __init__(self, status_code: int, payload: dict) -> None:
                self.status_code = status_code
                self._payload = payload
                self.text = json.dumps(payload, ensure_ascii=False)

            def json(self):
                return self._payload

        def _make_client_cls(handler):
            class _Client:
                def __init__(self, *args, **kwargs) -> None:
                    pass

                def __enter__(self):
                    return self

                def __exit__(self, *_args):
                    return False

                def post(self, url, headers=None, json=None):
                    calls.append(json)
                    return handler(json)

            return _Client

        brain = PersonaBrain()
        ds_cfg = AppConfig(
            api_base_url="https://api.deepseek.com",
            api_key="sk-ds-test",
            model="deepseek-flash",
            custom_system_prompt="你是毒舌傲娇的月下管家。",
        )
        dirty_state = BondState(
            chat_history=[
                {"role": "user", "content": "早上好"},
                {"role": "assistant", "content": "[M", "mood": "idle"},
                {"role": "user", "content": "前一轮"},
                {"role": "assistant", "content": "早安，人类。", "mood": "happy"},
            ]
        )

        def _trunc_then_ok_handler(payload):
            if payload.get("max_tokens", 0) < 8192:
                return _FakeResp(
                    200,
                    {"choices": [{"finish_reason": "length", "message": {"content": "[M"}}]},
                )
            return _FakeResp(
                200,
                {"choices": [{"finish_reason": "stop", "message": {"content": "[MOOD:happy] 早上好人类！昨晚睡得好吗？"}}]},
            )

        with patch.object(httpx, "Client", _make_client_cls(_trunc_then_ok_handler)):
            reply = brain.chat("早上好呀", ds_cfg, "sk-ds-test", dirty_state)
            self.assertEqual(reply.source, "llm")
            self.assertEqual(reply.error, "")
            self.assertEqual(reply.text, "早上好人类！昨晚睡得好吗？")
            self.assertEqual(len(calls), 2)
            self.assertGreaterEqual(calls[0]["max_tokens"], 4096)
            self.assertEqual(calls[1]["max_tokens"], 8192)
            sent_contents = [m["content"] for m in calls[0]["messages"]]
            self.assertNotIn("[M", sent_contents)
            self.assertIn("毒舌傲娇的月下管家", sent_contents[0])

        # Standard OpenAI-compat sends >= 2048 tokens
        calls.clear()
        oai_cfg = AppConfig(api_base_url="https://api.example.com/v1", api_key="sk-x", model="gpt-test")
        with patch.object(
            httpx,
            "Client",
            _make_client_cls(
                lambda _j: _FakeResp(200, {"choices": [{"finish_reason": "stop", "message": {"content": "[MOOD:idle] 完整测试回复。"}}]})
            ),
        ):
            r_oai = brain.chat("你好", oai_cfg, "sk-x", BondState())
            self.assertEqual(r_oai.text, "完整测试回复。")
            self.assertGreaterEqual(calls[0]["max_tokens"], 2048)

        # 4. PersonaEditorDialog template switch, reset & save
        saved_prompts: list[str] = []
        dlg = PersonaEditorDialog(on_save_persona=lambda txt: saved_prompts.append(txt))
        dlg.load_prompt("")
        self.assertEqual(dlg.current_effective_prompt(), "")
        dlg._template_buttons["assistant"].click()
        self.assertNotEqual(dlg.current_effective_prompt(), "")
        self.assertIn("全能", dlg.current_effective_prompt())
        dlg._reset_btn.click()
        self.assertEqual(dlg.current_effective_prompt(), "")
        dlg._editor.setPlainText("你是赛博朋克月下黑客，叫我老板。")
        dlg._save_btn.click()
        self.assertEqual(saved_prompts, ["你是赛博朋克月下黑客，叫我老板。"])
        dlg.close()

        # 5. SpeechBubble clamps giant replies cleanly and preserves full text on normal replies
        bubble = SpeechBubble(get_bands=lambda: [0.1] * 5)
        bubble.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
        med = "早上好，人类！新的一天开始了，今天也要记得多喝水、按时休息哦，我会一直陪在你身边看着你的。"
        bubble.show_speech(med, PetMood.HAPPY, 3.0)
        self.assertEqual(bubble._display_text, med)
        self.assertGreaterEqual(bubble.height(), 108)

        huge = "月下今天准备了草莓蛋糕、马卡龙和绯红玫瑰红茶，还想听你讲工作和生活里的每一件小事。" * 25
        bubble.show_speech(huge, PetMood.HAPPY, 3.0)
        self.assertLessEqual(bubble.height(), 320)
        self.assertTrue(bubble._display_text.endswith("…（完整内容见对话匣）"))
        bubble.close()

    def test_throw_physics_airborne_pose_and_eco_60fps(self) -> None:
        from PyQt6.QtCore import Qt
        from PyQt6.QtGui import QPainter
        from core.models import PerfMode
        from ui.pet_window import PetWindow

        # 1. PetAnimator airborne flight kinematics, bank tilt, shadow hide, and landing recovery
        anim = PetAnimator()
        anim.begin_drag()
        anim.begin_throw(vx=540.0, vy=-360.0)
        self.assertTrue(anim.is_airborne)
        self.assertTrue(anim.is_active_motion)

        pose = None
        for _ in range(12):
            anim.update_airborne_velocity(500.0, -180.0)
            pose = anim.step(0.016)
            self.assertTrue(0.8 <= pose.scale_x <= 1.2)
            self.assertTrue(0.8 <= pose.scale_y <= 1.2)
        self.assertIsNotNone(pose)
        assert pose is not None
        self.assertEqual(pose.curr_mood, PetMood.DRAG)
        self.assertEqual(pose.rotation_deg, 0.0)
        self.assertGreater(abs(pose.air_tilt_deg), 5.0)
        self.assertEqual(pose.shadow_alpha, 0.0)
        self.assertGreater(pose.arm_left_deg, 45.0)
        self.assertLess(pose.arm_right_deg, -45.0)

        anim.bounce_impact(wall=True)
        pose_b = anim.step(0.016)
        self.assertTrue(anim.is_airborne)
        self.assertTrue(0.8 <= pose_b.scale_x <= 1.2)

        anim.land_impact()
        self.assertFalse(anim.is_airborne)
        self.assertEqual(anim.mood, PetMood.HAPPY)

        # Verify ChibiRigRenderer paints airborne banked pose cleanly without crash
        rig = ChibiRigRenderer()
        self.assertTrue(rig.ready)
        from PyQt6.QtCore import QRectF
        from PyQt6.QtGui import QImage
        canvas = QImage(410, 470, QImage.Format.Format_ARGB32)
        canvas.fill(0)
        p = QPainter(canvas)
        rig.paint_rig(p, pose, QRectF(65.0, 86.0, 280.0, 350.0))
        p.end()

        # 2. PetWindow ECO mode switches to 16ms (60 FPS) during physics & drag, and ceiling bounce stays bounded
        audio = AudioEngine()
        try:
            pet = PetWindow(
                sprites=SpriteBank(),
                animator=PetAnimator(),
                vfx=VfxEngine(),
                audio=audio,
                on_headpat=lambda: None,
                on_poke=lambda _s: None,
                on_drag_start=lambda: None,
                on_drag_end=lambda: None,
                on_right_click=lambda _p: None,
                on_open_bond=lambda: None,
                on_anchor_moved=lambda _x, _y: None,
            )
            pet.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
            pet.set_perf_mode(PerfMode.ECO)
            pet._physics_active = True
            pet._physics_reason = "throw"
            pet._update_adaptive_interval()
            self.assertEqual(pet._render_timer.interval(), 16)

            # Rolling velocity window: fast flick returns velocity; pause returns (0, 0)
            pet._drag_samples.clear()
            pet._drag_samples.append((10.000, 100.0, 300.0))
            pet._drag_samples.append((10.040, 260.0, 200.0))
            vx, vy = pet._compute_throw_velocity(now_ts=10.050)
            self.assertGreater(vx, 3000.0)
            self.assertLess(vy, -2000.0)
            vx_idle, vy_idle = pet._compute_throw_velocity(now_ts=10.300)
            self.assertEqual((vx_idle, vy_idle), (0.0, 0.0))

            # Simulate ceiling hit at 60 FPS step -> stays >= min_y and reverses downward vel_y
            pet.show()
            geo = pet.screen().availableGeometry()
            sr_p = pet._sprite_rect()
            min_y = float(geo.top() - sr_p.top() + 8.0)
            pet._move_f(float(geo.center().x() - pet.width() / 2), min_y + 2.0)
            pet._throw_geo = geo
            pet._vel_x = 180.0
            pet._vel_y = -620.0
            pet._physics_reason = "throw"
            pet._physics_active = True
            pet._animator.begin_throw(180.0, -620.0)
            pet._last_frame_ts = time.perf_counter() - 0.016
            pet._on_frame()
            self.assertGreaterEqual(pet._pos_fy, min_y)
            self.assertGreater(pet._vel_y, 0.0)
            pet.close()
        finally:
            audio.close()

    def test_update_service_semver_and_mock_github_api(self) -> None:
        from types import SimpleNamespace
        from services.update_service import check_github_update, is_newer_version, parse_semver

        self.assertEqual(parse_semver("v1.0.1"), (1, 0, 1))
        self.assertEqual(parse_semver("1.2.3-rc1"), (1, 2, 3))
        self.assertTrue(is_newer_version("v1.0.2", "v1.0.1"))
        self.assertTrue(is_newer_version("v1.1.0", "v1.0.9"))
        self.assertFalse(is_newer_version("v1.0.1", "v1.0.1"))
        self.assertFalse(is_newer_version("v1.0.0", "v1.0.1"))

        fake_new = SimpleNamespace(
            status_code=200,
            json=lambda: {
                "tag_name": "v1.0.2",
                "name": "v1.0.2 Release",
                "body": "Line 1\nLine 2",
                "html_url": "https://github.com/LunarTHeresa/LunarVowPet/releases/tag/v1.0.2",
                "assets": [
                    {
                        "name": "LunarVowPet-Windows-x64-v1.0.2.exe",
                        "browser_download_url": "https://example.invalid/LunarVowPet-Windows-x64-v1.0.2.exe",
                    }
                ],
            },
        )
        with patch("services.update_service._request_json", return_value=fake_new):
            info = check_github_update("v1.0.1")
        self.assertTrue(info.ok)
        self.assertTrue(info.has_update)
        self.assertEqual(info.latest_version, "v1.0.2")
        self.assertTrue(info.download_url.endswith(".exe"))

        fake_same = SimpleNamespace(
            status_code=200,
            json=lambda: {"tag_name": "v1.0.1", "name": "v1.0.1", "body": "", "assets": []},
        )
        with patch("services.update_service._request_json", return_value=fake_same):
            info_same = check_github_update("v1.0.1")
        self.assertTrue(info_same.ok)
        self.assertFalse(info_same.has_update)

        with patch("services.update_service._request_json", side_effect=RuntimeError("offline")):
            info_err = check_github_update("v1.0.1")
        self.assertFalse(info_err.ok)
        self.assertFalse(info_err.has_update)
        self.assertIn("失败", info_err.error)

    def test_ambient_service_weather_dayphase_and_festivals(self) -> None:
        import datetime
        from services.ambient_service import (
            check_special_day,
            compute_day_phase,
            fetch_weather,
            map_wmo_weather,
            map_wttr_weather,
            normalize_birthday,
        )

        self.assertEqual(normalize_birthday("5-20"), "05-20")
        self.assertEqual(normalize_birthday("2001/02/29"), "02-29")
        self.assertEqual(normalize_birthday("13-40"), "")
        self.assertEqual(compute_day_phase(2), "midnight")
        self.assertEqual(compute_day_phase(8), "morning")
        self.assertEqual(compute_day_phase(15), "day")
        self.assertEqual(compute_day_phase(20), "evening")
        self.assertEqual(compute_day_phase(23), "late_night")
        self.assertEqual(map_wmo_weather(63)[0], "rain")
        self.assertEqual(map_wmo_weather(73)[0], "snow")
        self.assertEqual(map_wmo_weather(0)[0], "clear")
        self.assertEqual(map_wttr_weather(308)[0], "rain")
        self.assertEqual(map_wttr_weather(338)[0], "snow")
        self.assertEqual(map_wttr_weather(113)[0], "clear")

        # Birthday takes priority over Dec 25 Christmas
        ev_bday = check_special_day(datetime.date(2026, 12, 25), user_birthday="12-25")
        self.assertIsNotNone(ev_bday)
        assert ev_bday is not None
        self.assertIn("birthday", ev_bday.key)
        self.assertEqual(ev_bday.mood, PetMood.CHEER)

        ev_luna = check_special_day(datetime.date(2026, 3, 28), user_birthday="")
        self.assertIsNotNone(ev_luna)
        assert ev_luna is not None
        self.assertIn("03-28", ev_luna.key)

        self.assertIsNone(check_special_day(datetime.date(2026, 8, 12), user_birthday="05-20"))

        with tempfile.TemporaryDirectory() as tmp:
            store = ConfigStore(pathlib.Path(tmp))
            xp0 = store.get_state().affection_xp
            st1, first = store.mark_festival_celebrated("2026-03-28", xp_bonus=25)
            self.assertTrue(first)
            self.assertEqual(st1.affection_xp, xp0 + 25)
            st2, second = store.mark_festival_celebrated("2026-03-28", xp_bonus=25)
            self.assertFalse(second)
            self.assertEqual(st2.affection_xp, xp0 + 25)

        with patch("services.ambient_service._request_json", side_effect=OSError("net down")):
            w_err = fetch_weather("")
        self.assertFalse(w_err.ok)
        self.assertTrue(bool(w_err.error))

    def test_minigame_service_rps_quiz_and_store(self) -> None:
        import random
        from services.minigame_service import QUIZ_BANK, evaluate_quiz_answer, pick_quiz_question, play_rps

        self.assertGreaterEqual(len(QUIZ_BANK), 20)
        for q in QUIZ_BANK:
            self.assertEqual(len(q.options), 3)
            self.assertIn(q.answer_index, (0, 1, 2))

        rng = random.Random(42)
        seen_outcomes = set()
        for ch in ("rock", "scissors", "paper") * 6:
            res = play_rps(ch, satiety=18, rng=rng)
            seen_outcomes.add(res.outcome)
            self.assertIn("肚子", res.reply)
        self.assertTrue({"win", "lose", "draw"}.issubset(seen_outcomes))

        q0 = pick_quiz_question(exclude_ids=[q.qid for q in QUIZ_BANK[:-1]])
        self.assertEqual(q0.qid, QUIZ_BANK[-1].qid)
        r_ok = evaluate_quiz_answer(q0, q0.answer_index, satiety=80)
        self.assertTrue(r_ok.correct)
        self.assertEqual(r_ok.mood, PetMood.CHEER)
        r_no = evaluate_quiz_answer(q0, (q0.answer_index + 1) % 3, satiety=80)
        self.assertFalse(r_no.correct)
        self.assertEqual(r_no.mood, PetMood.POUT)

        with tempfile.TemporaryDirectory() as tmp:
            store = ConfigStore(pathlib.Path(tmp))
            st_r, _ = store.record_minigame("rps", "win", xp_delta=6, mood_delta=4, satiety_delta=-2)
            self.assertEqual(st_r.rps_wins, 1)
            st_q, _ = store.record_minigame("quiz", "win", xp_delta=8, mood_delta=6, satiety_delta=-1)
            self.assertEqual(st_q.quiz_correct, 1)
            self.assertEqual(st_q.quiz_total, 1)

    def test_weather_vfx_and_rain_umbrella_render(self) -> None:
        from PyQt6.QtCore import QRectF
        from PyQt6.QtGui import QImage, QPainter

        vfx = VfxEngine(410, 470)
        for mode, pkind in (("rain", "rain"), ("snow", "snow")):
            vfx.set_weather_effect(mode)
            for _ in range(30):
                vfx.step(0.033, 205.0, 235.0)
            self.assertGreater(sum(1 for p in vfx._particles if p.kind == pkind), 0)
        vfx.spawn_festival_burst(205.0, 235.0, "🎉")
        self.assertTrue(all(np.isfinite(p.x) and np.isfinite(p.y) for p in vfx._particles))

        # Switching to "off" cleanly clears rain/snow particles immediately
        vfx.set_weather_effect("rain")
        vfx.step(0.033, 205.0, 235.0)
        vfx.set_weather_effect("off")
        self.assertEqual(sum(1 for p in vfx._particles if p.kind in ("rain", "snow")), 0)

        for fname in ("gothic_umbrella.png", "gothic_umbrella_front.png", "gothic_umbrella_back.png"):
            umb_path = ROOT / "assets" / "accessories" / fname
            self.assertTrue(umb_path.exists(), f"Missing parasol asset: {umb_path}")
            umb_im = Image.open(umb_path)
            self.assertEqual(umb_im.mode, "RGBA")
            umb_arr = np.asarray(umb_im)
            self.assertEqual(int(umb_arr[0, 0, 3]), 0)
            self.assertGreater(int((umb_arr[:, :, 3] > 200).sum()), 25000)

        rig = ChibiRigRenderer()
        self.assertTrue(rig.ready)
        anim = PetAnimator()
        anim.set_weather_effect("rain")
        for patrol in (False, True):
            for _ in range(18):
                pose = anim.step(0.033, patrol_active=patrol)
            canvas = QImage(410, 470, QImage.Format.Format_ARGB32)
            canvas.fill(0)
            painter = QPainter(canvas)
            rig.paint_rig(painter, pose, QRectF(65.0, 86.0, 280.0, 350.0), weather_effect="rain")
            painter.end()
            ptr = canvas.bits()
            ptr.setsize(canvas.sizeInBytes())
            arr = np.frombuffer(ptr, dtype=np.uint8).reshape(470, 410, 4)
            # Parasol + Luna render cleanly with zero top-edge row 0 clipping and rich canopy pixels
            self.assertEqual(int(arr[0, :, 3].sum()), 0)
            self.assertGreater(int((arr[80:210, 90:320, 3] > 200).sum()), 4000)

    def test_minigame_dialog_and_laser_window_init(self) -> None:
        from PyQt6.QtCore import Qt
        from services.minigame_service import QUIZ_BANK, evaluate_quiz_answer, play_rps
        from ui.ball_window import DesktopLaserWindow
        from ui.minigame_dialog import MiniGameDialog

        dlg = MiniGameDialog(on_rps_choice=lambda _c: None, on_quiz_answer=lambda _q, _i: None)
        dlg.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
        st = ConfigStore().get_state()
        rps_res = play_rps("rock")
        dlg.show_rps_result(rps_res, st, 1)
        q = QUIZ_BANK[0]
        dlg.show_quiz_result(q, q.answer_index, evaluate_quiz_answer(q, q.answer_index), st, 1)
        dlg.close()

        laser = DesktopLaserWindow()
        laser.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
        laser.start()
        laser._tick()
        self.assertTrue(np.isfinite(laser.cursor_speed()))
        laser.stop()
        laser.close()

    def test_badminton_physics_ai_racket_render_and_store(self) -> None:
        import math
        from PyQt6.QtCore import QRect, QRectF, Qt
        from PyQt6.QtGui import QImage, QPainter
        from engine.homu_rig import HomuAnimState, paint_animated_homu
        from ui.badminton_game import (
            DEUCE_CAP_POINTS,
            DesktopBadmintonSession,
            HOMU_MAX_SPEED,
            MATCH_TARGET_POINTS,
        )
        from ui.drawer import CompanionDrawer

        # 1. Animator racket equip & smash swing choreography
        anim = PetAnimator()
        anim.set_holding_homu(True)
        anim.set_badminton_mode(True)
        anim.trigger_badminton_swing(smash=True, duration_sec=0.36)
        pose = anim.step(0.08, patrol_active=False)
        self.assertTrue(pose.holding_racket)
        self.assertFalse(pose.allow_homu)
        self.assertGreater(pose.racket_smash_glow, 0.1)

        rig = ChibiRigRenderer()
        self.assertTrue(rig.ready)
        for patrol in (False, True):
            for _ in range(10):
                p_step = anim.step(0.025, patrol_active=patrol)
            canvas = QImage(410, 470, QImage.Format.Format_ARGB32)
            canvas.fill(0)
            painter = QPainter(canvas)
            rig.paint_rig(painter, p_step, QRectF(65.0, 86.0, 280.0, 350.0))
            painter.end()

        # 2. All 6 official HOMU multi-pose RGBA cutouts & sprite-driven renderer
        for fname in ("homu_idle.png", "homu_run_1.png", "homu_run_2.png", "homu_jump.png", "homu_charge.png", "homu_miss.png"):
            hp = ROOT / "assets" / "homu" / fname
            self.assertTrue(hp.exists(), f"Missing official HOMU sprite: {hp}")
            im_h = Image.open(hp)
            self.assertEqual(im_h.mode, "RGBA")
            arr_h = np.asarray(im_h)
            self.assertEqual(int(arr_h[0, 0, 3]), 0)
            self.assertGreater(int((arr_h[:, :, 3] > 200).sum()), 5000)

        pose_specs = [
            HomuAnimState(facing=1, profile_amt=0.22),
            HomuAnimState(facing=1, vx=340.0, run_phase=1.2, profile_amt=0.92, dash_timer=0.12),
            HomuAnimState(facing=1, charge=1.0, aim_mode="smash", profile_amt=0.30),
            HomuAnimState(facing=1, on_ground=False, altitude=84.0, vy=-220.0, swing_flash=0.85, swing_power=0.95, aim_mode="smash"),
            HomuAnimState(facing=-1, vx=-310.0, run_phase=2.4, profile_amt=0.90, emote="miss"),
        ]
        for pst in pose_specs:
            h_img = QImage(276, 252, QImage.Format.Format_ARGB32)
            h_img.fill(0)
            hp_painter = QPainter(h_img)
            paint_animated_homu(hp_painter, 104.0, 192.0, pst)
            hp_painter.end()
            h_ptr = h_img.bits()
            h_ptr.setsize(h_img.sizeInBytes())
            h_arr = np.frombuffer(h_ptr, dtype=np.uint8).reshape(252, 276, 4)
            self.assertGreater(int((h_arr[:, :, 3] > 120).sum()), 4000)
            self.assertEqual(int(h_arr[0, :, 3].sum()), 0)

        # 3. Procedural badminton SFX prewarm & keep-awake guard
        audio = AudioEngine()
        try:
            audio.set_keep_awake(True)
            audio.prewarm_badminton_sfx()
            for sfx_key in ("racket_0_0", "racket_1_0", "racket_1_1", "net_thud", "charge_ready"):
                self.assertIn(sfx_key, audio._sfx_cache)
            audio._schedule_idle_suspend(0.05)
            self.assertIsNone(audio._suspend_timer)
            audio.set_keep_awake(False)
            audio.play_racket_hit(smash=False)
            audio.play_racket_hit(smash=True)
            audio.play_racket_hit(smash=True, ultimate=True)
            audio.play_net_thud()
            audio.play_charge_ready()
        finally:
            audio.close()

        # 4. Keyboard footwork, charge physics, directional shots, manual timing & rules
        net_faults: List[bool] = []
        charge_max_hits: List[int] = []
        match_results: List[Tuple[bool, int, int, int]] = []
        session = DesktopBadmintonSession(
            on_net_touch=lambda is_fault: net_faults.append(is_fault),
            on_match_finished=lambda p_won, ps, ls, best: match_results.append((p_won, ps, ls, best)),
            on_charge_max=lambda: charge_max_hits.append(1),
        )
        try:
            court = QRect(0, 0, 1920, 1040)
            session.start(court, pet_cx=1400.0, pet_cy=820.0, best_rally=2, show_windows=False)
            self.assertTrue(session.is_active)

            # Court bg cache, IME immunity, HUD NoFocus & HOMU windows render cleanly
            from PyQt6.QtWidgets import QPushButton

            self.assertFalse(session.input_shield.testAttribute(Qt.WidgetAttribute.WA_InputMethodEnabled))
            for btn in session.hud.findChildren(QPushButton):
                self.assertEqual(btn.focusPolicy(), Qt.FocusPolicy.NoFocus)
            self.assertIsNotNone(session.court._bg_cache)
            session.court.show_banner("🔥 赛点！", accent="gold", duration=1.0)
            court_img = QImage(session.court.size(), QImage.Format.Format_ARGB32)
            court_img.fill(0)
            session.court.render(court_img)
            c_ptr = court_img.bits()
            c_ptr.setsize(court_img.sizeInBytes())
            c_arr = np.frombuffer(c_ptr, dtype=np.uint8).reshape(court_img.height(), court_img.width(), 4)
            self.assertGreater(int((c_arr[:, :, 3] > 60).sum()), 8000)

            # Finite keyboard speed, jump, dash & net boundary clamping (cursor cannot teleport HOMU)
            start_hx = session.homu.gx
            for _ in range(12):
                session.homu.step_physics(0.02, 1, False, 700.0, 500.0, False, 0.0, "drive")
            self.assertGreater(session.homu.gx, start_hx)
            self.assertLessEqual(abs(session.homu.vx), HOMU_MAX_SPEED + 1e-3)
            session.homu.step_physics(0.02, 0, True, 700.0, 500.0, False, 0.0, "drive")
            self.assertFalse(session.homu.on_ground)
            self.assertLess(session.homu.foot_y, session.homu.floor_y)
            self.assertTrue(session.homu.trigger_dash(1))
            self.assertFalse(session.homu.trigger_dash(1))
            raw_clamp = session.homu._clamp_target_x(float(session.net_x + 320.0))
            self.assertLessEqual(raw_clamp, session.net_x - 36.0)
            self.assertTrue(session.homu.clamped_at_net)

            # Difficulty cycle & focus-lock toggle
            self.assertEqual(session.difficulty, "normal")
            self.assertEqual(session.cycle_difficulty(), "blood_moon")
            self.assertEqual(session.cycle_difficulty(), "casual")
            self.assertEqual(session.cycle_difficulty(), "normal")
            self.assertFalse(session.toggle_mouse_lock())
            self.assertTrue(session.toggle_mouse_lock())

            # Standing idle without swing does NOT auto-hit shuttlecock
            _, court_right, floor_y = session.court_bounds()
            sx, sy = session.homu.strike_point()
            session._state = "rally"
            session._last_hitter = "luna"
            session._player_hit_cd = 0.0
            session._charging = False
            session._swing_window_until = 0.0
            session._drop_window_until = 0.0
            session.shuttle.gx = sx
            session.shuttle.gy = sy
            session.shuttle.vx = 0.0
            session.shuttle.vy = 180.0
            session.step_physics(0.02)
            self.assertEqual(session.last_hitter, "luna")

            # Hold-to-charge ramp hits 1.0 & triggers hitstop + high-velocity MAX smash on release
            session._state = "rally"
            session._last_hitter = "luna"
            session.shuttle.gx = session.net_x + 320.0
            session.shuttle.gy = 280.0
            session.shuttle.vx = 0.0
            session.shuttle.vy = -120.0
            session.start_charge()
            fake_perf = [1000.0]
            with patch("ui.badminton_game.time.perf_counter", side_effect=lambda: fake_perf[0]):
                session._last_step_ts = 1000.0
                for _ in range(25):
                    fake_perf[0] += 0.032
                    session._tick()
            self.assertGreaterEqual(session.charge_level, 0.99)
            self.assertEqual(len(charge_max_hits), 1)

            # Compare uncharged clear speed vs MAX charge smash speed, horizontal punch & hit-stop
            session._last_hitter = "luna"
            session._player_hit_cd = 0.0
            session.shuttle.gx = sx + 8.0
            session.shuttle.gy = session.net_top_y - 140.0
            session._handle_player_racket_hit(time.time(), charge=0.0, perfect_release=False, aim_mode="clear")
            vx_tap = session.shuttle.vx
            v_tap = math.hypot(session.shuttle.vx, session.shuttle.vy)

            session._last_hitter = "luna"
            session._player_hit_cd = 0.0
            session.shuttle.gx = sx + 8.0
            session.shuttle.gy = session.net_top_y - 140.0
            session._handle_player_racket_hit(time.time(), charge=1.0, perfect_release=True, aim_mode="smash")
            v_charged = math.hypot(session.shuttle.vx, session.shuttle.vy)
            self.assertGreater(session.shuttle.vx, vx_tap * 1.40)
            self.assertGreater(v_charged, v_tap * 1.12)
            self.assertEqual(session.shuttle.fx_style, "ultimate")
            self.assertGreater(session._hitstop_left, 0.0)

            # Half-court strike zone guard, ballistic net clearance & OUT baseline (no wall bounce)
            self.assertFalse(session._in_homu_strike_zone(session.net_x + 25.0, sy, reach_pad=18.0))
            session._state = "rally"
            session._last_hitter = "luna"
            session._player_hit_cd = 0.0
            session.shuttle.gx = session.net_x - 240.0
            session.shuttle.gy = session.net_top_y - 120.0
            session._handle_player_racket_hit(time.time(), charge=1.0, aim_mode="smash")
            fault_before = len(net_faults)
            for _ in range(30):
                session.step_physics(0.02)
                if session.shuttle.gx >= session.net_x + 40.0:
                    break
            self.assertEqual(len(net_faults), fault_before)
            self.assertGreaterEqual(session.shuttle.gx, session.net_x)

            # Fast long ball sailing past right screen boundary triggers OUT without fake wall bounce
            session._state = "rally"
            session._last_hitter = "player"
            session._player_hit_cd = time.time() + 1.0
            session.shuttle.gx = court_right + 10.0
            session.shuttle.gy = 500.0
            session.shuttle.vx = 1400.0
            session.shuttle.vy = -100.0
            self.assertTrue(session.is_shuttle_going_out(floor_y))
            # Verify ballistic landing cache returns identical value AND invalidates on direct mutation
            cached_lx = session._simulate_landing_x(floor_y)
            session._pred_shot_seq = -1
            fresh_lx = session._simulate_landing_x(floor_y)
            self.assertAlmostEqual(cached_lx, fresh_lx, places=3)
            session.shuttle.vx = 120.0
            slow_lx = session._simulate_landing_x(floor_y)
            self.assertLess(slow_lx, fresh_lx - 100.0)
            session.shuttle.vx = 1400.0
            luna_before_out = session.luna_score
            for _ in range(12):
                if session.state != "rally":
                    break
                session.step_physics(0.02)
            self.assertEqual(session.luna_score, luna_before_out + 1)
            session._luna_score = luna_before_out

            # Drop shot produces short gentle net arc
            session._state = "rally"
            session._last_hitter = "luna"
            session._player_hit_cd = 0.0
            session.shuttle.gx = session.net_x - 160.0
            session.shuttle.gy = session.net_top_y - 60.0
            session._handle_player_racket_hit(time.time(), charge=0.0, aim_mode="drop")
            self.assertFalse(session.shuttle.is_smash)
            self.assertLess(session.shuttle.vx, 580.0)

            # Center net collision by Player -> net fault awards point to Luna
            session._state = "rally"
            session._last_hitter = "player"
            session._player_hit_cd = time.time() + 1.0
            session.shuttle.gx = session.net_x - 8.0
            session.shuttle.gy = session.net_top_y + 42.0
            session.shuttle.vx = 520.0
            session.shuttle.vy = 20.0
            session.step_physics(0.03)
            self.assertIn(True, net_faults)
            self.assertEqual(session.luna_score, 1)

            # Floor drop on right court awards point & rotates serve to player
            session._state = "rally"
            session._player_hit_cd = time.time() + 1.0
            session.shuttle.gx = session.net_x + 260.0
            session.shuttle.gy = floor_y - 2.0
            session.shuttle.vx = 0.0
            session.shuttle.vy = 220.0
            session.step_physics(0.02)
            self.assertEqual(session.player_score, 1)
            self.assertEqual(session.server, "player")

            session.begin_player_serve()
            self.assertEqual(session.state, "player_serve")
            session.release_swing()
            self.assertEqual(session.state, "rally")
            self.assertEqual(session.last_hitter, "player")
            self.assertGreater(session.shuttle.vx, 200.0)

            # Out-of-bounds right baseline by Player awards point to Luna
            session._state = "rally"
            session._last_hitter = "player"
            session._player_hit_cd = time.time() + 1.0
            session.shuttle.gx = court_right + 30.0
            session.shuttle.gy = floor_y - 2.0
            session.shuttle.vx = 0.0
            session.shuttle.vy = 220.0
            session.step_physics(0.02)
            self.assertEqual(session.luna_score, 2)

            # Deuce 6:6 overtime rules: 7:6 continues, 8:6 wins; 10:9 cap wins
            session._player_score = MATCH_TARGET_POINTS - 1
            session._luna_score = MATCH_TARGET_POINTS - 1
            session._state = "rally"
            session._player_hit_cd = time.time() + 1.0
            session.shuttle.gx = session.net_x + 240.0
            session.shuttle.gy = floor_y - 2.0
            session.shuttle.vx = 0.0
            session.shuttle.vy = 220.0
            session.step_physics(0.02)
            self.assertEqual(session.player_score, MATCH_TARGET_POINTS)
            self.assertNotEqual(session.state, "match_over")

            session._state = "rally"
            session._player_hit_cd = time.time() + 1.0
            session.shuttle.gx = session.net_x + 240.0
            session.shuttle.gy = floor_y - 2.0
            session.shuttle.vx = 0.0
            session.shuttle.vy = 220.0
            session.step_physics(0.02)
            self.assertEqual(session.state, "match_over")
            self.assertEqual(session.player_score, MATCH_TARGET_POINTS + 1)
            self.assertEqual(len(match_results), 1)
            self.assertTrue(match_results[0][0])

            session.rematch()
            self.assertEqual(session.state, "rally")
            self.assertEqual(session.player_score, 0)
            self.assertEqual(session.luna_score, 0)
            session._player_score = DEUCE_CAP_POINTS - 1
            session._luna_score = DEUCE_CAP_POINTS - 1
            session.shuttle.gx = session.net_x + 240.0
            session.shuttle.gy = floor_y - 2.0
            session.shuttle.vx = 0.0
            session.shuttle.vy = 220.0
            session._player_hit_cd = time.time() + 1.0
            session.step_physics(0.02)
            self.assertEqual(session.state, "match_over")
            self.assertEqual(session.player_score, DEUCE_CAP_POINTS)
        finally:
            session.stop()
            session.input_shield.close()
            session.court.close()
            session.hud.close()
            session.homu.close()
            session.shuttle.close()

        # 5. CompanionDrawer dedicated Game Center tab separation
        drawer = CompanionDrawer(
            on_send_chat=lambda _t: None,
            on_peek=lambda: None,
            on_replay_line=lambda _t: None,
            on_play_gallery=lambda _i: None,
            on_feed_snack=lambda _k: None,
            on_set_accessory=lambda _a: None,
            on_cute_action=lambda _k: None,
            on_start_focus=lambda _m: None,
            on_stop_focus=lambda: None,
            on_save_config=lambda _d: None,
            on_scale_preview=lambda _s: None,
        )
        try:
            self.assertIn("games", drawer._tab_buttons)
            drawer.switch_tab("games")
            self.assertEqual(drawer._stack.currentIndex(), 2)
            self.assertIn("badminton", drawer._action_buttons)
            self.assertNotIn("minigame", drawer._action_buttons)
        finally:
            drawer.close()

        # 6. Persistent best rally, wins/losses & XP store update
        with tempfile.TemporaryDirectory() as tmp:
            store = ConfigStore(pathlib.Path(tmp))
            xp0 = store.get_state().affection_xp
            st, is_rec = store.record_badminton_rally(9)
            self.assertTrue(is_rec)
            self.assertEqual(st.badminton_best_rally, 9)
            self.assertGreater(st.affection_xp, xp0)

            st_win, _ = store.record_badminton_match(True, best_rally=12)
            self.assertEqual(st_win.badminton_wins, 1)
            self.assertEqual(st_win.badminton_losses, 0)
            self.assertEqual(st_win.badminton_best_rally, 12)
            st_loss, _ = store.record_badminton_match(False, best_rally=8)
            self.assertEqual(st_loss.badminton_wins, 1)
            self.assertEqual(st_loss.badminton_losses, 1)
            self.assertEqual(st_loss.badminton_best_rally, 12)

    def test_performance_optimizations_lazy_imports_and_caches(self) -> None:
        import urllib.error
        import urllib.request
        from PyQt6.QtCore import QRectF, Qt
        from PyQt6.QtGui import QImage, QPainter
        from core.models import PerfMode
        import services.ambient_service as ambient_service
        import services.http_lite as http_lite
        import services.update_service as update_service
        import services.window_watcher as ww
        from ui.pet_window import PetWindow

        # 1. SpriteBank keeps full pixmaps & extras lazy while Alpha8 masks hit-test accurately
        bank = SpriteBank()
        self.assertEqual(len(bank._pixmaps), 0)
        self.assertEqual(len(bank._extra), 0)
        self.assertTrue(bank.is_opaque_at(PetMood.IDLE, 0.5, 0.5))
        self.assertFalse(bank.is_opaque_at(PetMood.IDLE, 0.0, 0.0))
        self.assertTrue(bank.is_opaque_at(PetMood.CHEER, 0.5, 0.5))
        self.assertIsNotNone(bank.extra_pixmap("blink"))
        self.assertIsNotNone(bank.extra_pixmap("talk"))
        self.assertIsNone(bank.extra_pixmap("unknown_extra"))

        # 2. ChibiRigRenderer skips side-rig decoding at startup, loads lazily on walk, & supports mipmap scaling
        rig = ChibiRigRenderer()
        self.assertTrue(rig.ready)
        self.assertTrue(rig.has_side_rig)
        self.assertEqual(len(rig._side_parts), 0)
        anim = PetAnimator()
        for scale_val in (0.5, 1.0, 1.8):
            rig.set_render_scale(scale_val, dpr=1.0)
            pose = anim.step(0.02, patrol_active=(scale_val == 1.0))
            if scale_val == 1.0:
                for _ in range(30):
                    pose = anim.step(0.02, patrol_active=True)
            img = QImage(320, 400, QImage.Format.Format_ARGB32)
            img.fill(0)
            pt = QPainter(img)
            rig.paint_rig(pt, pose, QRectF(20.0, 25.0, 280.0, 350.0))
            pt.end()
            raw = img.bits().asstring(img.sizeInBytes())
            arr = np.frombuffer(raw, dtype=np.uint8).reshape((400, 320, 4))
            self.assertGreater(int(arr[:, :, 3].sum()), 50000)
        self.assertGreater(len(rig._side_parts), 0)

        # 3. AudioEngine opens no stream at __init__, caches procedural SFX, and decodes WAV via stdlib wave
        audio = AudioEngine()
        try:
            self.assertIsNone(audio._stream)
            self.assertTrue(audio._available)
            wav_p = ROOT / "assets" / "voice" / "lines" / "greet_hello.wav"
            dur = audio.play_voice_file(wav_p)
            self.assertGreater(dur, 0.5)
            audio.play_chime()
            buf1 = audio._sfx_cache["chime"]
            audio.play_chime()
            self.assertIs(audio._sfx_cache["chime"], buf1)
            audio.play_heartbeat()
            audio.play_swoosh()
            audio.play_racket_hit(smash=True, ultimate=True)
            audio.play_net_thud()
            audio.play_charge_ready()
            self.assertIn("racket_1_1", audio._sfx_cache)
            audio.stop_voice()
        finally:
            audio.close()

        # 4. http_lite powers update & weather services without requiring httpx
        self.assertIs(update_service._request_json, http_lite._request_json)
        self.assertIs(ambient_service._request_json, http_lite._request_json)

        class _FakeUrllibResp:
            status = 200

            def __init__(self, body: bytes) -> None:
                self._body = body

            def read(self) -> bytes:
                return self._body

            def __enter__(self):
                return self

            def __exit__(self, *_a):
                return False

        calls: List[bool] = []

        class _FakeOpener:
            def __init__(self, bypass: bool) -> None:
                self.bypass = bypass

            def open(self, _req, timeout=5.0):
                calls.append(self.bypass)
                if not self.bypass:
                    raise urllib.error.URLError("proxy failed")
                return _FakeUrllibResp(b'{"ok": true}')

        def _fake_build_opener(*handlers):
            bypass = any(isinstance(h, urllib.request.ProxyHandler) for h in handlers)
            return _FakeOpener(bypass)

        with patch("services.http_lite.urllib.request.build_opener", side_effect=_fake_build_opener):
            resp = http_lite._request_json("GET", "https://example.invalid/api", {}, None, 5.0)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json(), {"ok": True})
        self.assertEqual(calls, [False, True])

        # 5. PetWindow pauses timers when hidden, resumes on show, caches geo, & throttles in fullscreen
        audio2 = AudioEngine()
        try:
            pet = PetWindow(
                sprites=SpriteBank(),
                animator=PetAnimator(),
                vfx=VfxEngine(),
                audio=audio2,
                on_headpat=lambda: None,
                on_poke=lambda _s: None,
                on_drag_start=lambda: None,
                on_drag_end=lambda: None,
                on_right_click=lambda _p: None,
                on_open_bond=lambda: None,
                on_anchor_moved=lambda _x, _y: None,
            )
            pet.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
            pet.show()
            self.assertTrue(pet._render_timer.isActive())
            self.assertTrue(pet._cursor_timer.isActive())
            geo1 = pet._get_cached_geo()
            self.assertIsNotNone(geo1)
            pet._drag_active = False
            pet._physics_active = False
            pet._hovered = False
            pet._animator.clear_special_states()
            pet._vfx._summon_until = 0.0
            pet.set_perf_mode(PerfMode.ECO)
            pet.set_fullscreen_throttled(True)
            self.assertEqual(pet._render_timer.interval(), 500)
            pet._physics_active = True
            pet._update_adaptive_interval()
            self.assertEqual(pet._render_timer.interval(), 16)
            pet._physics_active = False
            pet.hide()
            self.assertFalse(pet._render_timer.isActive())
            self.assertFalse(pet._cursor_timer.isActive())
            pet.show()
            self.assertTrue(pet._render_timer.isActive())
            self.assertTrue(pet._cursor_timer.isActive())
            pet.close()
        finally:
            audio2.close()

        # 5b. VfxEngine Zzz sleep emote does not trigger 60 FPS burst whereas active emotes do
        vfx_z = VfxEngine()
        vfx_z._summon_until = 0.0
        vfx_z.spawn_emote("Zzz", 100.0, 100.0)
        self.assertFalse(vfx_z.has_burst)
        vfx_z.spawn_emote("✨", 100.0, 100.0)
        self.assertTrue(vfx_z.has_burst)

        # 6. WindowWatcher caches PID names & find_first_real_user_window stops cleanly
        ww._PID_NAME_CACHE.clear()
        with patch("services.window_watcher.psutil.Process") as mock_proc:
            mock_proc.return_value.name.return_value = "python.exe"
            self.assertEqual(ww._resolve_proc_name(os.getpid()), "python.exe")
            self.assertEqual(ww._resolve_proc_name(os.getpid()), "python.exe")
            self.assertEqual(mock_proc.call_count, 1)
        top = ww.find_first_real_user_window(exclude_pid=os.getpid())
        self.assertTrue(top is None or len(top) == 4)

    def test_desk_mode_input_monitor_renderer_and_music_react(self) -> None:
        import math
        from PyQt6.QtCore import QPointF, Qt
        from PyQt6.QtGui import QImage, QPainter
        from engine.desk_renderer import DESK_BASE_H, DESK_BASE_W, DeskModeRenderer, _key_center
        from services.audio_react_service import analyze_pcm_samples
        from services.input_monitor import DeskInputMonitor
        from ui.pet_window import PetWindow

        # 1. DeskInputMonitor: privacy-safe zone mapping, auto-switch, fast typing APM
        mon = DeskInputMonitor()
        t0 = 100.0
        mon.inject_key_event("left", 1, 2, now=t0)
        s1 = mon.build_snapshot(now=t0)
        self.assertTrue(s1.left_down)
        self.assertEqual(s1.left_key_slot, (1, 2))
        self.assertIn((1, 2), s1.active_keys)

        mon.inject_key_event("right", 7, 1, now=t0 + 0.05)
        s2 = mon.build_snapshot(now=t0 + 0.05)
        self.assertTrue(s2.right_down)
        self.assertEqual(s2.right_key_slot, (7, 1))
        self.assertEqual(s2.right_hand_mode, "keyboard")
        self.assertIn((7, 1), s2.active_keys)

        mon.inject_key_event("center", 4, 3, now=t0 + 0.10)
        s3 = mon.build_snapshot(now=t0 + 0.10)
        self.assertIn((4, 3), s3.active_keys)

        mon.inject_mouse_event(0.6, 0.4, lmb=True, now=t0 + 0.15)
        s4 = mon.build_snapshot(now=t0 + 0.15)
        self.assertEqual(s4.right_hand_mode, "mouse")
        self.assertAlmostEqual(s4.lmb_glow, 1.0, places=3)
        self.assertAlmostEqual(s4.mouse_nx, 0.6, places=3)
        self.assertAlmostEqual(s4.mouse_ny, 0.4, places=3)

        # Rolling 10s APM >= 140 triggers is_fast_typing (24 events * 6 = 144)
        for i in range(24):
            mon.inject_key_event("left", i % 5, i % 4, now=t0 + 0.5 + i * 0.05)
        s_fast = mon.build_snapshot(now=t0 + 2.0)
        self.assertTrue(s_fast.is_fast_typing)
        self.assertGreaterEqual(s_fast.apm, 140.0)
        # Confirm snapshot stores zone tuples & counts only (zero character logging)
        for k in s_fast.active_keys.keys():
            self.assertIsInstance(k, tuple)
            self.assertEqual(len(k), 2)
        self.assertIn(s_fast.right_hand_mode, ("keyboard", "mouse"))

        # 2. analyze_pcm_samples: silence vs 100 Hz bass kick + 1 kHz melody
        rms_0, bass_0, beat_0, bands_0, _, _ = analyze_pcm_samples(
            [0.0] * 512, 48000, avg_bass=0.0, last_beat_ts=-10.0, now_ts=1.0
        )
        self.assertEqual(rms_0, 0.0)
        self.assertEqual(bass_0, 0.0)
        self.assertEqual(beat_0, 0.0)
        self.assertEqual(bands_0, (0.0,) * 8)

        mix = [
            0.7 * math.sin(2.0 * math.pi * 100.0 * n / 48000.0)
            + 0.35 * math.sin(2.0 * math.pi * 1000.0 * n / 48000.0)
            for n in range(1024)
        ]
        rms_m, bass_m, beat_m, bands_m, _, _ = analyze_pcm_samples(
            mix, 48000, avg_bass=0.0, last_beat_ts=-10.0, now_ts=1.0
        )
        self.assertGreater(rms_m, 0.2)
        self.assertGreater(bass_m, 0.15)
        self.assertGreater(beat_m, 0.5)
        self.assertEqual(len(bands_m), 8)
        self.assertGreater(max(bands_m[:2]), 0.1)
        self.assertGreater(bands_m[4], 0.1)

        # 3. Authentic 3/4 oblique Bongo-Cat-Mver desk & prop assets integrity
        desk_dir = ROOT / "assets" / "desk"
        meta_p = desk_dir / "desk_meta.json"
        self.assertTrue(meta_p.exists())
        meta = json.loads(meta_p.read_text(encoding="utf-8"))
        for fn in (
            "desk_mouse.png",
            "desk_teacup.png",
        ):
            fp = desk_dir / fn
            self.assertTrue(fp.exists(), f"Missing Banana desk asset: {fn}")
            im = Image.open(fp)
            self.assertEqual(im.mode, "RGBA")
            arr_p = np.asarray(im)
            self.assertEqual(int(arr_p[0, 0, 3]), 0, f"Corner not transparent in {fn}")
            self.assertGreater(int((arr_p[:, :, 3] > 200).sum()), 2000, f"Too few opaque pixels in {fn}")

        # 3b. Verify authentic clockwise Bongo-Cat slope: upper-left higher than upper-right, mousepad LEFT, Spacebar TOP!
        desk_q = meta["desk_quad"]
        self.assertGreater(float(desk_q[1][1]), float(desk_q[0][1]), "Desk must slope clockwise (upper-left higher -> lower-right lower)")
        kb_q = meta["kb_quad"]
        pad_q = meta["pad_quad"]
        kb_cx = sum(pt[0] for pt in kb_q) / 4.0
        pad_cx = sum(pt[0] for pt in pad_q) / 4.0
        self.assertLess(pad_cx, kb_cx, "Mousepad must sit on viewer-LEFT (Luna's right hand)")
        self.assertLess(_key_center(kb_q, 4, 3).y(), _key_center(kb_q, 4, 0).y(), "Spacebar (row 3) must face Luna at TOP edge")
        self.assertGreater(_key_center(kb_q, 0, 0).x(), _key_center(kb_q, 9, 0).x(), "Esc (col 0) must sit on Luna's left side (viewer-RIGHT)")

        # 4. DeskModeRenderer: oblique desk render, keycap check, ALL 8 accessories (incl. HOMU_PLUSH w/ show_props=False), hit-test
        rig = ChibiRigRenderer()
        vfx = VfxEngine(DESK_BASE_W, DESK_BASE_H)
        vfx._summon_until = 0.0
        desk = DeskModeRenderer()
        anim = PetAnimator()
        idle_mon = DeskInputMonitor()
        idle_snap = idle_mon.build_snapshot(now=t0)
        desk.step(0.02, idle_snap)
        pose = anim.step(0.02)

        def _render_desk(inp, accs=(), bands=(), energy=0.0, weather="clear", show_props=True, show_counter=True) -> np.ndarray:
            img = QImage(DESK_BASE_W, DESK_BASE_H, QImage.Format.Format_ARGB32)
            img.fill(0)
            pt = QPainter(img)
            desk.paint_desk(
                painter=pt,
                rig=rig,
                vfx=vfx,
                pose=pose,
                inp=inp,
                width=DESK_BASE_W,
                height=DESK_BASE_H,
                accessories=accs,
                weather_effect=weather,
                music_bands=bands,
                music_energy=energy,
                show_props=show_props,
                show_counter=show_counter,
                today_total=1284,
            )
            pt.end()
            raw = img.bits().asstring(img.sizeInBytes())
            return np.frombuffer(raw, dtype=np.uint8).reshape((DESK_BASE_H, DESK_BASE_W, 4)).copy()

        # BGRA layout for Format_ARGB32 on little-endian Windows (trapezoid keypad on viewer-RIGHT!)
        arr_idle = _render_desk(idle_snap, show_props=False)
        kb_crop = arr_idle[260:328, 180:322]
        light_keycaps = (kb_crop[:, :, 2] > 180) & (kb_crop[:, :, 1] > 160) & (kb_crop[:, :, 3] > 200)
        self.assertGreater(int(light_keycaps.sum()), 350, "Cel-shaded keycaps missing inside viewer-RIGHT keypad region")

        # Verify live shoulder sockets actually shift with mouse follow-through (never frozen!) + 180° true mouse axes!
        from PyQt6.QtCore import QRectF
        from engine.desk_renderer import _mouse_pos
        rr = QRectF(*meta["rig_rect"])
        sh_tl = rig.desk_shoulder_positions(pose, rr, facing_left=True, desk_tilt_deg=2.0, extra_dx=-2.8, extra_dy=-1.3, extra_torso_rot=-1.6)[0]
        sh_br = rig.desk_shoulder_positions(pose, rr, facing_left=True, desk_tilt_deg=2.0, extra_dx=2.8, extra_dy=1.3, extra_torso_rot=1.6)[0]
        self.assertGreater(math.hypot(sh_br.x() - sh_tl.x(), sh_br.y() - sh_tl.y()), 4.5, "Shoulders must follow mouse/lean motion")
        mp_right_up = _mouse_pos(pad_q, 1.0, 0.0)
        mp_left_dn = _mouse_pos(pad_q, 0.0, 1.0)
        self.assertLess(mp_right_up.x(), mp_left_dn.x(), "User mouse RIGHT must move facing Luna's mouse to viewer-LEFT")
        self.assertGreater(mp_right_up.y(), mp_left_dn.y(), "User mouse UP/forward must move facing Luna's mouse toward viewer-DOWN")

        # Verify ALL 8 accessories adapt cleanly & HOMU_PLUSH renders on TOP-LEFT desk corner even when show_props=False
        all_accs = tuple(a for a in AccessoryId if a != AccessoryId.NONE)
        arr_all8 = _render_desk(
            s_fast,
            accs=all_accs,
            bands=[0.8] * 8,
            energy=0.8,
            weather="rain",
            show_props=False,
        )
        self.assertGreater(int((arr_all8[:, :, 3] > 200).sum()), 30000)
        left_homu_crop = arr_all8[180:268, 36:116]
        homu_yellow = (
            (left_homu_crop[:, :, 2] > 205)
            & (left_homu_crop[:, :, 1] > 165)
            & (left_homu_crop[:, :, 0] < 120)
            & (left_homu_crop[:, :, 3] > 200)
        )
        self.assertGreater(int(homu_yellow.sum()), 120, "HOMU_PLUSH accessory missing on top-left desk corner when show_props=False")

        # Hit-test check
        self.assertTrue(DeskModeRenderer.is_interactive_at(QPointF(200.0, 140.0), DESK_BASE_W, DESK_BASE_H))
        self.assertTrue(DeskModeRenderer.is_interactive_at(QPointF(200.0, 290.0), DESK_BASE_W, DESK_BASE_H))
        self.assertFalse(DeskModeRenderer.is_interactive_at(QPointF(8.0, 8.0), DESK_BASE_W, DESK_BASE_H))

        # 5. PetWindow.set_pet_mode anchor preservation (400x360 <-> 410x470) & _poll_typing_rhythm guard
        audio = AudioEngine()
        try:
            pet = PetWindow(
                sprites=SpriteBank(),
                animator=PetAnimator(),
                vfx=VfxEngine(),
                audio=audio,
                on_headpat=lambda: None,
                on_poke=lambda _s: None,
                on_drag_start=lambda: None,
                on_drag_end=lambda: None,
                on_right_click=lambda _p: None,
                on_open_bond=lambda: None,
                on_anchor_moved=lambda _x, _y: None,
            )
            pet.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
            old_bottom = pet.y() + pet.height()
            old_cx = pet.x() + pet.width() / 2.0
            pet.set_pet_mode("desk")
            self.assertEqual((pet.width(), pet.height()), (400, 360))
            self.assertAlmostEqual(pet.y() + pet.height(), old_bottom, delta=12.0)
            self.assertAlmostEqual(pet.x() + pet.width() / 2.0, old_cx, delta=28.0)

            with patch("ui.pet_window.ctypes.windll.user32.GetAsyncKeyState") as mock_gaks:
                pet._poll_typing_rhythm()
                mock_gaks.assert_not_called()

            pet.set_pet_mode("full")
            self.assertEqual((pet.width(), pet.height()), (410, 470))
            pet.close()
        finally:
            audio.close()

        # 6. Standalone Desk Module Tab in CompanionDrawer (separated from 互动玩法)
        from ui.drawer import CompanionDrawer

        drawer = CompanionDrawer(
            on_send_chat=lambda _t: None,
            on_peek=lambda: None,
            on_replay_line=lambda _t: None,
            on_play_gallery=lambda _i: None,
            on_feed_snack=lambda _k: None,
            on_set_accessory=lambda _a: None,
            on_cute_action=lambda _k: None,
            on_start_focus=lambda _m: None,
            on_stop_focus=lambda: None,
            on_save_config=lambda _d: None,
            on_scale_preview=lambda _s: None,
        )
        try:
            self.assertIn("desk", drawer._tab_buttons)
            drawer.switch_tab("games")
            self.assertEqual(drawer._stack.currentIndex(), 2)
            drawer.switch_tab("desk")
            self.assertEqual(drawer._stack.currentIndex(), 3)
            self.assertNotIn("desk_mode", drawer._action_buttons)
            self.assertIn("music_react", drawer._action_buttons)
        finally:
            drawer.close()

        # 7. ConfigStore.record_desk_inputs daily rollover & 500-input milestone XP (+3)
        with tempfile.TemporaryDirectory() as tmp:
            store = ConfigStore(pathlib.Path(tmp))
            xp0 = store.get_state().affection_xp
            st1, m1 = store.record_desk_inputs(200, 100, today_str="2026-12-27")
            self.assertEqual(st1.desk_today_keys + st1.desk_today_clicks, 300)
            self.assertFalse(m1)
            self.assertEqual(st1.affection_xp, xp0)

            st2, m2 = store.record_desk_inputs(150, 100, today_str="2026-12-27")
            self.assertEqual(st2.desk_today_keys + st2.desk_today_clicks, 550)
            self.assertTrue(m2)
            self.assertEqual(st2.affection_xp, xp0 + 3)

            st3, m3 = store.record_desk_inputs(10, 5, today_str="2026-12-28")
            self.assertFalse(m3)
            self.assertEqual((st3.desk_today_keys, st3.desk_today_clicks), (10, 5))
            self.assertEqual(st3.desk_total_inputs, 565)


if __name__ == "__main__":
    unittest.main()
