"""Exercise the CCCC inbox HTTP projection and its separate acknowledgment authority."""

from __future__ import annotations

import asyncio
import importlib
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from fastapi import FastAPI, HTTPException
import httpx
import pytest


@pytest.fixture
def implementation(monkeypatch: pytest.MonkeyPatch) -> Any:
    """Import the separately installed plugin source for the route contract tests."""

    monkeypatch.syspath_prepend(
        str(Path(__file__).resolve().parents[3] / "packages/houmao-cccc/src")
    )
    return importlib.import_module("houmao_cccc.inbox")


class InboxWire:
    """Supply deterministic provider pages for two recipients of the same chat."""

    def __init__(self, implementation: Any) -> None:
        """Track unread membership independently for each logical recipient binding."""

        self.m_error: Any = implementation.ProviderError
        self.m_chunks: list[str] = [
            '𝄞"雪\\\n' * 16,
            "🪷a\\\t" * 20,
            "多言語の応答" * 12,
            "多言語の応答" * 12,
            "末尾",
        ]
        self.m_messages: dict[str, str] = {
            "long": "".join(self.m_chunks),
            "urgent": "Please review the faster kernel.",
            "observation-only": "From another recipient's visible chat history.",
        }
        self.m_unread: dict[str, set[str]] = {
            "alpha": {"long", "urgent"},
            "bravo": {"urgent"},
        }
        self.m_calls: list[tuple[str, dict[str, Any], bool]] = []
        self.m_acks: list[tuple[str, str]] = []
        self.m_body_observed: set[str] = set()

    def _header(self, event_id: str) -> dict[str, Any]:
        """Provide only immutable metadata before the caller selects a body."""

        return {
            "event_id": event_id,
            "sender": "peer-b",
            "timestamp": "2026-01-01T00:00:00Z",
            "mode": "request_reply",
            "body_bytes": len(self.m_messages[event_id].encode()),
        }

    async def call(
        self, operation: str, arguments: dict[str, Any], *, mutation: bool = False
    ) -> dict[str, Any]:
        """Respond to the public provider contract without any body-readiness API."""

        self.m_calls.append((operation, arguments, mutation))
        binding = arguments["binding_tag"]
        if operation == "chat.inbox.ack":
            prefix = f"{binding}.receipt."
            if not arguments["receipt"].startswith(prefix):
                raise self.m_error("receipt_scope_error", 422)
            event_id = arguments["receipt"].removeprefix(prefix)
            if event_id in self.m_unread[binding]:
                self.m_unread[binding].remove(event_id)
                self.m_acks.append((binding, event_id))
            return {"event_id": event_id, "acknowledged": True}
        cursor = arguments.get("cursor")
        if operation == "chat.inbox.list":
            assert 0 < arguments["per_event_overhead_bytes"] < 100
            unseen = sorted(self.m_unread[binding])
            if cursor is not None:
                if not cursor.startswith(f"{binding}.page."):
                    raise self.m_error("cursor_stale", 409)
                unseen = [event for event in unseen if event > cursor.rsplit(".", 1)[-1]]
            cutoff = arguments["limit"]
            has_more = len(unseen) > cutoff
            result = {
                "unread_count": len(self.m_unread[binding]),
                "messages": [self._header(event) for event in unseen[:cutoff]],
                "cursor": f"{binding}.page.{unseen[cutoff - 1]}" if has_more else None,
                "has_more": has_more,
            }
        else:
            assert operation == "chat.inbox.details"
            assert 0 < arguments["response_overhead_bytes"] < 300
            event_id = arguments["event_id"]
            chunks = self.m_chunks if event_id == "long" else [self.m_messages[event_id]]
            offset = 0
            if cursor is not None:
                prefix = f"{binding}.{event_id}."
                if not cursor.startswith(prefix):
                    raise self.m_error("cursor_stale", 409)
                offset = int(cursor.removeprefix(prefix))
            complete = offset == len(chunks) - 1
            addressed = event_id != "observation-only"
            result = {
                **self._header(event_id),
                "text": chunks[offset],
                "reply_to": "parent",
                "cursor": None if complete else f"{binding}.{event_id}.{offset + 1}",
                "complete": complete,
                "receipt": f"{binding}.receipt.{event_id}" if complete and addressed else None,
            }
            self.m_body_observed.add(event_id)
        envelope = json.dumps(
            {"ok": True, "result": result}, ensure_ascii=False, separators=(",", ":")
        )
        reserve = arguments.get("response_overhead_bytes", 0) + arguments.get(
            "per_event_overhead_bytes", 0
        ) * len(result.get("messages", []))
        if len(envelope.encode()) + reserve > arguments["max_bytes"]:
            raise self.m_error("content_limit", 422)
        return result

    def router(self, implementation: Any, instance: str, binding: str) -> Any:
        """Use scoped handles and supply the route dependencies from one gateway."""

        handles = {f"history-{instance}": "observation-only"}

        def mint(event_id: str) -> str:
            """Produce a scope-specific test handle of the same shape as production."""

            handle = f"msg_{instance}.{len(handles):016x}"
            handles[handle] = event_id
            return handle

        def resolve(handle: str) -> str:
            """Return typed staleness before asking the provider about a foreign handle."""

            if handle not in handles:
                raise HTTPException(409, detail={"error_code": "message_handle_stale"})
            return handles[handle]

        plugin = SimpleNamespace(
            m_provider_capabilities={"limits": {"max_inbox_messages": 5, "max_inbox_bytes": 4096}},
            m_phase="connected",
            m_error_code=None,
            _context=lambda: SimpleNamespace(instance_id=instance),
            _inbox_qualified=lambda: True,
            _limits=lambda: {"max_response_bytes": 8192},
            _binding_tag=lambda: binding,
            _queries=lambda request, allowed: None,
            _mint_handle=mint,
            _handle_event_id=resolve,
            _call=self.call,
        )
        return implementation.ChatInbox.from_plugin(plugin).router


