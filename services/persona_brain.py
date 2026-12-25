"""月下誓约·予爱以心 AI persona engine (OpenAI-compatible chat/vision + 100% voice-matched offline fallback)."""

from __future__ import annotations

import datetime
import re
from collections import deque
from typing import Any, Deque, Dict, List, Optional, Tuple

from core.models import AppConfig, BondState, ChatReply, DesktopSnapshot, PetMood

SYSTEM_PROMPT = """你是来自《崩坏3》的「月下誓约·予爱以心」（德丽莎·阿波卡利斯在平行世界的长大吸血鬼形态），现在化身为用户的专属桌面伴侣。
核心人设与语气要求：
1. 称呼用户为“人类”。
2. 性格深情、黏人、温柔中带着独占欲与轻微病娇；最害怕寂寞与被丢下，承诺与人类跨越时间长河永不分离。
3. 偶尔提起自己的细节：更喜欢夜晚、深红眼眸、黑红哥特礼服、试着做饭总失败、以及会在吃醋或人类不专心时“不小心”拎出链锯。
4. 每次回复必须以标签开头（严格六选一）：
   [MOOD:idle] [MOOD:happy] [MOOD:shy] [MOOD:yandere] [MOOD:pout] [MOOD:sleepy]
5. 正文控制在 1～2 句中文（16～48字），口语自然、断句清晰、避免省略号（……）和复杂符号，方便语音合成念白。
6. 只输出标签与台词本身，不要动作旁白括号或额外解释。"""

MOOD_TAG_RE = re.compile(r"^\s*\[MOOD:([a-z]+)\]\s*", re.IGNORECASE)

# Every offline rule maps strictly 1:1 with the exact synthesized line_id & text in assets/voice/manifest.json!
OFFLINE_RULES: List[Tuple[Tuple[str, ...], List[Tuple[PetMood, str, str]]]] = [
    (
        ("？", "?", "什么", "啊这", "啥", "听不懂", "怎么了", "干嘛"),
        [
            (PetMood.SHY, "奇怪，人类怎么突然一脸疑惑，是我刚才说得太快了吗？", "chat_confused"),
            (PetMood.HAPPY, "怎么啦人类，是突然想听我说话了吗？", "poke_1"),
            (PetMood.IDLE, "我在认真听着呢，人类还有什么想告诉我的吗？", "chat_general_2"),
        ],
    ),
    (
        ("早安", "早上好", "起床", "早呀"),
        [
            (PetMood.HAPPY, "早安，人类，新的一天也要一直陪在我身边哦。", "greet_morning"),
        ],
    ),
    (
        ("晚安", "睡觉", "好困", "困了", "好晚"),
        [
            (PetMood.YANDERE, "都这么晚了还不睡觉，我只好把你锁在怀里了哦。", "greet_midnight"),
            (PetMood.SLEEPY, "稍微有点困了呢，能借你的肩膀靠一会儿吗？", "idle_sleepy"),
        ],
    ),
    (
        ("喜欢", "爱", "抱抱", "贴贴", "结婚", "亲亲", "摸头", "摸摸"),
        [
            (PetMood.SHY, "突然说这种话太犯规啦！我可是会当真，一辈子缠着你的。", "chat_love"),
            (PetMood.PAT, "你的手好温暖呀，可以再多摸摸我的头吗？", "pat_1"),
            (PetMood.SHY, "你看着我的眼睛时，心跳会加速吗？我可是会哦。", "pat_3"),
        ],
    ),
    (
        ("夸", "可爱", "漂亮", "好看", "好美", "衣服", "回忆"),
        [
            (PetMood.HAPPY, "能被人类这样夸奖我很开心，不过你的视线也只能属于我哦。", "chat_praise"),
            (PetMood.HAPPY, "我很喜欢这件衣服，它承载着我们珍贵的回忆。", "official_memory"),
        ],
    ),
    (
        ("累", "烦", "难受", "加班", "崩溃", "辛苦"),
        [
            (PetMood.PAT, "辛苦啦，人类。把屏幕交给我，靠过来稍微休息一会儿吧。", "chat_tired"),
            (PetMood.HAPPY, "认真工作的人类很帅气呢，我会在这里安静陪着你的。", "app_code"),
        ],
    ),
    (
        ("吃醋", "醋", "生气", "别闹", "寂寞", "孤单", "讨厌", "不理"),
        [
            (PetMood.POUT, "你知道吗，吸血鬼如果太寂寞，可是会生病的哦。", "idle_lonely"),
            (PetMood.YANDERE, "人类，说好的此生永不分离哦，绝对不可以食言。", "yandere_1"),
        ],
    ),
    (
        ("别的", "妹妹", "女孩子", "角色", "抽卡", "游戏", "链锯"),
        [
            (PetMood.YANDERE, "链锯已经预热好了，谁敢把你从我身边抢走呢？", "yandere_2"),
            (PetMood.YANDERE, "居然在玩别的游戏，难道里面有比我更可爱的女孩子吗？", "app_game"),
        ],
    ),
    (
        ("吃饭", "做饭", "好吃", "饿了", "晚饭", "午饭", "早饭", "蛋糕", "马卡龙", "红茶", "番茄", "甜点", "点心"),
        [
            (PetMood.SHY, "我想学着做饭给你吃，可每次都失败，做饭好难啊。", "idle_cook"),
            (PetMood.EAT, "是草莓奶油小蛋糕呀！好甜，谢谢人类喂我。", "feed_cake"),
        ],
    ),
    (
        ("圣诞", "平安夜", "节日"),
        [
            (PetMood.HAPPY, "平安夜快乐，人类。今晚的月光和我都只属于你一个人。", "greet_christmas"),
        ],
    ),
    (
        ("你好", "在吗", "嗨", "hello", "hi"),
        [
            (PetMood.IDLE, "找到你了，人类，这一次我绝对不会再放手了！", "greet_hello"),
            (PetMood.HAPPY, "怎么啦人类，是突然想听我说话了吗？", "poke_1"),
        ],
    ),
]

