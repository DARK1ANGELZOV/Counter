"""Synthesize voice-over lines with the project's VITS2 voice service and check each by speech recognition."""
import json, sys, httpx, difflib, re
from pathlib import Path
OUT = Path("/opt/prilavok-video/vo"); OUT.mkdir(parents=True, exist_ok=True)
D, E = 2, 1  # Dima narrator, Sveta = Енот
LINES = [
 ("l01", D, 0, 1.0, "Один и тот же товар в разных магазинах стоит по-разному. А с доставкой — тем более."),
 ("l02", D, 0, 1.0, "Сравнивать вручную — это десяток вкладок и полчаса времени."),
 ("l03", D, 0, 1.0, "Знакомьтесь: Прилавок. ИИ-помощник для покупок."),
 ("l04", E, 1, 1.0, "Привет! Я Енот. Скажите, что нужно, — а я найду, где дешевле."),
 ("l05", D, 0, 1.0, "Пишете задачу своими словами. Например: собери для дачи триммер, шланг и колонку до пятнадцати тысяч."),
 ("l06", D, 0, 1.0, "Енот ищет сразу во всех подключённых магазинах, считает итог с доставкой и раскладывает покупку так, чтобы вышло дешевле."),
 ("l07", D, 0, 1.0, "Цену считает магазин, а не нейросеть. Сумма фиксируется до оплаты, и помощник не может её изменить."),
 ("l08", D, 0, 1.0, "Оплачиваете вы сами — на защищённой странице ЮКассы. Без вашего подтверждения ничего не покупается."),
 ("l09", D, 0, 1.0, "Дорого сейчас? Поручите Еноту следить за ценой."),
 ("l10", E, 1, 1.0, "Подешевеет — сразу напишу в Телеграм!"),
 ("l11", D, 0, 1.0, "Магазины получают новых покупателей и видят спрос: сколько людей ждут товар и по какой цене."),
 ("l12", D, 0, 1.0, "А любой ИИ-агент может работать с Прилавком по протоколу эм-си-пи."),
 ("l13", D, 0, 1.0, "Всё это работает на живом сервере: семьдесят из семидесяти автоматических проверок пройдены."),
 ("l14", D, 1, 1.0, "Прилавок. Находим дешевле — решаете вы."),
]
only = set(sys.argv[1:])
norm = lambda s: re.sub(r"[^а-яё0-9 ]", "", s.lower().replace("ё", "е"))
meta = json.loads((OUT / "meta.json").read_text()) if (OUT / "meta.json").exists() else {}
with httpx.Client(timeout=300) as c:
    for lid, spk, emo, speed, text in LINES:
        if only and lid not in only: continue
        r = c.post("http://127.0.0.1:18996/tts", json={"text": text, "speaker": spk, "emotion": emo, "speed": speed}); r.raise_for_status()
        (OUT / f"{lid}.wav").write_bytes(r.content)
        s = c.post("http://127.0.0.1:18996/stt", content=r.content, headers={"Content-Type": "audio/wav"})
        heard = s.json().get("text", "") if s.status_code == 200 else f"ERR {s.status_code} {s.text[:80]}"
        ratio = difflib.SequenceMatcher(None, norm(text), norm(heard)).ratio()
        meta[lid] = {"text": text, "speaker": spk, "dur": float(r.headers["X-Audio-S"]), "heard": heard, "match": round(ratio, 2)}
        print(lid, meta[lid]["dur"], meta[lid]["match"], "|", heard, flush=True)
(OUT / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1))
print("total", round(sum(m["dur"] for m in meta.values()), 1))
