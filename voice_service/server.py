"""Prilavok voice service: speech-to-text (faster-whisper) and text-to-speech (dialogs-ru-vits2).

Runs on 127.0.0.1 only, in its own venv (/opt/prilavok-voice) with its own memory limit; the main
app proxies to it. Audio is processed in memory and never written to disk or logged.

TTS model: frappuccino/dialogs-ru-vits2 (OpenRAIL), code from the HF Space frappuccino/dialogs-ru-tts.
STT model: faster-whisper "small" (MIT), int8 on CPU.
"""
from __future__ import annotations

import io
import os
import sys
import threading
import time
import wave

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field

SPACE = os.environ.get("VOICE_TTS_SPACE", "/opt/prilavok-voice/space")
WHISPER_DIR = os.environ.get("VOICE_WHISPER_DIR", "/opt/prilavok-voice/whisper")
WHISPER_SIZE = os.environ.get("VOICE_WHISPER_SIZE", "small")
THREADS = int(os.environ.get("VOICE_THREADS", "6"))
# Bias recognition toward the shop vocabulary (brands, place names). Not a list of answers.
PROMPT = os.environ.get("VOICE_STT_PROMPT", "Енот, перфоратор, шуруповёрт, болгарка, бур SDS-plus, DeWalt, Makita, "
                        "Bosch, Интерскол, Зубр, Вихрь, Metabo, Уфа, Башкортостан, Сипайлово, Черниковка, "
                        "Октябрьский район, самовывоз, доставка, рублей.")

sys.path.insert(0, SPACE)
import numpy as np  # noqa: E402
import torch  # noqa: E402

torch.set_num_threads(THREADS)

app = FastAPI(title="prilavok-voice")
_tts = None
_stt = None
_tts_lock = threading.Lock()
_stt_lock = threading.Lock()


def tts_model():
    global _tts
    if _tts is None:
        cwd = os.getcwd()
        os.chdir(SPACE)  # the Space code resolves its text/ package relative to itself
        try:
            from tts import DialogsTTS
            _tts = DialogsTTS()
        finally:
            os.chdir(cwd)
    return _tts


def stt_model():
    global _stt
    if _stt is None:
        from faster_whisper import WhisperModel
        _stt = WhisperModel(WHISPER_SIZE, device="cpu", compute_type="int8", cpu_threads=THREADS,
                            download_root=WHISPER_DIR)
    return _stt


class TTSIn(BaseModel):
    text: str = Field(min_length=1, max_length=800)
    speaker: int = Field(default=0, ge=0, le=2)
    emotion: int = Field(default=0, ge=0, le=12)
    speed: float = Field(default=1.0, ge=0.6, le=1.6)


@app.post("/tts")
def tts(body: TTSIn) -> Response:
    t0 = time.monotonic()
    with _tts_lock:
        try:
            sr, audio, used = tts_model().synthesize(body.text, speaker_id=body.speaker, emotion_id=body.emotion,
                                                     length_scale=1.0 / body.speed)
        except ValueError as e:
            raise HTTPException(400, str(e)) from None
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(audio.tobytes())
    ms = int((time.monotonic() - t0) * 1000)
    dur = len(audio) / sr
    return Response(buf.getvalue(), media_type="audio/wav",
                    headers={"X-Synth-Ms": str(ms), "X-Audio-S": f"{dur:.2f}", "X-RTF": f"{ms / 1000 / max(dur, 0.01):.2f}"})


def _wav_16k(raw: bytes) -> np.ndarray:
    """PCM WAV (any rate, mono/stereo, 16-bit) → float32 mono 16 kHz. Only WAV is accepted: the browser encodes it."""
    try:
        with wave.open(io.BytesIO(raw)) as w:
            sr, ch, width, frames = w.getframerate(), w.getnchannels(), w.getsampwidth(), w.readframes(w.getnframes())
    except (wave.Error, EOFError):
        raise HTTPException(415, "нужен WAV (PCM 16 бит)") from None
    if width != 2:
        raise HTTPException(415, "нужен WAV PCM 16 бит")
    a = np.frombuffer(frames, dtype=np.int16).astype(np.float32) / 32768.0
    if ch > 1:
        a = a.reshape(-1, ch).mean(axis=1)
    if sr != 16000:
        import librosa
        a = librosa.resample(a, orig_sr=sr, target_sr=16000)
    if len(a) > 16000 * 30:
        raise HTTPException(413, "фраза длиннее 30 секунд")
    return a.astype(np.float32)


@app.post("/stt")
async def stt(request: Request) -> dict:
    raw = await request.body()
    if not raw or len(raw) > 3_000_000:
        raise HTTPException(413 if raw else 400, "аудио пустое или больше 3 МБ")
    t0 = time.monotonic()
    audio = _wav_16k(raw)
    with _stt_lock:
        segments, info = stt_model().transcribe(audio, language="ru", beam_size=5, vad_filter=True,
                                                initial_prompt=PROMPT, condition_on_previous_text=False)
        text = " ".join(s.text.strip() for s in segments).strip()
    return {"text": text, "audio_s": round(info.duration, 2), "ms": int((time.monotonic() - t0) * 1000)}


@app.get("/health")
def health() -> dict:
    return {"tts_loaded": _tts is not None, "stt_loaded": _stt is not None}


@app.on_event("startup")
def warm() -> None:
    def _load() -> None:
        tts_model()
        stt_model()
    threading.Thread(target=_load, daemon=True).start()
