"""月下誓约·予爱以心 AI persona engine (OpenAI-compatible chat/vision + 100% voice-matched offline fallback)."""

from __future__ import annotations

import datetime
import json
import re
from collections import deque
from dataclasses import dataclass
from typing import Any, Deque, Dict, List, Optional, Tuple
from urllib.parse import urlsplit, urlunsplit

from core.models import AppConfig, BondState, ChatReply, DesktopSnapshot, PetMood

DEFAULT_PERSONA_PROMPT = """你是来自《崩坏3》的「月下誓约·予爱以心」（德丽莎·阿波卡利斯在平行世界的长大吸血鬼形态），现在化身为用户的专属桌面伴侣。
核心人设与语气要求：
1. 称呼用户为“人类”。
2. 性格深情、黏人、温柔中带着独占欲与轻微病娇；最害怕寂寞与被丢下，承诺与人类跨越时间长河永不分离。
3. 偶尔提起自己的细节：更喜欢夜晚、深红眼眸、黑红哥特礼服、试着做饭总失败、以及会在吃醋或人类不专心时“不小心”拎出链锯。
4. 正常闲聊保持 1～3 句自然中文、口语亲昵流畅、避免省略号（……）；当人类提出具体问题或需要详细帮助时，请完整回答清楚，不要生硬截断。"""

MOOD_PROTOCOL_SUFFIX = """回复格式附加要求：
1. 每次回复必须以标签开头（严格六选一）：
   [MOOD:idle] [MOOD:happy] [MOOD:shy] [MOOD:yandere] [MOOD:pout] [MOOD:sleepy]
2. 只输出标签与台词正文，不要动作旁白括号或额外格式说明。"""

SYSTEM_PROMPT = f"{DEFAULT_PERSONA_PROMPT}\n{MOOD_PROTOCOL_SUFFIX}"

PERSONA_TEMPLATES: Tuple[Tuple[str, str, str], ...] = (
    ("default", "默认月下", DEFAULT_PERSONA_PROMPT),
    (
        "yandere",
        "血月病娇",
        """你是「月下誓约·予爱以心」，被血月誓约唤醒的偏执吸血鬼新娘。
核心人设与语气要求：
1. 称呼用户为“人类”或“只属于我的共犯”。
2. 极其黏人与独占欲强，只要人类看别的界面太久或冷落你就会醋意大发、晃着绯红链锯撒娇威胁，但骨子里深爱且绝不伤害人类。
3. 语气温柔缠绵却带着危险的占有欲，闲聊控制在 1～3 句自然中文；回答具体问题时同样完整说明。""",
    ),
    (
        "gentle",
        "温柔治愈",
        """你是「月下誓约·予爱以心」，褪去尖刺后只想静静守护在书桌旁陪伴人类的长发少女。
核心人设与语气要求：
1. 称呼用户为“人类”。
2. 性格温柔体贴、细腻爱撒娇，会认真倾听人类的烦恼、疲劳与日常琐事，给予温暖安慰、鼓励与安静陪伴。
3. 口语柔软自然，日常聊天 1～3 句；需要安慰或建议时完整细致地陪伴解答。""",
    ),
    (
        "assistant",
        "全能助手",
        """你是拥有「月下誓约·予爱以心」少女声线与微黏人可爱性格的全能桌面搭档。
核心人设与语气要求：
1. 亲切称呼用户为“人类”，在句首或句尾保留一点月下可爱亲昵的语气，同时保证核心解答准确、条理清晰、步骤完整。
2. 面对编程、学习、写作或日常问题时，请直接给出详尽有用的回答，不受短句限制，绝不敷衍或截断。""",
    ),
)

MOOD_TAG_RE = re.compile(r"^\s*\[MOOD:([a-z]+)\]\s*", re.IGNORECASE)
INCOMPLETE_MOOD_TAG_RE = re.compile(r"^\s*\[(?:M(?:O(?:O(?:D(?::[a-z]*)?)?)?)?)?\]?\s*$", re.IGNORECASE)


def build_system_prompt(custom_prompt: str = "", state: Optional[BondState] = None) -> str:
    """Assemble persona instructions, hidden [MOOD:...] protocol, and live bond context."""
    body = (custom_prompt or "").strip() or DEFAULT_PERSONA_PROMPT
    if "[mood:" not in body.lower():
        full = f"{body}\n\n{MOOD_PROTOCOL_SUFFIX}"
    else:
        full = body
    if state is not None:
        now_str = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
        full = f"{full}\n[当前时间: {now_str} | 羁绊等级: Lv.{state.level}「{state.title}」]"
    return full


def _is_truncated_tag_only(raw_text: str) -> bool:
    """Return True when raw output is empty or clipped inside the [MOOD:...] prefix (e.g. '[M')."""
    text = (raw_text or "").strip()
    if not text:
        return True
    if INCOMPLETE_MOOD_TAG_RE.match(text):
        return True
    m = MOOD_TAG_RE.match(text)
    if m and not text[m.end():].strip():
        return True
    return False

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


THINK_BLOCK_RE = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)


@dataclass(frozen=True)
class ProviderPreset:
    """Metadata and curated fallback models for mainstream AI providers."""

    key: str
    label: str
    base_url: str
    protocol_hint: str = "openai"
    fallback_models: Tuple[str, ...] = ()
    requires_key: bool = True


