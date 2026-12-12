"""Requests the code answers itself, before the model: a PC build, a compatibility question, «the most powerful X» and
«how to choose X». The numbers in these replies come from tools; the wording is a template (RU/EN), so a small local
model cannot pick the wrong tool or misquote a price. Everything else goes to the model as before."""
from __future__ import annotations

import re
from typing import Any

PC_BUILD = re.compile(r"(?:собер|собра|сборк|конфигур|подбер|подобра)\w*[^.?!]{0,40}?(?:компьютер|\bпк\b|\bpc\b|системник|системн\w* блок)"
                      r"|(?:игров|рабоч|офисн|мощн)\w*\s+(?:компьютер|\bпк\b)"
                      r"|\bbuild\b[^.?!]{0,30}\b(?:pc|computer)\b|\b(?:gaming|office|workstation)\s+(?:pc|computer)\b", re.I)
PC_COMPAT = re.compile(r"подойд|подход|совмест|встан|заработа|compatib|\bfit\b|\bwork with\b", re.I)
SPEC_BEST = re.compile(r"(?:сам\w{2,3}|наиболее|\bmost\b|\bbest\b)\s+\w+|(?:мощнее|легче|тише|дольше)\s+всего", re.I)
GUIDE = re.compile(r"как\s+выбрат|на\s+что\s+(?:смотреть|обратить)|что\s+важно|что\s+учесть|чем\s+отличает|как\s+подобрать\s+правильн"
                   r"|какой\s+\w+\s+лучше\s+для|how\s+to\s+(?:choose|pick)|what\s+to\s+look\s+for", re.I)


def pc_args(text: str) -> dict[str, Any]:
    t = re.sub(r"(\d)\s(?=\d{3}\b)", r"\1", text.lower())
    args: dict[str, Any] = {}
    m = re.search(r"(?:до|за|бюджет\w*|около|не дороже|under|budget|for)\s*(\d+(?:[.,]\d+)?)\s*(к\b|k\b|тыс|т\.р)?", t)
    if m:
        v = float(m.group(1).replace(",", ".")) * (1000 if m.group(2) else 1)
        if v >= 1000:
            args["budget"] = v
    if re.search(r"монтаж|3d|рендер|программир|разработ|видеомонтаж|стрим|editing|render|workstation|\bwork\b", t):
        args["purpose"] = "work"
    elif re.search(r"офис|учёб|учеб|документ|бухгалт|office|study|school", t):
        args["purpose"] = "office"
    elif re.search(r"игр|gaming|game", t):
        args["purpose"] = "games"
    else:
        args["purpose"] = "universal"
    m = re.search(r"(\d{2,3})\s*(?:гб|gb)\s*(?:оперативн|памят|озу|ram)", t)
    if m:
        args["ram_gb"] = int(m.group(1))
    if re.search(r"wi-?fi|вай-?фай", t):
        args["wifi"] = True
    for word, brand in (("ryzen", "amd"), ("amd", "amd"), ("intel", "intel"), ("geforce", "nvidia"), ("nvidia", "nvidia"),
                        ("rtx", "nvidia"), ("radeon", "radeon")):
        if re.search(rf"\b{word}\b", t):
            args["prefer"] = brand
            break
    return args


def _rub(v: Any) -> str:
    return f"{float(v):,.0f}".replace(",", "\u00a0") + "\u00a0₽"


def _cpu_gpu(b: dict[str, Any]) -> tuple[str, str | None]:
    cpu = next(p["name"] for p in b["parts"] if p["kind"] == "cpu")
    gpu = next((p["name"] for p in b["parts"] if p["kind"] == "gpu"), None)
    clean = lambda s: re.sub(r"^(Процессор|Видеокарта)\s+|\s*\(демо\)$", "", s)   # noqa: E731
    return clean(cpu), clean(gpu) if gpu else None


