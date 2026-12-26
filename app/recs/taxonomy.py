"""What the recommender knows about goods in general: product types, wide interests, «goes together» links, lifetimes.

These are editorial rules written by hand, NOT statistics. Links between PC parts, audio and other types present in the open
purchase dataset are learned (model.json → trans); the hand-written ones only cover the types the dataset does not have.
"""
from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class Kind:
    title: str
    rx: str
    group: str                      # at most one recommendation per group
    life_days: int | None = None    # typical replacement period; None = never offered again
    consumable: bool = False        # bought again and again


# Order matters: the first match wins («Кулер для процессора» before «Процессор», «шланг … триммер»).
KINDS: dict[str, Kind] = {
    "cool": Kind("кулер для процессора", r"кулер", "pc-cool"),
    "mb": Kind("материнская плата", r"материнск", "pc-mb"),
    "ram": Kind("оперативная память", r"оперативн\w* памят", "pc-ram"),
    "gpu": Kind("видеокарта", r"видеокарт", "pc-gpu", 4 * 365),
    "psu": Kind("блок питания", r"блок\w* питания", "pc-psu"),
    "case": Kind("корпус", r"^корпус", "pc-case"),
    "ssd": Kind("накопитель SSD", r"\bssd\b|накопител", "pc-ssd"),
    "cpu": Kind("процессор", r"^процессор", "pc-cpu"),
    "drill_bit": Kind("бур SDS-plus", r"\bбур(ы|ов)?\b", "bits", consumable=True),
    "gloves": Kind("рабочие перчатки", r"перчатк", "gloves", consumable=True),
    "cement": Kind("цементная смесь", r"смесь|цемент", "cement", consumable=True),
    "rotary_hammer": Kind("перфоратор", r"перфоратор", "rotary_hammer", 7 * 365),
    "drill": Kind("дрель-шуруповёрт", r"дрел|шуруп[оеё]в[её]рт", "drill", 5 * 365),
    "grinder": Kind("болгарка (УШМ)", r"болгарк|\bушм\b", "grinder", 7 * 365),
    "mower": Kind("газонокосилка", r"газонокосилк", "mower", 7 * 365),
    "trimmer": Kind("триммер", r"трим+ер", "mower", 5 * 365),
    "hose": Kind("поливочный шланг", r"шланг", "hose", 4 * 365),
    "shovel": Kind("лопата", r"лопат", "shovel", 5 * 365),
    "hp_sport": Kind("спортивные наушники", r"наушник\w* .*спорт|спортивн\w* наушник", "headphones", 2 * 365),
    "hp_tws": Kind("наушники-вкладыши (TWS)", r"наушник\w* .*tws|\btws\b|вкладыш", "headphones", 2 * 365),
    "hp_full": Kind("беспроводные наушники", r"наушник", "headphones", 3 * 365),
    "speaker": Kind("портативная колонка", r"колонк", "speaker", 4 * 365),
    "powerbank": Kind("внешний аккумулятор", r"внешн\w* аккумулятор|повербанк|power ?bank", "powerbank", 3 * 365),
    "robot_vac": Kind("робот-пылесос", r"робот-?\s?пылесос", "vacuum", 4 * 365),
    "vacuum": Kind("беспроводной пылесос", r"пылесос", "vacuum", 5 * 365),
    "kettle": Kind("электрический чайник", r"чайник", "kettle", 4 * 365),
    "router": Kind("Wi-Fi роутер", r"ро[уа]тер", "router", 5 * 365),
    "shoes_trail": Kind("трейловые кроссовки", r"кроссовк\w* .*трейл|трейлов\w* кроссовк", "shoes", 365),
    "shoes_run": Kind("беговые кроссовки", r"кроссовк", "shoes", 365),
    "bike": Kind("велосипед", r"велосипед", "bike", 7 * 365),
    "dumbbells": Kind("гантели", r"гантел", "dumbbells"),
    "yoga_mat": Kind("коврик для йоги", r"коврик", "yoga_mat", 3 * 365),
}
PC_KINDS = ("cpu", "mb", "ram", "gpu", "case", "psu", "cool", "ssd")   # the order in which missing parts are chosen