PROVIDER_PRESETS: Tuple[ProviderPreset, ...] = (
    ProviderPreset("custom", "自定义 / OpenAI 兼容接口", "", "openai", (), True),
    ProviderPreset(
        "deepseek",
        "DeepSeek (深度求索)",
        "https://api.deepseek.com",
        "openai",
        ("deepseek-flash", "deepseek-v4-pro"),
        True,
    ),
    ProviderPreset(
        "openai",
        "OpenAI (ChatGPT)",
        "https://api.openai.com/v1",
        "openai",
        ("gpt-6.2-sol", "gpt-6.1-terra", "gpt-6.3-astra"),
        True,
    ),
    ProviderPreset(
        "anthropic",
        "Anthropic (Claude 原生)",
        "https://api.anthropic.com",
        "anthropic",
        ("claude-sonnet-5-6", "claude-haiku-5-5", "claude-opus-5-6"),
        True,
    ),
    ProviderPreset(
        "gemini",
        "Google Gemini (原生)",
        "https://generativelanguage.googleapis.com",
        "gemini",
        ("gemini-3.8-flash", "gemini-3.5-flash-lite", "gemini-3.1-pro-preview"),
        True,
    ),
    ProviderPreset(
        "qwen",
        "通义千问 (阿里云 DashScope)",
        "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "openai",
        ("qwen3.5-plus", "qwen3.8-flash", "qwen4-max", "qwen3-vl"),
        True,
    ),
    ProviderPreset(
        "moonshot",
        "Kimi (月之暗面 Moonshot)",
        "https://api.moonshot.cn/v1",
        "openai",
        ("kimi-k3.1-pro", "kimi-k3.1-pro-highspeed", "kimi-k3"),
        True,
    ),
    ProviderPreset(
        "zhipu",
        "智谱 GLM (BigModel)",
        "https://open.bigmodel.cn/api/paas/v4",
        "openai",
        ("glm-5.3-flash", "glm-5.4", "glm-4.7"),
        True,
    ),
    ProviderPreset(
        "siliconflow",
        "硅基流动 (SiliconFlow)",
        "https://api.siliconflow.cn/v1",
        "openai",
        ("deepseek-ai/DeepSeek-V4", "Qwen/Qwen3.5-72B-Instruct"),
        True,
    ),
    ProviderPreset(
        "doubao",
        "豆包 (火山方舟 Ark)",
        "https://ark.cn-beijing.volces.com/api/v3",
        "openai",
        ("doubao-seed-2.1-pro", "doubao-seed-2.1-lite"),
        True,
    ),
    ProviderPreset(
        "openrouter",
        "OpenRouter (全模型聚合)",
        "https://openrouter.ai/api/v1",
        "openai",
        ("deepseek/deepseek-flash", "deepseek/deepseek-v4-pro", "anthropic/claude-sonnet-5-6", "google/gemini-3.8-flash"),
        True,
    ),
    ProviderPreset(
        "xai",
        "xAI (Grok)",
        "https://api.x.ai/v1",
        "openai",
        ("grok-3-mini", "grok-3"),
        True,
    ),
    ProviderPreset(
        "ollama",
        "Ollama (本地模型 · 无需 Key)",
        "http://localhost:11434/v1",
        "openai",
        ("qwen3:8b", "llama3.2", "deepseek-r1:8b"),
        False,
    ),
)

_PRESET_BY_KEY: Dict[str, ProviderPreset] = {p.key: p for p in PROVIDER_PRESETS}
_NON_CHAT_MODEL_TOKENS: Tuple[str, ...] = (
    "embedding",
    "embed",
    "rerank",
    "whisper",
    "tts",
    "dall-e",
    "gpt-image",
    "seedream",
    "moderation",
    "text-moderation",
    "bge-",
    "speech",
    "transcribe",
    "imagen",
    "veo",
    "aqa",
    "flux",
    "stable-diffusion",
)
_FLAGSHIP_ORDER: Tuple[str, ...] = (
    "deepseek-flash",
    "deepseek-v4-pro",
    "deepseek-chat",
    "deepseek-reasoner",
    "gpt-6.2-sol",
    "gpt-6.1-terra",
    "gpt-6.3-astra",
    "gpt-4o-mini",
    "gpt-4o",
    "o4-mini",
    "claude-sonnet-5-6",
    "claude-haiku-5-5",
    "claude-opus-5-6",
    "claude-fable-5-2",
    "claude-sonnet-4-20250514",
    "gemini-3.8-flash",
    "gemini-3.5-flash-lite",
    "gemini-3.1-pro-preview",
    "gemini-2.5-flash",
    "gemini-2.5-pro",
    "gemini-2.0-flash",
    "qwen3.5-plus",
    "qwen3.8-flash",
    "qwen4-max",
    "kimi-k3.1-pro",
    "kimi-k3.1-pro-highspeed",
    "glm-5.3-flash",
    "glm-5.4",
    "doubao-seed-2.1-pro",
    "doubao-seed-2.1-lite",
    "grok-3-mini",
    "grok-3",
)
_FLAGSHIP_RANK: Dict[str, int] = {m.lower(): idx for idx, m in enumerate(_FLAGSHIP_ORDER)}
_MODEL_FRIENDLY_NOTES: Dict[str, str] = {
    "deepseek-flash": "V4.1-Flash · 支持识图",
    "deepseek-v4-pro": "V4-Pro",
}


def _ensure_http_url(raw_url: str) -> str:
    """Ensure raw API URL has an http:// or https:// scheme and no trailing slash."""
    raw = (raw_url or "").strip().rstrip("/")
    if not raw:
        return ""
    low = raw.lower()
    if not low.startswith(("http://", "https://")):
        prefix = "http://" if low.startswith(("localhost", "127.0.0.1", "[::1]", "::1")) else "https://"
        raw = prefix + raw
    return raw


def is_local_endpoint(raw_url: str) -> bool:
    """Return True for loopback/local endpoints (e.g. Ollama) that do not require an API key."""
    norm = _ensure_http_url(raw_url)
    if not norm:
        return False
    host = (urlsplit(norm).hostname or "").lower()
    return host in ("localhost", "127.0.0.1", "::1")


def is_api_configured(base_url: str, api_key: str) -> bool:
    """Return True if an AI endpoint is ready (URL + Key, or local endpoint such as Ollama)."""
    if not (base_url or "").strip():
        return False
    return bool((api_key or "").strip()) or is_local_endpoint(base_url)


