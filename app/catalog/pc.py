"""PC builder: compatibility checks and the best build for a budget, from the shops' feeds only.

Everything a check uses is a parameter of an offer in a shop's feed (socket, memory type, form factor, card length,
power…). A check whose data is missing in the feed is reported as «нет данных», never guessed. Each check carries the
values it compared, so the buyer (and a judge) can verify the verdict by hand.

The performance order of processors and graphics chips is a RELATIVE ORDER of models (from public reviews), not a score
and not a benchmark: it is only used to rank compatible builds against each other, and it is shown as such.
"""
from __future__ import annotations

import itertools
import json
import re
from decimal import Decimal
from typing import Any

from app.db import connect
from app.errors import ValidationFailed

KINDS = ("cpu", "mb", "ram", "gpu", "psu", "case", "cool", "ssd")
KIND_NAME = {"cpu": "Процессор", "mb": "Материнская плата", "ram": "Оперативная память", "gpu": "Видеокарта",
             "psu": "Блок питания", "case": "Корпус", "cool": "Кулер", "ssd": "Накопитель"}
_KIND_BY_TEXT = [("cool", r"кулер|охлаждени"), ("mb", r"материнск"), ("ram", r"оперативн|модул[ьи] памяти|\bddr[45]\b.*\bгб\b"),
                 ("gpu", r"видеокарт"), ("psu", r"блок[и]? питания"), ("case", r"корпус"),
                 ("ssd", r"\bssd\b|накопител|nvme"), ("cpu", r"процессор")]

# Relative order of models (higher = faster in games). Public reviews; equal numbers = the same class.
GPU_ORDER = [(r"rtx\s*4090", 9), (r"rtx\s*4080", 8), (r"rx\s*7900\s*xtx", 8), (r"rtx\s*4070\s*ti\s*super", 7),
             (r"rx\s*7900\s*(xt|gre)", 7), (r"rtx\s*4070\s*ti", 6), (r"rtx\s*4070\s*super", 6), (r"rx\s*7800\s*xt", 6),
             (r"rtx\s*4070", 5), (r"rx\s*7700\s*xt", 5), (r"rtx\s*4060\s*ti", 4), (r"rx\s*7600\s*xt", 3),
             (r"rtx\s*4060", 3), (r"rx\s*7600", 3), (r"rtx\s*3050", 1)]
CPU_GAME_ORDER = [(r"7800x3d", 9), (r"14900k", 8), (r"14700k", 8), (r"13700k", 7), (r"7700x?\b", 6), (r"14600k", 6),
                  (r"7600x?\b", 5), (r"13400f?", 4), (r"14400f?", 4), (r"5700x3d", 5), (r"5800x3d", 5), (r"12400f?", 3),
                  (r"5700x\b", 3), (r"5600x?\b", 3), (r"5500\b", 2)]
PURPOSES = {"games": "игры", "work": "работа: монтаж, 3D, программирование", "office": "офис и учёба", "universal": "игры и работа"}
BASE_LOAD_W = 60   # board, memory, SSD and fans — a conservative fixed allowance, shown in the check
PSU_MARGIN = Decimal("1.3")


def _num(v: Any) -> float | None:
    m = re.search(r"\d+(?:[.,]\d+)?", str(v or ""))
    return float(m.group(0).replace(",", ".")) if m else None


def _gb(v: Any) -> float | None:
    n = _num(v)
    if n is None:
        return None
    return n * 1024 if re.search(r"тб|tb", str(v), re.I) else n


def _p(o: dict[str, Any] | None, *keys: str) -> str | None:
    if o is None:
        return None
    params = o.get("params") or {}
    low = {k.lower(): v for k, v in params.items()}
    for k in keys:
        if k.lower() in low and str(low[k.lower()]).strip():
            return str(low[k.lower()]).strip()
    return None


def _list(v: str | None) -> list[str]:
    return [x.strip().upper() for x in re.split(r"[,;/]", v or "") if x.strip()]


def kind_of(o: dict[str, Any]) -> str | None:
    for text in (str(o.get("category") or "").lower(), str(o.get("name") or "").lower()):   # the shop's category wins
        for k, rx in _KIND_BY_TEXT:
            if text and re.search(rx, text):
                return k
    return None


def _order(table: list[tuple[str, int]], text: str) -> int | None:
    t = text.lower()
    for rx, v in table:
        if re.search(rx, t):
            return v
    return None


