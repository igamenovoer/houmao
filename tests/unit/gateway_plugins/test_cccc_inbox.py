"""Exercise the CCCC inbox HTTP projection and its separate acknowledgment authority."""

from __future__ import annotations

import asyncio
from hashlib import md5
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
        self.m_retrieved: set[tuple[str, str]] = set()
        self.m_lose_ack: bool = False
        self.m_expire_receipt: bool = False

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
            if self.m_expire_receipt:
                self.m_expire_receipt = False
                raise self.m_error("inbox_receipt_expired", 422)
            prefix = f"{binding}.receipt."
            if not arguments["receipt"].startswith(prefix):
                raise self.m_error("receipt_scope_error", 422)
            event_id = arguments["receipt"].removeprefix(prefix)
            if event_id in self.m_unread[binding]:
                self.m_unread[binding].remove(event_id)
                self.m_acks.append((binding, event_id))
            if self.m_lose_ack:
                self.m_lose_ack = False
                raise self.m_error("provider_unavailable", 503, outcome="unknown")
            return {"event_id": event_id, "acknowledged": True}
        cursor = arguments.get("cursor")
        if operation == "chat.inbox.list":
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
            assert 0 <= arguments["response_overhead_bytes"] < 512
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
            if complete and addressed:
                self.m_retrieved.add((binding, event_id))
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

        from houmao_cccc.references import ReferenceCodec

        codec = ReferenceCodec()
        codec.m_key = (binding.encode() * 32)[:32]
        codec.m_scope = {"instance": instance, "binding": binding}
        plugin = SimpleNamespace(
            m_connection_token="current",
            m_rotate=asyncio.Event(),
            m_message_evidence=None,
            _references=lambda: codec,
            m_provider_capabilities={"limits": {"max_inbox_messages": 5, "max_inbox_bytes": 4096}},
            m_phase="connected",
            m_error_code=None,
            _context=lambda: SimpleNamespace(instance_id=instance, binding_id=binding),
            _inbox_qualified=lambda: True,
            _limits=lambda: {"max_response_bytes": 8192},
            _binding_tag=lambda: binding,
            _queries=lambda request, allowed: None,
            _mint_handle=mint,
            _handle_event_id=resolve,
            _call=self.call,
            _remember_body_page=lambda request, cursor, response: None,
            _trace_begin=lambda *args, **kwargs: None,
            _trace_finish=lambda *args, **kwargs: None,
        )
        return implementation.ChatInbox.from_plugin(plugin).router


@pytest.mark.parametrize(
    "text",
    [
        "",
        "x" * 49,
        "x" * 50,
        "x" * 51,
        "🪷" * 50 + "end",
        "a\u0301" * 25 + "after",
        "  \t" + "x" * 45 + "\r\n" + "marker",
        "pre" * 64 + "\n",
    ],
)
def test_exact_preview_and_staged_body(implementation: Any, text: str) -> None:
    """Compare HTTP preview, projected cache and full UTF-8 response against the original."""

    async def run() -> None:
        wire = InboxWire(implementation)
        wire.m_messages["urgent"] = text
        wire.m_unread["alpha"] = {"urgent"}
        app = FastAPI()
        app.include_router(wire.router(implementation, "team", "alpha"))
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://local"
        ) as client:
            result = (await client.get("/chat/inbox")).json()
            assert result["next_cursor"] is None
            (row,) = result["messages"]
            assert row["preview"] == text[:50] and row["preview_truncated"] == (len(text) > 50)
            checksum = md5(text.encode(), usedforsecurity=False).hexdigest()
            assert row["body_md5"] == checksum and "text" not in row
            handle = row["handle"]
            preview = await client.get(f"/chat/messages/{handle}")
            assert preview.json()["body_md5"] == checksum
            assert len([op for op, _, _ in wire.m_calls if op == "chat.inbox.details"]) == 2
            body = await client.get(f"/chat/messages/{handle}/body")
            assert (
                body.headers["content-type"] == "text/plain; charset=utf-8"
                and body.content == text.encode()
            )
            assert body.headers["x-houmao-body-md5"] == checksum
            assert wire.m_unread["alpha"] == {"urgent"}

    asyncio.run(run())