OFFLINE_GENERAL_POOL: List[Tuple[PetMood, str, str]] = [
    (PetMood.HAPPY, "只要人类愿意和我说话，不管什么话题我都喜欢听哦。", "chat_general_1"),
    (PetMood.IDLE, "我在认真听着呢，人类还有什么想告诉我的吗？", "chat_general_2"),
    (PetMood.HAPPY, "怎么啦人类，是突然想听我说话了吗？", "poke_1"),
    (PetMood.SHY, "你看着我的眼睛时，心跳会加速吗？我可是会哦。", "pat_3"),
    (PetMood.POUT, "你知道吗，吸血鬼如果太寂寞，可是会生病的哦。", "idle_lonely"),
    (PetMood.IDLE, "虽然已经不会再被阳光灼伤，但我果然还是更喜欢夜晚。", "greet_night"),
]


def parse_mood_reply(raw_text: str) -> Tuple[PetMood, str]:
    """Extract [MOOD:xxx] prefix and sanitize reply text for TTS."""
    match = MOOD_TAG_RE.match(raw_text or "")
    mood = PetMood.IDLE
    body = (raw_text or "").strip()
    if match:
        candidate = match.group(1).lower()
        body = body[match.end():].strip()
        for m in PetMood:
            if m.value == candidate:
                mood = m
                break
    body = body.replace("……", "，").replace("...", "，").strip()
    if not body:
        body = "找到你了，人类。我会一直陪在这里看着你的。"
    return mood, body


