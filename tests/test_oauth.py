"""Sign-in with VK ID / Yandex ID: PKCE is used, the state is single-use and bound to the session, a new account is
linked to the current buyer, an already-linked account brings its buyer back on another device."""
from __future__ import annotations

from typing import Any
from urllib.parse import parse_qs, urlparse

import httpx
import pytest


@pytest.fixture()
def providers(env: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    from app.auth import oauth
    from app.config import get_settings
    s = get_settings()
    monkeypatch.setattr(s, "vk_client_id", "vk-app-1")
    monkeypatch.setattr(s, "yandex_client_id", "ya-app-1")
    monkeypatch.setattr(s, "yandex_client_secret", "ya-secret")
    seen: list[httpx.Request] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(req)
        if req.url.host == "id.vk.ru" and req.url.path == "/oauth2/auth":
            form = parse_qs(req.content.decode())
            if form.get("code") == ["bad"]:
                return httpx.Response(400, json={"error": "invalid_grant", "error_description": "code expired"})
            return httpx.Response(200, json={"access_token": "vk-at", "user_id": 777})
        if req.url.host == "id.vk.ru" and req.url.path == "/oauth2/user_info":
            return httpx.Response(200, json={"user": {"user_id": "777", "first_name": "Анна", "last_name": "К.", "avatar": "https://vk/a.jpg"}})
        if req.url.host == "oauth.yandex.ru":
            return httpx.Response(200, json={"access_token": "ya-at"})
        if req.url.host == "login.yandex.ru":
            assert req.headers["Authorization"] == "OAuth ya-at"
            return httpx.Response(200, json={"id": "y-55", "display_name": "anna", "default_avatar_id": "123/abc", "is_avatar_empty": False})
        return httpx.Response(404)
    monkeypatch.setattr(oauth, "TRANSPORT", httpx.MockTransport(handler))
    return {"seen": seen}


def _state(url: str) -> dict[str, str]:
    return {k: v[0] for k, v in parse_qs(urlparse(url).query).items()}


def test_only_configured_providers_are_offered(env: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    from app.auth import oauth
    from app.config import get_settings
    from app.errors import NotConfigured
    monkeypatch.setattr(get_settings(), "vk_client_id", "")
    monkeypatch.setattr(get_settings(), "yandex_client_id", "")
    assert oauth.configured() == []
    with pytest.raises(NotConfigured):
        oauth.start("vk", "s_x")


def test_vk_links_the_current_buyer_with_pkce(providers: dict[str, Any]) -> None:
    import base64
    import hashlib

    from app.agents import buyer_agent
    from app.auth import oauth
    s = buyer_agent.new_session("web:anna")
    q = _state(oauth.start("vk", s["session_id"]))
    assert q["code_challenge_method"] == "S256" and q["redirect_uri"].endswith("/auth/vk/callback") and q["scope"] == "vkid.personal_info"
    r = oauth.finish("vk", "c1", q["state"], device_id="dev-1")
    assert r == {"session_id": s["session_id"], "buyer_id": "web:anna", "linked": "new", "name": "Анна К."}
    form = parse_qs(providers["seen"][0].content.decode())
    verifier = form["code_verifier"][0]
    assert base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode() == q["code_challenge"]
    assert form["device_id"] == ["dev-1"]
    assert oauth.accounts("web:anna")[0]["name"] == "Анна К."


def test_state_is_single_use(providers: dict[str, Any]) -> None:
    from app.agents import buyer_agent
    from app.auth import oauth
    s = buyer_agent.new_session("web:b")
    q = _state(oauth.start("vk", s["session_id"]))
    with pytest.raises(oauth.AuthFailed):
        oauth.finish("vk", "bad", q["state"], device_id="d")      # the provider refused the code
    with pytest.raises(oauth.AuthFailed):
        oauth.finish("vk", "c1", q["state"], device_id="d")       # the same state cannot be replayed
    with pytest.raises(oauth.AuthFailed):
        oauth.finish("yandex", "c1", "forged-state")
    assert oauth.accounts("web:b") == []


def test_linked_account_returns_its_buyer_on_another_device(providers: dict[str, Any]) -> None:
    from app.agents import buyer_agent
    from app.auth import oauth
    first = buyer_agent.new_session("web:owner")
    q = _state(oauth.start("yandex", first["session_id"]))
    assert q["scope"] == "login:info login:avatar"
    assert oauth.finish("yandex", "c", q["state"])["linked"] == "new"
    other = buyer_agent.new_session()                              # a new phone: a fresh anonymous buyer
    q2 = _state(oauth.start("yandex", other["session_id"]))
    r = oauth.finish("yandex", "c", q2["state"])
    assert r["linked"] == "existing" and r["buyer_id"] == "web:owner" and r["session_id"] != other["session_id"]
    assert buyer_agent.load_session(r["session_id"])["buyer_id"] == "web:owner"
    acc = oauth.accounts("web:owner")[0]
    assert acc["avatar"] == "https://avatars.yandex.net/get-yapic/123/abc/islands-68"
    assert oauth.unlink("web:owner", "yandex") == 1 and oauth.accounts("web:owner") == []


def test_callback_hands_the_session_back_in_the_fragment(providers: dict[str, Any]) -> None:
    pytest.importorskip("mcp.server.mcpserver")
    from fastapi.testclient import TestClient

    from app.agents import buyer_agent
    from app.main import app
    s = buyer_agent.new_session("web:c")
    c = TestClient(app)   # no lifespan: the worker and logging setup stay out of this test
    url = c.post("/api/auth/vk/start", json={"session_id": s["session_id"]}).json()["url"]
    st = _state(url)["state"]
    r = c.get(f"/auth/vk/callback?code=c1&state={st}&device_id=d", follow_redirects=False)
    assert r.status_code == 302 and r.headers["location"] == f"/#login={s['session_id']}&via=vk&linked=new"
    r = c.get("/auth/vk/callback?error=access_denied", follow_redirects=False)
    assert r.headers["location"] == "/#login_error=cancelled"
    assert c.get(f"/api/auth/{s['session_id']}/me").json()["accounts"][0]["provider"] == "vk"
    assert c.post("/api/auth/vk/start", json={"session_id": "s_unknown"}).status_code == 404
