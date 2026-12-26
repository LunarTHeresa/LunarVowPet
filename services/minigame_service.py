"""Lightweight desktop mini-games: Rock-Paper-Scissors & Quick Q&A with satiety/mood synergy."""

from __future__ import annotations

import random
from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence, Tuple

from core.models import PetMood

RPS_CHOICES: Tuple[str, ...] = ("rock", "scissors", "paper")
RPS_LABELS: Dict[str, str] = {
    "rock": "✊ 石头",
    "scissors": "✌️ 剪刀",
    "paper": "🖐 布",
}
_RPS_BEATS: Dict[str, str] = {
    "rock": "scissors",
    "scissors": "paper",
    "paper": "rock",
}


@dataclass(frozen=True)
class RpsRoundResult:
    """Single Rock-Paper-Scissors showdown outcome."""

    player: str
    luna: str
    outcome: str        # "win" | "lose" | "draw" (from player perspective)
    mood: PetMood
    reply: str
    xp_delta: int
    mood_delta: int
    satiety_delta: int


_RPS_PLAYER_WIN_LINES: Tuple[str, ...] = (
    "唔…这次居然让人类猜中了！才不算输呢，下一局我一定会扳回来的！",
    "可恶…刚才明明就想出另一个的！不许笑得这么得意啦，人类！",
    "哼、人类欺负吸血鬼…罚你一会儿多摸摸我的头哄哄我！",
)
_RPS_LUNA_WIN_LINES: Tuple[str, ...] = (
    "哼哼，是我赢啦~ 果然我最了解人类的心思了，快夸我聪明！",
    "大获全胜！作为胜利者的奖励，今天不许冷落月下哦~",
    "嘻嘻，连手心的小动作都瞒不过我呢，乖乖认输吧人类！",
)
_RPS_DRAW_LINES: Tuple[str, ...] = (
    "哇…竟然撞在一起了！这就是人类和我的心有灵犀吗？",
    "一样的耶~ 再来一局嘛，人类肯定也刚想出这个吧！",
)


def play_rps(player_choice: str, satiety: int = 80, rng: Optional[random.Random] = None) -> RpsRoundResult:
    """Resolve one Rock-Paper-Scissors round and generate Luna's reaction & care deltas."""
    choice = player_choice if player_choice in RPS_LABELS else "rock"
    gen = rng or random
    luna = gen.choice(RPS_CHOICES)

    if choice == luna:
        outcome = "draw"
        mood = PetMood.SHY
        reply = gen.choice(_RPS_DRAW_LINES)
        xp_delta, mood_delta, satiety_delta = 5, 4, -1
    elif _RPS_BEATS[choice] == luna:
        outcome = "win"
        mood = PetMood.POUT
        reply = gen.choice(_RPS_PLAYER_WIN_LINES)
        xp_delta, mood_delta, satiety_delta = 6, 4, -2
    else:
        outcome = "lose"
        mood = PetMood.CHEER
        reply = gen.choice(_RPS_LUNA_WIN_LINES)
        xp_delta, mood_delta, satiety_delta = 4, 6, -2

    if satiety <= 22:
        reply += "（不过肚子有点咕噜响啦，玩完记得投喂我哦~）"

    return RpsRoundResult(
        player=choice,
        luna=luna,
        outcome=outcome,
        mood=mood,
        reply=reply,
        xp_delta=xp_delta,
        mood_delta=mood_delta,
        satiety_delta=satiety_delta,
    )


@dataclass(frozen=True)
class QuizQuestion:
    """Multiple-choice trivia card for Quick Q&A."""

    qid: str
    question: str
    options: Tuple[str, str, str]
    answer_index: int
    right_reply: str
    wrong_reply: str


@dataclass(frozen=True)
class QuizAnswerResult:
    """Evaluation outcome after player selects an option."""

    correct: bool
    mood: PetMood
    reply: str
    xp_delta: int
    mood_delta: int
    satiety_delta: int


