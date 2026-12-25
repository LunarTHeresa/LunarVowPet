"""Automated unit & asset integrity tests for Lunar Vow Desktop Pet."""

from __future__ import annotations

import json
import os
import pathlib
import tempfile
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

        # 6. CompanionDrawer stays fixed at width 446 even with populated 52-line voice gallery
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
        self.assertEqual((drawer.width(), drawer.height()), (446, 592))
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


if __name__ == "__main__":
    unittest.main()
