"""Fault injection around real CCCC mutations, restart, leases and retained state."""

from __future__ import annotations

import asyncio
from dataclasses import replace
import sqlite3
import subprocess
import sys

import pytest

from houmao_cccc.client import ProviderError
from houmao_cccc.service_auth import public_key
from houmao_cccc.service_store import ServiceStore, registration
from tests.integration.cccc.service_fixture import service as service


@pytest.mark.parametrize("fault", ["competing", "lost", "before_commit", "after_commit"])
def test_interrupted_mail_decisions(service, fault, monkeypatch):
    """Never infer consumption or resubmit an unconfirmed read after restart."""

    async def exercise():
        await service.start()
        c = service.m_coordinator
        reader = service.m_clients["receiver"]
        other = await service.enroll("profile", "standalone", reader.binding)
        admin = await service.enroll("admin", "operator", reader.binding)
        read = dict(operation_id="interrupted", expected_cursor="", limit=1)
        lookup = dict(operation_id="interrupted")
        native = c.m_native.call
        calls = []

        async def interrupted(op, args):
            """Compete or lose the response only on the consuming operation."""
            if op == "inbox_read":
                calls.append(args["limit"])
                if fault == "competing":
                    await native(op, args)
                result = await native(op, args)
                if fault == "lost":
                    raise ProviderError("daemon_unavailable", outcome="unknown")
                return result
            return await native(op, args)

        try:
            monkeypatch.setattr(c.m_native, "call", interrupted)
            empty = dict(read, operation_id="empty")
            assert (await c.request(reader, "mail.read", empty))["outcome"] == "empty"
            for i in range(3):
                await service.call(
                    "sender",
                    "mail.send",
                    dict(operation_id=f"post{i}", to=["receiver"], text="private content" + str(i)),
                )
            assert (await c.request(reader, "mail.read", empty))["outcome"] == "already_completed"
            with pytest.raises(ProviderError):
                await c.request(other, "mail.read", dict(read, max_bytes=1))
            assert not calls
            if fault == "before_commit":

                def fail_commit(*args):
                    """Simulate an interruption inside the final SQLite transaction."""
                    raise sqlite3.OperationalError()

                monkeypatch.setattr(c.m_store, "finish", fail_commit)
            if fault == "after_commit":
                await c.request(reader, "mail.read", read)
            else:
                with pytest.raises(ProviderError) as exc:
                    await c.request(reader, "mail.read", read)
                assert exc.value.outcome == "unknown"
            await c.close()
            await c.start()
            assert not (await c.request(other, "mail.read-receipts", lookup))["found"]
            assert (await c.request(reader, "mail.read-receipts", lookup))["found"] == (
                fault == "after_commit"
            )
            assert calls == [1]
            cursor = (await c.request(other, "mail.cursor", {}))["cursor"]["event_id"]
            assert cursor
            if fault == "after_commit":
                assert (await c.request(reader, "mail.read", read))[
                    "outcome"
                ] == "already_completed"
                with pytest.raises(
                    ProviderError, check=lambda e: e.code == "read_operation_conflict"
                ):
                    await c.request(reader, "mail.read", dict(read, limit=2))
                return
            pending = await c.request(reader, "mail.read-receipts", lookup)
            assert pending["recovery"] == "review_required"
            assert pending["expected_cursor"] == "" and pending["current_cursor"] == cursor
            assert "current_cursor" not in await c.request(other, "mail.read-receipts", lookup)
            fresh = dict(read, operation_id="fresh", expected_cursor=cursor)
            with pytest.raises(ProviderError, check=lambda e: e.code == "mail_read_unresolved"):
                await c.request(other, "mail.read", fresh)
            with pytest.raises(ProviderError, check=lambda e: e.code == "permission_denied"):
                await c.request(other, "mail.recover", dict(lookup, expected_cursor=cursor))
            with pytest.raises(ProviderError, check=lambda e: e.code == "cursor_conflict"):
                await c.request(admin, "mail.recover", dict(lookup, expected_cursor=""))
            assert (await c.request(admin, "mail.recover", dict(lookup, expected_cursor=cursor)))[
                "released"
            ]
            assert (await c.request(other, "mail.cursor", {}))["cursor"]["event_id"] == cursor
            with pytest.raises(ProviderError, check=lambda e: e.code == "mail_read_unresolved"):
                await c.request(reader, "mail.read", read)
            assert calls == [1]
            monkeypatch.setattr(c.m_native, "call", native)
            assert (await c.request(other, "mail.read", fresh))["consumed"]
            assert not (await c.request(reader, "mail.read-receipts", lookup))["found"]
        finally:
            await c.close()

    asyncio.run(exercise())