def test_private_page_seams_and_marks(implementation: Any) -> None:
    """Verify a multipage body, refresh expired receipts, and reconcile an ambiguous silent mark."""

    async def run() -> None:
        wire = InboxWire(implementation)
        app = FastAPI()
        app.include_router(wire.router(implementation, "team", "alpha"))
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://local"
        ) as client:
            rows = (await client.get("/chat/inbox")).json()["messages"]
            handle = rows[0]["handle"]
            body = await client.get(f"/chat/messages/{handle}/body")
            assert body.content == wire.m_messages["long"].encode()
            assert rows[0]["body_md5"] == md5(body.content, usedforsecurity=False).hexdigest()
            before = len(wire.m_calls)
            wire.m_expire_receipt = True
            wire.m_lose_ack = True
            assert (await client.put(f"/chat/messages/{handle}/read")).status_code == 503
            result = await client.put(f"/chat/messages/{handle}/read")
            assert result.json() == {"status": "read", "handle": handle}
            assert len([op for op, _, _ in wire.m_calls[before:] if op == "chat.inbox.ack"]) == 3
            assert wire.m_acks == [("alpha", "long")]
            assert wire.m_unread["bravo"] == {"urgent"}

    asyncio.run(run())


def test_inbox_scope_and_byte_budget(implementation: Any) -> None:
    """Reject foreign handles, changed pagination inputs, and subminimum byte budgets."""

    async def run() -> None:
        wire = InboxWire(implementation)
        wire.m_messages["long"] = wire.m_messages["urgent"]
        wire.m_chunks = [wire.m_messages["long"]]
        app = FastAPI()
        app.include_router(wire.router(implementation, "team", "alpha"), prefix="/team")
        app.include_router(wire.router(implementation, "other", "bravo"), prefix="/other")
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://local"
        ) as client:
            first = (await client.get("/team/chat/inbox?limit=1")).json()
            (row,) = first["messages"]
            cursor = first["next_cursor"]
            assert (
                cursor
                and (
                    await client.get("/other/chat/inbox", params={"limit": 1, "cursor": cursor})
                ).status_code
                == 409
            )
            assert (
                await client.get("/team/chat/inbox", params={"limit": 2, "cursor": cursor})
            ).status_code == 409
            second = (
                await client.get("/team/chat/inbox", params={"limit": 1, "cursor": cursor})
            ).json()["messages"][0]
            assert second["handle"] != row["handle"] and second["body_md5"] == row["body_md5"]
            before = len(wire.m_calls)
            assert (await client.get("/other/chat/messages/" + row["handle"])).status_code == 409
            assert before == len(wire.m_calls)
            refused = await client.get("/team/chat/inbox?max_bytes=8")
            assert refused.status_code == 422 and refused.json()["detail"]["minimum_bytes"] > 8
            assert (await client.put("/team/chat/messages/history-team/read")).status_code == 403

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


@pytest.mark.parametrize("fault", ["cursor_cycle", "changed_scope", "denied", "interrupted"])
def test_mid_read_failure_keeps_content_private(implementation: Any, fault: str) -> None:
    """Fail before publishing the response, including after a previously authorized cache hit."""

    async def run() -> None:
        wire = InboxWire(implementation)
        wire.m_messages["long"] = "".join(wire.m_chunks)
        scoped_call = wire.call
        active_fault = False

        async def scripted(operation: str, args: dict[str, Any], **kwargs: Any) -> dict[str, Any]:
            if active_fault and operation == "chat.inbox.details" and fault == "denied":
                raise wire.m_error("permission_denied", 403)
            result = await scoped_call(operation, args, **kwargs)
            if active_fault and operation == "chat.inbox.details" and args.get("cursor"):
                if fault == "cursor_cycle":
                    result.update(cursor=args["cursor"], complete=False, receipt=None)
                if fault == "changed_scope":
                    result["sender"] = "replacement"
                if fault == "interrupted":
                    raise wire.m_error("provider_unavailable", 503)
            return result

        wire.call = scripted
        app = FastAPI()
        app.include_router(wire.router(implementation, "team", "alpha"))
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://local"
        ) as client:
            (row,) = (await client.get("/chat/inbox?limit=1")).json()["messages"]
            active_fault = True
            endpoint = "/chat/messages/" + row["handle"] + ("" if fault == "denied" else "/body")
            refused = await client.get(endpoint)
            assert refused.status_code >= 400 and wire.m_chunks[0] not in refused.text
            assert "body_md5" not in refused.text and "x-houmao-body-md5" not in refused.headers

    asyncio.run(run())
