"""Check native CCCC status and the vendor namespace against the pinned daemons."""

from __future__ import annotations

import asyncio
import os
import sqlite3
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx
from houmao_cccc.progress_adapter import (
    AUTHOR,
    KIND,
    Observation,
    ProgressAdapter,
    Registration,
    StatusSelection,
    unix_daemon,
)

from tests.integration.cccc.test_receiver_provider import _result, _rpc
from tests.integration.cccc.test_receiver_provider import actors as actors


def test_stock_native_status_reply_and_vendor_events() -> None:
    """Use stock native messaging and round-trip one bounded vendor record."""

    endpoint = os.environ["HOUMAO_CCCC_STOCK_TEST_URL"]
    assert endpoint.startswith("http://127.0.0.1:")
    daemon = unix_daemon(Path(os.environ["HOUMAO_CCCC_STOCK_TEST_SOCKET"]))

    async def exercise() -> None:
        """Inspect the same native source ID before and after a reply."""

        group = (await daemon("group_create", {"title": "stock-qualification-" + uuid4().hex}))[
            "group"
        ]["group_id"]
        try:
            await daemon(
                "actor_add", {"group_id": group, "actor_id": "peer", "by": "user", "enabled": False}
            )
            sent = (
                await daemon(
                    "send",
                    {
                        "group_id": group,
                        "by": "user",
                        "to": ["peer"],
                        "text": "Native status qualification",
                        "message_mode": "request_reply",
                    },
                )
            )["event"]
            event_id = sent["id"]
            args = {"group_id": group, "event_ids": [event_id]}
            before = (await daemon("ledger_statuses", args))["statuses"][event_id]
            assert before["obligation_status"]["peer"]["delivery_state"] in {
                "",
                "claimed",
                "failed",
            }
            assert before["obligation_status"]["peer"]["replied"] is False
            reply = await daemon(
                "reply",
                {
                    "group_id": group,
                    "by": "peer",
                    "reply_to": event_id,
                    "text": "Native reply",
                },
            )
            assert reply["event"]["data"]["reply_to"] == event_id
            after = (await daemon("ledger_statuses", args))["statuses"][event_id]
            assert after["obligation_status"]["peer"]["delivery_state"] in {"", "claimed", "failed"}
            assert after["obligation_status"]["peer"]["replied"] is True
            opaque_id = uuid4().hex
            await daemon(
                "event_append",
                {
                    "event": {
                        "id": opaque_id,
                        "kind": KIND,
                        "group_id": group,
                        "by": AUTHOR,
                        "data": {"source_event_id": event_id, "stage": "processed"},
                    }
                },
            )
            ledger = await daemon("ledger_search", {"group_id": group, "kind": "all", "by": AUTHOR})
            assert [event["id"] for event in ledger["events"]] == [opaque_id]
            chat = await daemon("ledger_search", {"group_id": group, "kind": "chat"})
            assert [event["id"] for event in chat["events"]] == [event_id, reply["event"]["id"]]
            final = (await daemon("ledger_statuses", args))["statuses"][event_id]
            assert final["obligation_status"]["peer"]["replied"] is True
        finally:
            with httpx.Client(
                headers={"Origin": endpoint, "Referer": endpoint + "/"}, trust_env=False
            ) as client:
                _result(client.delete(endpoint + f"/api/v1/groups/{group}"))

    asyncio.run(exercise())


