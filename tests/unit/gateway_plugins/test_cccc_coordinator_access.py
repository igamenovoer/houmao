"""Order queued client handoff and revocation on the registration lock."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from houmao_cccc.client import ProviderError
from houmao_cccc.coordinator import Coordinator
from houmao_cccc.service_config import AuthenticatedClient, Binding, ServiceConfig
from houmao_cccc.service_store import registration


class AccessStore:
    """Model access commits while retaining registration state for these races."""

    def __init__(self) -> None:
        self.m_revoked: set[str] = set()

    def check_client(self, client: AuthenticatedClient) -> None:
        """Reject authorization withdrawn before the registration lock is acquired."""
        if client.enrollment_id in self.m_revoked:
            raise ProviderError("unauthorized", 401)

    def pin(self, client: AuthenticatedClient) -> None:
        """Leave identity validation to the separate durable store tests."""

    def state(self, scope: str) -> dict[str, Any]:
        """Retain the initialized boundary for an existing registration."""
        return {"anchor": "original"}


class Native:
    """Count reads without launching or mutating a native daemon."""

    def __init__(self) -> None:
        self.m_calls: int = 0

    async def verify(self, *args: Any) -> dict[str, Any]:
        """Report a passive registration after recording native access."""
        self.m_calls += 1
        return {"state": "active"}


def test_queued_revocation_prevents_native_handoff(tmp_path, monkeypatch) -> None:
    """A queued request rechecks access after the admin write releases the lock."""

    async def exercise() -> None:
        binding = Binding(
            binding_id="b",
            agent_id="owner",
            group_id="g",
            group_generation="g1",
            actor_id="a",
            actor_generation="a1",
        )
        coordinator = Coordinator(ServiceConfig(cccc_home=tmp_path, state_dir=tmp_path / "state"))
        store, native = AccessStore(), Native()
        coordinator.m_store = store
        coordinator.m_native = native
        coordinator.activate(binding)
        client = AuthenticatedClient("client", "principal", "managed", binding, ("binding",))
        async with coordinator.binding_lock(binding):
            queued = asyncio.create_task(coordinator.request(client, "binding", {}))
            await asyncio.sleep(0)
            store.m_revoked.add("client")
        with pytest.raises(ProviderError, check=lambda e: e.code == "unauthorized"):
            await queued
        assert native.m_calls == 0
        peer = AuthenticatedClient("peer", "principal", "managed", binding, ("binding",))
        result = await coordinator.request(peer, "binding", {})
        assert result["binding_id"] == "b" and native.m_calls == 1

    asyncio.run(exercise())


def test_handed_off_request_settles_before_access_change(tmp_path, monkeypatch) -> None:
    """A registration write waits for the request's recorded decision."""

    async def exercise() -> None:
        binding = Binding(
            binding_id="b",
            agent_id="owner",
            group_id="g",
            group_generation="g1",
            actor_id="a",
            actor_generation="a1",
        )
        coordinator = Coordinator(ServiceConfig(cccc_home=tmp_path, state_dir=tmp_path / "state"))
        store, native = AccessStore(), Native()
        coordinator.m_store = store
        coordinator.m_native = native
        coordinator.activate(binding)
        started, settle = asyncio.Event(), asyncio.Event()
        order: list[str] = []

        async def route(*args: Any) -> dict[str, Any]:
            """Pause after native handoff and before the durable decision."""
            started.set()
            await settle.wait()
            order.append("receipt")
            return {"recorded": True}

        monkeypatch.setattr(coordinator, "_route", route)
        client = AuthenticatedClient("client", "principal", "managed", binding, ("binding",))
        request = asyncio.create_task(coordinator.request(client, "binding", {}))
        await started.wait()

        async def revoke() -> None:
            """Commit the access withdrawal under the same registration lock."""
            async with coordinator.binding_lock(binding):
                store.m_revoked.add("client")
                order.append("revoked")

        write = asyncio.create_task(revoke())
        await asyncio.sleep(0)
        assert not write.done()
        settle.set()
        assert await request == {"recorded": True}
        await write
        assert order == ["receipt", "revoked"]
        assert registration(binding) in coordinator.m_signals

    asyncio.run(exercise())


def test_revocation_preserves_uncertain_starts_and_peer_lease(tmp_path) -> None:
    """Retire one credential's lease while preserving other registrations."""
    import sqlite3

    from houmao_cccc.service_delivery import Lease

    class NoticeStore:
        """Retain only notice outcome state needed to verify lease retirement."""

        def __init__(self) -> None:
            self.db = sqlite3.connect(":memory:")
            for table in ("notices", "mail_notices"):
                self.db.execute(f"CREATE TABLE {table}(scope TEXT,outcome TEXT)")
                self.db.executemany(
                    f"INSERT INTO {table} VALUES (?,?)",
                    [("own", "started"), ("peer", "started"), ("own", "accepted")],
                )

    async def exercise() -> None:
        coordinator = Coordinator(ServiceConfig(cccc_home=tmp_path, state_dir=tmp_path / "state"))
        store = NoticeStore()
        coordinator.m_store = store
        coordinator.m_leases = {
            "own": Lease("revoked", 1, "push", "own"),
            "peer": Lease("other", 1, "push", "peer"),
        }
        coordinator.m_signals = {scope: asyncio.Event() for scope in coordinator.m_leases}
        try:
            await coordinator.revoke("revoked")
            assert set(coordinator.m_leases) == {"peer"}
            assert coordinator.m_signals["own"].is_set()
            assert not coordinator.m_signals["peer"].is_set()
            for table in ("notices", "mail_notices"):
                assert store.db.execute(
                    f"SELECT scope,outcome FROM {table} ORDER BY rowid"
                ).fetchall() == [("own", "uncertain"), ("peer", "started"), ("own", "accepted")]
        finally:
            store.db.close()

    asyncio.run(exercise())