def test_send_reconciliation_and_private_inbox(service, monkeypatch):
    """Recover the original id without repeating a native send or disclosing another caller."""

    async def exercise():
        await service.start()
        c = service.m_coordinator
        profile = await service.enroll(
            "receiver-profile", "standalone", service.m_clients["receiver"].binding
        )
        author = replace(service.m_clients["sender"], caller_id="private-caller-trace")
        native = c.m_native.call
        writes = []

        async def interrupted(op, args):
            """Lose the response after stock CCCC commits the event."""
            result = await native(op, args)
            if op == "message_send":
                writes.append(op)
                if len(writes) == 1:
                    raise ProviderError("daemon_unavailable", outcome="unknown")
            return result

        monkeypatch.setattr(c.m_native, "call", interrupted)
        args = dict(operation_id="original", to=["receiver"], text="secret content 測試")
        try:
            with pytest.raises(ProviderError) as error:
                await c.request(author, "chat.send", args)
            assert error.value.outcome == "unknown"
            await c.close()
            await c.start()
            lookup = {"operation_id": "original"}
            assert (await service.call("sender", "chat.reconcile", lookup))["status"] == "unknown"
            found = await c.request(author, "chat.reconcile", lookup)
            assert found["status"] == "stored"
            assert (await c.request(author, "chat.send", args))["duplicate"]
            with pytest.raises(ProviderError, check=lambda e: e.code == "operation_conflict"):
                await c.request(author, "chat.send", dict(args, text="changed"))
            assert writes == ["message_send"]
            event = {"event_id": found["event_id"]}
            handle = await c.request(profile, "chat.handle", event)
            with pytest.raises(ProviderError):
                await c.request(replace(profile, enrollment_id="other"), "chat.handle", handle)
            with pytest.raises(ProviderError):
                await c.request(profile, "mail.handle", handle)
            for n in range(2):
                await c.request(author, "chat.send", dict(args, operation_id=f"new{n}"))
            page = await c.request(profile, "chat.inbox.list", {"limit": 1})
            assert (
                page["unread_count"] == 3 and page["messages"][0]["event_id"] == event["event_id"]
            )
            await service.call("receiver", "chat.inbox.ack", event)
            await c.request(author, "chat.send", dict(args, operation_id="later"))
            rest = await c.request(profile, "chat.inbox.list", {"cursor": page["cursor"]})
            assert len(rest["messages"]) == 2 and rest["unread_count"] == 3
            await c.close()
            await c.start()
            assert await c.request(profile, "chat.handle", handle) == event
            assert (await c.request(profile, "chat.inbox.status", {}))["unread_count"] == 3
            data = (c.m_config.state_dir / "coordination.sqlite3").read_bytes()
            assert b"secret content" not in data and b"private-caller-trace" not in data
            signer = c.store.one("SELECT signer FROM identity")["signer"]
            assert public_key(signer) == c.store.service_public_key
        finally:
            await c.close()

    asyncio.run(exercise())