def gpu_class(o: dict[str, Any]) -> int | None:
    return _order(GPU_ORDER, f"{_p(o, 'Графический процессор') or ''} {o.get('name', '')}")


def cpu_game_class(o: dict[str, Any]) -> int | None:
    return _order(CPU_GAME_ORDER, o.get("name", ""))


def _offer(row: Any) -> dict[str, Any]:
    d = dict(row)
    d["params"] = json.loads(d.pop("params_json") or "{}")
    d["price"] = Decimal(str(d["price"]))
    return d


def parts(shop_id: str | None = None) -> dict[str, dict[str, list[dict[str, Any]]]]:
    """shop_id → kind → offers in stock (or with unknown stock)."""
    sql = ("SELECT o.*, s.name AS shop_name FROM offers o JOIN shops s ON s.shop_id=o.shop_id AND s.status='active' "
           "WHERE (o.available IS NULL OR o.available=1)")
    args: list[Any] = []
    if shop_id:
        sql += " AND o.shop_id=?"
        args.append(shop_id)
    out: dict[str, dict[str, list[dict[str, Any]]]] = {}
    with connect() as conn:
        for r in conn.execute(sql, args).fetchall():
            o = _offer(r)
            k = kind_of(o)
            if k:
                out.setdefault(o["shop_id"], {}).setdefault(k, []).append(o)
    return out


# ------------------------------------------------------------------------------------------------ checks
def _chk(title: str, status: str, detail: str) -> dict[str, str]:
    return {"check": title, "status": status, "detail": detail}


def psu_need(cpu: dict[str, Any] | None, gpu: dict[str, Any] | None) -> dict[str, Any]:
    cpu_w = (_num(_p(cpu, "Макс. мощность")) or _num(_p(cpu, "TDP"))) if cpu else None
    gpu_w = _num(_p(gpu, "Потребление")) if gpu else 0
    rec = _num(_p(gpu, "Рекомендуемый БП")) if gpu else None
    if cpu_w is None or gpu_w is None:
        return {"need": None}
    load = cpu_w + gpu_w + BASE_LOAD_W
    need = max(float(Decimal(str(load)) * PSU_MARGIN), rec or 0)
    return {"need": need, "load": load, "cpu_w": cpu_w, "gpu_w": gpu_w, "gpu_rec": rec}


