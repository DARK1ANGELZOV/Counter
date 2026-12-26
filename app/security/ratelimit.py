"""In-process sliding-window rate limits (one app process behind nginx).

Memory is bounded: stale keys are pruned and the number of tracked keys is capped, so a flood of
distinct addresses cannot grow the tables without limit. With several app processes this moves to
Redis or to nginx `limit_req` (see docs/RUNBOOK.md).
"""
from __future__ import annotations

import threading
import time
from collections import OrderedDict, deque


class RateLimiter:
    def __init__(self, name: str, limit: int, window_s: float = 60.0, max_keys: int = 20_000) -> None:
        self.name, self.limit, self.window_s, self.max_keys = name, limit, window_s, max_keys
        self._hits: OrderedDict[str, deque[float]] = OrderedDict()
        self._lock = threading.Lock()

    def allow(self, key: str, now: float | None = None) -> bool:
        t = time.monotonic() if now is None else now
        with self._lock:
            q = self._hits.pop(key, None) or deque()
            while q and t - q[0] >= self.window_s:
                q.popleft()
            allowed = len(q) < self.limit
            if allowed:
                q.append(t)
            self._hits[key] = q  # most recently used goes last
            while len(self._hits) > self.max_keys:
                self._hits.popitem(last=False)
            return allowed

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()

    def __len__(self) -> int:
        return len(self._hits)


# One limiter per kind of action; limits are per client address per minute.
LIMITS: dict[str, RateLimiter] = {
    lim.name: lim for lim in (
        RateLimiter("ext_check", 60),        # browser extension price checks
        RateLimiter("voice_stt", 30),
        RateLimiter("voice_tts", 60),
        RateLimiter("chat_session", 60),     # new buyer sessions
        RateLimiter("chat_message", 40),     # each message may run the LLM: the costly path
        RateLimiter("manual_tool", 180),     # «без ИИ» mode: cards, quotes and checkout call tools directly
        RateLimiter("client_event", 240),    # analytics beacons
        RateLimiter("experiment", 30),
        RateLimiter("recs", 90),             # personal recommendations: the home page and product cards
        RateLimiter("tg_link", 20),
        RateLimiter("auth", 20),             # VK ID / Yandex ID sign-in starts
    )
}


def reset_all() -> None:
    for lim in LIMITS.values():
        lim.reset()
