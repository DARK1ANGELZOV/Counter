"""Voice-over with ElevenLabs (voice «Stanislav» from the Voice Library), checked by our own speech recognition.
Key: /opt/prilavok-video/.eleven_key (chmod 600) — never printed. Writes vo/lNN.wav + vo/meta.json (VITS2 originals → vo_vits/).
"""
from __future__ import annotations

import difflib
import json
import re
import shutil
import subprocess
from pathlib import Path

import httpx

HERE = Path("/opt/prilavok-video")
KEY = (HERE / ".eleven_key").read_text().strip()
API = "https://api.elevenlabs.io"
H = {"xi-api-key": KEY}
VO_AT = {"l01": .8, "l02": 6.4, "l03": 10.6, "l04": 14.6, "l05": 20.0, "l06": 26.9, "l07": 34.8, "l08": 41.6,
         "l09": 53.6, "l10": 57.0, "l11": 63.9, "l12": 70.0, "l13": 76.0, "l14": 82.8}
END = 87.0
# what is said (spelled for speech) — subtitles keep their own spelling in render.py
TEXT = {
    "l01": "Один и тот же товар в разных магазинах стоит по-разному. А с доставкой — тем более.",
    "l02": "Сравнивать вручную — это десяток вкладок и полчаса времени.",
    "l03": "Знакомьтесь: Прилавок. Умный помощник для покупок.",
    "l04": "Привет! Я Енот. Скажите, что нужно, — а я найду, где дешевле.",
    "l05": "Пишете задачу своими словами. Например: собери для дачи триммер, шланг и колонку до пятнадцати тысяч.",
    "l06": "Енот ищет сразу во всех подключённых магазинах, считает итог с доставкой и раскладывает покупку так, чтобы вышло дешевле.",
    "l07": "Цену считает магазин, а не нейросеть. Сумма фиксируется до оплаты, и помощник не может её изменить.",
    "l08": "Оплачиваете вы сами — на защищённой странице ЮКассы. Без вашего подтверждения ничего не покупается.",
    "l09": "Дорого сейчас? Поручите Еноту следить за ценой.",
    "l10": "Как только подешевеет — сразу напишу в Телеграм!",
    "l11": "Магазины получают новых покупателей и видят спрос: сколько людей ждут товар и по какой цене.",
    "l12": "А любой агент с искусственным интеллектом может работать с Прилавком по протоколу эм-си-пи.",
    "l13": "Всё это работает на живом сервере: семьдесят из семидесяти автоматических проверок пройдены.",
    "l14": "Прилавок. Находим дешевле — решаете вы.",
}
ENOT = {"l04", "l10"}
norm = lambda s: re.sub(r"[^а-яё0-9 ]", "", s.lower().replace("ё", "е"))


def find_voice(c: httpx.Client) -> str:
    mine = c.get(f"{API}/v1/voices", headers=H).json().get("voices", [])
    for v in mine:
        if "stanislav" in v["name"].lower():
            return v["voice_id"]
    r = c.get(f"{API}/v1/shared-voices", headers=H, params={"search": "Stanislav", "page_size": 30}).json()
    cands = [v for v in r.get("voices", []) if "stanislav" in v["name"].lower()]
    cands.sort(key=lambda v: (v.get("language") != "ru", -(v.get("cloned_by_count") or 0)))
    if not cands:
        raise SystemExit("Голос Stanislav не найден в библиотеке ElevenLabs")
    v = cands[0]
    print("voice:", v["name"], v.get("language"), v.get("accent"), v.get("description", "")[:80])
    c.post(f"{API}/v1/voices/add/{v['public_owner_id']}/{v['voice_id']}", headers=H, json={"new_name": v["name"]}).raise_for_status()
    return v["voice_id"]


def synth(c: httpx.Client, vid: str, text: str, enot: bool, speed: float) -> bytes:
    body = {"text": text, "model_id": "eleven_multilingual_v2", "language_code": "ru",
            "voice_settings": {"stability": .4 if enot else .55, "similarity_boost": .8, "style": .45 if enot else .15,
                               "use_speaker_boost": True, "speed": speed}}
    r = c.post(f"{API}/v1/text-to-speech/{vid}", headers=H, params={"output_format": "mp3_44100_128"}, json=body, timeout=120)
    if r.status_code == 400 and "language_code" in r.text:
        body.pop("language_code")
        r = c.post(f"{API}/v1/text-to-speech/{vid}", headers=H, params={"output_format": "mp3_44100_128"}, json=body, timeout=120)
    if r.status_code != 200:
        raise SystemExit(f"ElevenLabs {r.status_code}: {r.text[:300]}")
    return r.content


def to_wav(mp3: bytes, out: Path) -> float:
    tmp = out.with_suffix(".mp3")
    tmp.write_bytes(mp3)
    # trim leading/trailing silence so the timeline places speech exactly
    subprocess.run([str(HERE / "ffmpeg"), "-v", "error", "-y", "-i", str(tmp), "-af",
                    "silenceremove=start_periods=1:start_threshold=-45dB,areverse,silenceremove=start_periods=1:start_threshold=-45dB,areverse",
                    "-ar", "44100", "-ac", "1", str(out)], check=True)
    tmp.unlink()
    p = subprocess.run([str(HERE / "ffmpeg"), "-i", str(out)], capture_output=True, text=True).stderr
    h, m, s = re.search(r"Duration: (\d+):(\d+):([\d.]+)", p).groups()
    return int(h) * 3600 + int(m) * 60 + float(s)


def main() -> None:
    vo = HERE / "vo"
    bak = HERE / "vo_vits"
    if not bak.exists():
        shutil.copytree(vo, bak)
    keys = list(VO_AT)
    meta = {}
    with httpx.Client(timeout=60) as c:
        vid = find_voice(c)
        for i, k in enumerate(keys):
            slot = (VO_AT[keys[i + 1]] if i + 1 < len(keys) else END) - VO_AT[k] - .25
            speed, best = 1.0, None
            for _ in range(3):
                d = to_wav(synth(c, vid, TEXT[k], k in ENOT, speed), vo / f"{k}.wav")
                raw = (vo / f"{k}.wav").read_bytes()
                heard = httpx.post("http://127.0.0.1:18996/stt", content=subprocess.run(
                    [str(HERE / "ffmpeg"), "-v", "error", "-i", str(vo / f"{k}.wav"), "-ar", "16000", "-f", "wav", "-"],
                    capture_output=True, check=True).stdout, headers={"Content-Type": "audio/wav"}, timeout=120).json().get("text", "")
                match = difflib.SequenceMatcher(None, norm(TEXT[k]), norm(heard)).ratio()
                best = {"text": TEXT[k], "speaker": 1 if k in ENOT else 2, "dur": round(d, 2), "heard": heard,
                        "match": round(match, 2), "speed": speed, "voice": "elevenlabs:Stanislav"}
                (vo / f"{k}.best.wav").write_bytes(raw) if match >= .85 and d <= slot else None
                if d <= slot and match >= .85:
                    break
                speed = round(min(1.2, max(speed, d / slot * 1.03)), 2) if d > slot else speed
            if (vo / f"{k}.best.wav").exists():
                (vo / f"{k}.best.wav").replace(vo / f"{k}.wav")
            meta[k] = best
            print(k, best["dur"], "/", round(slot, 2), "match", best["match"], "speed", best["speed"], "|", heard, flush=True)
    (vo / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1))
    print("total", round(sum(m["dur"] for m in meta.values()), 1))


if __name__ == "__main__":
    main()