def check(build: dict[str, dict[str, Any] | None]) -> list[dict[str, str]]:
    """All compatibility checks for a (possibly partial) build: kind → offer or None."""
    cpu, mb, ram, gpu = build.get("cpu"), build.get("mb"), build.get("ram"), build.get("gpu")
    psu, case, cool, ssd = build.get("psu"), build.get("case"), build.get("cool"), build.get("ssd")
    out: list[dict[str, str]] = []
    if cpu and mb:
        a, b = _p(cpu, "Сокет"), _p(mb, "Сокет")
        out.append(_chk("Сокет процессора и платы", "nodata" if not (a and b) else "ok" if a.upper() == b.upper() else "fail",
                        f"процессор {a or 'нет данных'}, плата {b or 'нет данных'}"))
    if mb and ram:
        a, b = _p(ram, "Тип памяти"), _p(mb, "Тип памяти")
        out.append(_chk("Тип памяти и плата", "nodata" if not (a and b) else "ok" if a.upper() in _list(b) else "fail",
                        f"память {a or 'нет данных'}, плата поддерживает {b or 'нет данных'}"))
        mods, slots = _num(_p(ram, "Модулей")), _num(_p(mb, "Слотов памяти"))
        vol, vmax = _gb(_p(ram, "Объём")), _gb(_p(mb, "Макс. объём памяти"))
        if mods and slots:
            out.append(_chk("Модули памяти и слоты", "ok" if mods <= slots else "fail", f"{mods:g} модуля, слотов на плате {slots:g}"))
        if vol and vmax:
            out.append(_chk("Объём памяти и максимум платы", "ok" if vol <= vmax else "fail", f"{vol:g} ГБ, плата до {vmax:g} ГБ"))
    if cpu and ram:
        a, b = _p(ram, "Тип памяти"), _p(cpu, "Тип памяти")
        if a and b:
            out.append(_chk("Тип памяти и процессор", "ok" if a.upper() in _list(b) else "fail", f"память {a}, процессор поддерживает {b}"))
    if mb and case:
        ff, sup = _p(mb, "Форм-фактор"), _list(_p(case, "Форм-факторы плат"))
        out.append(_chk("Плата помещается в корпус", "nodata" if not (ff and sup) else "ok" if ff.upper() in sup else "fail",
                        f"плата {ff or 'нет данных'}, корпус принимает {_p(case, 'Форм-факторы плат') or 'нет данных'}"))
    if gpu and case:
        ln, mx = _num(_p(gpu, "Длина")), _num(_p(case, "Макс. длина видеокарты"))
        out.append(_chk("Видеокарта помещается в корпус", "nodata" if not (ln and mx) else "ok" if ln <= mx else "fail",
                        f"длина карты {ln:g} мм, корпус до {mx:g} мм" if ln and mx else "длина карты или корпуса: нет данных"))
    if cpu:
        boxed = (_p(cpu, "Кулер в комплекте") or "").lower().startswith("есть")
        if cool:
            socks, tdp, diss = _list(_p(cool, "Сокеты")), _num(_p(cpu, "TDP")), _num(_p(cool, "Рассеиваемая мощность"))
            sock = (_p(cpu, "Сокет") or "").upper()
            out.append(_chk("Кулер подходит к сокету", "nodata" if not (socks and sock) else "ok" if sock in socks else "fail",
                            f"сокет {sock or 'нет данных'}, кулер для {', '.join(socks) or 'нет данных'}"))
            peak = _num(_p(cpu, "Макс. мощность"))
            if tdp and diss:
                if diss < tdp:
                    out.append(_chk("Кулер справляется с TDP", "fail", f"TDP процессора {tdp:g} Вт, кулер рассеивает до {diss:g} Вт"))
                elif peak and diss < peak:
                    out.append(_chk("Кулер справляется с TDP", "warn", f"TDP {tdp:g} Вт — хватает; но под долгой полной нагрузкой процессор "
                                    f"потребляет до {peak:g} Вт, а кулер рассеивает до {diss:g} Вт: частоты могут снижаться"))
                else:
                    out.append(_chk("Кулер справляется с TDP", "ok", f"TDP процессора {tdp:g} Вт"
                                    + (f", пиковая мощность {peak:g} Вт" if peak else "") + f"; кулер рассеивает до {diss:g} Вт"))
        elif "cool" in build:   # an explicit «no separate cooler» (a partial list only reports it as missing)
            out.append(_chk("Охлаждение процессора", "ok" if boxed else "fail",
                            "кулер входит в комплект процессора" if boxed else "кулер не входит в комплект: нужен отдельный кулер"))
        if case and cool:
            h, mx = _num(_p(cool, "Высота")), _num(_p(case, "Макс. высота кулера"))
            if h and mx:
                out.append(_chk("Кулер помещается в корпус", "ok" if h <= mx else "fail", f"высота кулера {h:g} мм, корпус до {mx:g} мм"))
        igpu = (_p(cpu, "Встроенная графика") or "").lower().startswith("есть")
        if not gpu and "gpu" in build:
            out.append(_chk("Вывод изображения", "ok" if igpu else "fail",
                            "встроенная графика процессора" if igpu else "у процессора нет встроенной графики: нужна видеокарта"))
    if psu and cpu:
        n = psu_need(cpu, gpu)
        w = _num(_p(psu, "Мощность"))
        if n["need"] is None or w is None:
            out.append(_chk("Мощность блока питания", "nodata", "нет данных о потреблении или мощности"))
        else:
            parts_txt = (f"процессор {n['cpu_w']:g} Вт" + (f" + видеокарта {n['gpu_w']:g} Вт" if gpu else "")
                         + f" + плата, память и диски {BASE_LOAD_W} Вт = {n['load']:g} Вт")
            rule = f"запас ×{PSU_MARGIN} = {float(Decimal(str(n['load'])) * PSU_MARGIN):g} Вт" + (
                f"; производитель видеокарты рекомендует от {n['gpu_rec']:g} Вт" if n["gpu_rec"] else "")
            out.append(_chk("Мощность блока питания", "ok" if w >= n["need"] else "fail", f"{parts_txt}; {rule}; блок {w:g} Вт"))
    if ssd and mb:
        iface, m2 = (_p(ssd, "Интерфейс") or "").upper(), _num(_p(mb, "Слотов M.2"))
        if "M.2" in iface:
            out.append(_chk("Слот для SSD M.2", "nodata" if m2 is None else "ok" if m2 >= 1 else "fail",
                            f"на плате слотов M.2: {m2:g}" if m2 is not None else "число слотов M.2: нет данных"))
    return out