QUIZ_BANK: Tuple[QuizQuestion, ...] = (
    QuizQuestion(
        qid="q_title",
        question="月下在桌面上最完整的装甲全称是哪一个呀？",
        options=("月下誓约 · 予爱以心", "月下初拥 · 绯红咏叹", "血月骑士 · 银发恋歌"),
        answer_index=0,
        right_reply="答对啦~ 只要能一直呆在人类身边，名字的意义就完整了。",
        wrong_reply="不对哦！是「月下誓约 · 予爱以心」才对，惩罚你多看我两眼~",
    ),
    QuizQuestion(
        qid="q_weapon",
        question="当人类在专注模式偷偷摸鱼时，月下最常“不小心”掏出来的是？",
        options=("绯红电锯", "魔法扫帚", "大葱法杖"),
        answer_index=0,
        right_reply="嗡嗡作响的链锯已经擦亮喽~ 所以下次不许分心哦！",
        wrong_reply="笨蛋人类，当然是我的绯红电锯呀，可别想蒙混过关~",
    ),
    QuizQuestion(
        qid="q_call",
        question="月下平时最习惯怎样亲昵地称呼你呢？",
        options=("指挥官", "人类", "舰长先生"),
        answer_index=1,
        right_reply="嗯嗯，从最初开始就只属于我们之间的「人类」称呼~",
        wrong_reply="唔…那不是别人的称呼嘛，月下一直叫你「人类」的！",
    ),
    QuizQuestion(
        qid="q_drink",
        question="下面哪种特调饮品能让吸血鬼少女喝完心里暖呼呼、干劲满满？",
        options=("冰美式黑咖啡", "鲜榨绯红番茄汁", "加辣碳酸汽水"),
        answer_index=1,
        right_reply="好想喝一口冰凉甘甜的番茄汁…人类要记住投喂我呀~",
        wrong_reply="才不要苦苦的咖啡呢！月下的最爱明明是番茄汁呀！",
    ),
    QuizQuestion(
        qid="q_plush",
        question="配饰「吼姆玩偶」抱在月下怀里时，是哪只金黄色的可爱小吉祥物？",
        options=("吼姆 (HOMU)", "皮卡丘", "史莱姆王"),
        answer_index=0,
        right_reply="软乎乎的吼姆超好抱，不过人类要是吃醋的话我也可以换抱你哦~",
        wrong_reply="连金黄长耳朵的吼姆都认不出来嘛，呆头鹅人类！",
    ),
    QuizQuestion(
        qid="q_eyes",
        question="月下的发色与瞳色分别是怎样的搭配呢？",
        options=("乌黑长发 · 翠绿瞳", "银白双马尾 · 深红眼眸", "金黄短发 · 湛蓝瞳"),
        answer_index=1,
        right_reply="答对啦！只倒映着人类身影的绯红双眸，好好看进心里吧~",
        wrong_reply="唔，你真的有仔细盯着月下看吗…人家是银发红眸啦！",
    ),
    QuizQuestion(
        qid="q_pat",
        question="想让月下开心闭眼并冒出爱心粒子，直接在桌面怎么互动最快？",
        options=("连续猛击屏幕五下", "在头部区域轻轻左右抚摸", "把音量调成零"),
        answer_index=1,
        right_reply="最喜欢人类掌心停在头顶的温度了，再多摸几下也可以哦~",
        wrong_reply="轻摸头顶才会撒娇开心呀，乱戳可是会唤醒血月狂宴的！",
    ),
    QuizQuestion(
        qid="q_hotkey_lock",
        question="打游戏怕误触到桌宠，按下哪组快捷键可以一键锁定/解锁鼠标穿透？",
        options=("Ctrl + Alt + G", "Alt + F4", "Shift + Tab"),
        answer_index=0,
        right_reply="记住啦！Ctrl+Alt+G 藏起来不添乱，Ctrl+Alt+L 显隐开关~",
        wrong_reply="小心别按成 Alt+F4 了啦！是 Ctrl+Alt+G 才对哦~",
    ),
    QuizQuestion(
        qid="q_birthday",
        question="哪一天是官方设定里月下格外珍视的诞生纪念日呀？",
        options=("3 月 28 日", "7 月 15 日", "9 月 9 日"),
        answer_index=0,
        right_reply="连 3 月 28 日都记在心上呀…人类真是太让我开心了！",
        wrong_reply="记好小本本哦，是 3 月 28 日呀~ 明年可不许忘啦。",
    ),
    QuizQuestion(
        qid="q_scale",
        question="想要快速把桌面上的月下调大或缩小，除了设置滑条还可以直接？",
        options=("对着月下滚动鼠标滚轮", "重启三次电脑", "狂按空格键"),
        answer_index=0,
        right_reply="对呀，滚轮轻轻一滚就能在 50% 到 200% 之间自由变身！",
        wrong_reply="只要鼠标悬停在月下身上滚滚轮就好啦，超级方便的！",
    ),
    QuizQuestion(
        qid="q_poke4",
        question="如果连续调皮地戳月下 4 次，最终会触发什么华丽状态？",
        options=("安静去睡大觉", "血月狂宴 Overdrive", "变成小蝴蝶飞走"),
        answer_index=1,
        right_reply="嘻嘻，还敢不敢再戳第四下了？猩红闪电可不会认生哦~",
        wrong_reply="第 1 开心、第 2 害羞、第 3 鼓嘴、第 4 下可就是血月狂宴啦！",
    ),
    QuizQuestion(
        qid="q_rain",
        question="当桌面切换到「下雨天」模式时，月下会拿出什么贴心小道具？",
        options=("撑起一把绯红哥特小伞", "掏出一口大黑锅", "披上一张报纸"),
        answer_index=0,
        right_reply="虽然我才不怕雨滴呢，但撑着小伞陪人类一起看雨很有氛围吧~",
        wrong_reply="当然是精致的绯红小伞啦，人家才不会拿奇怪的东西挡雨！",
    ),
    QuizQuestion(
        qid="q_night",
        question="到了凌晨 0 点到 5 点还熬夜不睡时，月下会变成什么状态？",
        options=("精神百倍拆主机", "微倦依偎并轻声催睡", "自动消失不见"),
        answer_index=1,
        right_reply="熬太晚对眼睛和身体都不好，听到我催睡就要乖乖去休息哦~",
        wrong_reply="才不会丢下人类呢！我会犯困摇摇晃晃地陪着、顺便催你早点睡~",
    ),
    QuizQuestion(
        qid="q_desert",
        question="在投喂甜点菜单里，哪一道点心是蓬松奶油加上绯红草莓的？",
        options=("草莓蛋糕", "芥末拌饭", "烤苦瓜"),
        answer_index=0,
        right_reply="奶油和草莓甜甜地融在嘴里…最喜欢人类投喂的草莓蛋糕啦~",
        wrong_reply="唔，那些黑暗料理还是别端上桌吧，草莓蛋糕才最美味！",
    ),
    QuizQuestion(
        qid="q_perch",
        question="把月下拖拽到任意软件窗口的标题栏边缘松手，她会做什么？",
        options=("坐上标题栏栖息跟随", "把窗口关掉", "卡进任务栏里面"),
        answer_index=0,
        right_reply="哼哼，乖乖坐在窗口上晃着小腿看你做事，是不是超级萌？",
        wrong_reply="是稳稳坐上窗口标题栏并陪着窗口移动哦，随时都能试试看！",
    ),
    QuizQuestion(
        qid="q_honkai",
        question="「予爱以心」这套月下誓约装甲出自米哈游的哪部作品？",
        options=("《崩坏3》", "《未定事件簿》", "《绝区零》"),
        answer_index=0,
        right_reply="答对啦~ 在《崩坏3》的故事里与你重逢，真的是奇迹呢。",
        wrong_reply="怎么能连家园都记错呀，是《崩坏3》才对哦！",
    ),
    QuizQuestion(
        qid="q_focus",
        question="「誓约专注」番茄钟最常推荐的单轮黄金专注时长是多久？",
        options=("25 分钟", "180 分钟不休息", "30 秒"),
        answer_index=0,
        right_reply="专注 25 分钟再稍微喘口气，人类和我的配合一定超有节奏！",
        wrong_reply="通常选 25 分钟最合适啦，累了月下也会记得叫你喝水歇歇~",
    ),
    QuizQuestion(
        qid="q_throw",
        question="在桌面上按住月下快速甩出去并松手，会发生什么物理效果？",
        options=("在桌面边界反弹并旋转飞起", "原地卡死不动", "立刻黑屏关机"),
        answer_index=0,
        right_reply="呜哇——虽然飞起来晕乎乎的，但你可要记得稳稳接住我呀！",
        wrong_reply="只要开启物理抛掷，我就会咻地飞起来弹跳哦，不过别太用力啦~",
    ),
    QuizQuestion(
        qid="q_tea",
        question="在甜品台里和马卡龙一样深受少女喜欢的暖胃热饮是？",
        options=("绯红红茶", "加冰醋汁", "浓缩酱油"),
        answer_index=0,
        right_reply="捧着热乎乎的绯红玫瑰红茶，连指尖都暖和起来了呢~",
        wrong_reply="这种古怪饮料请务必远离开水壶！当然是香香的绯红红茶呀~",
    ),
    QuizQuestion(
        qid="q_promise",
        question="如果人类答应早睡却一直没关电脑，月下心里其实最希望你怎么做？",
        options=("早点躺好休息，明天继续相见", "再刷两小时短视频", "干脆通宵不闭眼"),
        answer_index=0,
        right_reply="好孩子~ 快去盖好被子，明天早上醒来我还会第一时间出现在这里的。",
        wrong_reply="才不准这么熬夜糟蹋自己呢！听话去睡觉才是正解~",
    ),
    QuizQuestion(
        qid="q_vram",
        question="默认离线模式下，月下桌面伴侣运行需要占用多少显卡显存 (VRAM)？",
        options=("0 MB 显存", "至少 8 GB 显存", "24 GB 双卡交火"),
        answer_index=0,
        right_reply="零显存占用又丝滑省电！就算轻薄本一边打游戏也不会拖后腿~",
        wrong_reply="完全不用担心啦，纯原生绘制默认 0 MB 显存占用，轻巧得很！",
    ),
    QuizQuestion(
        qid="q_laser",
        question="开启「激光笔逗月下」后，用什么按键可以随时收起光点结束追逐？",
        options=("Esc 键（或再点一次开关）", "连续重启路由器", "拔掉显示器电源"),
        answer_index=0,
        right_reply="不过刚跑得这么开心…确定不先多溜我两圈再收起光点嘛？",
        wrong_reply="只要按下 Esc 键或点一下「激光笔逗月下」按钮就收好啦！",
    ),
)


