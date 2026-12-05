"""Background jobs inside the app process: price watches (поручения) and unpaid-order reminders.

Each job is isolated: a failure is logged with its traceback and the loop goes on. The worker keeps a
heartbeat that /readyz checks, so a stuck or dead loop shows up in monitoring instead of silently
stopping auto-purchases. With several app processes, run exactly one worker (see docs/RUNBOOK.md).
"""
from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, field

from fastapi.concurrency import run_in_threadpool

log = logging.getLogger("prilavok.worker")


@dataclass
class WorkerState:
    started_at: float = 0.0
    last_tick_at: float = 0.0
    ticks: int = 0
    failures: dict[str, int] = field(default_factory=dict)
    interval_s: float = 300.0

    def healthy(self, now: float | None = None) -> bool:
        """A tick is due every interval; allow two missed ticks before calling the worker stale."""
        t = time.time() if now is None else now
        ref = self.last_tick_at or self.started_at
        return bool(self.started_at) and t - ref < 3 * self.interval_s


STATE = WorkerState()


def _jobs() -> list[tuple[str, Callable[[], object]]]:
    from app import tg
    from app.orders import watch
    from app.payments import sync
    return [("payments.sync_open", sync.sync_open), ("watch.check_all", watch.check_all),
            ("tg.remind_unpaid", tg.remind_unpaid)]


async def run_once() -> None:
    for name, job in _jobs():
        t0 = time.perf_counter()
        try:
            await run_in_threadpool(job)
        except Exception:
            STATE.failures[name] = STATE.failures.get(name, 0) + 1
            log.exception("job failed", extra={"fields": {"job": name}})
        else:
            log.debug("job done", extra={"fields": {"job": name, "ms": round((time.perf_counter() - t0) * 1000)}})
    STATE.last_tick_at = time.time()
    STATE.ticks += 1


async def loop(interval_s: float) -> None:
    STATE.interval_s = interval_s
    STATE.started_at = time.time()
    log.info("worker started", extra={"fields": {"interval_s": interval_s}})
    while True:
        await asyncio.sleep(interval_s)
        await run_once()