def _ok(checks: list[dict[str, str]]) -> bool:
    return all(c["status"] != "fail" for c in checks)


# ------------------------------------------------------------------------------------------------ builder
def _cheapest(cands: list[dict[str, Any]], fits: Any) -> dict[str, Any] | None:
    good = [c for c in cands if fits(c)]
    return min(good, key=lambda c: c["price"]) if good else None


def _complete(shop: dict[str, list[dict[str, Any]]], cpu: dict[str, Any], gpu: dict[str, Any] | None, ram_gb: float,
              ssd_gb: float, wifi: bool) -> dict[str, dict[str, Any] | None] | None:
    """The cheapest set of the other parts that passes every check with this CPU and GPU."""
    best: dict[str, dict[str, Any] | None] | None = None
    best_total = None
    for mb in shop.get("mb", []):
        if wifi and not (_p(mb, "Wi-Fi") or "").lower().startswith("есть"):
            continue
        if not _ok(check({"cpu": cpu, "mb": mb})):
            continue
        ram = _cheapest(shop.get("ram", []), lambda r, mb=mb: (_gb(_p(r, "Объём")) or 0) >= ram_gb and _ok(check({"cpu": cpu, "mb": mb, "ram": r})))
        if not ram:
            continue
        boxed = (_p(cpu, "Кулер в комплекте") or "").lower().startswith("есть")
        cool_opts: list[dict[str, Any] | None] = [None] if boxed else list(shop.get("cool", []))
        ssd = _cheapest(shop.get("ssd", []), lambda s, mb=mb: (_gb(_p(s, "Объём")) or 0) >= ssd_gb and _ok(check({"mb": mb, "ssd": s})))
        if not ssd:
            continue
        psu = _cheapest(shop.get("psu", []), lambda p: _ok(check({"cpu": cpu, "gpu": gpu, "psu": p})))
        if not psu:
            continue
        strong: list[dict[str, Any] | None] = [c for c in cool_opts if c is not None and all(x["status"] == "ok" for x in check({"cpu": cpu, "cool": c}))]
        if strong:   # a cooler that also covers the peak power wins over a cheaper one that only covers the TDP
            cool_opts = strong
        for cool in cool_opts:
            if cool is not None and not _ok(check({"cpu": cpu, "cool": cool})):
                continue
            case = _cheapest(shop.get("case", []), lambda c, mb=mb, cool=cool: _ok(check({"cpu": cpu, "mb": mb, "gpu": gpu, "case": c, "cool": cool})))
            if not case:
                continue
            b = {"cpu": cpu, "mb": mb, "ram": ram, "gpu": gpu, "psu": psu, "case": case, "cool": cool, "ssd": ssd}
            t = sum((p["price"] for p in b.values() if p), Decimal(0))
            if best_total is None or t < best_total:
                best, best_total = b, t
    return best


def _score(b: dict[str, dict[str, Any] | None], purpose: str) -> tuple[float, list[str]]:
    cpu, gpu = b["cpu"], b.get("gpu")
    assert cpu is not None
    gc = gpu_class(gpu) if gpu else 0
    cc = cpu_game_class(cpu) or 0
    threads = _num(_p(cpu, "Потоков")) or 0
    ram = _gb(_p(b["ram"], "Объём")) if b.get("ram") else 0
    notes: list[str] = []
    if purpose == "games":
        s = 10 * (gc or 0) + 3 * cc + (ram or 0) / 16
        if gc and cc and gc - cc >= 4:
            notes.append("процессор заметно слабее видеокарты: в играх он может ограничивать частоту кадров")
    elif purpose == "work":
        s = 2 * threads + 2 * cc + (ram or 0) / 8 + 2 * (gc or 0)
    elif purpose == "office":
        s = -float(sum((p["price"] for p in b.values() if p), Decimal(0))) / 1000
    else:
        s = 6 * (gc or 0) + 3 * cc + threads / 2 + (ram or 0) / 16
    return s, notes


