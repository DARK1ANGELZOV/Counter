"""Wake word «Енот»: false-alarm and miss rates of the in-browser recognizer (same Vosk model, same logic).

Phrases are synthesized by our TTS in all three voices; the recognizer is fed in 85 ms chunks like the
browser does. Synthetic speech is a proxy for real voices: the numbers show the effect of a setting,
not the exact rate with real people. Run with the voice venv:
  /opt/prilavok-voice/.venv/bin/python bench/wake_eval.py
"""
from __future__ import annotations

import io
import json
import sys
import urllib.request
import wave

import librosa
import numpy as np
from vosk import KaldiRecognizer, Model, SetLogLevel

SetLogLevel(-1)
MODEL = "/opt/prilavok-voice/vosk-small-ru"
POSITIVE = ["Енот.", "Енот, найди дрель.", "Енот, где дешевле болгарка?", "Енот! Покажи мои заказы.",
            "Енот, я хочу перфоратор девольт."]
# Phrases that sound like «енот» on purpose (the hard case) and ordinary speech.
SIMILAR = ["Нет, это не тот.", "Вот он, на столе.", "Это кот, а не собака.", "Ещё нет, подожди минутку.",
           "Иной вариант тоже подойдёт.", "Он нот не знает.", "А это что такое?", "Енисей — большая река.",
           "Не надо, спасибо."]
ORDINARY = ["Найди перфоратор девольт рядом с Сипайлово. Это разговор без слова для вызова.",
            "Где тут ближайший магазин?", "Перфоратор Зубр стоит восемь тысяч рублей.",
            "Сегодня хорошая погода, пойдём гулять.", "Позвони маме вечером.", "Он сказал: ничего не нужно."]
NEGATIVE = SIMILAR + ORDINARY


def tts(text: str, speaker: int) -> np.ndarray:
    req = urllib.request.Request("http://127.0.0.1:18996/tts", data=json.dumps({"text": text, "speaker": speaker}).encode(),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=60) as r, wave.open(io.BytesIO(r.read())) as w:
        sr = w.getframerate()
        a = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float32) / 32768.0
    a = np.concatenate([np.zeros(int(sr * 0.6), np.float32), a * 0.8, np.zeros(int(sr * 1.2), np.float32)])
    return librosa.resample(a, orig_sr=sr, target_sr=16000)


def fires(model: Model, audio: np.ndarray, grammar: list[str], rule: str) -> bool:
    rec = KaldiRecognizer(model, 16000, json.dumps(grammar, ensure_ascii=False))
    rec.SetWords(True)
    pcm = (audio * 32767).astype(np.int16).tobytes()
    step = 1360 * 2  # 85 ms at 16 kHz
    for i in range(0, len(pcm), step):
        if rec.AcceptWaveform(pcm[i:i + step]):
            res = json.loads(rec.Result())
            if _final_ok(res, rule):
                return True
        else:
            part = json.loads(rec.PartialResult()).get("partial", "")
            if rule == "partial_any" and "енот" in part.split():
                return True
            if rule == "partial_first" and part.split()[:1] == ["енот"]:
                return True
    return _final_ok(json.loads(rec.FinalResult()), rule)


def _final_ok(res: dict, rule: str) -> bool:
    words = res.get("result", [])
    if rule in ("partial_any", "partial_first"):
        return any(w["word"] == "енот" for w in words) if rule == "partial_any" else (words[:1] and words[0]["word"] == "енот")
    if rule.startswith("hybrid:"):  # the browser rule: alone ≥ a, in one breath ≥ b, word at least m seconds long
        a, b, m = (float(x) for x in rule.split(":")[1:])
        return (bool(words) and words[0]["word"] == "енот" and words[0]["conf"] >= (a if len(words) == 1 else b)
                and words[0]["end"] - words[0]["start"] >= m)
    thr = float(rule.split(":")[1])
    return bool(words) and words[0]["word"] == "енот" and words[0]["conf"] >= thr


