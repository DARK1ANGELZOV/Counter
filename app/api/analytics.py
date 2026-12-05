"""Product analytics: client-side events (whitelisted names, scalar props only) and the A/B experiment."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field

from app import db
from app.api.deps import rate_limited
from app.errors import PrilavokError

router = APIRouter(prefix="/api", tags=["analytics"])
MAX_PROPS, MAX_PROP_CHARS = 20, 200


class EventIn(BaseModel):
    name: str = Field(max_length=60)
    session_id: str | None = Field(default=None, max_length=40)
    props: dict[str, Any] = {}


class ExpStart(BaseModel):
    participant: str = Field(min_length=1, max_length=40)
    arm: str = Field(pattern="^[AB]$")
    task_id: str = Field(max_length=40)


class ExpFinish(BaseModel):
    report: dict[str, Any] = {}
    ratings: dict[str, int] = {}


def clean_props(props: dict[str, Any]) -> dict[str, Any]:
    """Only scalars, at most 20 keys, strings cut to 200 chars: the event table never stores free-form blobs."""
    out = {str(k)[:40]: v for k, v in list(props.items())[:MAX_PROPS] if isinstance(v, (int, float, str, bool)) or v is None}
    return {k: (v[:MAX_PROP_CHARS] if isinstance(v, str) else v) for k, v in out.items()}


@router.post("/events", dependencies=[Depends(rate_limited("client_event"))])
async def client_event(body: EventIn) -> dict[str, Any]:
    from app.agents import buyer_agent
    from app.analytics import events as ev
    if body.name not in ev.CLIENT_EVENTS:
        raise HTTPException(400, "unknown event")
    props = clean_props(body.props)
    buyer = None
    if body.session_id:
        try:
            buyer = (await run_in_threadpool(buyer_agent.load_session, body.session_id))["buyer_id"]
        except PrilavokError:
            buyer = None
    shop = props.pop("shop_id", None)
    order = props.pop("order_id", None)
    await run_in_threadpool(lambda: ev.track(body.name, buyer_id=buyer, session_id=body.session_id,
                                             channel="web", shop_id=str(shop) if shop else None,
                                             order_id=str(order) if order else None, **props))
    return {"ok": True}


@router.post("/exp/start", dependencies=[Depends(rate_limited("experiment"))])
async def exp_start(body: ExpStart) -> dict[str, Any]:
    from app.agents import buyer_agent
    from app.analytics import events as ev

    def _start() -> dict[str, Any]:
        with db.connect() as conn:
            tid = conn.execute("INSERT INTO experiment_tasks(participant,arm,task_id,started_at) VALUES (?,?,?,?)",
                               (body.participant, body.arm, body.task_id, db.now())).lastrowid
        out: dict[str, Any] = {"task_run_id": tid}
        if body.arm == "B":
            sess = buyer_agent.new_session()
            with db.connect() as conn:
                conn.execute("UPDATE chat_sessions SET experiment_task_id=? WHERE session_id=?", (tid, sess["session_id"]))
                conn.execute("UPDATE experiment_tasks SET session_id=? WHERE id=?", (sess["session_id"], tid))
            out["session_id"] = sess["session_id"]
        ev.track("experiment_task_started", session_id=out.get("session_id"), arm=body.arm, task_id=body.task_id)
        return out
    return await run_in_threadpool(_start)


@router.post("/exp/{run_id}/finish", dependencies=[Depends(rate_limited("experiment"))])
async def exp_finish(run_id: int, body: ExpFinish) -> dict[str, Any]:
    from app.analytics import events as ev
    rep = {k: (v[:300] if isinstance(v, str) else v) for k, v in list(body.report.items())[:12]}
    rat = {k: max(1, min(5, int(v))) for k, v in body.ratings.items() if k in ("csat", "reuse", "quality")}

    def _fin() -> None:
        with db.connect() as conn:
            conn.execute("UPDATE experiment_tasks SET finished_at=?, report_json=?, ratings_json=? WHERE id=? "
                         "AND finished_at IS NULL", (db.now(), db.dumps(rep), db.dumps(rat), run_id))
        ev.track("experiment_task_finished", run_id=run_id, csat=rat.get("csat"), reuse=rat.get("reuse"),
                 quality=rat.get("quality"))
    await run_in_threadpool(_fin)
    return {"ok": True}