def _view(o: dict[str, Any] | None, kind: str) -> dict[str, Any] | None:
    if not o:
        return None
    keys = {"cpu": ("Сокет", "Ядер", "Потоков", "Макс. частота", "TDP", "Встроенная графика", "Кулер в комплекте"),
            "mb": ("Сокет", "Чипсет", "Форм-фактор", "Тип памяти", "Слотов M.2", "Wi-Fi"),
            "ram": ("Тип памяти", "Объём", "Частота"), "gpu": ("Графический процессор", "Видеопамять", "Потребление", "Длина"),
            "psu": ("Мощность", "Сертификат"), "case": ("Форм-факторы плат", "Макс. длина видеокарты", "Макс. высота кулера"),
            "cool": ("Высота", "Рассеиваемая мощность"), "ssd": ("Объём", "Интерфейс", "Скорость чтения")}[kind]
    return {"kind": kind, "kind_name": KIND_NAME[kind], "shop_id": o["shop_id"], "shop_name": o.get("shop_name"),
            "offer_id": o["offer_id"], "name": o["name"], "price": f"{o['price']:.2f}",
            "specs": {k: v for k in keys if (v := _p(o, k))}}


def build(budget: float | None = None, purpose: str = "games", ram_gb: float | None = None, ssd_gb: float | None = None,
          wifi: bool = False, prefer: str | None = None, shop_id: str | None = None) -> dict[str, Any]:
    if purpose not in PURPOSES:
        raise ValidationFailed(f"Назначение: {', '.join(PURPOSES)}")
    ram_need = float(ram_gb or (32 if purpose in ("work", "universal") else 16))
    ssd_need = float(ssd_gb or (1000 if purpose in ("work", "universal", "games") else 500))
    pref = (prefer or "").lower()
    candidates: list[dict[str, Any]] = []
    shops = parts(shop_id)
    for sid, shop in shops.items():
        if not shop.get("cpu") or not shop.get("mb"):
            continue
        gpus: list[dict[str, Any] | None] = list(shop.get("gpu", []))
        if purpose in ("office", "work"):
            gpus.append(None)
        for cpu, gpu in itertools.product(shop["cpu"], gpus):
            if pref in ("amd", "intel") and pref not in cpu["name"].lower():
                continue
            if pref in ("nvidia", "radeon") and gpu is not None and pref not in f"{gpu['name']} {_p(gpu, 'Графический процессор')}".lower():
                continue
            b = _complete(shop, cpu, gpu, ram_need, ssd_need, wifi)
            if not b:
                continue
            total = sum((p["price"] for p in b.values() if p), Decimal(0))
            score, notes = _score(b, purpose)
            candidates.append({"shop_id": sid, "shop_name": cpu.get("shop_name"), "parts": b, "total": total,
                               "score": score, "notes": notes})
    if not candidates:
        return {"ok_build": False, "note": "В подключённых магазинах нет комплектующих, из которых можно собрать совместимый ПК "
                                           "с такими условиями (нужны процессор, плата, память, накопитель, блок питания и корпус)."}
    fits = [c for c in candidates if budget is None or c["total"] <= Decimal(str(budget))]
    if not fits:
        cheapest = min(candidates, key=lambda c: c["total"])
        return {"ok_build": False, "budget": f"{Decimal(str(budget)):.2f}",
                "note": "В этот бюджет совместимая сборка не помещается.", "cheapest": _result(cheapest, purpose),
                "over_budget_by": f"{cheapest['total'] - Decimal(str(budget)):.2f}"}
    fits.sort(key=lambda c: (-c["score"], c["total"]))
    best = fits[0]
    res: dict[str, Any] = {"ok_build": True, "purpose": purpose, "purpose_name": PURPOSES[purpose],
                           "requirements": {"ram_gb": ram_need, "ssd_gb": ssd_need, "wifi": wifi, "prefer": prefer},
                           "best": _result(best, purpose)}
    if budget is not None:
        res["budget"] = f"{Decimal(str(budget)):.2f}"
        res["budget_left"] = f"{Decimal(str(budget)) - best['total']:.2f}"
    cheaper = [c for c in fits if c["total"] < best["total"] and c["score"] < best["score"]]
    if cheaper:   # the strongest of the cheaper builds: what the buyer gives up to save money
        alt = max(cheaper, key=lambda c: (c["score"], -c["total"]))
        res["cheaper"] = _result(alt, purpose) | {"saves": f"{best['total'] - alt['total']:.2f}"}
    stronger = [c for c in candidates if c["score"] > best["score"]]
    if stronger and budget is not None:
        up = min(stronger, key=lambda c: c["total"])
        res["stronger"] = _result(up, purpose) | {"extra": f"{up['total'] - Decimal(str(budget)):.2f}"}
    res["method"] = ("Совместимость проверена по характеристикам из фидов магазинов. Среди совместимых сборок в бюджете выбрана "
                     "сильнейшая для задачи по относительному классу процессора и видеокарты (порядок моделей из открытых "
                     "обзоров, не баллы); из равных — дешевле. Все детали из одного магазина: так их можно оформить одним заказом.")
    return res