def test_durable_lease_fences_and_explicit_retry(service):
    """Cover lost starts, explicit consent, renewal, late settlement and revocation."""

    async def exercise():
        await service.start()
        c = service.m_coordinator
        client = service.m_clients["receiver"]
        profile = await service.enroll("profile", "standalone", client.binding)

        async def receiver(op, args):
            """Use the one managed worker."""
            return await c.request(client, op, args)

        async def acquire(transport):
            """Get a new fenced worker identity."""
            lease = await receiver(
                "lease.acquire",
                dict(
                    transport=transport,
                    receiver="gateway",
                    chat_contract="inbox_notices_v1",
                    binding_tag="tag",
                ),
            )
            return {k: v for k, v in lease.items() if k.startswith("lease_")}

        try:
            event = (
                await service.call(
                    "sender", "chat.send", dict(operation_id="send", text="text", to=["receiver"])
                )
            )["event"]["id"]
            lease = await acquire("pull")
            with pytest.raises(ProviderError):
                await acquire("push")
            with pytest.raises(ProviderError):
                await c.request(profile, "lease.acquire", {})
            status = await receiver("chat.inbox.status", lease)
            start = dict(lease, dispatch_id="first", watermark=status["watermark"])
            assert (await receiver("chat.notice.start", start))["outcome"] == "started"
            await c.close()
            await c.start()
            second = await acquire("push")
            assert second["lease_generation"] > lease["lease_generation"]
            with pytest.raises(ProviderError):
                await receiver(
                    "chat.notice.settle", dict(lease, dispatch_id="first", outcome="accepted")
                )
            new = dict(start, **second)
            new["dispatch_id"] = "second"
            assert (await receiver("chat.notice.start", new))["outcome"] == "covered"
            retry = dict(event_id=event, actor_ids=["receiver"])
            with pytest.raises(
                ProviderError, check=lambda e: e.code == "uncertain_retry_requires_confirmation"
            ):
                await service.call("sender", "chat.retry", retry)
            await service.call("sender", "chat.retry", dict(retry, allow_uncertain_retry=True))
            assert (await receiver("chat.notice.start", new))["outcome"] == "started"
            settlement = dict(second, dispatch_id="second", outcome="refused")
            for _ in range(2):
                assert (await receiver("chat.notice.settle", settlement))["outcome"] == "refused"
            await service.call("sender", "chat.retry", retry)
            assert len((await service.call("sender", "chat.history"))["messages"]) == 1
            await c.request(profile, "chat.inbox.ack", dict(event_id=event))
            assert (await receiver("chat.notice.start", dict(new, dispatch_id="third")))[
                "outcome"
            ] == "empty"
            c.m_leases[registration(client.binding)].deadline = 0
            with pytest.raises(ProviderError):
                await receiver("lease.renew", second)
            third = await acquire("pull")
            await c.revoke(client.enrollment_id)
            with pytest.raises(ProviderError):
                await receiver("lease.renew", third)
        finally:
            await c.close()

    asyncio.run(exercise())


def test_installation_lock_and_state_continuity(service):
    """Race a separate process, then reject lost or replaced coordination state."""

    async def exercise():
        await service.start()
        c = service.m_coordinator
        try:
            probe = subprocess.run(
                [
                    sys.executable,
                    "-c",
                    "import fcntl,os,sys; fcntl.flock(os.open(sys.argv[1], os.O_DIRECTORY),fcntl.LOCK_EX|fcntl.LOCK_NB)",
                    str(c.m_config.cccc_home),
                ],
                capture_output=True,
            )
            assert probe.returncode and b"BlockingIOError" in probe.stderr
            with pytest.raises(BlockingIOError):
                ServiceStore(c.m_config.model_copy(update={"state_dir": service.m_root / "other"}))
            await service.call("receiver", "binding")
            reader = service.m_clients["receiver"]
            with pytest.raises(ProviderError, check=lambda e: e.code == "stale_binding"):
                await c.request(replace(reader, principal_id="wrong"), "binding", {})
            root = c.m_config.state_dir
            await c.close()
            backup = root.with_name("backup")
            root.rename(backup)
            with pytest.raises(ValueError):
                await c.start()
            root.rmdir()
            backup.rename(root)
            await c.start()
            await c.close()
            (root / "installation").write_text("wrong installation")
            with pytest.raises(ValueError):
                await c.start()
        finally:
            await c.close()

    asyncio.run(exercise())


