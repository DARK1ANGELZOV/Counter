"""Buyer sign-in with VK ID and Yandex ID (OAuth 2.1 authorization code + PKCE S256).

Why: a buyer of Прилавок is a session id kept by the browser. Signing in links that buyer to an external account,
so on another device or after clearing the browser the same buyer comes back: orders, saved cards (only their
YooKassa ids), price watches and returns. Nothing else changes: money still moves only after the buyer confirms.

What is read from the provider: the account id, the display name and the avatar URL. No e-mail, phone or friends.
What is stored: (provider, subject) → buyer_id, name, avatar. Tokens of the provider are used once and dropped.

Flow:
  start(provider, session_id) → authorize URL (state + PKCE verifier saved for 10 minutes, bound to the session)
  finish(provider, code, state, device_id) → the session id the browser should use:
     • account already linked → a new session of the linked buyer (another device signs in)
     • not linked yet        → link it to the buyer of the session that started the flow (nothing moves)
Endpoints (VKCOM/vkid-web-sdk; yandex.ru/dev/id):
  VK ID:  https://id.vk.ru/authorize · POST https://id.vk.ru/oauth2/auth · POST https://id.vk.ru/oauth2/user_info
  Yandex: https://oauth.yandex.ru/authorize · POST https://oauth.yandex.ru/token · GET https://login.yandex.ru/info
"""
from __future__ import annotations

import base64
import hashlib
import secrets
from typing import Any
from urllib.parse import urlencode

import httpx

from app.config import get_settings
from app.db import connect, now
from app.errors import NotConfigured, NotFound, PrilavokError

STATE_TTL_S = 600
TRANSPORT: httpx.BaseTransport | None = None   # tests put an httpx.MockTransport here
PROVIDERS = ("vk", "yandex")
TITLES = {"vk": "VK ID", "yandex": "Яндекс ID"}


class AuthFailed(PrilavokError):
    code = "AUTH_FAILED"
    http_status = 400


def _cfg(provider: str) -> tuple[str, str]:
    s = get_settings()
    if provider == "vk":
        return s.vk_client_id, s.vk_client_secret
    if provider == "yandex":
        return s.yandex_client_id, s.yandex_client_secret
    raise NotFound("Неизвестный способ входа")


def configured() -> list[dict[str, str]]:
    """Providers whose client id is set: the page shows a button only for these."""
    return [{"id": p, "title": TITLES[p]} for p in PROVIDERS if _cfg(p)[0]]


def redirect_uri(provider: str) -> str:
    return get_settings().public_base_url.rstrip("/") + f"/auth/{provider}/callback"


def _challenge(verifier: str) -> str:
    return base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()


def start(provider: str, session_id: str) -> str:
    client_id, _ = _cfg(provider)
    if not client_id:
        raise NotConfigured(f"Вход через {TITLES.get(provider, provider)} не настроен")
    state, verifier = secrets.token_urlsafe(24), secrets.token_urlsafe(48)
    with connect() as conn:
        conn.execute("DELETE FROM oauth_states WHERE created_at < ?", (now() - STATE_TTL_S,))
        conn.execute("INSERT INTO oauth_states(state,provider,verifier,session_id,created_at) VALUES (?,?,?,?,?)",
                     (state, provider, verifier, session_id, now()))
    q = {"response_type": "code", "client_id": client_id, "redirect_uri": redirect_uri(provider), "state": state,
         "code_challenge": _challenge(verifier), "code_challenge_method": "S256"}
    if provider == "vk":
        return "https://id.vk.ru/authorize?" + urlencode({**q, "scope": "vkid.personal_info"})
    return "https://oauth.yandex.ru/authorize?" + urlencode({**q, "scope": "login:info login:avatar", "force_confirm": "no"})


def _http() -> httpx.Client:
    return httpx.Client(timeout=10.0, transport=TRANSPORT)


