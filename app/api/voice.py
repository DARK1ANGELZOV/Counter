"""Voice assistant «Енот»: proxy to the local voice service (STT faster-whisper, TTS dialogs-ru-vits2).
Audio is never stored; synthesized replies are cached by text."""
from __future__ import annotations

import hashlib
import time
from typing import Any

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import Response
from pydantic import BaseModel, Field

from app.api.deps import rate_limited
from app.config import get_settings
from app.paths import TTS_CACHE

router = APIRouter(prefix="/api/voice", tags=["voice"])
MAX_WAV_BYTES = 3_000_000
_UP_TTL_S = 15.0
_up_cache: dict[str, float] = {"at": 0.0, "ok": 0.0}


def voice_up() -> bool:
    """Is the voice service ready? Cached for 15 s; if it is down, the feature is simply hidden in the UI."""
    if time.monotonic() - _up_cache["at"] < _UP_TTL_S:
        return bool(_up_cache["ok"])
    try:
        ok = httpx.get(get_settings().voice_url + "/health", timeout=1.5).json().get("stt_loaded") is True
    except (httpx.HTTPError, ValueError):
        ok = False
    _up_cache.update(at=time.monotonic(), ok=float(ok))
    return ok


@router.post("/stt", dependencies=[Depends(rate_limited("voice_stt"))])
async def voice_stt(request: Request) -> dict[str, Any]:
    """Speech → text. Body: WAV (PCM 16 bit) of one phrase."""
    from app.analytics import events as ev
    raw = await request.body()
    if not raw or len(raw) > MAX_WAV_BYTES:
        raise HTTPException(413 if raw else 400, "Нужна запись фразы (WAV до 3 МБ)")
    try:
        async with httpx.AsyncClient(timeout=40) as c:
            r = await c.post(get_settings().voice_url + "/stt", content=raw)
    except httpx.HTTPError:
        raise HTTPException(503, "Распознавание речи сейчас недоступно") from None
    if r.status_code != 200:
        raise HTTPException(r.status_code, r.json().get("detail", "ошибка распознавания"))
    out = r.json()
    await run_in_threadpool(lambda: ev.track("voice_command", channel="voice", audio_s=out.get("audio_s"),
                                             stt_ms=out.get("ms"), words=len(out.get("text", "").split())))
    return out


class TTSIn(BaseModel):
    text: str = Field(min_length=1, max_length=600)
    speaker: int = Field(default=0, ge=0, le=2)


@router.post("/tts", dependencies=[Depends(rate_limited("voice_tts"))])
async def voice_tts(body: TTSIn) -> Response:
    """Text → speech. Only assistant replies are voiced; results are cached by (speaker, text)."""
    key = hashlib.sha256(f"{body.speaker}|{body.text}".encode()).hexdigest()[:32]
    path = TTS_CACHE / f"{key}.wav"
    if path.exists():
        return Response(path.read_bytes(), media_type="audio/wav", headers={"X-Cache": "hit"})
    try:
        async with httpx.AsyncClient(timeout=40) as c:
            r = await c.post(get_settings().voice_url + "/tts", json={"text": body.text, "speaker": body.speaker})
    except httpx.HTTPError:
        raise HTTPException(503, "Синтез речи сейчас недоступен") from None
    if r.status_code != 200:
        raise HTTPException(r.status_code, "ошибка синтеза речи")
    TTS_CACHE.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_bytes(r.content)
    tmp.replace(path)  # atomic: a concurrent reader never gets half a file
    return Response(r.content, media_type="audio/wav", headers={"X-Cache": "miss", "X-RTF": r.headers.get("x-rtf", "")})
