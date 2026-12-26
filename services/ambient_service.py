"""Day/night phase, live zero-key weather fetching, and festival/birthday easter eggs."""

from __future__ import annotations

import datetime
import re
from dataclasses import dataclass
from typing import Dict, Optional, Tuple
from urllib.parse import quote

from core.models import PetMood
from services.http_lite import _request_json


def normalize_birthday(raw: str) -> str:
    """Normalize flexible birthday strings ('5-20', '05/20', '2002-05-20') to 'MM-DD', else ''."""
    s = str(raw or "").strip()
    if not s:
        return ""
    m = re.match(r"^(?:\d{4}[-/.])?(\d{1,2})[-/.月](\d{1,2})日?$", s)
    if not m:
        return ""
    month, day = int(m.group(1)), int(m.group(2))
    try:
        datetime.date(2024, month, day)  # 2024 is leap year so 02-29 stays valid
    except ValueError:
        return ""
    return f"{month:02d}-{day:02d}"


def compute_day_phase(hour: int) -> str:
    """Map local 24h hour to day phase: midnight | morning | day | evening | late_night."""
    h = int(hour) % 24
    if h < 5:
        return "midnight"
    if h < 11:
        return "morning"
    if h < 18:
        return "day"
    if h < 23:
        return "evening"
    return "late_night"


@dataclass(frozen=True)
class FestivalEvent:
    """Special calendar holiday or user birthday celebration."""

    key: str
    title: str
    mood: PetMood
    message: str
    emote: str
    voice_line_id: Optional[str] = None


_FESTIVAL_CALENDAR: Dict[str, Tuple[str, PetMood, str, str, Optional[str]]] = {
    "01-01": ("🎍 元旦快乐", PetMood.CHEER, "新年第一天睁眼就看到人类啦，今年也要一直只属于我哦！", "🎉", None),
    "02-14": ("🌹 绯红情人节", PetMood.SHY, "那个…巧克力我做糊了一半，但还是挑了最好看的那颗藏起来要送给人类~", "♥", None),
    "03-28": ("🕯️ 月下誓约纪念日", PetMood.HAPPY, "今天是我格外偏爱的日子呢…感谢人类跨越时光留在我身边，予爱以心~", "✨", None),
    "05-20": ("💘 520 誓约日", PetMood.SHY, "听人类说今天要对喜欢的人告白…那我早就先盖上绯红印章啦！", "♥", None),
    "06-01": ("🍬 甜心糖果日", PetMood.HAPPY, "就算变成大人模样，今天在人类面前也想任性讨一颗草莓糖吃~", "✨", None),
    "10-31": ("🎃 万圣夜狂欢", PetMood.YANDERE, "不给草莓蛋糕和抱抱的话…血月下的小蝙蝠和链锯可就要敲门捣蛋喽？", "🦇", None),
    "12-24": ("🎄 平安夜星灯", PetMood.HAPPY, "铃铛声好近呀，人类今晚什么都别想，好好陪着我就够啦！", "✨", "greet_christmas"),
    "12-25": ("🎁 圣诞誓约夜", PetMood.CHEER, "圣诞快乐，人类！比起礼物盒，把一整天的时间都系上蝴蝶结送给我吧~", "🎉", "greet_christmas"),
    "12-31": ("🎆 跨年倒数夜", PetMood.HAPPY, "这一年的最后一晚也要牵紧我的手哦，新的一年继续缠着人类不放手~", "✨", None),
}


def check_special_day(today: Optional[datetime.date] = None, user_birthday: str = "") -> Optional[FestivalEvent]:
    """Return a FestivalEvent if today matches user's birthday (highest priority) or built-in holiday."""
    d = today or datetime.date.today()
    mm_dd = f"{d.month:02d}-{d.day:02d}"
    norm_bday = normalize_birthday(user_birthday)
    if norm_bday and norm_bday == mm_dd:
        return FestivalEvent(
            key=f"{d.year}-birthday",
            title="🎂 人类生日快乐！",
            mood=PetMood.CHEER,
            message="生日快乐，我最珍贵的人类！今天许下的每一个愿望，月下都会一直守着帮你实现哦~",
            emote="🎉",
            voice_line_id=None,
        )
    entry = _FESTIVAL_CALENDAR.get(mm_dd)
    if entry is None:
        return None
    title, mood, msg, emote, v_id = entry
    return FestivalEvent(
        key=f"{d.year}-{mm_dd}",
        title=title,
        mood=mood,
        message=msg,
        emote=emote,
        voice_line_id=v_id,
    )


@dataclass
class WeatherSnapshot:
    """Normalized live weather snapshot."""

    condition: str = "clear"   # "clear" | "cloudy" | "rain" | "snow"
    temp_c: Optional[float] = None
    city: str = ""
    description_zh: str = "晴朗"
    source: str = ""
    ok: bool = False
    error: str = ""


_SNOW_WMO = {71, 73, 75, 77, 85, 86}
_RAIN_WMO = {51, 53, 55, 56, 57, 61, 63, 65, 66, 67, 80, 81, 82, 95, 96, 99}