def test_receiver_adapter_keeps_native_and_vendor_evidence_distinct(
    actors: tuple[Any, ...],
) -> None:
    """Observe actual direct acceptance, a linked reply, and a silent managed report."""

    client, group, (sender, receiver) = actors
    event = _result(
        _rpc(
            client,
            sender,
            "chat.send",
            {
                "operation_id": uuid4().hex,
                "to": ["receiver"],
                "text": "Direct progress fixture",
            },
        )
    )["event"]
    lease = _result(
        _rpc(client, receiver, "lease.acquire", {"receiver": "direct", "transport": "pull"})
    )
    scope = {field: lease[field] for field in ("lease_id", "lease_generation")}
    batch = _result(_rpc(client, receiver, "lease.next", {**scope, "limit": 1}))
    assert len(batch["offers"]) == 1 and batch["offers"][0]["event_id"] == event["id"]
    _result(_rpc(client, receiver, "lease.release", scope))
    _result(_rpc(client, receiver, "chat.ack", {"receipt": batch["receipt"]}))
    reply = _result(
        _rpc(
            client,
            receiver,
            "chat.reply",
            {
                "operation_id": uuid4().hex,
                "event_ref": batch["offers"][0]["event_ref"],
                "text": "Substantive reply",
            },
        )
    )["event"]
    assert reply["data"]["reply_to"] == event["id"]

    async def exercise() -> None:
        """Read native acceptance and record only the explicitly reported stage."""

        daemon = unix_daemon(Path(os.environ["HOUMAO_CCCC_TEST_SOCKET"]))
        with sqlite3.connect(":memory:") as db:
            adapter = ProgressAdapter(daemon, db)
            author = Registration.model_validate(
                {
                    "group_id": group,
                    "actor_id": "sender",
                    "generation": sender["actor_generation"],
                    "token": "a" * 40,
                }
            )
            peer = Registration.model_validate(
                {
                    "group_id": group,
                    "actor_id": "receiver",
                    "generation": receiver["actor_generation"],
                    "token": "b" * 40,
                }
            )
            selection = StatusSelection(event_id=event["id"])
            before = (await adapter.status(author, selection))["rows"][0]
            assert before["native"]["delivery_state"] == "accepted"
            assert before["native"]["replied"] is True
            assert before["milestones"] == {}
            observation = Observation(
                event_id=event["id"],
                stage="processed",
                evidence_kind="agent_reported",
                evidence_id="1" * 64,
            )
            assert await adapter.publish(peer, observation) == await adapter.publish(
                peer, observation
            )
            after = (await adapter.status(author, selection))["rows"][0]
            assert after["native"] == before["native"]
            assert after["milestones"] == {"processed": {"evidence_kind": "agent_reported"}}
            history = await daemon("ledger_search", {"group_id": group, "kind": "chat"})
            assert [item["id"] for item in history["events"]] == [event["id"], reply["id"]]

    asyncio.run(exercise())


def test_stock_mail_cancellation_and_tracked_task() -> None:
    """Exercise the native operations that own these independent lifecycle states."""

    endpoint = os.environ["HOUMAO_CCCC_STOCK_TEST_URL"]
    assert endpoint.startswith("http://127.0.0.1:")
    daemon = unix_daemon(Path(os.environ["HOUMAO_CCCC_STOCK_TEST_SOCKET"]))

    async def exercise() -> None:
        """Change each native state through its own maintained operation."""

        group = (await daemon("group_create", {"title": "native-lifecycle-" + uuid4().hex}))[
            "group"
        ]["group_id"]
        selection = {"group_id": group, "by": "user"}
        try:
            await daemon("actor_add", {**selection, "actor_id": "peer"})
            addressed = {**selection, "to": ["peer"]}
            mail = (
                await daemon(
                    "send",
                    {**addressed, "text": "Deferred Mail", "message_mode": "mail"},
                )
            )["event"]["id"]
            question = (
                await daemon(
                    "send",
                    {**addressed, "text": "Please reply", "message_mode": "request_reply"},
                )
            )["event"]["id"]
            status_args = {"group_id": group, "event_ids": [mail, question]}
            before = (await daemon("ledger_statuses", status_args))["statuses"]
            assert before[mail]["read_status"]["peer"] is False
            await daemon("inbox_read", {**selection, "actor_id": "peer", "limit": 1})
            await daemon("reply_request_cancel", {**selection, "source_event_id": question})
            after = (await daemon("ledger_statuses", status_args))["statuses"]
            assert after[mail]["read_status"]["peer"] is True
            assert "read_status" not in after[question]
            assert after[question]["obligation_status"]["peer"]["cancelled"] is True
            tracked = await daemon(
                "tracked_send",
                {
                    **addressed,
                    "title": "Actual linked task",
                    "text": "Implement and verify",
                    "outcome": "Fixture acceptance",
                    "idempotency_key": uuid4().hex,
                },
            )
            task_id = tracked["task_id"]
            assert tracked["event"]["data"]["refs"][0]["task_id"] == task_id
            for expected in ("active", "done"):
                await daemon(
                    "context_sync",
                    {
                        **selection,
                        "ops": [{"op": "task.move", "task_id": task_id, "status": expected}],
                    },
                )
                context = (await daemon("context_get", selection))["coordination"]
                [task] = [item for item in context["tasks"] if item["id"] == task_id]
                assert task["status"] == expected
            assert tracked["event"]["data"]["message_mode"] == "send"
        finally:
            with httpx.Client(
                headers={"Origin": endpoint, "Referer": endpoint + "/"}, trust_env=False
            ) as client:
                _result(client.delete(endpoint + f"/api/v1/groups/{group}"))

    asyncio.run(exercise())
