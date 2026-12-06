"""ElevenLabs takes for the 60-s film, made from this machine (the server is geo-blocked).
The key is read from the server into memory only; mp3s go straight to the server (algo/vo_raw/)."""
import json, subprocess, sys, urllib.request

TEXT = {
 "a1": "Одна фраза покупателя. Посмотрим, что происходит внутри Прилавка.",
 "b1": "Нейросеть не придумывает товар — она выбирает из реальных каталогов. Перфоратор уже есть — значит, нужны буры.",
 "b2": "Поиск идёт сразу по шести магазинам — с бюджетом и доставкой. А сумму заказа считает сервер, не нейросеть.",
 "c1": "Дальше — настоящие вызовы эм-си-пи ЮКассы в тестовом магазине: платёж, оплата картой, проверка статуса и суммы, чек.",
 "c2": "Возврат — тоже через эм-си-пи, с чеком возврата.",
 "d1": "Польза в цифрах. Тридцать две задачи из тридцати двух — против десяти у обычного поиска. Три действия до оплаты вместо тринадцати. Сто атак на сумму — ноль ошибок.",
 "e1": "Новый клиент подключается без строчки кода: ссылка на каталог, токен ЮКассы — и пять автоматических проверок.",
}
only = sys.argv[1:] or list(TEXT)
key = subprocess.run(["ssh", "prilavok", "cat /opt/prilavok-video/.eleven_key"], capture_output=True, text=True, check=True).stdout.strip()
H = {"xi-api-key": key, "Content-Type": "application/json"}
vid = "pNInz6obpgDQGcFmaJgB"  # Adam (premade); the key has TTS permission only
subprocess.run(["ssh", "prilavok", "mkdir -p /opt/prilavok-video/algo/vo_raw"], check=True)
for k in only:
    body = {"text": TEXT[k], "model_id": "eleven_multilingual_v2", "language_code": "ru",
            "voice_settings": {"stability": .5, "similarity_boost": .8, "style": .25, "use_speaker_boost": True, "speed": 1.05}}
    r = urllib.request.Request(f"https://api.elevenlabs.io/v1/text-to-speech/{vid}?output_format=mp3_44100_128",
                               data=json.dumps(body).encode(), headers=H, method="POST")
    try:
        mp3 = urllib.request.urlopen(r, timeout=120).read()
    except urllib.error.HTTPError as e:
        if e.code == 400:  # older accounts reject language_code
            body.pop("language_code")
            r = urllib.request.Request(r.full_url, data=json.dumps(body).encode(), headers=H, method="POST")
            mp3 = urllib.request.urlopen(r, timeout=120).read()
        else:
            print(k, "HTTP", e.code, e.read()[:200]); continue
    subprocess.run(["ssh", "prilavok", f"cat > /opt/prilavok-video/algo/vo_raw/{k}.mp3"], input=mp3, check=True)
    print(k, len(mp3), "bytes", flush=True)
json.dump(TEXT, open(__file__.replace("tts.py", "texts.json"), "w", encoding="utf-8"), ensure_ascii=False)