def test_details_fit_small_pages_and_ack_out_of_order(implementation: Any) -> None:
    """Exercise listing, arbitrary item detail, exact reconstruction, and double ack."""

    async def run() -> None:
        """Run the real routes with an independently bounded provider response."""

        wire = InboxWire(implementation)
        app = FastAPI()
        app.include_router(wire.router(implementation, "team", "alpha"), prefix="/team")
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://local"
        ) as client:
            response = await client.get("/team/chat/inbox")
            assert response.status_code == 200
            inbox = response.json()
            assert inbox["unread_count"] == 2
            assert wire.m_body_observed == set()
            assert "text" not in inbox["messages"][0]
            handles = {item["event_id"]: item["handle"] for item in inbox["messages"]}
            urgent = await client.get(f"/team/messages/{handles['urgent']}")
            assert urgent.status_code == 200
            assert urgent.json()["reply_to"] == "parent"
            assert (
                urgent.json()["ack_command"]
                == "houmao-cccc --instance team chat ack --receipt RECEIPT"
            )
            receipt = {"receipt": urgent.json()["receipt"]}
            lost = await client.post("/team/chat/ack", json=receipt)
            repeat = await client.post("/team/chat/ack", json=receipt)
            assert lost.status_code == repeat.status_code == 200
            assert lost.json() == repeat.json() == {"event_id": "urgent", "acknowledged": True}
            assert wire.m_unread == {"alpha": {"long"}, "bravo": {"urgent"}}
            assert wire.m_acks == [("alpha", "urgent")]

            cursor = None
            reconstructed = ""
            assert len(wire.m_messages["long"].encode()) > 640
            while True:
                params = {"max_bytes": 640, **({"cursor": cursor} if cursor else {})}
                page = await client.get(f"/team/messages/{handles['long']}", params=params)
                assert page.status_code == 200, page.text
                assert len(page.content) <= 640
                data = page.json()
                reconstructed += data["text"]
                cursor = data["cursor"]
                if data["complete"]:
                    assert cursor is None and data["receipt"]
                    break
                assert cursor and data["receipt"] is None
            assert reconstructed == wire.m_messages["long"]
            rejected = await client.get(
                f"/team/messages/{handles['long']}", params={"max_bytes": 5}
            )
            assert rejected.status_code == 422
            assert rejected.json()["detail"]["error_code"] == "content_limit"
            assert wire.m_unread["alpha"] == {"long"}

    asyncio.run(run())