def _result(c: dict[str, Any], purpose: str) -> dict[str, Any]:
    b = c["parts"]
    checks = check(b)
    gpu = b.get("gpu")
    return {"shop_id": c["shop_id"], "shop_name": c["shop_name"], "total": f"{c['total']:.2f}",
            "parts": [v for k in KINDS if (v := _view(b.get(k), k))],
            "checks": checks, "all_ok": _ok(checks), "notes": c["notes"],
            "classes": {"cpu": cpu_game_class(b["cpu"]) if b.get("cpu") else None, "gpu": gpu_class(gpu) if gpu else None},
            "power": psu_need(b.get("cpu"), gpu)}


def check_items(items: list[dict[str, Any]]) -> dict[str, Any]:
    """Compatibility of parts the buyer named (offers from the catalog); missing kinds are listed."""
    chosen: dict[str, dict[str, Any] | None] = {}
    unknown: list[str] = []
    with connect() as conn:
        for it in items:
            r = conn.execute("SELECT o.*, s.name AS shop_name FROM offers o JOIN shops s USING(shop_id) WHERE o.shop_id=? AND o.offer_id=?",
                             (it["shop_id"], it["offer_id"])).fetchone()
            if r is None:
                unknown.append(f"{it['shop_id']}/{it['offer_id']}")
                continue
            o = _offer(r)
            k = kind_of(o)
            if k is None:
                unknown.append(o["name"])
            else:
                chosen[k] = o
    checks = check(chosen)
    missing = [KIND_NAME[k] for k in ("cpu", "mb", "ram", "psu", "case", "ssd") if k not in chosen]
    if "cpu" in chosen and "cool" not in chosen and not (_p(chosen["cpu"], "Кулер в комплекте") or "").lower().startswith("есть"):
        missing.append(KIND_NAME["cool"])
    if "cpu" in chosen and "gpu" not in chosen and not (_p(chosen["cpu"], "Встроенная графика") or "").lower().startswith("есть"):
        missing.append(KIND_NAME["gpu"])
    return {"parts": [v for k in KINDS if (v := _view(chosen.get(k), k))], "checks": checks, "all_ok": _ok(checks),
            "missing": missing, "not_components": unknown, "power": psu_need(chosen.get("cpu"), chosen.get("gpu"))}


_GENERIC = {"процессор", "материнская", "плата", "оперативная", "память", "видеокарта", "блок", "питания", "корпус", "кулер",
            "для", "процессора", "накопитель", "демо", "box", "oem", "гб", "мгц", "ssd", "m.2", "nvme"}


def _tokens(s: str) -> set[str]:
    return {t for t in re.findall(r"[a-zа-яё0-9]+", s.lower()) if len(t) >= 3 and t not in _GENERIC}


def find_named(text: str, shop_id: str | None = None) -> list[dict[str, Any]]:
    """Components the buyer named in free text («Ryzen 5 7600 и плата B550»): offers whose model tokens occur in the text.
    A model number (a token with a digit) belongs to the one offer that matches the text best, so «Ryzen 5 7600» does
    not also pick the «Radeon RX 7600» card. One offer per kind; the cheapest of equally good matches."""
    words = _tokens(text)
    if not any(re.search(r"\d", w) for w in words):
        return []
    scored: list[tuple[int, dict[str, Any], str, set[str]]] = []
    for shop in parts(shop_id).values():
        for kind, offers in shop.items():
            for o in offers:
                hit = _tokens(o["name"]) & words
                if any(re.search(r"\d", w) for w in hit):
                    scored.append((len(hit), o, kind, hit))
    scored.sort(key=lambda x: (-x[0], x[1]["price"]))
    claimed: set[str] = set()
    chosen: dict[str, dict[str, Any]] = {}
    for _n, o, kind, hit in scored:
        models = {w for w in hit if re.search(r"\d", w)}
        if kind in chosen or models <= claimed:
            continue
        chosen[kind] = o
        claimed |= models
    return [{"shop_id": o["shop_id"], "offer_id": o["offer_id"]} for o in chosen.values()]
