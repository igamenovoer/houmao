"""Qualify the shared service's Actor and notice authority over stock CCCC."""

import asyncio

import pytest
from houmao_cccc.client import ProviderError
from tests.integration.cccc.service_fixture import service as service


def test_client_scope_and_notice_lease_fencing(service):
    """Deny authority substitution and keep one renewable managed notice holder."""

    async def exercise():
        await service.start()
        try:
            with pytest.raises(ProviderError):
                await service.call(
                    "sender",
                    "chat.send",
                    {"by": "user", "operation_id": "wrong", "to": ["receiver"], "text": "No"},
                )
            args = {
                "transport": "pull",
                "receiver": "gateway",
                "chat_contract": "inbox_notices_v1",
                "binding_tag": "a" * 64,
            }
            lease = await service.call("receiver", "lease.acquire", args)
            scope = {k: lease[k] for k in ("lease_id", "lease_generation")}
            original = service.m_clients["receiver"]
            service.m_clients["receiver"] = await service.enroll(
                "other", "managed", original.binding
            )
            with pytest.raises(ProviderError):
                await service.call("receiver", "lease.acquire", args)
            service.m_clients["receiver"] = original
            await service.call("receiver", "lease.renew", scope)
            sent = await service.call(
                "sender",
                "chat.send",
                {"operation_id": "sent", "to": ["receiver"], "text": "Hello", "mode": "send"},
            )
            status = await service.call("receiver", "chat.inbox.status", scope)
            assert status["unread_count"] == 1
            start = await service.call(
                "receiver",
                "chat.notice.start",
                {
                    **scope,
                    "binding_tag": "a" * 64,
                    "dispatch_id": "notice",
                    "watermark": status["watermark"],
                },
            )
            assert start["unread_count"] == 1
            await service.call(
                "receiver",
                "chat.notice.settle",
                {**scope, "binding_tag": "a" * 64, "dispatch_id": "notice", "outcome": "accepted"},
            )
            assert (await service.call("receiver", "chat.inbox.status", scope))[
                "covered_watermark"
            ] == status["watermark"]
            await service.call("receiver", "lease.release", scope)
            with pytest.raises(ProviderError):
                await service.call("receiver", "lease.renew", scope)
            assert (await service.call("receiver", "chat.inbox.list"))["messages"][0][
                "event_id"
            ] == sent["event"]["id"]
        finally:
            await service.close()

    asyncio.run(exercise())


def test_inbox_paging_exact_bytes_and_scoped_ack(service):
    """Read an oversized head in bounded pages while addressing later items independently."""

    async def exercise():
        await service.start()
        try:
            text = "café\r\n" * 2000
            sent = []
            for i, body in enumerate((text, "urgent")):
                sent.append(
                    (
                        await service.call(
                            "sender",
                            "chat.send",
                            {
                                "operation_id": "s" + str(i),
                                "to": ["receiver"],
                                "text": body,
                                "mode": "send",
                            },
                        )
                    )["event"]["id"]
                )
            page = await service.call(
                "receiver", "chat.inbox.list", {"limit": 1, "max_bytes": 4096}
            )
            assert page["messages"][0]["event_id"] == sent[0] and page["has_more"]
            later = await service.call(
                "receiver",
                "chat.inbox.list",
                {"limit": 1, "max_bytes": 4096, "cursor": page["cursor"]},
            )
            assert later["messages"][0]["event_id"] == sent[1]
            chunks = []
            cursor = None
            while True:
                args = {"event_id": sent[0], "max_bytes": 1024}
                if cursor:
                    args["cursor"] = cursor
                detail = await service.call("receiver", "chat.inbox.details", args)
                chunks.append(detail["text"])
                if detail["complete"]:
                    break
                cursor = detail["cursor"]
            assert "".join(chunks) == text
            await service.call("receiver", "chat.inbox.ack", {"event_id": sent[1]})
            assert (await service.call("receiver", "chat.inbox.status"))["unread_count"] == 1
            with pytest.raises(ProviderError):
                await service.call("sender", "chat.inbox.ack", {"event_id": sent[1]})
        finally:
            await service.close()

    asyncio.run(exercise())
