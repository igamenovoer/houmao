"""Qualify 99 silent acknowledgments through the stock CCCC coordinator."""

from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path
from typing import Any
from uuid import uuid4

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from houmao_cccc.coordinator import Coordinator
from houmao_cccc.native import NativeDaemon
from houmao_cccc.service_auth import encode
from houmao_cccc.service_config import AuthenticatedClient, Binding, ServiceConfig
from houmao_cccc.service_protocol import _FIELDS


async def exercise(cccc_home: Path, state_dir: Path) -> dict[str, Any]:
    """Write one broadcast, record recipient ACKs, then append one native reply."""
    daemon = NativeDaemon(cccc_home)
    group = (await daemon.call("group_create", {"title": "Stock broadcast " + uuid4().hex}))[
        "group"
    ]
    gid = group["group_id"]
    coordinator: Coordinator | None = None
    try:
        bindings = []
        for index in range(100):
            actor_id = f"peer{index:02}"
            await daemon.call(
                "actor_add",
                {
                    "group_id": gid,
                    "actor_id": actor_id,
                    "runtime": "custom",
                    "enabled": False,
                    "command": [],
                },
            )
        actors = (await daemon.call("actor_list", {"group_id": gid}))["actors"]
        for actor in actors:
            bindings.append(
                Binding(
                    binding_id=actor["id"],
                    agent_id=actor["id"],
                    group_id=gid,
                    group_generation=group["generation"],
                    actor_id=actor["id"],
                    actor_generation=actor["generation"],
                )
            )
        config = ServiceConfig(
            service_id=uuid4().hex,
            private_key=encode(Ed25519PrivateKey.generate().private_bytes_raw()),
            cccc_home=cccc_home,
            state_dir=state_dir,
            bindings=bindings,
            enrollments=[],
        )
        coordinator = Coordinator(config)
        await coordinator.start()
        clients = [
            AuthenticatedClient(
                enrollment_id=b.actor_id,
                principal_id=b.agent_id,
                client_type="managed",
                binding=b,
                actions=tuple(_FIELDS),
            )
            for b in bindings
        ]
        source = await coordinator.request(
            clients[0],
            "chat.send",
            {
                "operation_id": uuid4().hex,
                "to": [b.actor_id for b in bindings[1:]],
                "text": "One broadcast, independent acknowledgments.",
                "mode": "send",
            },
        )
        event_id = source["event"]["id"]
        acknowledgments = []
        for client in clients[1:]:
            await coordinator.request(
                client, "chat.inbox.list", {"limit": 100, "max_bytes": 262144}
            )
            acknowledgments.append(
                await coordinator.request(client, "chat.inbox.ack", {"event_id": event_id})
            )
            await coordinator.request(client, "chat.inbox.ack", {"event_id": event_id})
            await coordinator.request(
                client,
                "progress.observations",
                {
                    "event_id": event_id,
                    "stage": "processed",
                    "evidence_kind": "agent_reported",
                    "evidence_id": uuid4().hex,
                },
            )
            status = await coordinator.request(client, "chat.inbox.list", {"limit": 1})
            assert not status.get("messages", status.get("items", []))
        await coordinator.close()
        coordinator = Coordinator(config)
        await coordinator.start()
        for client in clients[1:]:
            page = await coordinator.request(client, "chat.inbox.list", {"limit": 1})
            assert not page["messages"]
        evidence = await coordinator.request(clients[0], "progress.status", {"event_id": event_id})
        assert len(evidence["rows"]) == 99
        assert all(
            row["milestones"]["processed"]["evidence_kind"] == "agent_reported"
            for row in evidence["rows"]
        )
        before = await daemon.call("ledger_search", {"group_id": gid, "kind": "chat", "limit": 100})
        assert len(before["events"]) == 1
        reply = await coordinator.request(
            clients[1],
            "chat.reply",
            {
                "operation_id": uuid4().hex,
                "event_id": event_id,
                "text": "Review complete",
                "mode": "send",
            },
        )
        child = reply["event"]
        assert child["data"]["reply_to"] == event_id
        assert child["data"]["to"] == [bindings[0].actor_id]
        after = await daemon.call("ledger_search", {"group_id": gid, "kind": "chat", "limit": 100})
        assert len(after["events"]) == 2
        assert not any(
            a["running"] for a in (await daemon.call("actor_list", {"group_id": gid}))["actors"]
        )
        return {
            "actors": 100,
            "silent_read_updates": len(acknowledgments),
            "repeat_acks": 99,
            "processed_rows": len(evidence["rows"]),
            "chat_events": len(after["events"]),
            "author_directed_native_reply": True,
            "native_runtime_launches": 0,
            "scope": "actual stock daemon and coordinator; HTTP authentication qualified separately",
        }
    finally:
        if coordinator is not None:
            await coordinator.close()
        await daemon.call("group_delete", {"group_id": gid, "by": "user"})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cccc-home", required=True, type=Path)
    parser.add_argument("--state-dir", required=True, type=Path)
    arguments = parser.parse_args()
    print(json.dumps(asyncio.run(exercise(arguments.cccc_home, arguments.state_dir))))