def test_replay_boundary_role_and_gap(service, monkeypatch):
    """Bootstrap once, catch up multiple native pages and surface a lost anchor."""

    async def exercise():
        await service.start()
        c = service.m_coordinator
        receiver = service.m_clients["receiver"]
        scope = registration(receiver.binding)
        native = service.m_provider.native
        gid = receiver.binding.group_id

        async def post(text):
            """Simulate native arrivals while neither Houmao client is connected."""
            return (
                await native.call(
                    "message_send",
                    dict(
                        group_id=gid, by="sender", to=["receiver"], text=text, message_mode="send"
                    ),
                )
            )["event"]

        try:
            await c.close()
            await post("historical")
            # An explicitly new service has no previous notification boundary.
            c.m_config = c.m_config.model_copy(update={"state_dir": service.m_root / "fresh"})
            await c.start()
            from tests.integration.cccc.admin_fixture import provision

            for client in service.m_clients.values():
                binding = client.binding
                await provision(service.m_app, [binding.model_dump()], [])
                service.m_clients[client.binding.actor_id] = await service.enroll(
                    client.enrollment_id, client.client_type, binding, client.principal_id
                )
            assert (await service.call("receiver", "chat.inbox.status"))["unread_count"] == 0
            assert len((await service.call("receiver", "chat.history"))["messages"]) == 1
            await c.close()
            for i in range(104):
                await post(f"arrival {i}")
            await c.start()
            assert (await service.call("receiver", "chat.inbox.status"))["unread_count"] == 104
            original = c.m_store.state(scope)["anchor"]
            # Replaying part of the same retained page cannot duplicate a copy.
            with c.m_store.db as db:
                first = db.execute(
                    "SELECT event FROM inbox WHERE scope=? ORDER BY seq LIMIT 1", (scope,)
                ).fetchone()[0]
                db.execute("UPDATE registrations SET anchor=? WHERE scope=?", (first, scope))
            assert (await service.call("receiver", "chat.inbox.status"))["unread_count"] == 104
            assert original == c.m_store.state(scope)["anchor"]
            with c.m_store.db as db:
                db.execute("UPDATE registrations SET anchor='missing' WHERE scope=?", (scope,))
            with pytest.raises(ProviderError, check=lambda e: e.code == "cursor_stale"):
                await service.call("receiver", "chat.inbox.status")
            assert c.m_store.state(scope)["anchor"] == "missing"
        finally:
            await c.close()

    asyncio.run(exercise())


def test_membership_race_refuses_unauthorized_send(service, monkeypatch):
    """Refuse mixed targets and a changed Actor generation before IPC submission."""

    async def exercise():
        await service.start()
        c = service.m_coordinator
        native = c.m_native.call
        calls = []

        async def changing(op, args):
            """Replace the selected generation after the initial roster check."""
            calls.append(op)
            result = await native(op, args)
            if op == "actor_list" and args.get("by") == "sender" and calls.count("actor_list") >= 4:
                next(a for a in result["actors"] if a["id"] == "receiver")["generation"] = "new"
            return result

        try:
            monkeypatch.setattr(c.m_native, "call", changing)
            args = dict(operation_id="test", to=["receiver"], text="test")
            for override in (
                {"by": "user"},
                {"to": ["receiver", "user"]},
                {"to": []},
                {"mode": "mail"},
            ):
                with pytest.raises(ProviderError):
                    await service.call("sender", "chat.send", {**args, **override})
            assert not calls
            with pytest.raises(ProviderError, check=lambda e: e.code == "registration_changed"):
                await service.call("sender", "chat.send", args)
            assert "message_send" not in calls
        finally:
            await c.close()

    asyncio.run(exercise())
