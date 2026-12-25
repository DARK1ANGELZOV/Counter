"""One self-contained HTML page with the demo results. Catalog and profile texts are escaped."""
from __future__ import annotations

from datetime import date
from html import escape as e
from typing import Any

_CSS = """
:root{--ink:#14202b;--dim:#5d6b78;--line:#dfe5ea;--bg:#f5f7f9;--card:#fff;--ok:#0a7a5a;--warn:#8a5a00;--acc:#0b5fd6}
@media(prefers-color-scheme:dark){:root{--ink:#e8eef3;--dim:#9babb8;--line:#2c3843;--bg:#10171d;--card:#182129;--ok:#4cc79f;--warn:#e3b25a;--acc:#7db2ff}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:16px/1.5 system-ui,'Segoe UI',sans-serif}
main{max-width:1080px;margin:0 auto;padding:32px 20px 64px}h1{font-size:30px;line-height:1.2;margin:0 0 8px}h2{font-size:21px;margin:0 0 4px}
.dim{color:var(--dim)}.small{font-size:14px}section{border-top:1px solid var(--line);padding:28px 0;display:grid;grid-template-columns:270px 1fr;gap:28px}
section>*{min-width:0}ul{margin:6px 0;padding-left:18px}.item{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:14px 16px;margin-bottom:10px}
.top{display:flex;justify-content:space-between;gap:16px;align-items:baseline}.top b{font-size:17px}.price{font-weight:700;white-space:nowrap;font-variant-numeric:tabular-nums}
.warn{color:var(--warn)}.ok{color:var(--ok)}summary{cursor:pointer;color:var(--acc)}table{border-collapse:collapse;width:100%;font-size:14px}
td,th{text-align:left;padding:6px 10px 6px 0;border-bottom:1px solid var(--line);vertical-align:top}
@media(max-width:760px){section{grid-template-columns:1fr;gap:14px}}
"""
_PARTS = {"relevance": "нужность", "specs": "характеристики", "price": "уровень цены", "offer": "наличие", "brand": "марка"}


def _rub(v: Any) -> str:
    return f"{float(v):,.0f}".replace(",", " ") + " ₽"


def _list(rows: list[str], cls: str = "") -> str:
    return f'<ul class="small {cls}">' + "".join(f"<li>{e(r)}</li>" for r in rows) + "</ul>" if rows else ""


def _item(i: dict[str, Any]) -> str:
    how = {"pickup": "самовывозом", "delivery": "доставкой"}.get(i["fulfillment"] or "")
    more = []
    if i["compatibility"]:
        more.append("<b>Совместимость</b>" + _list(i["compatibility"], "ok"))
    more.append("<b>Характеристики из фида</b>" + (_list([f"{k}: {v}" for k, v in i["params"].items()]) or "<p>нет</p>"))
    if i["other_shops"]:
        more.append("<b>Этот же товар в других магазинах</b>" + _list([f"{o['shop_name']}: {_rub(o['price'])}, {o['availability']}" for o in i["other_shops"]]))
    if a := i["alternative"]:
        more.append(f"<p><b>Запасной вариант:</b> {e(a['name'])}, {_rub(a['price'])}, {e(a['shop_name'])}</p>")
    parts = ", ".join(f"{_PARTS[k]} {v:.2f}" for k, v in i["score_parts"].items())
    return (f'<div class="item"><div class="top"><b>{e(i["name"])}</b><span class="price">{_rub(i["price"])}</span></div>'
            f'<div class="small dim">{e(i["shop_name"])}. {e(i["availability"][:1].upper() + i["availability"][1:])}.'
            + (f" Итого с {how}: {_rub(i['total'])}." if how else "") + "</div>"
            + _list(i["reasons"]) + _list(i["warnings"], "warn")
            + f'<details class="small"><summary>Подробнее</summary>{"".join(more)}<p class="dim">Оценка {i["score"]:.2f}: {parts}</p></details></div>')


def _case(c: dict[str, Any]) -> str:
    p, r = c["profile"], c["result"]
    bought = [f"{x['name']}, {date.fromisoformat(x['date']):%d.%m.%Y}" + (" (вернул)" if x.get("returned") else "") for x in p["purchases"]]
    limits = [f"не дороже {_rub(p['max_price'])} за товар"] if p.get("max_price") else []
    limits += [f"не предлагать: {d}" for d in p.get("dislikes", [])]
    rej = "".join(f"<tr><td>{e(x['name'])}</td><td>{e(x['shop_name'])}</td><td>{e(x['why'])}</td></tr>" for x in r["rejected"])
    return (f'<section><div><h2>{e(p["title"])}</h2><p class="small"><b>Интересы</b></p>{_list(p["interests"])}'
            f'<p class="small"><b>История покупок</b></p>{_list(bought) or "<p class=small>нет</p>"}'
            + (f'<p class="small"><b>Условия</b></p>{_list(limits)}' if limits else "")
            + (_list(["Проверка не пройдена: " + x for x in c["problems"]], "warn") if c["problems"] else "") + "</div><div>"
            + "".join(_item(i) for i in r["items"]) + _list(r["notes"], "dim")
            + (f'<details class="small"><summary>Что отсеяно и почему: {len(r["rejected"])}</summary><table>{rej}</table></details>' if rej else "")
            + "</div></section>")


def html(d: dict[str, Any]) -> str:
    cat, passed = d["cases"][0]["result"]["catalog"], sum(not c["problems"] for c in d["cases"])
    live = ""
    if d["live"]:
        rows = "".join(f"<tr><td>{e(s['title'])}</td><td>" + (f"{e(s['pick']['name'])}</td><td>{e(s['pick']['shop_name'])}</td><td>{_rub(s['pick']['price'])}"
                       if s["pick"] else "ничего</td><td></td><td>") + "</td></tr>" for s in d["live"]["steps"])
        live = (f'<section><div><h2>Цена и наличие меняются</h2><p class="small dim">Тот же покупатель, три запроса подряд. Между ними '
                f'изменён товар «{e(d["live"]["product"])}».</p></div><div><table><tr><th>Что произошло</th><th>Рекомендация</th>'
                f"<th>Магазин</th><th>Цена</th></tr>{rows}</table></div></section>")
    return (f'<!DOCTYPE html><html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            f"<title>Прилавок: тест рекомендаций</title><style>{_CSS}</style></head><body><main><h1>Рекомендации по истории и интересам</h1>"
            f"<p>Тестовый модуль, в Прилавок не встроен. Покупатели вымышленные, магазины и цены демонстрационные.</p>"
            f'<p class="small dim">Источник: {e(d["source"])}, {cat["offers"]} предложений, {cat["shops"]} магазинов. Дата расчёта {date.fromisoformat(d["today"]):%d.%m.%Y}. '
            f'Свободные фразы разбирает: {e(d["llm"] or "только словарь, без модели")}. Профилей с ожидаемым результатом: {passed} из {len(d["cases"])}.</p>'
            + "".join(_case(c) for c in d["cases"]) + live + "</main></body></html>")
