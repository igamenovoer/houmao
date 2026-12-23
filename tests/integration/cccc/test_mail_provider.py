"""Qualify native Mail behind the shared service without receiver patches."""

import asyncio

import pytest
from houmao_cccc.client import ProviderError
from tests.integration.cccc.service_fixture import service as service


def test_mail_batches_and_conflicting_consumers(service):
    """Keep Mail deferred and serialize two readers over one native cursor."""

    async def exercise():
        await service.start()
        try:
            mail = await service.call(
                "sender",
                "mail.send",
                {"operation_id": "mail", "to": ["receiver"], "text": "Deferred"},
            )
            await service.call(
                "sender",
                "chat.send",
                {"operation_id": "chat", "to": ["receiver"], "text": "Ordinary", "mode": "send"},
            )
            before = (await service.call("receiver", "mail.cursor"))["cursor"]["event_id"]
            peek = await service.call("receiver", "mail.peek", {"limit": 5, "max_bytes": 262144})
            assert [m["id"] for m in peek["messages"]] == [mail["event"]["id"]]
            assert (await service.call("receiver", "mail.cursor"))["cursor"]["event_id"] == before
            requests = [
                service.call(
                    "receiver",
                    "mail.read",
                    {
                        "operation_id": op,
                        "expected_cursor": before,
                        "limit": 1,
                        "max_bytes": 262144,
                    },
                )
                for op in ("read1", "read2")
            ]
            results = await asyncio.gather(*requests, return_exceptions=True)
            successful = [r for r in results if isinstance(r, dict)]
            assert len(successful) == 1
            assert any(
                isinstance(r, ProviderError) and r.code == "cursor_conflict" for r in results
            )
            receipt = successful[0]["receipt"]
            assert receipt["event_ids"] == [mail["event"]["id"]]
            recovered = await service.call(
                "receiver", "mail.read-receipts", {"operation_id": receipt["operation_id"]}
            )
            assert recovered["receipt"] == receipt
            reply = await service.call(
                "receiver",
                "mail.reply",
                {
                    "operation_id": "reply",
                    "event_id": mail["event"]["id"],
                    "text": "Deferred reply",
                },
            )
            assert reply["event"]["data"]["reply_to"] == mail["event"]["id"]
            assert reply["event"]["data"]["message_mode"] == "mail"
        finally:
            await service.close()

    asyncio.run(exercise())


def test_mail_size_and_recipient_refusals(service):
    """Reject human and foreign audiences before touching the cursor."""

    async def exercise():
        await service.start()
        try:
            for recipient in ("user", "outside@example.test"):
                with pytest.raises(ProviderError):
                    await service.call(
                        "sender",
                        "mail.send",
                        {"operation_id": "reject", "to": [recipient], "text": "No"},
                    )
            sent = await service.call(
                "sender",
                "mail.send",
                {"operation_id": "large", "to": ["receiver"], "text": "large" * 400},
            )
            before = (await service.call("receiver", "mail.cursor"))["cursor"]["event_id"]
            with pytest.raises(ProviderError) as error:
                await service.call(
                    "receiver",
                    "mail.read",
                    {
                        "operation_id": "too-small",
                        "expected_cursor": before,
                        "limit": 1,
                        "max_bytes": 100,
                    },
                )
            assert error.value.code == "content_limit"
            assert (await service.call("receiver", "mail.cursor"))["cursor"]["event_id"] == before
            assert (await service.call("receiver", "mail.peek"))["messages"][0]["id"] == sent[
                "event"
            ]["id"]
        finally:
            await service.close()

    asyncio.run(exercise())
