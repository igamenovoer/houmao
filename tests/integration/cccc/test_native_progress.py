"""Keep Houmao progress separate from daemon-owned native evidence."""

import asyncio
from tests.integration.cccc.service_fixture import service as service


def test_progress_is_silent_and_native_reply_remains_authoritative(service):
    """Publish one observation without raw appends or a new chat event."""

    async def exercise():
        await service.start()
        try:
            event = (
                await service.call(
                    "sender",
                    "chat.send",
                    {
                        "operation_id": "send",
                        "to": ["receiver"],
                        "text": "Work",
                        "mode": "request_reply",
                    },
                )
            )["event"]
            for _ in range(2):
                await service.call(
                    "receiver",
                    "progress.observations",
                    {
                        "event_id": event["id"],
                        "stage": "processed",
                        "evidence_kind": "agent_reported",
                        "evidence_id": "a" * 64,
                    },
                )
            status = await service.call(
                "sender", "progress.status", {"event_id": event["id"], "inspect": False}
            )
            assert status["rows"][0]["milestones"].get("processed")
            await service.call("receiver", "chat.inbox.ack", {"event_id": event["id"]})
            history = await service.call("sender", "chat.history")
            assert [e["id"] for e in history["messages"]] == [event["id"]]
            reply = (
                await service.call(
                    "receiver",
                    "chat.reply",
                    {
                        "operation_id": "reply",
                        "event_id": event["id"],
                        "text": "Done",
                        "mode": "send",
                    },
                )
            )["event"]
            assert reply["data"]["reply_to"] == event["id"]
            status = await service.call(
                "sender", "progress.status", {"event_id": event["id"], "inspect": False}
            )
            assert status["rows"][0]["native"]["replied"] is True
        finally:
            await service.close()

    asyncio.run(exercise())
