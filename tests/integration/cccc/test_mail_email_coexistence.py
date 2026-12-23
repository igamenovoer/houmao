"""Keep native deferred consumption independent of retained email reminder state."""

import asyncio

from houmao.agents.realm_controller.gateway_storage import read_gateway_mail_notifier_record
from tests.fixtures.gateway_access import configure_fixture_gateway_access
from tests.integration.cccc.service_fixture import service as service
from tests.unit.agents.realm_controller.test_gateway_dual_mail import _runtime


def test_stock_mail_does_not_change_email_state(tmp_path, monkeypatch, service):
    """Consume real CCCC Mail while the configured email backend remains independent."""
    configure_fixture_gateway_access(tmp_path, monkeypatch)
    session = tmp_path / "email-session"
    session.mkdir()
    runtime = _runtime(session, monkeypatch, dual=True, enabled=True)
    before = runtime.get_mail_status().model_dump(mode="json")
    # This metadata check does not claim a live Stalwart send or model turn.
    notifier = read_gateway_mail_notifier_record(
        runtime.m_paths.queue_path, scope_key=runtime._mail_notifier_scope_key("offline")
    )

    async def exercise():
        await service.start()
        try:
            sent = (
                await service.call(
                    "sender",
                    "mail.send",
                    {"operation_id": "deferred", "to": ["receiver"], "text": "Deferred work"},
                )
            )["event"]
            cursor = (await service.call("receiver", "mail.cursor"))["cursor"]["event_id"]
            batch = await service.call(
                "receiver",
                "mail.read",
                {
                    "operation_id": "consume",
                    "expected_cursor": cursor,
                    "limit": 1,
                    "max_bytes": 32768,
                },
            )
            assert batch["receipt"]["event_ids"] == [sent["id"]]
            assert batch["cursor"]["event_id"] == sent["id"]
            reply = (
                await service.call(
                    "receiver",
                    "mail.reply",
                    {"operation_id": "reply", "event_id": sent["id"], "text": "Deferred answer"},
                )
            )["event"]
            assert reply["data"]["message_mode"] == "mail"
            assert runtime.get_mail_status().model_dump(mode="json") == before
            assert (
                read_gateway_mail_notifier_record(
                    runtime.m_paths.queue_path,
                    scope_key=runtime._mail_notifier_scope_key("offline"),
                )
                == notifier
            )
        finally:
            await service.close()

    asyncio.run(exercise())