def _profile(provider: str, code: str, verifier: str, state: str, device_id: str | None) -> dict[str, str]:
    client_id, secret = _cfg(provider)
    with _http() as c:
        if provider == "vk":
            if not device_id:
                raise AuthFailed("VK ID не передал device_id")
            form = {"grant_type": "authorization_code", "code": code, "code_verifier": verifier, "client_id": client_id,
                    "device_id": device_id, "redirect_uri": redirect_uri("vk"), "state": state}
            tok = c.post("https://id.vk.ru/oauth2/auth", data=form).json()
            if not tok.get("access_token"):
                raise AuthFailed("VK ID не выдал доступ: " + str(tok.get("error_description") or tok.get("error") or "нет токена"))
            info = c.post("https://id.vk.ru/oauth2/user_info", data={"client_id": client_id, "access_token": tok["access_token"]}).json()
            u = info.get("user") or {}
            sub = str(u.get("user_id") or tok.get("user_id") or "")
            name = " ".join(x for x in (u.get("first_name"), u.get("last_name")) if x)
            return {"subject": sub, "name": name, "avatar": str(u.get("avatar") or "")}
        form = {"grant_type": "authorization_code", "code": code, "code_verifier": verifier, "client_id": client_id}
        if secret:
            form["client_secret"] = secret
        tok = c.post("https://oauth.yandex.ru/token", data=form).json()
        if not tok.get("access_token"):
            raise AuthFailed("Яндекс ID не выдал доступ: " + str(tok.get("error_description") or tok.get("error") or "нет токена"))
        u = c.get("https://login.yandex.ru/info", params={"format": "json"},
                  headers={"Authorization": "OAuth " + tok["access_token"]}).json()
        ava = u.get("default_avatar_id")
        return {"subject": str(u.get("id") or ""), "name": str(u.get("display_name") or u.get("real_name") or ""),
                "avatar": f"https://avatars.yandex.net/get-yapic/{ava}/islands-68" if ava and not u.get("is_avatar_empty") else ""}


def finish(provider: str, code: str, state: str, device_id: str | None = None) -> dict[str, Any]:
    with connect() as conn:
        row = conn.execute("SELECT * FROM oauth_states WHERE state=? AND provider=?", (state, provider)).fetchone()
        conn.execute("DELETE FROM oauth_states WHERE state=?", (state,))   # one use, whatever happens next
    if row is None or row["created_at"] < now() - STATE_TTL_S:
        raise AuthFailed("Ссылка входа устарела, нажмите «Войти» ещё раз")
    try:
        prof = _profile(provider, code, row["verifier"], state, device_id)
    except httpx.HTTPError as e:
        raise AuthFailed(f"{TITLES[provider]} не ответил: {type(e).__name__}") from e
    except ValueError as e:
        raise AuthFailed(f"{TITLES[provider]} вернул непонятный ответ") from e
    if not prof["subject"]:
        raise AuthFailed(f"{TITLES[provider]} не вернул идентификатор аккаунта")
    from app.agents import buyer_agent
    with connect() as conn:
        linked = conn.execute("SELECT buyer_id FROM buyer_accounts WHERE provider=? AND subject=?",
                              (provider, prof["subject"])).fetchone()
        sess = conn.execute("SELECT buyer_id FROM chat_sessions WHERE session_id=?", (row["session_id"],)).fetchone()
    if linked:
        buyer = linked["buyer_id"]
        with connect() as conn:
            conn.execute("UPDATE buyer_accounts SET name=?, avatar=?, last_login_at=? WHERE provider=? AND subject=?",
                         (prof["name"], prof["avatar"], now(), provider, prof["subject"]))
        same = sess is not None and sess["buyer_id"] == buyer
        sid = row["session_id"] if same else buyer_agent.new_session(buyer)["session_id"]
        return {"session_id": sid, "buyer_id": buyer, "linked": "existing", "name": prof["name"]}
    if sess is None:
        raise AuthFailed("Сессия, с которой начался вход, не найдена: откройте Прилавок и нажмите «Войти» ещё раз")
    with connect() as conn:
        conn.execute("INSERT INTO buyer_accounts(provider,subject,buyer_id,name,avatar,created_at,last_login_at) VALUES (?,?,?,?,?,?,?)",
                     (provider, prof["subject"], sess["buyer_id"], prof["name"], prof["avatar"], now(), now()))
    return {"session_id": row["session_id"], "buyer_id": sess["buyer_id"], "linked": "new", "name": prof["name"]}


def accounts(buyer_id: str) -> list[dict[str, Any]]:
    with connect() as conn:
        rows = conn.execute("SELECT provider,name,avatar,last_login_at FROM buyer_accounts WHERE buyer_id=? ORDER BY last_login_at DESC",
                            (buyer_id,)).fetchall()
    return [{"provider": r["provider"], "title": TITLES.get(r["provider"], r["provider"]), "name": r["name"], "avatar": r["avatar"]} for r in rows]


def unlink(buyer_id: str, provider: str) -> int:
    with connect() as conn:
        return conn.execute("DELETE FROM buyer_accounts WHERE buyer_id=? AND provider=?", (buyer_id, provider)).rowcount
