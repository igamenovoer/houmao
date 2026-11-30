"""Qualify read and progress silence for a broadcast to 99 real receiver registrations."""

from __future__ import annotations

import argparse
import asyncio
from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path
import secrets
import sqlite3
from typing import Any
from uuid import uuid4

import httpx
from houmao_cccc.client import ProviderClient
from houmao_cccc.configuration import CcccConfiguration
from houmao_cccc.progress_adapter import (
    Observation,
    ProgressAdapter,
    Registration,
    StatusSelection,
    unix_daemon,
)


@dataclass
class Actor:
    """Keep ephemeral receiver authority entirely in the running qualifier."""

    client: ProviderClient
    registration: Registration
    tag: str
    lease: dict[str, Any] | None = None

    async def acquire(self) -> dict[str, Any]:
        """Get or renew a live fenced gateway lease."""
        args = {
            "receiver": "gateway",
            "transport": "pull",
            "chat_contract": "inbox_notices_v1",
            "binding_tag": self.tag,
        }
        if self.lease is None:
            lease = await self.client.request("lease.acquire", args)
        else:
            from houmao_cccc.client import ProviderError

            try:
                lease = await self.client.request("lease.renew", self.lease)
            except ProviderError as exc:
                if exc.code not in {"lease_expired", "stale_lease", "receiver_lease_lost"}:
                    raise
                lease = await self.client.request("lease.acquire", args)
        self.lease = {k: lease[k] for k in ("lease_id", "lease_generation")}
        return {**self.lease, "binding_tag": self.tag}


async def exercise(endpoint: str, daemon_socket: Path) -> dict[str, Any]:
    """Compare notice eligibility and native chat before and after 99 status writes."""

    actors: list[Actor] = []
    database = sqlite3.connect(":memory:")
    adapter = ProgressAdapter(unix_daemon(daemon_socket), database)
    async with httpx.AsyncClient(
        base_url=endpoint,
        trust_env=False,
        timeout=30,
        headers={"Origin": endpoint, "Referer": endpoint + "/"},
    ) as admin:

        async def create(path: str, document: dict[str, Any]) -> dict[str, Any]:
            """Require a successful operator response without reflecting private grant data."""
            response = await admin.post(path, json=document)
            response.raise_for_status()
            reply = response.json()
            if reply.get("ok") is not True:
                raise RuntimeError("Native operator refused qualification setup")
            return dict(reply["result"])

        group = (
            await create("/api/v1/groups", {"title": "broadcast-qualification-" + uuid4().hex})
        )["group_id"]
        try:
            for i in range(100):
                actor = f"peer{i:02}"
                await create(
                    f"/api/v1/groups/{group}/actors",
                    {"actor_id": actor, "runtime": "custom", "command": ["/bin/true"]},
                )
                grant = await create(
                    "/api/v1/external-receiver/v2/grants", {"group_id": group, "actor_id": actor}
                )
                config = CcccConfiguration(
                    endpoint=endpoint,
                    group_id=group,
                    actor_id=actor,
                    actor_generation=grant["actor_generation"],
                )
                registration = Registration(
                    group_id=group,
                    actor_id=actor,
                    generation=config.actor_generation,
                    token=secrets.token_urlsafe(32),
                )
                actors.append(
                    Actor(
                        ProviderClient.from_credentials(config, grant["token"]),
                        registration,
                        sha256(f"{group}/{actor}".encode()).hexdigest(),
                    )
                )
            for peer in actors:
                await peer.client.verify_binding()
                await peer.acquire()
            root = (
                await actors[0].client.request(
                    "chat.send",
                    {
                        "operation_id": uuid4().hex,
                        "mode": "request_reply",
                        "to": [p.registration.actor_id for p in actors[1:]],
                        "text": "Please compare the selected kernel with the reference implementation.",
                    },
                )
            )["event"]["id"]
            semaphore = asyncio.Semaphore(4)

            async def read_and_report(peer: Actor) -> None:
                """Perform one addressed read and idempotent processed report under its original scope."""
                async with semaphore:
                    handle = await peer.acquire()
                    status = await peer.client.request("chat.inbox.status", handle)
                    assert status["unread_count"] == 1
                    detail = await peer.client.request(
                        "chat.inbox.details", {"event_id": root, "binding_tag": peer.tag}
                    )
                    assert detail["complete"] is True
                    decision = await peer.client.request(
                        "chat.inbox.ack", {"binding_tag": peer.tag, "receipt": detail["receipt"]}
                    )
                    assert decision["event_id"] == root and decision["acknowledged"] is True
                    report = Observation(
                        event_id=root,
                        stage="processed",
                        evidence_kind="agent_reported",
                        evidence_id=sha256(root.encode()).hexdigest(),
                    )
                    await adapter.publish(peer.registration, report)
                    await adapter.publish(peer.registration, report)
                    final = await peer.client.request("chat.inbox.status", handle)
                    assert (
                        final["unread_count"] == 0
                        and final["watermark"] == status["watermark"]
                        and not final["retry_pending"]
                    )
                    notice = await peer.client.request(
                        "chat.notice.start",
                        {**handle, "dispatch_id": uuid4().hex, "watermark": final["watermark"]},
                    )
                    assert notice["outcome"] == "empty"

            await asyncio.gather(*(read_and_report(peer) for peer in actors[1:]))
            sender = actors[0]
            visible = await adapter.status(sender.registration, StatusSelection(event_id=root))
            rows = visible["rows"]
            assert len(rows) == 99 and all(
                row["milestones"]["processed"]["evidence_kind"] == "agent_reported" for row in rows
            )
            before = await sender.client.request("chat.history", {"limit": 4})
            assert [row["id"] for row in before["messages"]] == [root]
            reply = await actors[-1].client.request(
                "chat.reply",
                {
                    "event_id": root,
                    "mode": "send",
                    "operation_id": uuid4().hex,
                    "text": "The retained implementation passes every reference shape. I will compare timings next.",
                },
            )
            final = await sender.client.request("chat.history", {"limit": 4})
            child, original = final["messages"]
            assert (
                original["id"] == root
                and child["id"] == reply["event"]["id"]
                and child["data"]["reply_to"] == root
            )
            assert child["data"]["to"] == [sender.registration.actor_id]
            return {
                "actors": 100,
                "silent_read_updates": 99,
                "processed_rows": len(rows),
                "new_notice_watermarks": 0,
                "suppressed_empty_notices": 99,
                "chat_events": 2,
                "author_directed_native_reply": True,
            }
        finally:
            await asyncio.gather(*(peer.client.aclose() for peer in actors))
            database.close()
            response = await admin.delete(f"/api/v1/groups/{group}")
            response.raise_for_status()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--endpoint", required=True)
    parser.add_argument("--daemon-socket", required=True, type=Path)
    args = parser.parse_args()
    print(json.dumps(asyncio.run(exercise(args.endpoint.rstrip("/"), args.daemon_socket))))
