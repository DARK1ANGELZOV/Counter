"""HTML pages of the web app and demo feeds (static assets are mounted in app.main)."""
from __future__ import annotations

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse, Response

from app.paths import FEEDS, STATIC

router = APIRouter(include_in_schema=False)
PAGES = ("merchant", "shop", "lab", "experiment", "extension", "verify", "video")
_NO_CACHE = {"Cache-Control": "no-cache"}


@router.get("/")
async def index() -> FileResponse:
    return FileResponse(STATIC / "index.html", headers=_NO_CACHE)


def _page(name: str):  # type: ignore[no-untyped-def]
    async def serve() -> FileResponse:
        return FileResponse(STATIC / f"{name}.html", headers=_NO_CACHE)
    serve.__name__ = f"page_{name}"
    return serve


for _name in PAGES:
    router.add_api_route(f"/{_name}", _page(_name), methods=["GET"])


@router.get("/demo-feeds/{name}")
async def demo_feed(name: str) -> Response:
    path = (FEEDS / name).resolve()
    if path.parent != FEEDS.resolve() or not path.exists() or path.suffix not in (".yml", ".xml"):
        raise HTTPException(404)
    return Response(path.read_bytes(), media_type="application/xml")
