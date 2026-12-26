"""HTML pages of the web app and demo feeds (static assets are mounted in app.main)."""
from __future__ import annotations

from html import escape

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse, Response

from app.config import get_settings
from app.paths import FEEDS, STATIC

router = APIRouter(include_in_schema=False)
PAGES = ("merchant", "shop", "lab", "experiment", "extension", "verify", "video", "business", "privacy")
_NO_CACHE = {"Cache-Control": "no-cache"}


@router.get("/")
async def index() -> FileResponse:
    return FileResponse(STATIC / "index.html", headers=_NO_CACHE)


@router.get("/en")
async def english() -> RedirectResponse:
    # the English version of the site: the same pages, the language is remembered in the browser (static/i18n.js)
    return RedirectResponse("/?lang=en", status_code=302)


def _page(name: str):  # type: ignore[no-untyped-def]
    async def serve() -> FileResponse:
        return FileResponse(STATIC / f"{name}.html", headers=_NO_CACHE)
    serve.__name__ = f"page_{name}"
    return serve


for _name in PAGES:
    router.add_api_route(f"/{_name}", _page(_name), methods=["GET"])


@router.get("/recommendations")
async def recommendation_rules() -> HTMLResponse:
    """The rules of recommendations with the owner's contacts from the server settings (they are not kept in the public code)."""
    s = get_settings()
    name, mail = escape(s.owner_name.strip()), escape(s.owner_email.strip())
    owner = (f'<p>{name}</p><p>Почта для юридически значимых сообщений: <a href="mailto:{mail}">{mail}</a></p>' if name and mail else
             '<p>Имя владельца и почта для юридически значимых сообщений ещё не опубликованы. Пока напишите в поддержку: '
             f'<a href="https://t.me/{escape(s.telegram_bot_name)}">@{escape(s.telegram_bot_name)}</a>.</p>')
    html = (STATIC / "recommendations.html").read_text(encoding="utf-8").replace("<!--OWNER-->", owner)
    return HTMLResponse(html, headers=_NO_CACHE)


@router.get("/widget.js")
async def widget_js() -> FileResponse:
    return FileResponse(STATIC / "widget.js", media_type="application/javascript", headers={"Cache-Control": "public, max-age=300"})


@router.get("/demo-feeds/{name}")
async def demo_feed(name: str) -> Response:
    path = (FEEDS / name).resolve()
    if path.parent != FEEDS.resolve() or not path.exists() or path.suffix not in (".yml", ".xml"):
        raise HTTPException(404)
    return Response(path.read_bytes(), media_type="application/xml")