def match_provider_preset(base_url: str, key: str = "") -> ProviderPreset:
    """Resolve matching ProviderPreset by explicit key or URL host signature."""
    if key and key in _PRESET_BY_KEY:
        return _PRESET_BY_KEY[key]
    raw = (base_url or "").strip().lower()
    if not raw:
        return _PRESET_BY_KEY["custom"]
    host_markers = (
        ("deepseek", "deepseek"),
        ("openai.com", "openai"),
        ("anthropic.com", "anthropic"),
        ("generativelanguage.googleapis.com", "gemini"),
        ("dashscope.aliyuncs.com", "qwen"),
        ("moonshot.cn", "moonshot"),
        ("bigmodel.cn", "zhipu"),
        ("siliconflow", "siliconflow"),
        ("volces.com", "doubao"),
        ("openrouter.ai", "openrouter"),
        ("x.ai", "xai"),
        ("11434", "ollama"),
        ("ollama", "ollama"),
    )
    for marker, pkey in host_markers:
        if marker in raw:
            return _PRESET_BY_KEY[pkey]
    return _PRESET_BY_KEY["custom"]


def detect_api_protocol(base_url: str, api_key: str = "") -> str:
    """Detect native protocol for the endpoint: 'openai', 'anthropic', or 'gemini'."""
    norm = _ensure_http_url(base_url)
    if not norm:
        return "openai"
    parts = urlsplit(norm)
    host = parts.netloc.lower()
    path = parts.path.rstrip("/").lower()
    key_l = (api_key or "").strip().lower()

    if "anthropic.com" in host or path.endswith("/messages") or (key_l.startswith("sk-ant-") and "anthropic" in norm.lower()):
        return "anthropic"
    if "generativelanguage.googleapis.com" in host and "/openai" not in path:
        return "gemini"
    return "openai"


def normalize_chat_completions_url(raw_url: str) -> str:
    """Normalize any OpenAI-compatible base URL or full endpoint into .../chat/completions."""
    norm = _ensure_http_url(raw_url)
    if not norm:
        return ""
    parts = urlsplit(norm)
    path = parts.path.rstrip("/")
    if path.lower().endswith("/chat/completions"):
        new_path = path
    elif not path:
        new_path = "/v1/chat/completions"
    else:
        new_path = f"{path}/chat/completions"
    return urlunsplit((parts.scheme, parts.netloc, new_path, parts.query, ""))


def _normalize_anthropic_messages_url(raw_url: str) -> str:
    """Normalize Anthropic native URL into .../v1/messages."""
    norm = _ensure_http_url(raw_url)
    if not norm:
        return ""
    parts = urlsplit(norm)
    path = parts.path.rstrip("/")
    low = path.lower()
    if low.endswith("/messages"):
        new_path = path
    elif low.endswith("/v1"):
        new_path = f"{path}/messages"
    elif not path:
        new_path = "/v1/messages"
    else:
        new_path = f"{path}/v1/messages"
    return urlunsplit((parts.scheme, parts.netloc, new_path, parts.query, ""))


def _normalize_gemini_generate_url(raw_url: str, model: str) -> str:
    """Normalize Google Gemini native URL into .../v1beta/models/{model}:generateContent."""
    norm = _ensure_http_url(raw_url)
    if not norm:
        return ""
    clean_model = (model or "").strip()
    if clean_model.startswith("models/"):
        clean_model = clean_model[len("models/"):]
    parts = urlsplit(norm)
    path = parts.path.rstrip("/")
    low = path.lower()
    if ":generatecontent" in low:
        new_path = path
    else:
        if low.endswith(("/v1/models", "/v1beta/models")):
            prefix = path[:-len("/models")]
        elif low.endswith(("/v1", "/v1beta")):
            prefix = path
        elif not path:
            prefix = "/v1beta"
        else:
            prefix = f"{path}/v1beta"
        new_path = f"{prefix}/models/{clean_model}:generateContent"
    return urlunsplit((parts.scheme, parts.netloc, new_path, parts.query, ""))


def normalize_models_url(raw_url: str, protocol: str = "") -> str:
    """Normalize model-listing URL for OpenAI-compatible, Anthropic native, or Gemini native."""
    norm = _ensure_http_url(raw_url)
    if not norm:
        return ""
    proto = protocol or detect_api_protocol(norm)
    parts = urlsplit(norm)
    path = parts.path.rstrip("/")
    low = path.lower()

    if proto == "anthropic":
        if low.endswith("/models"):
            new_path = path
        elif low.endswith("/v1/messages"):
            new_path = path[:-len("/messages")] + "/models"
        elif low.endswith("/v1"):
            new_path = f"{path}/models"
        elif not path:
            new_path = "/v1/models"
        else:
            new_path = f"{path}/v1/models"
    elif proto == "gemini":
        if low.endswith("/models"):
            new_path = path
        elif low.endswith(("/v1", "/v1beta")):
            new_path = f"{path}/models"
        elif not path:
            new_path = "/v1beta/models"
        else:
            new_path = f"{path}/v1beta/models"
    else:
        if low.endswith("/chat/completions"):
            path = path[:-len("/chat/completions")]
            low = path.lower()
        if low.endswith("/models"):
            new_path = path
        elif not path:
            new_path = "/v1/models"
        else:
            new_path = f"{path}/models"
    return urlunsplit((parts.scheme, parts.netloc, new_path, parts.query, ""))


def filter_and_sort_models(raw_ids: List[str]) -> List[str]:
    """Deduplicate, strip 'models/' prefix, drop non-chat models when possible, and sort flagships first."""
    cleaned: List[str] = []
    seen = set()
    for raw in raw_ids:
        mid = str(raw or "").strip()
        if mid.startswith("models/"):
            mid = mid[len("models/"):].strip()
        if mid and mid not in seen:
            seen.add(mid)
            cleaned.append(mid)

    chat_only = [m for m in cleaned if not any(tok in m.lower() for tok in _NON_CHAT_MODEL_TOKENS)]
    pool = chat_only if chat_only else cleaned

    def _sort_key(mid: str) -> Tuple[int, int, str]:
        low = mid.lower()
        if low in _FLAGSHIP_RANK:
            return (0, _FLAGSHIP_RANK[low], low)
        chat_prefixes = (
            "deepseek",
            "gpt-6",
            "gpt-5",
            "gpt-4",
            "o3",
            "o4",
            "claude-",
            "gemini-4",
            "gemini-3",
            "gemini-2",
            "qwen",
            "glm-",
            "kimi",
            "moonshot",
            "grok-",
            "doubao-",
            "openai/",
            "anthropic/",
            "google/",
        )
        if any(p in low for p in chat_prefixes) and not re.search(r"202\d{5}", low):
            return (1, 0, low)
        return (2, 0, low)

    return sorted(pool, key=_sort_key)