def map_wmo_weather(code: int) -> Tuple[str, str]:
    """Map WMO weather interpretation codes to ('clear'|'cloudy'|'rain'|'snow', zh_desc)."""
    c = int(code)
    if c in _SNOW_WMO:
        return ("snow", "降雪")
    if c in _RAIN_WMO:
        return ("rain", "降雨" if c < 95 else "雷雨")
    if c in (0, 1):
        return ("clear", "晴朗")
    return ("cloudy", "多云/阴")


_WTTR_SNOW = {
    179, 182, 185, 227, 230, 323, 326, 329, 332, 335, 338, 368, 371, 374, 377, 392, 395,
}
_WTTR_RAIN = {
    176, 200, 263, 266, 281, 284, 293, 296, 299, 302, 305, 308, 311, 314, 317, 320, 350, 353, 356, 359, 362, 365, 386, 389,
}


def map_wttr_weather(code: int) -> Tuple[str, str]:
    """Map wttr.in / WorldWeatherOnline numeric codes cleanly to normalized condition."""
    c = int(code)
    if c in _WTTR_SNOW:
        return ("snow", "下雪")
    if c in _WTTR_RAIN:
        return ("rain", "下雨")
    if c == 113:
        return ("clear", "晴朗")
    return ("cloudy", "多云/阴")


def _fetch_city_open_meteo(city: str, timeout: float) -> WeatherSnapshot:
    geo_url = (
        f"https://geocoding-api.open-meteo.com/v1/search?name={quote(city.strip())}"
        "&count=1&language=zh&format=json"
    )
    geo_resp = _request_json("GET", geo_url, {"Accept": "application/json"}, None, timeout)
    if geo_resp.status_code != 200:
        return WeatherSnapshot(ok=False, error=f"城市检索失败 ({geo_resp.status_code})")
    geo_data = geo_resp.json()
    results = geo_data.get("results") or []
    if not results:
        return WeatherSnapshot(ok=False, error=f"未找到城市「{city}」，可尝试英文拼写。")
    place = results[0]
    lat = place["latitude"]
    lon = place["longitude"]
    resolved_city = str(place.get("name") or city).strip()

    fc_url = (
        f"https://api.open-meteo.com/v1/forecast?latitude={lat}&longitude={lon}"
        "&current=temperature_2m,weather_code&timezone=auto"
    )
    fc_resp = _request_json("GET", fc_url, {"Accept": "application/json"}, None, timeout)
    if fc_resp.status_code != 200:
        return WeatherSnapshot(ok=False, error=f"天气接口返回 {fc_resp.status_code}")
    fc_data = fc_resp.json()
    current = fc_data.get("current") or {}
    wmo = int(current.get("weather_code", 0))
    temp = current.get("temperature_2m")
    temp_f = float(temp) if temp is not None else None
    cond, desc_zh = map_wmo_weather(wmo)
    return WeatherSnapshot(
        condition=cond,
        temp_c=temp_f,
        city=resolved_city,
        description_zh=desc_zh,
        source="Open-Meteo",
        ok=True,
    )


def _fetch_ip_wttr(timeout: float) -> WeatherSnapshot:
    url = "https://wttr.in/?format=j1&lang=zh"
    headers = {"User-Agent": "curl/8.0", "Accept": "application/json"}
    resp = _request_json("GET", url, headers, None, timeout)
    if resp.status_code != 200:
        return WeatherSnapshot(ok=False, error=f"定位天气返回 {resp.status_code}")
    data = resp.json()
    cond_list = data.get("current_condition") or []
    if not cond_list:
        return WeatherSnapshot(ok=False, error="天气返回缺少当前实况。")
    cc = cond_list[0]
    code = int(cc.get("weatherCode", 113))
    temp = cc.get("temp_C")
    temp_f = float(temp) if temp is not None else None
    cond, desc_zh = map_wttr_weather(code)

    zh_desc = ""
    lang_arr = cc.get("lang_zh") or cc.get("weatherDesc") or []
    if isinstance(lang_arr, list) and lang_arr and isinstance(lang_arr[0], dict):
        zh_desc = str(lang_arr[0].get("value") or "").strip()

    city_name = ""
    areas = data.get("nearest_area") or []
    if isinstance(areas, list) and areas and isinstance(areas[0], dict):
        an = areas[0].get("areaName") or []
        if isinstance(an, list) and an and isinstance(an[0], dict):
            city_name = str(an[0].get("value") or "").strip()

    return WeatherSnapshot(
        condition=cond,
        temp_c=temp_f,
        city=city_name or "当前位置",
        description_zh=zh_desc or desc_zh,
        source="wttr.in",
        ok=True,
    )


def fetch_weather(city: str = "", timeout: float = 7.0) -> WeatherSnapshot:
    """Fetch live weather without any API key, degrading cleanly on network errors."""
    clean_city = (city or "").strip()
    try:
        if clean_city:
            return _fetch_city_open_meteo(clean_city, timeout)
        return _fetch_ip_wttr(timeout)
    except Exception as exc:
        return WeatherSnapshot(
            ok=False,
            city=clean_city,
            error=f"获取天气失败 ({type(exc).__name__})",
        )