def production_config(js_path: str) -> tuple[list[str], str]:
    """Grammar and rule exactly as deployed in the browser (app/ui/static/voice.js)."""
    import re
    src = open(js_path, encoding="utf-8").read()
    grammar = json.loads(re.search(r"const WAKE_GRAMMAR = (\[.*?\]);", src).group(1))
    alone = float(re.search(r"const WAKE_CONF = ([0-9.]+);", src).group(1))
    breath = float(re.search(r"const WAKE_CONF_BREATH = ([0-9.]+);", src).group(1))
    min_s = float(re.search(r"const WAKE_MIN_S = ([0-9.]+);", src).group(1))
    return grammar, f"hybrid:{alone}:{breath}:{min_s}"


def main() -> None:
    model = Model(MODEL)
    if "--production" in sys.argv:
        grammar, rule = production_config(sys.argv[sys.argv.index("--production") + 1])
        reps = int(sys.argv[sys.argv.index("--reps") + 1]) if "--reps" in sys.argv else 1
        pos = [(t, s, tts(t, s)) for _ in range(reps) for t in POSITIVE for s in (0, 1, 2)]
        neg = [(t, s, tts(t, s)) for _ in range(reps) for t in NEGATIVE for s in (0, 1, 2)]
        missed = [(t, s) for t, s, a in pos if not fires(model, a, grammar, rule)]
        fa = [(t, s) for t, s, a in neg if fires(model, a, grammar, rule)]
        fa_sim = [x for x in fa if x[0] in SIMILAR]
        fa_ord = [x for x in fa if x[0] in ORDINARY]
        print(json.dumps({"grammar": grammar, "conf": rule, "detected": len(pos) - len(missed), "positives": len(pos),
                          "similar_total": reps * len(SIMILAR) * 3, "ordinary_total": reps * len(ORDINARY) * 3,
                          "fa_similar": fa_sim, "fa_ordinary": fa_ord,
                          "false_alarms": len(fa), "negatives": len(neg), "missed": missed, "false_alarm_phrases": fa,
                          "negative_phrases": NEGATIVE, "positive_phrases": POSITIVE}, ensure_ascii=False))
        return
    pos = [(t, s, tts(t, s)) for t in POSITIVE for s in (0, 1, 2)]
    neg = [(t, s, tts(t, s)) for t in NEGATIVE for s in (0, 1, 2)]
    distractors = ["енот", "нет", "вот", "кот", "тот", "нот", "енисей", "иной", "он", "это", "[unk]"]
    small = ["енот", "нет", "вот", "кот", "тот", "енисей", "[unk]"]
    configs = [("A: [енот], любое «енот» в промежуточном (было)", ["енот", "[unk]"], "partial_any"),
               ("C: + похожие слова, первым словом в промежуточном", distractors, "partial_first")]
    configs += [(f"D{thr}: + похожие слова, первым в итоге, уверенность ≥ {thr}", distractors, f"final:{thr}")
                for thr in (0.5, 0.6, 0.7, 0.8, 0.9)]
    configs += [(f"E{thr}: меньше похожих, первым в итоге, уверенность ≥ {thr}", small, f"final:{thr}") for thr in (0.6, 0.8)]
    out = []
    for name, grammar, rule in configs:
        missed = [(t, s) for t, s, a in pos if not fires(model, a, grammar, rule)]
        hits = len(pos) - len(missed)
        fa = [(t, s) for t, s, a in neg if fires(model, a, grammar, rule)]
        out.append({"config": name, "detected": f"{hits}/{len(pos)}", "false_alarms": f"{len(fa)}/{len(neg)}",
                    "false_alarm_phrases": sorted({t for t, _ in fa})})
        out[-1]["missed"] = missed
        print(f"{name}: «Енот» {hits}/{len(pos)}, ложных {len(fa)}/{len(neg)}; пропуски {missed}; ложные {sorted({t for t, _ in fa})}",
              flush=True)
    if len(sys.argv) > 1:
        with open(sys.argv[1], "w", encoding="utf-8") as f:
            json.dump(out, f, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
