"""Filesystem layout of the deployed app (code is read-only for the service; data/ and the report dirs are writable)."""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STATIC = ROOT / "app" / "ui" / "static"
FEEDS = ROOT / "demo_feeds"
RESULTS = ROOT / "docs" / "results"            # bench / verify reports (written by `make verify`, `make bench`)
VERIFY_SCREENS = ROOT / "docs" / "screens" / "verify"
VOICE_ASSETS = ROOT / "voice_assets"           # vosk-browser + small Russian model for the wake word (46 MB, not in git)
MEDIA = ROOT / "media"                       # demo videos (large, not in git; copied to the server by hand, kept across releases)
TTS_CACHE = ROOT / "data" / "tts_cache"
