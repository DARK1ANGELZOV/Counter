"""Builds the «microphone input» for the voice end-to-end check: a WAV that Chromium plays as a fake microphone.

The phrase is spoken by our own TTS (male voice «Дима», the assistant answers with «Маша»):
  [1.5 s silence] «Енот.» [0.5 s] «Найди перфоратор девольт по самой низкой цене рядом с Сипайлово.» [6 s silence]
Run with the voice service venv (numpy, librosa): /opt/prilavok-voice/.venv/bin/python bench/voice_fixture.py out.wav
"""
from __future__ import annotations

import io
import json
import sys
import urllib.request
import wave

import librosa
import numpy as np

VOICE = "http://127.0.0.1:18996"
WAKE = "Енот."
COMMAND = "Найди перфоратор девольт по самой низкой цене рядом с Сипайлово."


def tts(text: str) -> tuple[int, np.ndarray]:
    req = urllib.request.Request(VOICE + "/tts", data=json.dumps({"text": text, "speaker": 2}).encode(),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=60) as r, wave.open(io.BytesIO(r.read())) as w:
        sr = w.getframerate()
        a = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float32) / 32768.0
    return sr, a


def wake_ok(wake: np.ndarray, sr: int) -> bool:
    """Same recognizer and rules as the browser (bench/wake_eval.py reads them from voice.js)."""
    import os
    sys.path.insert(0, os.path.dirname(__file__))
    import wake_eval as we
    grammar, rule = we.production_config(os.path.join(os.path.dirname(__file__), "..", "app", "ui", "static", "voice.js"))
    a = np.concatenate([np.zeros(int(sr * 0.6), np.float32), wake * 0.8, np.zeros(int(sr * 1.2), np.float32)])
    return we.fires(we.Model(we.MODEL), librosa.resample(a, orig_sr=sr, target_sr=16000), grammar, rule)


def main(out: str, command: str = COMMAND, with_wake: bool = True) -> None:
    sr, cmd = tts(command)
    sil = lambda s: np.zeros(int(sr * s), dtype=np.float32)  # noqa: E731
    parts = [sil(1.5)]
    attempts = 0
    if with_wake:
        # TTS output differs on every call; the chain test needs a «Енот» the browser accepts. How often a «Енот»
        # is missed is measured separately (wake_eval, check V6). The number of attempts is reported.
        for attempts in range(1, 9):
            _, wake = tts(WAKE)
            if wake_ok(wake, sr):
                break
        parts += [wake * 0.8, sil(0.5)]
    audio = np.concatenate([*parts, cmd * 0.8, sil(6.0)])
    audio = librosa.resample(audio, orig_sr=sr, target_sr=48000)
    pcm = (np.clip(audio, -1, 1) * 32767).astype(np.int16)
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(48000)
        w.writeframes(pcm.tobytes())
    print(json.dumps({"file": out, "seconds": round(len(pcm) / 48000, 2), "wake": WAKE if with_wake else None,
                      "wake_attempts": attempts,
                      "command": command}, ensure_ascii=False))


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else COMMAND, "--no-wake" not in sys.argv)