def test_inbox_routes_fence_handles_continuations_and_receipts(implementation: Any) -> None:
    """A different scope can see its own chat but cannot read or ack foreign entries."""

    async def run() -> None:
        """Mount two independent bindings and exercise their public endpoints."""

        wire = InboxWire(implementation)
        app = FastAPI()
        app.include_router(wire.router(implementation, "team", "alpha"), prefix="/team")
        app.include_router(wire.router(implementation, "other", "bravo"), prefix="/other")
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://local"
        ) as client:
            first = (await client.get("/team/chat/inbox", params={"limit": 1})).json()
            assert first["has_more"] and first["messages"][0]["event_id"] == "long"
            cursor = first["cursor"]
            foreign_list = await client.get("/other/chat/inbox", params={"cursor": cursor})
            assert foreign_list.status_code == 409
            next_page = (
                await client.get("/team/chat/inbox", params={"limit": 1, "cursor": cursor})
            ).json()
            assert [entry["event_id"] for entry in next_page["messages"]] == ["urgent"]
            handle = next_page["messages"][0]["handle"]
            calls = len(wire.m_calls)
            assert (await client.get(f"/other/messages/{handle}")).status_code == 409
            assert len(wire.m_calls) == calls
            unread = (await client.get(f"/team/messages/{handle}")).json()
            receipt = unread["receipt"]
            assert (
                await client.post("/other/chat/ack", json={"receipt": receipt})
            ).status_code == 422
            rewritten = receipt.replace("ack_team.", "ack_other.", 1)
            assert (
                await client.post("/other/chat/ack", json={"receipt": rewritten})
            ).status_code == 422
            history = await client.get("/team/messages/history-team")
            assert history.status_code == 200
            assert history.json()["complete"] and history.json()["receipt"] is None
            assert wire.m_acks == []

    asyncio.run(run())


def test_delivery_projection_hides_other_recipients_backlogs(implementation: Any) -> None:
    """Preserve native recipient outcomes and omit counts from both nested levels."""

    plugin = importlib.import_module("houmao_cccc.plugin").CcccPlugin
    acknowledged = plugin._project_delivery(
        {
            "event_id": "event1",
            "actor_id": "seen",
            "state": "pending",
            "inbox_state": "available_read",
            "retrieved": True,
            "unread_count": 27,
            "notice": {
                "dispatch_id": "dispatch1",
                "outcome": "accepted",
                "watermark": 4,
                "unread_count": 27,
            },
        }
    )
    offline = plugin._project_delivery(
        {
            "actor_id": "offline",
            "event_id": "event1",
            "state": "pending",
            "inbox_state": "available_unread",
        }
    )
    old = plugin._project_delivery({"actor_id": "legacy", "event_id": "old", "state": "accepted"})
    assert acknowledged == {
        "event_id": "event1",
        "actor_id": "seen",
        "state": "pending",
        "inbox_state": "available_read",
        "retrieved": True,
        "notice": {"dispatch_id": "dispatch1", "outcome": "accepted", "watermark": 4},
    }
    assert offline["actor_id"] == "offline" and offline["inbox_state"] == "available_unread"
    assert old == {"actor_id": "legacy", "event_id": "old", "state": "accepted"}