# wide wishes in a search query → product types with weights («для дачи», «для бега»)
INTERESTS: dict[str, dict[str, float]] = {
    r"трейл|бег\w* (по|в) (лес|гор|парк)": {"shoes_trail": 1.0, "hp_sport": .7},
    r"\bбег(а\w*|у|ом|овы\w*)?\b|пробежк|марафон": {"shoes_run": 1.0, "hp_sport": .7},
    r"йог|растяжк|пилатес": {"yoga_mat": 1.0},
    r"фитнес|трениров|спортзал": {"dumbbells": 1.0, "yoga_mat": .8},
    r"путешеств|поездк|перел[её]т|командировк|поход|кемпинг": {"powerbank": 1.0, "hp_tws": .6},
    r"\bремонт": {"rotary_hammer": 1.0, "drill": .8, "grinder": .6},
    r"\bдач|\bсад(ом|ов|ы|у|а|е)?\b|огород|газон": {"trimmer": 1.0, "mower": .8, "hose": .8, "shovel": .6},
    r"уборк": {"vacuum": 1.0, "robot_vac": .9},
    r"\bигров\w+ (пк|компьютер)|собрать (пк|компьютер)|собери .*(пк|компьютер)": {"gpu": 1.0, "cpu": .9, "mb": .8, "ram": .7, "ssd": .7},
}

# bought A → B is useful: (A, B, weight, reason)
COMPLEMENTS: list[tuple[str, str, float, str]] = [
    ("rotary_hammer", "drill_bit", .9, "для работы перфоратору нужны буры SDS-plus"),
    ("rotary_hammer", "gloves", .5, "защита рук при работе с перфоратором"),
    ("grinder", "gloves", .7, "защита рук при работе с болгаркой"),
    ("trimmer", "gloves", .5, "защита рук при покосе"),
    ("mower", "hose", .5, "полив газона после покоса"),
    ("trimmer", "hose", .5, "полив участка"),
    ("shovel", "gloves", .6, "защита рук при земляных работах"),
    ("shoes_run", "hp_sport", .6, "наушники для пробежек"),
    ("shoes_trail", "hp_sport", .6, "наушники для пробежек"),
    ("dumbbells", "yoga_mat", .6, "коврик для упражнений на полу"),
    ("yoga_mat", "dumbbells", .4, "следующий шаг для домашних тренировок"),
    ("hp_tws", "powerbank", .3, "подзарядить кейс и телефон в дороге"),
]

# B makes sense only together with an owned A
REQUIRES: dict[str, tuple[str, str]] = {"drill_bit": ("rotary_hammer", "бур SDS-plus подходит только к перфоратору, а его нет в покупках")}


def kinds_in(query: str) -> dict[str, float]:
    """Every product type a search query asks for: named directly (1.0) or through a wide wish."""
    q = (query or "").lower()
    out: dict[str, float] = {}
    for k, v in KINDS.items():
        if re.search(v.rx.replace("^", ""), q) and not (k in ("hp_full", "vacuum", "shoes_run") and any(KINDS[x].group == v.group for x in out)):
            out[k] = 1.0
    for rx, kinds in INTERESTS.items():
        if not out and re.search(rx, q):
            out.update(kinds)
    return out


def _match(t: str) -> str | None:
    return next((k for k, v in KINDS.items() if re.search(v.rx, t)), None)


def kind_of(text: str) -> str | None:
    """«Чехол для наушников» is not headphones: what the thing is stands before «для», the rest only makes it more precise."""
    t = (text or "").lower()
    head = _match(re.split(r"\s(?:для|к|под)\s", t, maxsplit=1)[0])
    whole = _match(t)
    return whole if head and whole and KINDS[whole].group == KINDS[head].group else head
