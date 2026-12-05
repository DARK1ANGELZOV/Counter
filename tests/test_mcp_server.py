"""The public MCP server: tools with standard annotations, resources and prompts (needs mcp>=2, as in requirements.lock)."""
from __future__ import annotations

import json
from typing import Any

import pytest

ms = pytest.importorskip("app.mcp.merchant_server", exc_type=ImportError)


@pytest.mark.anyio
async def test_every_tool_is_annotated_and_money_tools_are_not_read_only(env: Any) -> None:
    tl = {t.name: t for t in await ms.server.list_tools()}
    assert {"plan_basket", "watch_price", "my_watches", "cancel_watch", "find_offers", "payment_init"} <= set(tl)
    assert set(tl) == set(ms.ANN)                       # no tool without hints
    for name, t in tl.items():
        assert t.annotations is not None and t.annotations.open_world_hint is False, name
    assert tl["find_offers"].annotations.read_only_hint is True
    for name in ("checkout", "payment_init", "request_return", "watch_price", "cancel_watch"):
        assert tl[name].annotations.read_only_hint is False, name
    assert tl["cancel_watch"].annotations.destructive_hint is True
    # the saved-card tools stay out of MCP: an agent can never charge a card
    assert not {"pay_saved", "watch_price_auto", "saved_methods", "forget_method"} & set(tl)


@pytest.mark.anyio
async def test_resources_and_prompts(env: Any) -> None:
    uris = {str(r.uri) for r in await ms.server.list_resources()}
    assert {"prilavok://policy", "prilavok://shops"} <= uris
    assert any("prilavok://orders/{order_id}" == t.uri_template for t in await ms.server.list_resource_templates())
    policy = list(await ms.server.read_resource("prilavok://policy"))[0].content
    assert "order_id и cart_hash" in policy and "сохранённой картой" in policy
    shops = json.loads(list(await ms.server.read_resource("prilavok://shops"))[0].content)
    assert {s["shop_id"] for s in shops["shops"]} == {"shop-a", "shop-b"}
    names = {p.name for p in await ms.server.list_prompts()}
    assert names == {"buy_for_task", "payment_failed"}
    msg = await ms.server.get_prompt("buy_for_task", {"task": "полить огород", "budget": "3000"})
    text = msg.messages[0].content.text
    assert "полить огород" in text and "max_price" in text and "prilavok://policy" in text
