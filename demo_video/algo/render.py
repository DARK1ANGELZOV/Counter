"""60-second film «как это работает»: VO timeline → data.js → frames (film.html, deterministic time) → MP4.
Usage: python render.py data | preview 3 12 25 | all [workers]"""
from __future__ import annotations

import json
import re
import subprocess
import sys
from multiprocessing import Process
from pathlib import Path

from playwright.sync_api import sync_playwright

A = Path("/opt/prilavok-video/algo")
FF = "/opt/prilavok-video/ffmpeg"
FPS, DUR = 30, 59.5
TEMPO = 1.04  # narrator lines, except the reused closing take
VO_AT = {"a1": .7, "b1": 5.0, "b2": 12.35, "c1": 19.9, "c2": 31.0, "d1": 35.0, "e1": 47.0, "f1": 55.0}
SC = {"s1": [0, 5.0], "s2": [4.7, 19.7], "s3": [19.4, 34.7], "s4": [34.4, 47.0], "s5": [46.7, 55.0], "s6": [54.7, DUR]}
CAP = {"c1": "Дальше — настоящие вызовы MCP ЮKassa в тестовом магазине: платёж, оплата картой, проверка статуса и суммы, чек.",
       "c2": "Возврат — тоже через MCP, с чеком возврата.",
       "d1": "Польза в цифрах: 32 задачи из 32 — против 10 у обычного поиска. 3 действия до оплаты вместо 13. 100 атак на сумму — 0 ошибок.",
       "e1": "Новый клиент подключается без строчки кода: ссылка на каталог, токен ЮKassa — и 5 автоматических проверок."}
dur = lambda p: float(re.search(r"Duration: \d+:\d+:([\d.]+)", subprocess.run([FF, "-i", str(p)], capture_output=True, text=True).stderr).group(1))


def write_data() -> None:
    meta = json.loads((A / "vo/meta.json").read_text())
    vo, prev_end = {}, 0.0
    for k, at in VO_AT.items():
        src, out = A / "vo" / f"{k}.wav", A / "vo" / f"{k}.t.wav"
        f = 1.0 if k == "f1" else TEMPO
        subprocess.run([FF, "-v", "error", "-y", "-i", str(src), "-af", f"atempo={f}", str(out)], check=True)
        d = dur(out)
        assert at >= prev_end + .2, f"{k} overlaps the previous line ({at} < {prev_end:.2f})"
        prev_end = at + d
        vo[k] = {"at": at, "dur": round(d, 2), "text": meta[k]["text"], "cap": CAP.get(k)}
    assert prev_end < DUR - .6, prev_end
    clips = {}
    for d in sorted((A / "clips").iterdir()):
        j = json.loads((d / "times.json").read_text())
        t0 = j["t"][0]
        clips[d.name] = {"t": [round(x - t0, 4) for x in j["t"]], "end": round(j["end"] - t0, 3)}
    data = {"vo": vo, "clips": clips, "sc": SC, "dur": DUR}
    (A / "data.js").write_text("window.DATA = " + json.dumps(data, ensure_ascii=False) + ";")
    (A / "timeline.json").write_text(json.dumps({"vo": vo, "sc": SC, "fps": FPS, "dur": DUR}, ensure_ascii=False, indent=1))
    print("vo end", round(prev_end, 2), {k: v["dur"] for k, v in vo.items()})


def open_film(p):
    b = p.chromium.launch(args=["--allow-file-access-from-files"])
    pg = b.new_page(viewport={"width": 1920, "height": 1080}, device_scale_factor=1)
    pg.goto(f"file://{A}/film.html")
    pg.wait_for_function("document.fonts.ready.then(() => document.fonts.check('800 40px \"Golos Text\"'))", timeout=30000)
    return b, pg


def shoot(pg, t: float, path: Path) -> None:
    pg.evaluate(f"render({t})")
    pg.screenshot(path=str(path), type="jpeg", quality=93)


def worker(frames: list[int]) -> None:
    with sync_playwright() as p:
        b, pg = open_film(p)
        for f in frames:
            shoot(pg, f / FPS, A / "frames" / f"f_{f:05d}.jpg")
        b.close()


if __name__ == "__main__":
    write_data()
    cmd = sys.argv[1] if len(sys.argv) > 1 else "data"
    if cmd == "preview":
        (A / "preview").mkdir(exist_ok=True)
        with sync_playwright() as p:
            b, pg = open_film(p)
            for s in sys.argv[2:]:
                shoot(pg, float(s), A / "preview" / f"p_{s}.jpg")
            b.close()
    elif cmd == "all":
        n = int(sys.argv[2]) if len(sys.argv) > 2 else 8
        (A / "frames").mkdir(exist_ok=True)
        for f in (A / "frames").glob("*.jpg"):
            f.unlink()
        total = int(DUR * FPS)
        ps = [Process(target=worker, args=(list(range(i, total, n)),)) for i in range(n)]
        for pr in ps:
            pr.start()
        for pr in ps:
            pr.join()
        print("frames", len(list((A / "frames").glob("*.jpg"))), "of", total)