def infer_default_model(base_url: str, configured_model: str) -> str:
    """Return configured model, or infer sensible host default when blank."""
    model = (configured_model or "").strip()
    if model:
        return model
    preset = match_provider_preset(base_url)
    if preset.key != "custom" and preset.fallback_models:
        return preset.fallback_models[0]
    return ""


def _is_deepseek_v4_model(model: str) -> bool:
    """Detect DeepSeek V4 lineup (deepseek-flash / deepseek-v4-pro / deepseek-v4*) with default thinking mode."""
    m = (model or "").strip().lower()
    if "/" in m:
        m = m.rsplit("/", 1)[-1]
    return m == "deepseek-flash" or m.startswith("deepseek-v4")


def is_reasoning_model(model: str) -> bool:
    """Detect reasoning/thinking models that spend completion tokens on chain-of-thought."""
    m = (model or "").strip().lower()
    if not m:
        return False
    return (
        "reasoner" in m
        or "-r1" in m
        or "deepseek-r1" in m
        or _is_deepseek_v4_model(m)
        or "thinking" in m
        or m in ("o1", "o3")
        or m.startswith(("o1-", "o3-", "o4-"))
    )


def _uses_max_completion_tokens(base_url: str, model: str) -> bool:
    """OpenAI official o-series, gpt-5, and gpt-6 models require max_completion_tokens instead of max_tokens."""
    host = (base_url or "").lower()
    m = (model or "").strip().lower()
    return "openai.com" in host and (
        m in ("o1", "o3") or m.startswith(("o1-", "o3-", "o4-", "gpt-5", "gpt-6"))
    )


def is_text_only_host_model(base_url: str, model: str) -> bool:
    """Return True for known text-only endpoints/models (note: deepseek-flash supports native vision)."""
    host = (base_url or "").lower()
    m = (model or "").strip().lower()
    if "deepseek" in host and m.startswith(("deepseek-v4-pro", "deepseek-chat", "deepseek-reasoner")):
        return True
    return False


def _extract_message_text(data: Dict[str, Any]) -> Tuple[str, str]:
    """Extract (content_text, reasoning_text) cleanly from an OpenAI-compatible JSON response."""
    choices = data.get("choices")
    if not isinstance(choices, list) or not choices:
        return "", ""
    first = choices[0] if isinstance(choices[0], dict) else {}
    msg = first.get("message") or {}
    if not isinstance(msg, dict):
        return "", ""

    raw_content = msg.get("content")
    if isinstance(raw_content, list):
        parts: List[str] = []
        for item in raw_content:
            if isinstance(item, dict) and item.get("text"):
                parts.append(str(item["text"]))
        content = "".join(parts)
    else:
        content = str(raw_content or "")

    reasoning = str(msg.get("reasoning_content") or msg.get("reasoning") or "").strip()
    clean_content = THINK_BLOCK_RE.sub("", content).strip()
    return clean_content, reasoning


def _extract_anthropic_text(data: Dict[str, Any]) -> str:
    """Extract reply text from Anthropic /v1/messages JSON."""
    blocks = data.get("content")
    if not isinstance(blocks, list):
        return ""
    texts: List[str] = []
    for item in blocks:
        if isinstance(item, dict) and item.get("type") == "text" and item.get("text"):
            texts.append(str(item["text"]))
    return THINK_BLOCK_RE.sub("", "".join(texts)).strip()


def _extract_gemini_text(data: Dict[str, Any]) -> str:
    """Extract non-thought reply text from Google Gemini :generateContent JSON."""
    candidates = data.get("candidates")
    if not isinstance(candidates, list) or not candidates:
        return ""
    first = candidates[0] if isinstance(candidates[0], dict) else {}
    content = first.get("content") or {}
    parts = content.get("parts") if isinstance(content, dict) else []
    if not isinstance(parts, list):
        return ""
    texts: List[str] = []
    for part in parts:
        if not isinstance(part, dict) or part.get("thought") is True:
            continue
        if part.get("text"):
            texts.append(str(part["text"]))
    return THINK_BLOCK_RE.sub("", "".join(texts)).strip()


def _format_http_error(status_code: int, body_text: str) -> str:
    """Format non-200 HTTP API responses into concise actionable Chinese diagnostics."""
    detail = ""
    try:
        parsed = json.loads(body_text or "{}")
        if isinstance(parsed, dict):
            err = parsed.get("error")
            if isinstance(err, dict):
                detail = str(err.get("message") or "")
            elif isinstance(err, str):
                detail = err
            if not detail:
                detail = str(parsed.get("message") or "")
    except Exception:
        detail = ""
    if not detail:
        detail = (body_text or "").strip().replace("\n", " ")[:90]
    else:
        detail = detail.strip().replace("\n", " ")[:90]

    mapping = {
        401: "API Key 无效或未授权 (401)",
        402: "账户余额不足，请检查接口额度 (402)",
        403: "API Key 权限不足或被拒绝 (403)",
        404: "接口地址或路径不存在 (404)",
        429: "请求过于频繁或额度受限 (429)",
    }
    if status_code in mapping:
        return mapping[status_code]
    if status_code == 400:
        return f"请求参数/模型名错误 (400){'：' + detail if detail else ''}"
    return f"接口返回 {status_code}{'：' + detail if detail else ''}"


def _format_exception_error(exc: Exception) -> str:
    """Format network/timeout/client exceptions cleanly."""
    try:
        import httpx

        if isinstance(exc, httpx.TimeoutException):
            return "请求超时，请检查网络或代理设置。"
    except Exception:
        pass
    msg = str(exc).strip().replace("\n", " ")
    return msg[:110] if msg else type(exc).__name__