def pick_quiz_question(exclude_ids: Sequence[str] = (), rng: Optional[random.Random] = None) -> QuizQuestion:
    """Pick a random quiz question avoiding recently asked IDs when possible."""
    gen = rng or random
    excluded = set(exclude_ids)
    pool: List[QuizQuestion] = [q for q in QUIZ_BANK if q.qid not in excluded]
    if not pool:
        pool = list(QUIZ_BANK)
    return gen.choice(pool)


def evaluate_quiz_answer(q: QuizQuestion, chosen_idx: int, satiety: int = 80) -> QuizAnswerResult:
    """Grade chosen option (0..2) and return mood reaction + BondState deltas."""
    correct = int(chosen_idx) == int(q.answer_index)
    if correct:
        reply = q.right_reply
        mood = PetMood.CHEER
        xp_delta, mood_delta, satiety_delta = 8, 6, -1
    else:
        reply = q.wrong_reply
        mood = PetMood.POUT
        xp_delta, mood_delta, satiety_delta = 3, -2, -1

    if satiety <= 22:
        reply += "（月下有点饿啦，答完这题要给点小蛋糕补充能量哦~）"

    return QuizAnswerResult(
        correct=correct,
        mood=mood,
        reply=reply,
        xp_delta=xp_delta,
        mood_delta=mood_delta,
        satiety_delta=satiety_delta,
    )
