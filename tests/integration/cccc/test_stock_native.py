"""Qualify passive Actors and native messaging on an unmodified CCCC daemon."""

from __future__ import annotations

import asyncio
import json
import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from houmao_cccc.client import ProviderError
from tests.integration.cccc.stock_fixture import StockProvider


@pytest.fixture
def stock() -> Iterator[StockProvider]:
    """Require an explicit binary and create an owned short private home."""
    selected = os.environ.get("HOUMAO_CCCC_STOCK_BINARY")
    if not selected:
        pytest.skip("Select HOUMAO_CCCC_STOCK_BINARY for real stock daemon qualification")
    root = Path(__file__).resolve().parents[3] / "tmp" / "cccc-stock"
    root.mkdir(parents=True, exist_ok=True)
    provider = StockProvider(Path(selected), root)
    try:
        provider.start()
        yield provider
    finally:
        provider.stop()


def test_passive_actor_messaging_and_stream(stock: StockProvider) -> None:
    """Exchange exact native chat, replies and deferred Mail without runtime ownership."""

    async def exercise() -> None:
        """Verify source identities, original bytes, status and cursor changes."""
        daemon = stock.native
        group = await stock.group()
        group_id = group["group_id"]
        actors = (await daemon.call("actor_list", {"group_id": group_id}))["actors"]
        for actor in actors:
            await daemon.verify(group_id, group["generation"], actor["id"], actor["generation"])
        text = "Exact native UTF-8 café\r\nfinal newline\n"
        event = (
            await daemon.call(
                "send",
                {
                    "group_id": group_id,
                    "by": "sender",
                    "to": ["receiver"],
                    "text": text,
                    "message_mode": "request_reply",
                },
            )
        )["event"]
        assert event["by"] == "sender"
        history = await daemon.call(
            "message_history",
            {
                "group_id": group_id,
                "by": "receiver",
                "actor_id": "receiver",
                "event_id": event["id"],
            },
        )
        assert history["messages"][0]["data"]["text"] == text
        stream = daemon.events(group_id, "receiver")
        try:
            pending = asyncio.create_task(anext(stream))
            await asyncio.sleep(0.1)
            streamed = (
                await daemon.call(
                    "send",
                    {
                        "group_id": group_id,
                        "by": "sender",
                        "to": ["receiver"],
                        "text": "Live stream",
                        "message_mode": "send",
                    },
                )
            )["event"]
            observed = await asyncio.wait_for(pending, 10)
            assert observed["id"] == streamed["id"]
        finally:
            await stream.aclose()
        reply = (
            await daemon.call(
                "reply",
                {
                    "group_id": group_id,
                    "by": "receiver",
                    "reply_to": event["id"],
                    "text": "Reviewed",
                    "message_mode": "send",
                },
            )
        )["event"]
        assert reply["data"]["reply_to"] == event["id"]
        status = await daemon.call(
            "ledger_statuses", {"group_id": group_id, "event_ids": [event["id"]]}
        )
        assert status["statuses"][event["id"]]["obligation_status"]["receiver"]["replied"] is True
        mail = (
            await daemon.call(
                "send",
                {
                    "group_id": group_id,
                    "by": "sender",
                    "to": ["receiver"],
                    "text": "Deferred",
                    "message_mode": "mail",
                },
            )
        )["event"]
        args = {"group_id": group_id, "by": "receiver", "actor_id": "receiver"}
        peek = await daemon.call("inbox_peek", args)
        assert [m["id"] for m in peek["messages"]] == [mail["id"]]
        consumed = await daemon.call("inbox_read", {**args, "limit": 1})
        assert consumed["cursor"]["event_id"] == mail["id"]
        assert not (await daemon.call("inbox_peek", args))["messages"]
        for actor in (await daemon.call("actor_list", {"group_id": group_id}))["actors"]:
            assert actor["running"] is False
        with pytest.raises(ProviderError) as raised:
            await daemon.call("event_append", {})
        assert raised.value.code == "unknown_op"
        (stock.home.parent / "messaging-evidence.json").write_text(
            json.dumps(
                {
                    "group": group,
                    "actors": actors,
                    "message": event,
                    "history": history,
                    "status": status,
                    "mail": consumed,
                },
                indent=2,
            )
        )

    asyncio.run(exercise())


def test_passive_lifecycle_and_registration_continuity(stock: StockProvider) -> None:
    """Record actual human wake behavior and refuse changed native registration."""

    async def before_restart() -> dict[str, Any]:
        """Check broadcasts and explicit wake without an executable target."""
        daemon = stock.native
        group = await stock.group()
        gid = group["group_id"]
        original = (await daemon.call("actor_list", {"group_id": gid}))["actors"][-1]
        for audience in [["@all"], ["receiver"]]:
            await daemon.call(
                "send",
                {
                    "group_id": gid,
                    "by": "user",
                    "to": audience,
                    "text": "Human qualification",
                    "message_mode": "send",
                },
            )
        actors = (await daemon.call("actor_list", {"group_id": gid}))["actors"]
        assert all(a["running"] is False and not a["command"] for a in actors)
        await daemon.call(
            "actor_update", {"group_id": gid, "actor_id": "receiver", "enabled": False}
        )
        await daemon.verify(gid, group["generation"], "receiver", original["generation"])
        await daemon.call(
            "actor_update", {"group_id": gid, "actor_id": "receiver", "enabled": True}
        )
        with pytest.raises(ProviderError) as enabled:
            await daemon.verify(gid, group["generation"], "receiver", original["generation"])
        assert enabled.value.code == "unsafe_actor"
        await daemon.call(
            "actor_update", {"group_id": gid, "actor_id": "receiver", "enabled": False}
        )
        for state in ("paused", "active"):
            changed = await daemon.call(
                "group_set_state", {"group_id": gid, "state": state, "by": "user"}
            )
            assert changed["group"]["state"] == state
            assert not any(
                a["running"] for a in (await daemon.call("actor_list", {"group_id": gid}))["actors"]
            )
        await daemon.call("group_stop", {"group_id": gid, "by": "user"})
        await daemon.call("group_start", {"group_id": gid, "by": "user"})
        assert not any(
            a["running"] for a in (await daemon.call("actor_list", {"group_id": gid}))["actors"]
        )
        await daemon.call("actor_remove", {"group_id": gid, "actor_id": "receiver"})
        await daemon.call(
            "actor_add",
            {
                "group_id": gid,
                "actor_id": "receiver",
                "runtime": "custom",
                "command": [],
                "enabled": False,
            },
        )
        with pytest.raises(ProviderError) as raised:
            await daemon.verify(gid, group["generation"], "receiver", original["generation"])
        assert raised.value.code == "stale_binding"
        return group

    group = asyncio.run(before_restart())
    stock.stop()
    stock.start()
    restored = asyncio.run(stock.native.call("group_show", {"group_id": group["group_id"]}))[
        "group"
    ]
    assert restored["generation"] == group["generation"]


def test_stock_99_peer_silent_broadcast(stock: StockProvider) -> None:
    """99 per-recipient ACKs and repeats produce only one substantive child reply."""
    import runpy

    utility = Path(__file__).resolve().parents[3] / "scripts/qualification/cccc/broadcast.py"
    exercise = runpy.run_path(str(utility))["exercise"]
    result = asyncio.run(exercise(stock.home, stock.home.parent / "broadcast-state"))
    assert result["silent_read_updates"] == 99
    assert result["chat_events"] == 2