def pc_reply(r: dict[str, Any], lang: str = "ru") -> str:
    en = lang == "en"
    if not r.get("ok_build"):
        if r.get("cheapest"):
            c = r["cheapest"]
            return (f"A compatible build does not fit this budget: the most affordable one is <b>{_rub(c['total'])}</b> "
                    f"({_rub(r['over_budget_by'])} over), shown below." if en else
                    f"В этот бюджет совместимая сборка не помещается: самая доступная — <b>{_rub(c['total'])}</b> "
                    f"(дороже на {_rub(r['over_budget_by'])}), она ниже.")
        return ("The connected shops do not have the parts for a compatible PC." if en else str(r.get("note")))
    b = r["best"]
    cpu, gpu = _cpu_gpu(b)
    n = len(b["checks"])
    warns = [c for c in b["checks"] if c["status"] == "warn"]
    core = f"{cpu} + {gpu}" if gpu else f"{cpu} ({'integrated graphics' if en else 'встроенная графика'})"
    if en:
        task = {"games": "gaming", "work": "work (editing, 3D, coding)", "office": "office and study", "universal": "gaming and work"}
        text = (f"Best build for {task.get(r['purpose'], r['purpose'])}: <b>{core}</b>, total <b>{_rub(b['total'])}</b> at “{b['shop_name']}”"
                + (f", {_rub(r['budget_left'])} left of the budget" if r.get("budget") else "") + ". "
                f"All {n} compatibility checks passed — socket, memory, case, power supply, cooling; the numbers are in the card.")
    else:
        text = (f"Лучшая сборка для задачи «{r['purpose_name']}»: <b>{core}</b>, итого <b>{_rub(b['total'])}</b> в магазине «{b['shop_name']}»"
                + (f", от бюджета остаётся {_rub(r['budget_left'])}" if r.get("budget") else "") + ". "
                f"Совместимость проверена по {n} пунктам — сокет, память, корпус, блок питания, охлаждение; цифры в карточке.")
    if warns:
        text += (" Note: " if en else " Оговорка: ") + warns[0]["detail"] + "."
    for note in b.get("notes") or []:
        text += " " + note[0].upper() + note[1:] + "."
    if r.get("cheaper"):
        text += (f" Cheaper by {_rub(r['cheaper']['saves'])} — the alternative below." if en else
                 f" Есть вариант дешевле на {_rub(r['cheaper']['saves'])} — ниже.")
    return text + (" Add the whole build to the cart with the button." if en else " Всю сборку можно положить в корзину кнопкой.")


def check_reply(r: dict[str, Any], lang: str = "ru") -> str:
    en = lang == "en"
    if not r.get("found"):
        return "These parts are not in the connected shops' catalogs." if en else "Этих комплектующих нет в каталогах подключённых магазинов."
    names = ", ".join(re.sub(r"\s*\(демо\)$", "", p["name"]) for p in r["parts"])
    fails = [c for c in r["checks"] if c["status"] == "fail"]
    if not r["checks"]:
        return (f"Found: {names}. To check compatibility, name at least two related parts (e.g. a CPU and a motherboard)." if en else
                f"Нашёл: {names}. Для проверки назовите хотя бы две связанные детали, например процессор и плату.")
    if fails:
        why = "; ".join(f"{c['check'].lower()}: {c['detail']}" for c in fails)
        return (f"<b>Not compatible</b> ({names}): {why}." if en else f"<b>Несовместимо</b> ({names}): {why}.")
    text = (f"<b>Compatible</b>: {names} — {len(r['checks'])} checks passed." if en else
            f"<b>Совместимо</b>: {names} — пройдено проверок: {len(r['checks'])}.")
    if r.get("missing"):
        text += (" Still needed for a complete PC: " if en else " Для готового компьютера ещё нужно: ") + ", ".join(r["missing"]).lower() + "."
    return text


def rank_reply(r: dict[str, Any], lang: str = "ru") -> str:
    en = lang == "en"
    b = r.get("best")
    if not b:
        return ("The shops' data has no values for this characteristic." if en else
                "В данных магазинов нет значений этой характеристики для таких товаров.")
    better = ("more is better" if en else "больше — лучше") if r["better"] == "more" else ("less is better" if en else "меньше — лучше")
    text = (f"By «{b['param']}» ({better}) the best is <b>{b['name']}</b> in {b['shop_name']}: <b>{b['value']}</b>, {_rub(b['price'])}." if en else
            f"По параметру «{b['param']}» ({better}) лучший — <b>{b['name']}</b> в магазине «{b['shop_name']}»: <b>{b['value']}</b>, {_rub(b['price'])}.")
    if len(r["ranking"]) > 1:
        n2 = r["ranking"][1]
        text += (f" Next: {n2['name']} — {n2['value']}, {_rub(n2['price'])}." if en else f" Следом: {n2['name']} — {n2['value']}, {_rub(n2['price'])}.")
    return text + (" The full ranking is below." if en else " Весь рейтинг ниже.")


def guide_reply(g: dict[str, Any], found_offers: int, lang: str = "ru") -> str:
    if lang == "en":   # the guide card itself is translated by the page; the reply stays short
        text = f"<b>{g['title']}</b> — the key points are in the card below."
        return text + (" Matching products from the connected shops are below too." if found_offers else "")
    pts = "".join(f"<li>{p}</li>" for p in g["points"][:4])
    text = f"<b>{g['title']}</b>:<ul>{pts}</ul>"
    if g["topic"] == "компьютер":
        return text + "Напишите задачу и бюджет, например «собери игровой ПК до 100 000 ₽», — подберу совместимую сборку."
    return text + ("Ниже подходящие товары из подключённых магазинов; могу сравнить их по этим характеристикам." if found_offers
                   else "Скажите бюджет — подберу варианты в магазинах.")
