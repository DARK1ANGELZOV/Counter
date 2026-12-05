"""Narrator lines with ElevenLabs premade voice Adam. Usage: el_lines.py OUTDIR [key=speed ...] (no args → all at 1.0). Key from env EL_KEY."""
import json, os, sys, urllib.request, urllib.error
KEY = os.environ["EL_KEY"]; OUT = sys.argv[1]
VID = "pNInz6obpgDQGcFmaJgB"  # Adam (premade)
TEXT = {
    "l01": "Один и тот же товар в разных магазинах стоит по-разному. А с доставкой — тем более.",
    "l02": "Сравнивать вручную — это десяток вкладок и полчаса времени.",
    "l03": "Знакомьтесь: Прилавок. Умный помощник для покупок.",
    "l05": "Пишете задачу своими словами. Например: собери для дачи триммер, шланг и колонку до пятнадцати тысяч.",
    "l06": "Енот ищет сразу во всех подключённых магазинах, считает итог с доставкой и раскладывает покупку так, чтобы вышло дешевле.",
    "l07": "Цену считает магазин, а не нейросеть. Сумма фиксируется до оплаты, и помощник не может её изменить.",
    "l08": "Оплачиваете вы сами — на защищённой странице ЮКассы. Без вашего подтверждения ничего не покупается.",
    "l09": "Дорого сейчас? Поручите Еноту следить за ценой.",
    "l11": "Магазины получают новых покупателей и видят спрос: сколько людей ждут товар и по какой цене.",
    "m1": "Завтра покупать будут и агенты с искусственным интеллектом — как часть цифровой экономики.",
    "m2": "Прилавок уже открыт для них по протоколу эм-си-пи: агент сам находит товар, сравнивает и оформляет заказ, а оплату подтверждает человек.",
    "m3": "Правила задаёт человек: товар, лимит и срок. В этих пределах покупка проходит сама — и никогда дороже лимита.",
    "l13": "Всё это работает на живом сервере: семьдесят из семидесяти автоматических проверок пройдены.",
    "l14": "Прилавок. Находим дешевле — решаете вы.",
}
want = dict(a.split("=") for a in sys.argv[2:]) or {k: "1.0" for k in TEXT}
json.dump(TEXT, open(os.path.join(OUT, "texts.json"), "w", encoding="utf-8"), ensure_ascii=False)
for k, sp in want.items():
    body = {"text": TEXT[k], "model_id": "eleven_multilingual_v2",
            "voice_settings": {"stability": .5, "similarity_boost": .8, "style": .2, "use_speaker_boost": True, "speed": float(sp)}}
    req = urllib.request.Request(f"https://api.elevenlabs.io/v1/text-to-speech/{VID}?output_format=mp3_44100_128",
                                 data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
                                 headers={"xi-api-key": KEY, "Content-Type": "application/json; charset=utf-8"})
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            open(os.path.join(OUT, k + ".mp3"), "wb").write(r.read()); print(k, sp, "ok", flush=True)
    except urllib.error.HTTPError as e:
        print(k, e.code, e.read()[:200].decode("utf-8", "replace")); sys.exit(1)
