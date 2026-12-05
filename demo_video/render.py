"""Render film.html frame by frame (deterministic time) → frames/f_NNNNN.jpg.
Usage: python render.py data            — write data.js only
       python render.py preview 3 12 25  — single frames at these seconds → preview/p_<t>.jpg
       python render.py all [workers]    — the whole film at 30 fps
"""
from __future__ import annotations

import json
import sys
from multiprocessing import Process
from pathlib import Path

from playwright.sync_api import sync_playwright

HERE = Path("/opt/prilavok-video")
FPS, DUR = 30, 106.0
VO_AT = {"l01": .8, "l02": 6.4, "l03": 10.6, "l04": 14.6, "l05": 20.0, "l06": 26.9, "l07": 34.8, "l08": 41.6,
         "l09": 53.6, "l10": 57.0, "l11": 63.9, "m1": 71.0, "m2": 76.5, "m3": 86.6, "l13": 94.1, "l14": 100.9}


# subtitles: how a reader expects to see what the voice says in words
CAP = {"l08": "Оплачиваете вы сами — на защищённой странице ЮKassa. Без вашего подтверждения ничего не покупается.",
       "l10": "Как только подешевеет — сразу напишу в Telegram!",
       "m1": "Завтра покупать будут и ИИ-агенты — как часть цифровой экономики.",
       "m2": "Прилавок уже открыт для них по протоколу MCP: агент сам находит товар, сравнивает и оформляет заказ, а оплату подтверждает человек.",
       "m3": "Правила задаёт человек: товар, лимит и срок. В этих пределах покупка проходит сама — и никогда дороже лимита.",
       "l13": "Всё это работает на живом сервере: 70 из 70 автоматических проверок пройдены."}


def write_data() -> None:
    meta = json.loads((HERE / "vo/meta.json").read_text())
    vo = {k: {"at": at, "dur": meta[k]["dur"], "text": meta[k]["text"], "cap": CAP.get(k), "who": "enot" if meta[k]["speaker"] == 1 else "narrator"}
          for k, at in VO_AT.items()}
    clips = {}
    for d in sorted((HERE / "clips").iterdir()):
        j = json.loads((d / "times.json").read_text())
        t0 = j["t"][0]
        clips[d.name] = {"t": [round(x - t0, 4) for x in j["t"]], "end": round(j["end"] - t0, 3)}
    (HERE / "data.js").write_text("window.DATA = " + json.dumps({"vo": vo, "clips": clips}, ensure_ascii=False) + ";")
    (HERE / "timeline.json").write_text(json.dumps({"vo": vo, "fps": FPS, "dur": DUR}, ensure_ascii=False, indent=1))


def open_film(p):
    b = p.chromium.launch(args=["--allow-file-access-from-files"])
    pg = b.new_page(viewport={"width": 1920, "height": 1080}, device_scale_factor=1)
    pg.goto(f"file://{HERE}/film.html")
    pg.wait_for_function("document.fonts.ready.then(() => document.fonts.check('800 40px \"Golos Text\"'))", timeout=30000)
    return b, pg


def shoot(pg, t: float, path: Path) -> None:
    pg.evaluate(f"render({t})")
    pg.screenshot(path=str(path), type="jpeg", quality=93)


def worker(frames: list[int]) -> None:
    with sync_playwright() as p:
        b, pg = open_film(p)
        out = HERE / "frames"
        for f in frames:
            shoot(pg, f / FPS, out / f"f_{f:05d}.jpg")
        b.close()


if __name__ == "__main__":
    write_data()
    cmd = sys.argv[1] if len(sys.argv) > 1 else "data"
    if cmd == "preview":
        (HERE / "preview").mkdir(exist_ok=True)
        with sync_playwright() as p:
            b, pg = open_film(p)
            for s in sys.argv[2:]:
                shoot(pg, float(s), HERE / "preview" / f"p_{s}.jpg")
            b.close()
    elif cmd == "all":
        n = int(sys.argv[2]) if len(sys.argv) > 2 else 8
        out = HERE / "frames"
        out.mkdir(exist_ok=True)
        for f in out.glob("*.jpg"):
            f.unlink()
        total = int(DUR * FPS)
        ps = [Process(target=worker, args=(list(range(i, total, n)),)) for i in range(n)]
        for pr in ps:
            pr.start()
        for pr in ps:
            pr.join()
        print("frames", len(list(out.glob("*.jpg"))), "of", total)
