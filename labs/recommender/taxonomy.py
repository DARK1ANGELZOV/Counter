"""What the module knows about goods in general: product types, interests, «goes together» links, lifetimes.

These are editorial rules written by hand for the demo catalog, NOT statistics learned from buyers. Every rule carries
the text shown to the buyer. Facts about a concrete product (price, stock, specs) never come from here.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field


@dataclass(frozen=True)
class Kind:
    title: str
    rx: str
    group: str                      # at most one recommendation per group
    life_days: int | None = None    # typical replacement period; None = never offered again
    consumable: bool = False        # bought again and again
    no_score: tuple[str, ...] = ()  # parameters where «more/less is better» makes no sense for this type


# Order matters: the first match wins («Кулер для процессора» before «Процессор», «шланг … триммер»).
KINDS: dict[str, Kind] = {
    "cool": Kind("кулер для процессора", r"кулер", "pc-cool"),
    "mb": Kind("материнская плата", r"материнск", "pc-mb"),
    "ram": Kind("оперативная память", r"оперативн\w* памят", "pc-ram"),
    "gpu": Kind("видеокарта", r"видеокарт", "pc-gpu", 4 * 365),
    "psu": Kind("блок питания", r"блок\w* питания", "pc-psu", no_score=("мощность",)),
    "case": Kind("корпус", r"^корпус", "pc-case"),
    "ssd": Kind("накопитель SSD", r"\bssd\b|накопител", "pc-ssd"),
    "cpu": Kind("процессор", r"^процессор", "pc-cpu"),
    "drill_bit": Kind("бур SDS-plus", r"\bбур(ы|ов)?\b", "bits", consumable=True),
    "gloves": Kind("рабочие перчатки", r"перчатк", "gloves", consumable=True),
    "cement": Kind("цементная смесь", r"смесь|цемент", "cement", consumable=True, no_score=("вес",)),
    "rotary_hammer": Kind("перфоратор", r"перфоратор", "rotary_hammer", 7 * 365, no_score=("напряжение",)),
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
    "kettle": Kind("электрический чайник", r"чайник", "kettle", 4 * 365, no_score=("мощность",)),
    "router": Kind("Wi-Fi роутер", r"ро[уа]тер", "router", 5 * 365),
    "shoes_trail": Kind("трейловые кроссовки", r"кроссовк\w* .*трейл|трейлов\w* кроссовк", "shoes", 365),
    "shoes_run": Kind("беговые кроссовки", r"кроссовк", "shoes", 365),
    "bike": Kind("велосипед", r"велосипед", "bike", 7 * 365),
    "dumbbells": Kind("гантели", r"гантел", "dumbbells", no_score=("вес",)),
    "yoga_mat": Kind("коврик для йоги", r"коврик", "yoga_mat", 3 * 365),
}
PC_KINDS = ("cpu", "mb", "ram", "gpu", "case", "psu", "cool", "ssd")   # the order in which missing parts are chosen


@dataclass(frozen=True)
class Want:
    """A characteristic that matters for an interest: a regex on the parameter value or «more/less is better»."""
    param: str
    why: str
    value: str | None = None
    prefer: int = 0


@dataclass(frozen=True)
class Interest:
    title: str
    rx: str
    kinds: dict[str, float]
    wants: dict[str, tuple[Want, ...]] = field(default_factory=dict)


_ANC = Want("Шумоподавление", "глушит шум в дороге", value=r"актив")
_IPX = Want("Защита", "не боится пота и дождя", value=r"ipx?\d")

INTERESTS: dict[str, Interest] = {
    "trail": Interest("бег по пересечённой местности", r"трейл|бег\w* (по|в) (лес|гор|парк)", {"shoes_trail": 1.0, "hp_sport": .7},
                      {"hp_sport": (_IPX,)}),
    "run": Interest("бег", r"\bбег(а\w*|у|ом|овы\w*)?\b|пробежк|марафон", {"shoes_run": 1.0, "hp_sport": .8, "shoes_trail": .4}, {"hp_sport": (_IPX,)}),
    "yoga": Interest("йога и растяжка", r"йог|растяжк|пилатес", {"yoga_mat": 1.0, "hp_tws": .3}),
    "fitness": Interest("домашние тренировки", r"фитнес|трениров|спортзал|силов", {"dumbbells": 1.0, "yoga_mat": .8, "hp_sport": .6},
                        {"hp_sport": (_IPX,)}),
    "cycling": Interest("велопрогулки", r"вело", {"bike": 1.0, "powerbank": .4}),
    "travel": Interest("поездки и перелёты", r"путешеств|поездк|перел[её]т|командировк|самол[её]т",
                       {"powerbank": 1.0, "hp_tws": .8, "hp_full": .7},
                       {"hp_tws": (_ANC,), "hp_full": (_ANC, Want("Время работы", "хватает на долгую дорогу", prefer=1)),
                        "powerbank": (Want("Ёмкость", "больше зарядов телефона", prefer=1),)}),
    "outdoor": Interest("походы и отдых на природе", r"поход|кемпинг|пикник|природ|палатк",
                        {"powerbank": 1.0, "speaker": .7, "shoes_trail": .5},
                        {"powerbank": (Want("Ёмкость", "дольше без розетки", prefer=1),),
                         "speaker": (Want("Вес", "легче нести", prefer=-1),)}),
    "music": Interest("музыка", r"музык|меломан|подкаст", {"hp_full": 1.0, "speaker": .8, "hp_tws": .6},
                      {"hp_full": (Want("Время работы", "дольше без подзарядки", prefer=1),)}),
    "repair": Interest("ремонт", r"ремонт|\bстро(йк|ит)|^(?!.*музыкальн).*инструмент|отделк", {"rotary_hammer": 1.0, "drill": .8, "grinder": .7, "gloves": .4,
                                                                      "drill_bit": .5, "cement": .3},
                       {"rotary_hammer": (Want("Энергия удара", "быстрее сверлит бетон", prefer=1),)}),
    "garden": Interest("дача и сад", r"\bдач|\bсад(ом|ов|ы|у|а|е)?\b|огород|газон", {"trimmer": 1.0, "mower": .8, "hose": .8, "shovel": .6, "gloves": .5}),
    "cleaning": Interest("чистота дома", r"уборк|чистот|пыл[ьи]", {"vacuum": 1.0, "robot_vac": .95}),
    "tea": Interest("чай и кофе", r"\bча[йяе]\b|кофе|кухн", {"kettle": 1.0}),
    "gaming": Interest("компьютерные игры", r"\bигр(ы|ах|аю|ать|ов\w*)\b|гейм|steam|киберспорт", {"gpu": 1.0, "ram": .6, "ssd": .6, "hp_full": .3}),
    "work_pc": Interest("монтаж и 3D", r"монтаж видео|видеомонтаж|3d|рендер", {"ram": 1.0, "ssd": .9, "gpu": .7}),
    "network": Interest("работа из дома", r"удал[её]н|из дома|интернет|wi-?fi", {"router": 1.0, "hp_full": .5}, {"hp_full": (_ANC,)}),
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


def kind_of(text: str) -> str | None:
    t = (text or "").lower()
    return next((k for k, v in KINDS.items() if re.search(v.rx, t)), None)
