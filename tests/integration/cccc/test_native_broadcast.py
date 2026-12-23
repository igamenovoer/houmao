"""Verify broadcast acknowledgments through the unmodified daemon service."""

import asyncio
from tests.integration.cccc.service_fixture import service as service


def test_service_broadcast_and_silent_ack_progress(service):
    """Keep the original message immutable while a recipient acknowledges and reports."""

    async def exercise():
        await service.start()
        try:
            event = (
                await service.call(
                    "sender",
                    "chat.send",
                    {
                        "operation_id": "broadcast",
                        "to": ["@all"],
                        "text": "Broadcast",
                        "mode": "send",
                    },
                )
            )["event"]
            assert "receiver" in event["data"]["to"]
            await service.call("receiver", "chat.inbox.ack", {"event_id": event["id"]})
            await service.call("receiver", "chat.inbox.ack", {"event_id": event["id"]})
            assert (await service.call("receiver", "chat.inbox.status"))["unread_count"] == 0
            progress = await service.call("sender", "chat.deliveries", {"event_id": event["id"]})
            assert progress["deliveries"][0]["inbox_state"] == "available_read"
            assert len((await service.call("sender", "chat.history"))["messages"]) == 1
        finally:
            await service.close()

    asyncio.run(exercise())
