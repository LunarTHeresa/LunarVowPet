"""Zero-token Lunar Vow themed daily & spontaneous tarot fortune readings."""

from __future__ import annotations

import datetime
import hashlib
import random
from dataclasses import dataclass
from typing import Optional, Tuple

from core.models import PetMood


@dataclass(frozen=True)
class TarotFortune:
    """Single themed tarot reading card spoken by Luna."""

    card_no: str
    title: str
    luck_level: str
    advice: str
    luna_quote: str
    mood: PetMood


FORTUNES: Tuple[TarotFortune, ...] = (
    TarotFortune(
        card_no="I · 绯红誓约",
        title="月下同契",
        luck_level="大吉 · 红月偏爱",
        advice="今天适合把最在乎的那件事果断推进，你的专注会得到加倍回报。",
        luna_quote="「今天红月格外偏心于你哦，人类……放心往前走，我就在你身后看着。」",
        mood=PetMood.HAPPY,
    ),
    TarotFortune(
        card_no="II · 银发女巫",
        title="静夜灵犀",
        luck_level="中吉 · 直觉敏锐",
        advice="遇到拿不准的决定，先相信第一直觉，顺便喝一口温水醒醒神。",
        luna_quote="「灵感悄悄落在我发梢上了——快，人类，伸手接住它呀。」",
        mood=PetMood.SHY,
    ),
    TarotFortune(
        card_no="III · 蔷薇圣杯",
        title="甜蜜补给",
        luck_level="大吉 · 心情满格",
        advice="宜吃点喜欢的甜食、和亲近的人聊两句，快乐会像涟漪一样散开。",
        luna_quote="「今天轮到我投喂你一份好心情啦！张嘴……啊——不许躲开。」",
        mood=PetMood.CHEER,
    ),
    TarotFortune(
        card_no="VI · 红月恋人",
        title="羁绊升温",
        luck_level="大吉 · 陪伴加倍",
        advice="温柔的互动会带来意外之喜，试着把重要的人放在日程第一位。",
        luna_quote="「抽到这张牌的人，今天必须多摸摸我的头才算合规……这是契约！」",
        mood=PetMood.PAT,
    ),
    TarotFortune(
        card_no="VII · 猩红战车",
        title="势如破竹",
        luck_level="中吉 · 效率飙升",
        advice="开一轮 25 分钟专注番茄钟，卡住许久的难题会迎刃而解。",
        luna_quote="「阻挡人类的麻烦通通交给我的链锯就好，你只管冲到终点！」",
        mood=PetMood.CHEER,
    ),
    TarotFortune(
        card_no="IX · 月影隐者",
        title="独处回响",
        luck_level="小吉 · 宜蓄力",
        advice="暂时关掉多余的噪音，给自己留 10 分钟放空或听首喜欢的歌。",
        luna_quote="「安静一点也没关系……只要桌面角落还有我陪着你，就不算孤单。」",
        mood=PetMood.SIT,
    ),
    TarotFortune(
        card_no="X · 绯红命运轮",
        title="转机将至",
        luck_level="中吉 · 惊喜转折",
        advice="本来觉得平淡的事情可能会迎来有趣转折，不妨顺势接住新鲜变化。",
        luna_quote="「命运的指针咔哒一声转过来了哦，猜猜下一秒会发生什么好事？」",
        mood=PetMood.HAPPY,
    ),
    TarotFortune(
        card_no="XIV · 午夜茶会",
        title="节制安神",
        luck_level="小吉 · 步调稳健",
        advice="别把自己逼得太紧，保持平稳呼吸，按部就班完成眼前一项小目标。",
        luna_quote="「红茶再滚烫也要等它温热了再喝呀……工作也是一样，不准硬撑。」",
        mood=PetMood.HAPPY,
    ),
    TarotFortune(
        card_no="XVII · 寒夜繁星",
        title="心愿回音",
        luck_level="大吉 · 诸事顺遂",
        advice="之前悄悄许下的努力正在发芽，今天适合复盘并收获一点小小成就感。",
        luna_quote="「你看，天上的星星和我的眼睛，现在都在亮晶晶地看着你呢。」",
        mood=PetMood.CHEER,
    ),
    TarotFortune(
        card_no="XVIII · 猩红弦月",
        title="醋意预警",
        luck_level="小吉 · 小心分心",
        advice="容易被弹窗或杂事打断的一天，注意专心，也别冷落身边的月下哦。",
        luna_quote="「哼……今天如果敢只顾着看别的窗口不理我，我就要挂到你窗框上抗议了！」",
        mood=PetMood.POUT,
    ),
    TarotFortune(
        card_no="XIX · 晨曦微光",
        title="暖意破晓",
        luck_level="大吉 · 活力满满",
        advice="状态极佳！适合清理待办、整理桌面，或者来一局红球大冒险放松。",
        luna_quote="「阳光照不到吸血鬼，但我有你就够啦——走吧，今天一起元气出击！」",
        mood=PetMood.HAPPY,
    ),
    TarotFortune(
        card_no="XXI · 永夜世界",
        title="圆满收官",
        luck_level="大吉 · 万象更新",
        advice="圆满收尾的征兆，把挂念着的小事划上句号，今晚早点安心休息。",
        luna_quote="「不管今天过得有多热闹，最后合上书页时，我都会留在你身边哦。」",
        mood=PetMood.SHY,
    ),
)


def draw_fortune(
    daily: bool = True,
    *,
    date_str: Optional[str] = None,
    rng: Optional[random.Random] = None,
) -> TarotFortune:
    """Draw either today's deterministic daily card or a fresh spontaneous fortune card."""
    if daily:
        key_date = date_str or datetime.date.today().isoformat()
        digest = hashlib.sha256(f"lunar-vow-tarot:{key_date}".encode("utf-8")).digest()
        idx = int.from_bytes(digest[:4], "big") % len(FORTUNES)
        return FORTUNES[idx]
    picker = rng or random
    return picker.choice(FORTUNES)