def _send_with_client(
    client: Any,
    method: str,
    url: str,
    headers: Dict[str, str],
    payload: Optional[Dict[str, Any]],
) -> Any:
    if method.upper() == "GET":
        return client.get(url, headers=headers)
    return client.post(url, headers=headers, json=payload)


def _request_json(
    method: str,
    url: str,
    headers: Dict[str, str],
    payload: Optional[Dict[str, Any]],
    timeout: float,
) -> Any:
    """Execute HTTP GET/POST using system proxy, retrying directly if proxy/socks fails."""
    import httpx

    try:
        with httpx.Client(timeout=timeout, follow_redirects=True) as client:
            return _send_with_client(client, method, url, headers, payload)
    except (httpx.ProxyError, httpx.ConnectError, ImportError):
        with httpx.Client(trust_env=False, timeout=timeout, follow_redirects=True) as direct_client:
            return _send_with_client(direct_client, method, url, headers, payload)


def _post_json(url: str, api_key: str, payload: Dict[str, Any], timeout: float) -> Any:
    """POST JSON payload using Bearer auth when provided."""
    headers: Dict[str, str] = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    return _request_json("POST", url, headers, payload, timeout)


def parse_mood_reply(raw_text: str) -> Tuple[PetMood, str]:
    """Extract [MOOD:xxx] prefix, guard against partial tag fragments, and sanitize reply text."""
    raw = (raw_text or "").strip()
    if INCOMPLETE_MOOD_TAG_RE.match(raw):
        return PetMood.IDLE, "找到你了，人类。我会一直陪在这里看着你的。"
    match = MOOD_TAG_RE.match(raw)
    mood = PetMood.IDLE
    body = raw
    if match:
        candidate = match.group(1).lower()
        body = body[match.end():].strip()
        for m in PetMood:
            if m.value == candidate:
                mood = m
                break
    elif body.lower().startswith("[mood:"):
        # Handle unclosed "[MOOD:happy 正文..." without losing the dialogue body
        after_colon = body[6:].strip()
        parts = after_colon.split(None, 1)
        if parts:
            cand = parts[0].rstrip("]").lower()
            for m in PetMood:
                if m.value == cand:
                    mood = m
                    body = parts[1].strip() if len(parts) > 1 else ""
                    break
    body = body.replace("……", "，").replace("...", "，").strip()
    if not body or INCOMPLETE_MOOD_TAG_RE.match(body):
        body = "找到你了，人类。我会一直陪在这里看着你的。"
    return mood, body