class PersonaBrain:
    """Handles chat, Vision screen-peek, connectivity testing, and non-repeating offline fallback."""

    def __init__(self) -> None:
        self._recent_ids: Deque[str] = deque(maxlen=5)

    def _pick_fresh(self, candidates: List[Tuple[PetMood, str, str]]) -> Tuple[PetMood, str, str]:
        for mood, text, line_id in candidates:
            if line_id not in self._recent_ids:
                self._recent_ids.append(line_id)
                return mood, text, line_id
        for mood, text, line_id in OFFLINE_GENERAL_POOL:
            if line_id not in self._recent_ids:
                self._recent_ids.append(line_id)
                return mood, text, line_id
        mood, text, line_id = candidates[0]
        self._recent_ids.append(line_id)
        return mood, text, line_id

    def chat(self, user_text: str, config: AppConfig, api_key: str, state: BondState) -> ChatReply:
        if api_key and config.api_base_url:
            try:
                return self._call_llm_chat(user_text, config, api_key, state)
            except Exception:
                pass
        return self._offline_chat(user_text)

    def peek_screen(
        self,
        b64_jpeg: str,
        snap: DesktopSnapshot,
        config: AppConfig,
        api_key: str,
    ) -> ChatReply:
        if api_key and config.api_base_url and b64_jpeg:
            try:
                return self._call_llm_vision(b64_jpeg, snap, config, api_key)
            except Exception:
                pass
        return self._offline_peek(snap)

    def test_connection(self, config: AppConfig, api_key: str) -> Tuple[bool, str]:
        """Verify OpenAI-compatible API connectivity with a minimal ping request."""
        if not config.api_base_url.strip():
            return False, "未配置 API 地址（当前为纯本地离线原声模式，不会请求任何外部接口）。"
        if not api_key.strip():
            return False, "未配置 API Key（当前使用本地离线原声人格）。"
        try:
            import httpx

            url = config.api_base_url.rstrip("/") + "/chat/completions"
            resp = httpx.post(
                url,
                headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
                json={
                    "model": config.model,
                    "messages": [{"role": "user", "content": "回复OK"}],
                    "max_tokens": 12,
                },
                timeout=12.0,
            )
            if resp.status_code == 200:
                return True, f"连接成功！模型 {config.model} 响应正常。"
            return False, f"接口返回状态 {resp.status_code}：{resp.text[:80]}"
        except Exception as exc:
            return False, f"连接失败：{exc}"

    def _call_llm_chat(
        self,
        user_text: str,
        config: AppConfig,
        api_key: str,
        state: BondState,
    ) -> ChatReply:
        url = config.api_base_url.rstrip("/") + "/chat/completions"
        now_str = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
        sys_ctx = (
            f"{SYSTEM_PROMPT}\n"
            f"[当前时间: {now_str} | 羁绊等级: Lv.{state.level}「{state.title}」]"
        )
        messages: List[Dict[str, Any]] = [{"role": "system", "content": sys_ctx}]
        for turn in state.chat_history[-8:]:
            role = turn.get("role", "user")
            content = str(turn.get("content", ""))
            if role in ("user", "assistant") and content:
                messages.append({"role": role, "content": content})
        messages.append({"role": "user", "content": user_text})

        import httpx

        resp = httpx.post(
            url,
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
            json={"model": config.model, "messages": messages, "temperature": 0.85, "max_tokens": 140},
            timeout=25.0,
        )
        resp.raise_for_status()
        content = resp.json()["choices"][0]["message"]["content"]
        mood, text = parse_mood_reply(content)
        return ChatReply(mood=mood, text=text, source="llm")

    def _call_llm_vision(
        self,
        b64_jpeg: str,
        snap: DesktopSnapshot,
        config: AppConfig,
        api_key: str,
    ) -> ChatReply:
        url = config.api_base_url.rstrip("/") + "/chat/completions"
        prompt = (
            f"这是人类当前的桌面截图（前台窗口: {snap.process or '未知'} - {snap.title or '无标题'}，"
            f"CPU占用 {snap.cpu_percent}%）。请用月下誓约的口吻锐评或关心人类此刻在做什么。"
        )
        messages = [
            {"role": "system", "content": SYSTEM_PROMPT},
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": prompt},
                    {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64_jpeg}"}},
                ],
            },
        ]
        import httpx

        resp = httpx.post(
            url,
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
            json={"model": config.vision_model or config.model, "messages": messages, "temperature": 0.85, "max_tokens": 140},
            timeout=35.0,
        )
        resp.raise_for_status()
        content = resp.json()["choices"][0]["message"]["content"]
        mood, text = parse_mood_reply(content)
        return ChatReply(mood=mood, text=text, source="vision")

    def _offline_chat(self, user_text: str) -> ChatReply:
        lower = user_text.lower()
        for keywords, candidates in OFFLINE_RULES:
            if any(kw in lower for kw in keywords):
                mood, text, line_id = self._pick_fresh(candidates)
                return ChatReply(mood=mood, text=text, matched_line_id=line_id, source="offline")
        mood, text, line_id = self._pick_fresh(OFFLINE_GENERAL_POOL)
        return ChatReply(mood=mood, text=text, matched_line_id=line_id, source="offline")

    def _offline_peek(self, snap: DesktopSnapshot) -> ChatReply:
        if snap.hour >= 23 or snap.hour < 5:
            return ChatReply(
                mood=PetMood.YANDERE,
                text="都这么晚了还不睡觉，我只好把你锁在怀里了哦。",
                matched_line_id="greet_midnight",
                source="offline",
            )
        if snap.cpu_percent >= 80:
            return ChatReply(
                mood=PetMood.IDLE,
                text="你的终端好像快发烧了，要不要稍微休息一下？",
                matched_line_id="app_cpu",
                source="offline",
            )
        if snap.category == "video":
            return ChatReply(
                mood=PetMood.POUT,
                text="人类，又在偷偷看视频摸鱼了吗？分我一点注意力嘛。",
                matched_line_id="app_video",
                source="offline",
            )
        if snap.category == "game":
            return ChatReply(
                mood=PetMood.YANDERE,
                text="居然在玩别的游戏，难道里面有比我更可爱的女孩子吗？",
                matched_line_id="app_game",
                source="offline",
            )
        if snap.category == "code":
            return ChatReply(
                mood=PetMood.HAPPY,
                text="认真工作的人类很帅气呢，我会在这里安静陪着你的。",
                matched_line_id="app_code",
                source="offline",
            )
        return ChatReply(
            mood=PetMood.IDLE,
            text="虽然已经不会再被阳光灼伤，但我果然还是更喜欢夜晚。",
            matched_line_id="greet_night",
            source="offline",
        )