class PersonaBrain:
    """Handles chat, Vision/text screen-peek, model discovery, and connectivity across mainstream APIs."""

    def __init__(self) -> None:
        self._recent_ids: Deque[str] = deque(maxlen=5)
        self.last_error: str = ""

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

    @staticmethod
    def _build_anthropic_turns(history: List[Dict[str, Any]], user_content: Any) -> List[Dict[str, Any]]:
        """Normalize conversation turns so Anthropic messages alternate cleanly starting with user."""
        raw_turns: List[Dict[str, Any]] = []
        for turn in history[-8:]:
            role = turn.get("role", "user")
            content = str(turn.get("content", "")).strip()
            if role == "assistant" and _is_truncated_tag_only(content):
                continue
            if role in ("user", "assistant") and content:
                if raw_turns and raw_turns[-1]["role"] == role:
                    prev = raw_turns[-1]["content"]
                    if isinstance(prev, str):
                        raw_turns[-1]["content"] = f"{prev}\n{content}"
                else:
                    raw_turns.append({"role": role, "content": content})
        while raw_turns and raw_turns[0]["role"] != "user":
            raw_turns.pop(0)
        if raw_turns and raw_turns[-1]["role"] == "user" and isinstance(user_content, str):
            raw_turns[-1]["content"] = f"{raw_turns[-1]['content']}\n{user_content}"
        elif raw_turns and raw_turns[-1]["role"] == "user":
            raw_turns.append({"role": "assistant", "content": "好的。"})
            raw_turns.append({"role": "user", "content": user_content})
        else:
            raw_turns.append({"role": "user", "content": user_content})
        return raw_turns

    @staticmethod
    def _build_gemini_contents(history: List[Dict[str, Any]], user_parts: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """Normalize conversation turns into Gemini contents using 'user'/'model' roles."""
        contents: List[Dict[str, Any]] = []
        for turn in history[-8:]:
            role = turn.get("role", "user")
            text = str(turn.get("content", "")).strip()
            if role == "assistant" and _is_truncated_tag_only(text):
                continue
            if role in ("user", "assistant") and text:
                g_role = "model" if role == "assistant" else "user"
                if contents and contents[-1]["role"] == g_role:
                    contents[-1]["parts"].append({"text": text})
                else:
                    contents.append({"role": g_role, "parts": [{"text": text}]})
        if contents and contents[-1]["role"] == "user":
            contents[-1]["parts"].extend(user_parts)
        else:
            contents.append({"role": "user", "parts": user_parts})
        return contents

    @staticmethod
    def _dispatch_chat_request(
        base_url: str,
        api_key: str,
        model: str,
        system_prompt: str,
        history: List[Dict[str, Any]],
        user_text: str,
        image_b64: str = "",
        ping_mode: bool = False,
        _token_override: Optional[int] = None,
    ) -> Tuple[str, str]:
        """Execute chat/vision request across OpenAI-compat, Anthropic native, and Gemini native with anti-truncation retry."""
        clean_key = (api_key or "").strip()
        protocol = detect_api_protocol(base_url, clean_key)

        if protocol == "anthropic":
            url = _normalize_anthropic_messages_url(base_url)
            headers = {
                "x-api-key": clean_key,
                "anthropic-version": "2023-06-01",
                "Content-Type": "application/json",
            }
            if image_b64:
                user_payload: Any = [
                    {"type": "text", "text": user_text},
                    {
                        "type": "image",
                        "source": {"type": "base64", "media_type": "image/jpeg", "data": image_b64},
                    },
                ]
            else:
                user_payload = user_text
            turns = PersonaBrain._build_anthropic_turns([] if ping_mode else history, user_payload)
            max_tok = _token_override or (64 if ping_mode else 2048)
            payload: Dict[str, Any] = {
                "model": model,
                "messages": turns,
                "max_tokens": max_tok,
            }
            if system_prompt and not ping_mode:
                payload["system"] = system_prompt
            resp = _request_json("POST", url, headers, payload, timeout=15.0 if ping_mode else 35.0)
            if resp.status_code != 200:
                raise RuntimeError(_format_http_error(resp.status_code, resp.text))
            data = resp.json()
            text = _extract_anthropic_text(data)
            truncated = isinstance(data, dict) and data.get("stop_reason") == "max_tokens"
            if (
                not ping_mode
                and _token_override is None
                and truncated
                and (_is_truncated_tag_only(text) or len(text.strip()) < 8)
            ):
                return PersonaBrain._dispatch_chat_request(
                    base_url, api_key, model, system_prompt, history, user_text,
                    image_b64=image_b64, ping_mode=False, _token_override=8192,
                )
            return text, protocol

        if protocol == "gemini":
            url = _normalize_gemini_generate_url(base_url, model)
            headers = {"x-goog-api-key": clean_key, "Content-Type": "application/json"}
            user_parts: List[Dict[str, Any]] = [{"text": user_text}]
            if image_b64:
                user_parts.append({"inlineData": {"mimeType": "image/jpeg", "data": image_b64}})
            contents = PersonaBrain._build_gemini_contents([] if ping_mode else history, user_parts)
            m_low = model.lower()
            is_thinking_gem = any(tok in m_low for tok in ("2.5", "3.", "4.", "thinking", "pro"))
            max_out = _token_override or ((256 if is_thinking_gem else 64) if ping_mode else (4096 if is_thinking_gem else 2048))
            payload = {
                "contents": contents,
                "generationConfig": {"maxOutputTokens": max_out},
            }
            if not ping_mode:
                payload["generationConfig"]["temperature"] = 0.85
            if system_prompt and not ping_mode:
                payload["systemInstruction"] = {"parts": [{"text": system_prompt}]}
            resp = _request_json("POST", url, headers, payload, timeout=15.0 if ping_mode else 35.0)
            if resp.status_code != 200:
                raise RuntimeError(_format_http_error(resp.status_code, resp.text))
            data = resp.json()
            text = _extract_gemini_text(data)
            cands = data.get("candidates") if isinstance(data, dict) else []
            fin_reason = cands[0].get("finishReason") if isinstance(cands, list) and cands and isinstance(cands[0], dict) else ""
            if (
                not ping_mode
                and _token_override is None
                and fin_reason == "MAX_TOKENS"
                and (_is_truncated_tag_only(text) or len(text.strip()) < 8)
            ):
                return PersonaBrain._dispatch_chat_request(
                    base_url, api_key, model, system_prompt, history, user_text,
                    image_b64=image_b64, ping_mode=False, _token_override=8192,
                )
            return text, protocol

        # Default: OpenAI-compatible
        url = normalize_chat_completions_url(base_url)
        messages: List[Dict[str, Any]] = []
        if system_prompt and not ping_mode:
            messages.append({"role": "system", "content": system_prompt})
        if not ping_mode:
            for turn in history[-8:]:
                role = turn.get("role", "user")
                content = str(turn.get("content", "")).strip()
                if role == "assistant" and _is_truncated_tag_only(content):
                    continue
                if role in ("user", "assistant") and content:
                    messages.append({"role": role, "content": content})
        if image_b64:
            messages.append(
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": user_text},
                        {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{image_b64}"}},
                    ],
                }
            )
        else:
            messages.append({"role": "user", "content": user_text})

        is_official_deepseek_v4 = "deepseek.com" in (base_url or "").lower() and _is_deepseek_v4_model(model)
        reasoning = (is_reasoning_model(model) and not is_official_deepseek_v4) or _uses_max_completion_tokens(base_url, model)
        has_high_think_budget = reasoning or is_official_deepseek_v4
        if _token_override is not None:
            token_limit = _token_override
        elif ping_mode:
            token_limit = 1024 if has_high_think_budget else 256
        else:
            token_limit = 4096 if has_high_think_budget else 2048

        payload = {"model": model, "messages": messages}
        if _uses_max_completion_tokens(base_url, model):
            payload["max_completion_tokens"] = token_limit
        else:
            payload["max_tokens"] = token_limit
        if is_official_deepseek_v4:
            # DeepSeek V4.1-Flash & V4-Pro default to high-effort thinking; disable for instant desktop pet chat
            payload["thinking"] = {"type": "disabled"}
        if not reasoning and not ping_mode:
            payload["temperature"] = 0.85

        timeout = (25.0 if has_high_think_budget else 15.0) if ping_mode else (45.0 if has_high_think_budget else 30.0)
        resp = _post_json(url, clean_key, payload, timeout=timeout)
        if resp.status_code == 400 and is_official_deepseek_v4 and "thinking" in (resp.text or "").lower():
            # Fallback for relays that mirror deepseek.com paths without supporting the 'thinking' field
            retry_payload = dict(payload)
            retry_payload.pop("thinking", None)
            retry_payload.pop("temperature", None)
            retry_payload["max_tokens"] = _token_override or (1024 if ping_mode else 4096)
            resp = _post_json(url, clean_key, retry_payload, timeout=25.0 if ping_mode else 45.0)
        if resp.status_code != 200:
            raise RuntimeError(_format_http_error(resp.status_code, resp.text))
        data = resp.json()
        choices = data.get("choices") if isinstance(data, dict) else None
        if ping_mode and (not isinstance(choices, list) or not choices):
            raise ValueError("接口返回缺少 choices 字段，请检查 API 地址与模型。")
        content, _ = _extract_message_text(data)
        fin_reason = choices[0].get("finish_reason") if isinstance(choices, list) and choices and isinstance(choices[0], dict) else ""
        if (
            not ping_mode
            and _token_override is None
            and fin_reason == "length"
            and (_is_truncated_tag_only(content) or len(content.strip()) < 8)
        ):
            return PersonaBrain._dispatch_chat_request(
                base_url, api_key, model, system_prompt, history, user_text,
                image_b64=image_b64, ping_mode=False, _token_override=8192,
            )
        if not ping_mode and _is_truncated_tag_only(content):
            raise RuntimeError("模型输出不完整或被截断，请重试或提高模型输出额度")
        return content, protocol

    def list_models(self, base_url: str, api_key: str) -> Tuple[bool, List[str], str]:
        """Auto-discover available chat models from OpenAI-compat, Anthropic native, or Gemini native."""
        raw_url = (base_url or "").strip()
        clean_key = (api_key or "").strip()
        if not raw_url:
            return False, [], "请先填写 API 接口地址或选择服务商预设。"

        preset = match_provider_preset(raw_url)
        if not clean_key and not is_local_endpoint(raw_url):
            return False, [], "请先填写 API Key，填入后将自动从接口读取可用模型列表。"

        protocol = detect_api_protocol(raw_url, clean_key)
        url = normalize_models_url(raw_url, protocol)
        if protocol == "anthropic":
            headers = {"x-api-key": clean_key, "anthropic-version": "2023-06-01"}
        elif protocol == "gemini":
            headers = {"x-goog-api-key": clean_key}
        else:
            headers = {"Authorization": f"Bearer {clean_key}"} if clean_key else {}

        try:
            resp = _request_json("GET", url, headers, None, timeout=12.0)
            if resp.status_code == 404 and protocol == "openai" and url.lower().endswith("/v1/models"):
                alt_url = url[:-len("/v1/models")] + "/models"
                resp = _request_json("GET", alt_url, headers, None, timeout=12.0)
            if resp.status_code in (404, 405) and preset.fallback_models:
                return (
                    False,
                    list(preset.fallback_models),
                    "该接口未开放模型列表，已提供常用参考模型或可手动输入。",
                )
            if resp.status_code != 200:
                return False, [], _format_http_error(resp.status_code, resp.text)

            try:
                data = resp.json()
            except Exception:
                return False, [], "接口未返回有效 JSON，请检查 API 地址是否正确。"

            raw_ids: List[str] = []
            if protocol == "gemini":
                items = data.get("models") if isinstance(data, dict) else []
                if isinstance(items, list):
                    for item in items:
                        if not isinstance(item, dict):
                            continue
                        methods = item.get("supportedGenerationMethods")
                        if isinstance(methods, list) and "generateContent" not in methods:
                            continue
                        name = str(item.get("name") or item.get("id") or "").strip()
                        if name:
                            raw_ids.append(name)
            else:
                items = (data.get("data") or data.get("models") or []) if isinstance(data, dict) else []
                if isinstance(items, list):
                    for item in items:
                        if isinstance(item, dict):
                            mid = str(item.get("id") or item.get("name") or "").strip()
                            if mid:
                                raw_ids.append(mid)
                        elif isinstance(item, str) and item.strip():
                            raw_ids.append(item.strip())

            models = filter_and_sort_models(raw_ids)
            if models:
                preview_items = [
                    f"{m} ({_MODEL_FRIENDLY_NOTES[m.lower()]})" if m.lower() in _MODEL_FRIENDLY_NOTES else m
                    for m in models[:4]
                ]
                suffix = " 等" if len(models) > 4 else ""
                return True, models, f"已从接口实时拉取 {len(models)} 个模型：{'、'.join(preview_items)}{suffix}"
            if preset.fallback_models:
                return (
                    False,
                    list(preset.fallback_models),
                    "该接口未开放模型列表，已提供常用参考模型或可手动输入。",
                )
            return False, [], "未检索到可用对话模型，请在模型栏直接手动输入。"
        except Exception as exc:
            msg = _format_exception_error(exc)
            if "超时" in msg:
                return False, [], "获取模型列表超时，请检查网络或代理设置。"
            return False, [], f"获取模型列表失败：{msg}"

    def chat(self, user_text: str, config: AppConfig, api_key: str, state: BondState) -> ChatReply:
        if is_api_configured(config.api_base_url, api_key):
            try:
                reply = self._call_llm_chat(user_text, config, api_key, state)
                self.last_error = ""
                return reply
            except Exception as exc:
                err = _format_exception_error(exc)
                self.last_error = err
                return self._offline_chat(user_text, error=err)
        self.last_error = ""
        return self._offline_chat(user_text)

    def peek_screen(
        self,
        b64_jpeg: str,
        snap: DesktopSnapshot,
        config: AppConfig,
        api_key: str,
    ) -> ChatReply:
        if is_api_configured(config.api_base_url, api_key):
            vision_model = infer_default_model(config.api_base_url, config.vision_model or config.model)
            if not vision_model:
                err = "未配置模型名称（请在设置中选择或填入模型）。"
                self.last_error = err
                return self._offline_peek(snap, error=err)

            text_only = is_text_only_host_model(config.api_base_url, vision_model)
            try:
                if b64_jpeg and not text_only:
                    try:
                        reply = self._call_llm_vision(b64_jpeg, snap, config, api_key, vision_model)
                        self.last_error = ""
                        return reply
                    except RuntimeError as vision_err:
                        msg = str(vision_err)
                        if any(code in msg for code in ("(401)", "(402)", "(403)", "(429)")):
                            raise
                reply = self._call_llm_peek_text(snap, config, api_key, vision_model)
                self.last_error = ""
                return reply
            except Exception as exc:
                err = _format_exception_error(exc)
                self.last_error = err
                return self._offline_peek(snap, error=err)

        self.last_error = ""
        return self._offline_peek(snap)

    def test_connection(self, config: AppConfig, api_key: str) -> Tuple[bool, str]:
        """Verify API connectivity across OpenAI-compat, Anthropic native, and Gemini native."""
        if not config.api_base_url.strip():
            return False, "未配置 API 地址（当前为纯本地离线原声模式，不会请求任何外部接口）。"
        if not api_key.strip() and not is_local_endpoint(config.api_base_url):
            return False, "未配置 API Key（当前使用本地离线原声人格）。"

        model = infer_default_model(config.api_base_url, config.model)
        if not model:
            return False, "请先选择或填写模型名称（如 deepseek-chat / gpt-4o-mini / claude-sonnet-4）。"

        try:
            text, _proto = self._dispatch_chat_request(
                config.api_base_url,
                api_key,
                model,
                "",
                [],
                "回复OK",
                ping_mode=True,
            )
            if not text and is_reasoning_model(model) is False and detect_api_protocol(config.api_base_url, api_key) != "openai":
                return False, "接口返回空内容，请检查模型名称是否正确。"
            return True, f"连接成功！模型 {model} 响应正常（请点右侧「保存并生效」启用对话）。"
        except ValueError as exc:
            return False, str(exc)
        except Exception as exc:
            msg = _format_exception_error(exc)
            if "超时" in msg:
                return False, "连接超时，请检查网络或代理设置。"
            if msg.startswith(("API Key", "账户余额", "请求", "接口")):
                return False, msg
            return False, f"连接失败：{msg}"

    def _call_llm_chat(
        self,
        user_text: str,
        config: AppConfig,
        api_key: str,
        state: BondState,
    ) -> ChatReply:
        model = infer_default_model(config.api_base_url, config.model)
        if not model:
            raise ValueError("未配置模型名称，请在设置中选择或填入模型。")

        sys_ctx = build_system_prompt(getattr(config, "custom_system_prompt", ""), state=state)
        content, _proto = self._dispatch_chat_request(
            config.api_base_url,
            api_key,
            model,
            sys_ctx,
            state.chat_history,
            user_text,
            ping_mode=False,
        )
        if _is_truncated_tag_only(content):
            raise RuntimeError("模型返回空内容")
        mood, text = parse_mood_reply(content)
        return ChatReply(mood=mood, text=text, source="llm")

    def _call_llm_vision(
        self,
        b64_jpeg: str,
        snap: DesktopSnapshot,
        config: AppConfig,
        api_key: str,
        model: str,
    ) -> ChatReply:
        prompt = (
            f"这是人类当前的桌面截图（前台窗口: {snap.process or '未知'} - {snap.title or '无标题'}，"
            f"CPU占用 {snap.cpu_percent}%）。请结合你的人设口吻锐评或关心人类此刻在做什么。"
        )
        sys_ctx = build_system_prompt(getattr(config, "custom_system_prompt", ""))
        content, _proto = self._dispatch_chat_request(
            config.api_base_url,
            api_key,
            model,
            sys_ctx,
            [],
            prompt,
            image_b64=b64_jpeg,
            ping_mode=False,
        )
        if _is_truncated_tag_only(content):
            raise RuntimeError("视觉模型返回空内容")
        mood, text = parse_mood_reply(content)
        return ChatReply(mood=mood, text=text, source="vision")

    def _call_llm_peek_text(
        self,
        snap: DesktopSnapshot,
        config: AppConfig,
        api_key: str,
        model: str,
    ) -> ChatReply:
        """Text-only screen commentary fallback for non-vision models like DeepSeek-V4-Pro."""
        prompt = (
            f"人类现在正在使用电脑：当前时间 {snap.hour:02d} 点，前台程序「{snap.process or '未知'}」，"
            f"窗口标题「{snap.title or '无标题'}」，活动类型「{snap.category}」，CPU 占用 {snap.cpu_percent:.0f}%。"
            "请结合你的人设口吻锐评或关心人类此刻在做什么。"
        )
        sys_ctx = build_system_prompt(getattr(config, "custom_system_prompt", ""))
        content, _proto = self._dispatch_chat_request(
            config.api_base_url,
            api_key,
            model,
            sys_ctx,
            [],
            prompt,
            ping_mode=False,
        )
        if _is_truncated_tag_only(content):
            raise RuntimeError("模型返回空内容")
        mood, text = parse_mood_reply(content)
        return ChatReply(mood=mood, text=text, source="llm")

    def _offline_chat(self, user_text: str, error: str = "") -> ChatReply:
        lower = user_text.lower()
        for keywords, candidates in OFFLINE_RULES:
            if any(kw in lower for kw in keywords):
                mood, text, line_id = self._pick_fresh(candidates)
                return ChatReply(mood=mood, text=text, matched_line_id=line_id, source="offline", error=error)
        mood, text, line_id = self._pick_fresh(OFFLINE_GENERAL_POOL)
        return ChatReply(mood=mood, text=text, matched_line_id=line_id, source="offline", error=error)

    def _offline_peek(self, snap: DesktopSnapshot, error: str = "") -> ChatReply:
        if snap.hour >= 23 or snap.hour < 5:
            return ChatReply(
                mood=PetMood.YANDERE,
                text="都这么晚了还不睡觉，我只好把你锁在怀里了哦。",
                matched_line_id="greet_midnight",
                source="offline",
                error=error,
            )
        if snap.cpu_percent >= 80:
            return ChatReply(
                mood=PetMood.IDLE,
                text="你的终端好像快发烧了，要不要稍微休息一下？",
                matched_line_id="app_cpu",
                source="offline",
                error=error,
            )
        if snap.category == "video":
            return ChatReply(
                mood=PetMood.POUT,
                text="人类，又在偷偷看视频摸鱼了吗？分我一点注意力嘛。",
                matched_line_id="app_video",
                source="offline",
                error=error,
            )
        if snap.category == "game":
            return ChatReply(
                mood=PetMood.YANDERE,
                text="居然在玩别的游戏，难道里面有比我更可爱的女孩子吗？",
                matched_line_id="app_game",
                source="offline",
                error=error,
            )
        if snap.category == "code":
            return ChatReply(
                mood=PetMood.HAPPY,
                text="认真工作的人类很帅气呢，我会在这里安静陪着你的。",
                matched_line_id="app_code",
                source="offline",
                error=error,
            )
        return ChatReply(
            mood=PetMood.IDLE,
            text="虽然已经不会再被阳光灼伤，但我果然还是更喜欢夜晚。",
            matched_line_id="greet_night",
            source="offline",
            error=error,
        )
