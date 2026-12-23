"""Exercise CCCC plugin authority, immediate handoff, and connection retirement."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from hashlib import sha256
import importlib
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, Mock

from fastapi import FastAPI
import httpx
from pydantic import ValidationError
import pytest
from starlette.requests import Request

from houmao.gateway.access_models import GatewayOwner, GatewayTarget
from houmao.gateway.authorization_models import (
    AuthorizationActor,
    AuthorizationDecision,
    Permission,
)
from houmao.gateway.plugins import (
    PLUGIN_ATTESTATION_NAMESPACE,
    PluginDispatchError,
    PluginDispatchResult,
    PluginOwner,
    verify_plugin_attestation,
)


@pytest.fixture
def implementation(monkeypatch: pytest.MonkeyPatch) -> Any:
    """Import optional source only within the focused unit-test fixture."""

    source = Path(__file__).resolve().parents[3] / "packages/houmao-cccc/src"
    monkeypatch.syspath_prepend(str(source))
    return importlib.import_module("houmao_cccc.plugin")


class Service:
    """Supply an observable provider wire boundary for plugin-only tests."""

    def __init__(self) -> None:
        """Create isolated scripted transport and worker observations."""

        self.m_dispatches: dict[str, dict[str, Any]] = {}
        self.m_inbox_enabled: bool = True
        self.m_snapshot: dict[str, Any] = {
            "unread_count": 0,
            "watermark": 0,
            "revision": 0,
            "covered_watermark": 0,
            "retry_pending": False,
        }
        self.m_inbox: list[dict[str, Any]] = []
        self.m_calls: list[tuple[str, dict[str, Any]]] = []
        self.m_notices: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        self.m_outcomes: list[dict[str, Any]] = []
        self.m_failures: dict[str, Exception] = {}
        self.m_clients: list[Client] = []
        self.m_history: dict[str, Any] = {"messages": [], "has_more": False}
        self.m_stored_events: dict[str, dict[str, Any]] = {}
        self.m_chat_operations: dict[tuple[str, str], dict[str, Any]] = {}
        self.m_lose_chat_response: bool = False
        self.m_block_send: asyncio.Event | None = None
        self.m_send_started: asyncio.Event = asyncio.Event()
        self.m_binding: dict[str, Any] = {
            "protocol_version": 2,
            "group_id": "g1",
            "group_generation": "gg",
            "actor_id": "a1",
            "actor_generation": "gen1",
        }

    def arrive(self, *events: dict[str, Any]) -> None:
        """Commit addressed events to the scripted provider's inbox."""

        self.m_inbox.extend(events)
        self.m_snapshot["unread_count"] = len(self.m_inbox)
        self.m_snapshot["watermark"] += len(events)
        self.m_snapshot["revision"] += len(events)

    def new_client(self, _configuration: Any, _token: str) -> Client:
        """Return one close-observable client per connection epoch."""

        client = Client()
        client.m_service = self
        self.m_clients.append(client)
        return client


class Client:
    """Implement the selected asynchronous transport protocol without HTTP retries."""

    def __init__(self) -> None:
        """Initialize close state and its owning scripted service."""

        self.m_service: Service | None = None
        self.m_closed: bool = False

    async def request(self, operation: str, arguments: dict[str, Any]) -> dict[str, Any]:
        """Produce the exact provider results observed by the plugin worker."""

        assert self.m_service is not None
        service = self.m_service
        service.m_calls.append((operation, dict(arguments)))
        if operation in service.m_failures:
            raise service.m_failures[operation]
        if operation == "binding":
            return service.m_binding
        if operation == "capabilities":
            capabilities: dict[str, Any] = {
                "protocol_version": 2,
                "operations": [
                    "binding",
                    "capabilities",
                    "members",
                    "lease.acquire",
                    "lease.renew",
                    "lease.release",
                    "lease.outcome",
                    "lease.notice.next",
                    "lease.stream",
                    "chat.send",
                    "chat.reply",
                    "chat.retry",
                    "chat.history",
                    "chat.deliveries",
                    "mail.read",
                ],
                "features": {
                    "chat_inbox_notices_v1": service.m_inbox_enabled,
                },
                "limits": {
                    "max_batch_messages": 32,
                    "max_batch_bytes": 65536,
                    "max_handoff_seconds": 15,
                    "max_event_bytes": 65536,
                    "max_history_limit": 100,
                    "max_response_bytes": 262144,
                    "lease_seconds": 45,
                    "max_inbox_messages": 100,
                    "max_inbox_bytes": 262144,
                    "default_inbox_messages": 10,
                    "default_inbox_bytes": 8192,
                },
            }
            if service.m_inbox_enabled:
                capabilities["operations"].extend(
                    [
                        "chat.inbox.status",
                        "chat.inbox.list",
                        "chat.inbox.details",
                        "chat.inbox.ack",
                        "chat.notice.start",
                        "chat.notice.settle",
                    ]
                )
            return capabilities
        if operation == "lease.acquire":
            return {"lease_id": "lease1", "lease_generation": 1, "expires_in_seconds": 45}
        if operation == "lease.notice.next":
            return {"offer": None if service.m_notices.empty() else service.m_notices.get_nowait()}
        if operation == "chat.inbox.status":
            return dict(service.m_snapshot)
        if operation == "chat.notice.start":
            identifier = arguments["dispatch_id"]
            return service.m_dispatches.setdefault(
                identifier,
                {**service.m_snapshot, "dispatch_id": identifier, "outcome": "started"},
            )
        if operation == "chat.notice.settle":
            identifier = arguments["dispatch_id"]
            original = service.m_dispatches[identifier]
            decision = {**original, **arguments}
            service.m_outcomes.append(decision)
            if decision["outcome"] != "deferred":
                service.m_snapshot["covered_watermark"] = decision["watermark"]
            return decision
        if operation == "chat.inbox.list":
            start = int(arguments.get("cursor", "0"))
            messages = service.m_inbox[start : start + arguments["limit"]]
            more = start + len(messages) < len(service.m_inbox)
            return {
                "messages": [self._header(item) for item in messages],
                "unread_count": len(service.m_inbox),
                "cursor": str(start + len(messages)) if more else None,
                "has_more": more,
            }
        if operation == "chat.inbox.details":
            candidates = [*service.m_inbox, *service.m_history["messages"]]
            event_id = arguments["event_id"]
            message = next(item for item in candidates if item["id"] == event_id)
            return {
                **self._header(message),
                "text": message["data"]["text"],
                "reply_to": message["data"].get("reply_to"),
                "complete": True,
                "cursor": None,
                "receipt": "nonce.signature" if message in service.m_inbox else None,
            }
        if operation == "lease.outcome":
            service.m_outcomes.append(dict(arguments))
            return {"recorded": True}
        if operation in {"lease.renew", "lease.release"}:
            return {"ok": True}
        if operation == "chat.history":
            if stored := service.m_stored_events.get(arguments.get("event_id")):
                return {"messages": [stored], "has_more": False}
            rows = [
                *reversed(list(service.m_stored_events.values())),
                *service.m_history["messages"],
            ]
            if arguments.get("event_id"):
                rows = [row for row in rows if row["id"] == arguments["event_id"]]
            if before := arguments.get("before_event_id"):
                positions = [i for i, row in enumerate(rows) if row["id"] == before]
                if not positions:
                    from houmao_cccc.client import ProviderError

                    raise ProviderError("event_not_found", 404)
                rows = rows[positions[0] + 1 :]
            count = arguments.get("limit", 50)
            result = {"messages": rows[:count], "has_more": len(rows) > count}
            if len(json.dumps(result).encode()) > arguments.get("max_bytes", 1048576):
                from houmao_cccc.client import ProviderError

                raise ProviderError("content_limit", 422)
            return result
        if operation == "members":
            return {
                "members": [
                    {
                        "id": "a2",
                        "title": "Peer",
                        "role": "peer",
                        "enabled": True,
                        "receive_status": "connected",
                        "env": {"SECRET": "private"},
                    }
                ]
            }
        if operation in {"chat.send", "chat.reply"}:
            service.m_send_started.set()
            if service.m_block_send is not None:
                await service.m_block_send.wait()
            key = (operation, arguments["operation_id"])
            if previous := service.m_chat_operations.get(key):
                return {"stored": True, "event": previous, "deliveries": [], "duplicate": True}
            outgoing = event(
                "outgoing"
                if not service.m_stored_events
                else "outgoing-" + str(len(service.m_stored_events))
            )
            outgoing["data"]["to"] = arguments.get("to", ["a2"])
            outgoing["data"]["message_mode"] = arguments.get("mode", "send")

            outgoing["by"] = "a1"
            outgoing["data"]["text"] = arguments["text"]
            if operation == "chat.reply":
                outgoing["data"]["reply_to"] = arguments["event_id"]
            service.m_stored_events[outgoing["id"]] = outgoing
            service.m_chat_operations[key] = outgoing
            if service.m_lose_chat_response:
                service.m_lose_chat_response = False
                from houmao_cccc.client import ProviderError

                raise ProviderError("provider_unavailable", 503, True, outcome="unknown")
            return {"stored": True, "event": outgoing, "deliveries": []}
        if operation == "chat.deliveries":
            identifier = arguments["event_id"]
            original = service.m_stored_events.get(identifier) or next(
                (item for item in service.m_history["messages"] if item["id"] == identifier),
                None,
            )
            records = []
            if original is not None:
                for actor_id in original["data"]["to"]:
                    records.append(
                        {
                            "state": "uncertain",
                            "actor_id": actor_id,
                            "actor_generation": "gen1" if actor_id == "a1" else "gen2",
                        }
                    )
            return {
                "event_id": identifier,
                "deliveries": records,
                "has_more": False,
            }
        if operation == "chat.retry":
            return {"deliveries": [{"state": "uncertain", "actor_id": "a2"}]}
        if operation == "progress.status":
            return {
                "sender": True,
                "rows": [
                    {"actor_id": "a2", "actor_generation": "gen2", "native": {}, "milestones": {}}
                ],
                "native_available": False,
                "vendor_complete": False,
            }
        if operation == "chat.reconcile":
            operation_id = arguments["operation_id"]
            item = service.m_chat_operations.get(
                ("chat.send", operation_id)
            ) or service.m_chat_operations.get(("chat.reply", operation_id))
            if item is not None:
                return {"status": "stored", "event_id": item["id"]}
            return {"status": "unknown", "coverage": "complete"}
        raise AssertionError(operation)

    @staticmethod
    def _header(message: dict[str, Any]) -> dict[str, Any]:
        """Provide the wire header for one exact message."""

        return {
            "event_id": message["id"],
            "sender": message["by"],
            "timestamp": message["ts"],
            "mode": message["data"]["message_mode"],
            "body_bytes": len(message["data"]["text"].encode()),
        }

    async def verify_binding(self) -> None:
        """Exercise the service binding error contract on every connection."""

        binding = await self.request("binding", {})
        if binding["protocol_version"] != 2 or binding["actor_generation"] != "gen1":
            from houmao_cccc.client import ProviderError

            raise ProviderError("receiver_incompatible", 503, False)

    async def capabilities(self) -> dict[str, Any]:
        """Return the provider capabilities negotiated by the worker."""

        return await self.request("capabilities", {})

    async def offer_stream(
        self, lease_id: str, generation: int, **kwargs: Any
    ) -> AsyncIterator[dict[str, Any]]:
        """Supply independent bounded chat observations and deferred Mail offers."""

        assert self.m_service is not None
        service = self.m_service
        if kwargs["kind"] == "chat_notice":
            snapshot = service.m_snapshot
            if snapshot["revision"] > kwargs["after_sequence"]:
                yield {
                    **service.m_binding,
                    **snapshot,
                    "sequence": snapshot["revision"],
                    "lease_generation": generation,
                    "kind": "chat_notice",
                }
            await asyncio.sleep(0.005)
            return
        assert kwargs["kind"] == "mail_notice"
        try:
            result = await asyncio.wait_for(service.m_notices.get(), timeout=0.03)
        except TimeoutError:
            return
        if result["sequence"] > kwargs["after_sequence"]:
            yield result

    async def aclose(self) -> None:
        """Record transport cleanup without retaining request bodies."""

        self.m_closed = True


def event(identifier: str) -> dict[str, Any]:
    """Create a synthetic native CCCC history event."""

    return {
        "id": identifier,
        "kind": "chat.message",
        "by": "a2",
        "ts": "2026-01-01T00:00:00Z",
        "data": {"text": "Synthetic text", "to": ["a1"], "message_mode": "send"},
    }


def admitted(permissions: tuple[Permission, ...]) -> AuthorizationDecision:
    """Supply a pre-admitted open request in a plugin-only test gateway."""

    return AuthorizationDecision(
        actor=AuthorizationActor(
            kind="credential",
            principal_id="caller",
            key_id="SHA256:" + "a" * 43,
            enrollment_id="test-enrollment",
        ),
        target=GatewayTarget(
            owner=GatewayOwner(agent_id="owner1", context_id="context1"),
            incarnation="runtime1",
        ),
        listener_id="listener1",
        permissions=permissions,
        basis="open",
        policy_id="policy",
        policy_revision=0,
        open_epoch=0,
    )


def offer(**overrides: Any) -> dict[str, Any]:
    """Create one current finite delivery offer with full registration scope."""

    return {
        "attempt_id": "attempt1",
        "sequence": 1,
        "timestamp": "2026-01-01T00:00:00Z",
        "event_id": "event1",
        "group_id": "g1",
        "group_generation": "gg",
        "actor_id": "a1",
        "actor_generation": "gen1",
        "lease_generation": 1,
        "message_mode": "send",
        "text": "Synthetic incoming chat",
        "sender": "a2",
        "reply_to": None,
        "remaining_seconds": 1.0,
        **overrides,
    }


async def eventually(predicate: Any) -> None:
    """Bound waiting for a background event without hiding worker failures."""

    async with asyncio.timeout(2):
        while not predicate():
            await asyncio.sleep(0.005)


@asynccontextmanager
async def harness(
    implementation: Any,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    *,
    start: bool = True,
    delivery: Any = None,
) -> AsyncIterator[SimpleNamespace]:
    """Activate the real plugin lifespan against isolated public SDK capabilities."""

    service = Service()
    monkeypatch.setattr(implementation.ProviderClient, "from_config", service.new_client)
    config = implementation.CcccConfiguration(
        endpoint="http://127.0.0.1:8848",
        group_id="g1",
        group_generation="gg",
        actor_id="a1",
        actor_generation="gen1",
        service_id="service1",
        binding_id="binding1",
        delivery=delivery or implementation.DeliverySettings(pull_interval=0.02),
        reconnect_delay_seconds=0.05,
        renew_interval_seconds=0.01,
    )
    tasks: list[asyncio.Task[None]] = []

    def start_worker(_name: str, worker: Any) -> None:
        """Emulate host-owned asynchronous worker supervision."""

        if start:
            tasks.append(asyncio.create_task(worker()))

    context = SimpleNamespace(
        owner=PluginOwner(agent_id="owner1", runtime_session_id="runtime1"),
        instance_id="team",
        binding_id="binding1",
        listener=None,
        credentials=SimpleNamespace(
            read=Mock(
                return_value={
                    "agent_id": "owner1",
                    "endpoint": config.endpoint,
                    "group_id": "g1",
                    "group_generation": "gg",
                    "actor_id": "a1",
                    "actor_generation": "gen1",
                    "service_id": "service1",
                    "binding_id": "binding1",
                    "enrollment_id": "test-enrollment",
                    "private_key": "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=",
                    "server_public_key": "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=",
                }
            )
        ),
        state=SimpleNamespace(path=lambda name: tmp_path / name),
        events=SimpleNamespace(
            dispatch=AsyncMock(return_value=PluginDispatchResult(source_event_id="event1")),
            wait_until_ready=AsyncMock(return_value=object()),
            validate=Mock(),
        ),
        workers=SimpleNamespace(start_soon=start_worker),
        report_connection=Mock(),
        log=Mock(),
    )
    plugin = implementation.CcccPlugin.from_config(context, config)
    app = FastAPI()

    @app.middleware("http")
    async def admit_test_caller(request: Request, call_next: Any) -> Any:
        """Supply a gateway-style decision for this standalone plugin router."""

        action = (
            "plugin.cccc.messages.trace.read"
            if request.url.path.endswith("/trace")
            and request.headers.get("x-test-chat-only") is None
            else "plugin.cccc.chat.send"
        )
        request.state.gateway_grant = admitted(
            permissions=(Permission(action=action, resource="plugin:team:binding1"),)
        )
        return await call_next(request)

    app.include_router(plugin.router, prefix="/v1/plugins/team")
    async with plugin.lifespan():
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://local"
        ) as http:
            if start:
                await eventually(lambda: plugin.m_phase == "connected")
            try:
                yield SimpleNamespace(
                    plugin=plugin, service=service, context=context, http=http, tasks=tasks
                )
            finally:
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)


def test_factory_stages_routes_without_resources(implementation: Any, tmp_path: Path) -> None:
    """Construction must neither read credentials nor private reference state."""

    context = SimpleNamespace(credentials=Mock(), state=Mock(), workers=Mock())
    config = implementation.CcccConfiguration(
        endpoint="http://127.0.0.1:8848",
        group_id="g1",
        group_generation="gg",
        actor_id="a1",
        actor_generation="gen1",
        service_id="service1",
        binding_id="binding1",
    )
    plugin = implementation.CcccPlugin.from_config(context, config)
    assert plugin.router.routes
    context.credentials.read.assert_not_called()
    context.state.path.assert_not_called()
    context.workers.start_soon.assert_not_called()


@pytest.mark.parametrize(
    "overrides",
    [
        {"to": []},
        {"to": ["someone@example.test"]},
        {"to": ["user", "peer"]},
        {"to": ["peer", "peer"]},
        {"mode": "mail"},
        {"by": "user"},
        {"text": "  "},
    ],
)
def test_send_schema_rejects_unsupported_authority(implementation: Any, overrides: Any) -> None:
    """Reject recipient translation, deferred mode, and ordinary sender overrides."""

    with pytest.raises(ValidationError):
        implementation.SendRequest.model_validate(
            {
                "operation_id": "op1",
                "to": ["peer"],
                "text": "Synthetic",
                **overrides,
            }
        )


def test_status_members_and_capabilities_are_safe(
    implementation: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Snapshot reads avoid network calls and capabilities exclude unimplemented Mail."""

    async def exercise() -> None:
        """Read actual routes while observing the scripted provider."""

        async with harness(implementation, monkeypatch, tmp_path) as h:
            # The background lease can renew while either foreground route runs.
            foreground = AsyncMock(side_effect=AssertionError("Snapshot called the provider"))
            with monkeypatch.context() as snapshot:
                snapshot.setattr(h.plugin, "_call", foreground)
                binding = await h.http.get("/v1/plugins/team/binding")
                capabilities = await h.http.get("/v1/plugins/team/capabilities")
            foreground.assert_not_awaited()
            assert binding.json()["agent_id"] == "owner1"
            assert "token" not in binding.text
            assert "mail.read" not in capabilities.json()["operations"]
            assert capabilities.json()["mail"]["available"] is False
            assert capabilities.json()["mail"]["qualified"] is False
            members = await h.http.get("/v1/plugins/team/chat/members")
            assert members.status_code == 200
            assert "SECRET" not in members.text and "env" not in members.text
            assert set(members.json()) == {"members"}
            discovery = await h.http.get("/v1/plugins/team/discovery")
            assert discovery.status_code == 200
            assert discovery.json() == {
                "endpoint": "http://127.0.0.1:8848",
                "group_id": "g1",
                "actor_id": "a1",
                "actor_generation": "gen1",
                "protocol_version": 2,
                "operations": h.plugin.m_provider_capabilities["operations"],
            }
            rejected = await h.http.get("/v1/plugins/team/binding?sender=other")
            assert rejected.status_code == 422

    asyncio.run(exercise())


def test_members_asserts_the_selected_group_without_switching_provider_scope(
    implementation: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Compare an optional Group assertion before reading the existing membership."""

    async def exercise() -> None:
        """Check both successful calls and the requests rejected before provider access."""

        async with harness(implementation, monkeypatch, tmp_path) as h:
            route = "/v1/plugins/team/chat/members"
            plain = await h.http.get(route)
            matching = await h.http.get(route, params={"expected_group_id": "g1"})
            assert plain.status_code == matching.status_code == 200
            assert matching.json() == plain.json()
            mismatch = await h.http.get(route, params={"expected_group_id": "private-other-group"})
            assert mismatch.status_code == 409
            assert mismatch.json()["detail"]["error_code"] == "group_conflict"
            assert "gateway URL and instance" in mismatch.json()["detail"]["guidance"]
            assert "private-other-group" not in mismatch.text
            for params in (
                [("expected_group_id", "")],
                [("expected_group_id", " g1")],
                [("expected_group_id", "g\x00private")],
                [("expected_group_id", "g" * 257)],
                [("expected_group_id", "g1"), ("expected_group_id", "g1")],
            ):
                rejected = await h.http.get(route, params=params)
                assert rejected.status_code == 422
                assert rejected.json()["detail"]["error_code"] == "invalid_group_assertion"
            assert [args for op, args in h.service.m_calls if op == "members"] == [{}, {}]

    asyncio.run(exercise())


def test_delivery_receipts_select_the_same_events_by_handle_or_reference(
    implementation: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Incoming, outgoing, and history handles all use the original receipt operation."""

    async def exercise() -> None:
        """Compare both target forms against the recorded provider calls."""

        async with harness(implementation, monkeypatch, tmp_path) as h:
            h.service.arrive(event("event1"))
            inbox = await h.http.get("/v1/plugins/team/chat/inbox")
            incoming_handle = inbox.json()["messages"][0]["handle"]
            h.service.m_history = {"messages": [event("event1")], "has_more": False}
            selected = await h.http.get("/v1/plugins/team/chat/history")
            historical = selected.json()["messages"][0]
            sent = await h.http.post(
                "/v1/plugins/team/chat/messages",
                json={
                    "operation_id": "send1",
                    "to": ["a2"],
                    "text": "Synthetic",
                },
            )
            replied = await h.http.post(
                f"/v1/plugins/team/chat/messages/{incoming_handle}/replies",
                json={"operation_id": "reply1", "text": "Synthetic"},
            )
            assert selected.status_code == sent.status_code == replied.status_code == 200
            assert incoming_handle != historical["handle"]
            for handle in (
                incoming_handle,
                historical["handle"],
                sent.json()["handle"],
                replied.json()["handle"],
            ):
                response = await h.http.get(
                    f"/v1/plugins/team/chat/messages/{handle}/progress", params={"limit": 1}
                )
                assert response.status_code == 200 and response.json()["handle"] == handle
                assert "event" not in response.json() and "Synthetic" not in response.text
            assert [
                args["event_id"] for op, args in h.service.m_calls if op == "chat.deliveries"
            ] == ["event1", "event1", "outgoing", "outgoing-1"]

    asyncio.run(exercise())


def test_delivery_receipts_reject_invalid_or_foreign_targets_before_provider_read(
    implementation: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Reject malformed, expired, or foreign selectors with scope-specific diagnostics."""

    async def exercise() -> None:
        """Check the gateway route directly, including duplicate HTTP parameters."""

        async with harness(implementation, monkeypatch, tmp_path) as h:
            handle = h.plugin._mint_handle("event1")
            route = f"/v1/plugins/team/chat/messages/{handle}/progress"
            for query in ("handle", "event_id", "event_ref"):
                invalid = await h.http.get(route, params={query: "extra"})
                assert (
                    invalid.status_code == 422
                    and invalid.json()["detail"]["error_code"] == "unsupported_query"
                )
            foreign_context = SimpleNamespace(
                **{
                    **vars(h.context),
                    "owner": PluginOwner(agent_id="other", runtime_session_id="other-runtime"),
                    "binding_id": "other-binding",
                }
            )
            foreign = implementation.CcccPlugin.from_config(
                foreign_context, h.plugin.m_config.model_copy(update={"group_id": "other-group"})
            )
            foreign_handle = foreign._mint_handle("event1")
            foreign_ref = implementation.ReferenceCodec.from_context(foreign_context).encode(
                "event", {"event_id": "event1"}
            )
            monkeypatch.setattr(implementation, "_HANDLE_TTL_SECONDS", 0.0)
            expired_handle = h.plugin._mint_handle("event1")
            for stale in (foreign_handle, expired_handle):
                result = await h.http.get(f"/v1/plugins/team/chat/messages/{stale}/progress")
                assert result.status_code == 409
                assert result.json()["detail"]["error_code"] == "message_handle_stale"
                assert "authorized CCCC chat history" in result.json()["detail"]["guidance"]
            for invalid_ref in (foreign_ref, "mistyped"):
                result = await h.http.get(route, params={"event_ref": invalid_ref})
                assert result.status_code == 422
                assert result.json()["detail"]["error_code"] == "unsupported_query"
            assert all(op != "chat.deliveries" for op, _ in h.service.m_calls)

    asyncio.run(exercise())


def test_send_and_reply_preserve_actor_and_native_references(
    implementation: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Use one service mutation and scoped reply references without sender fields."""

    async def exercise() -> None:
        """Call the real HTTP handlers and inspect provider arguments."""

        async with harness(implementation, monkeypatch, tmp_path) as h:
            sent = await h.http.post(
                "/v1/plugins/team/chat/messages",
                json={
                    "operation_id": "send1",
                    "to": ["a2"],
                    "text": "Synthetic",
                },
            )
            assert sent.status_code == 200
            result = sent.json()
            assert result["status"] == "stored" and set(result) == {
                "status",
                "handle",
                "operation_id",
            }
            replied = await h.http.post(
                f"/v1/plugins/team/chat/messages/{result['handle']}/replies",
                json={
                    "operation_id": "reply1",
                    "text": "Reply",
                },
            )
            assert replied.status_code == 200
            calls = [
                (op, args) for op, args in h.service.m_calls if op in {"chat.send", "chat.reply"}
            ]
            assert [op for op, _ in calls] == ["chat.send", "chat.reply"]
            assert calls[1][1]["event_id"] == "outgoing"
            assert all("by" not in args and "actor_id" not in args for _, args in calls)

    asyncio.run(exercise())


def test_message_trace_verifies_only_with_its_own_permission(
    implementation: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Keep detached evidence private and verify an attestation after key rotation."""

    async def exercise() -> None:
        """Send, reply, and inspect the exact child and parent across rotation."""

        async with harness(implementation, monkeypatch, tmp_path) as h:
            historical = h.plugin._mint_handle("old-event")
            old = await h.http.get(f"/v1/plugins/team/messages/{historical}/trace")
            assert old.json()["state"] == "historical_evidence_unavailable"
            reply = await h.http.post(
                f"/v1/plugins/team/chat/messages/{historical}/replies",
                json={"operation_id": "reply-op", "text": "Private note"},
            )
            assert reply.status_code == 200
            assert set(reply.json()) == {"status", "handle", "operation_id"}
            child = reply.json()["handle"]
            route = f"/v1/plugins/team/messages/{child}/trace"
            denied = await h.http.get(route, headers={"x-test-chat-only": "1"})
            assert denied.status_code == 403 and "signature" not in denied.text
            replacement_key = h.plugin._trace_store().rotate()
            result = await h.http.get(route)
            assert result.status_code == 200 and "Private note" not in result.text
            evidence = result.json()["records"][0]
            assert evidence["state"] == "verified"
            assert evidence["namespace"] == PLUGIN_ATTESTATION_NAMESPACE
            metadata = evidence["metadata"]
            assert metadata["caller"]["kind"] == "credential"
            assert metadata["caller"]["basis"] == "open"
            assert metadata["operation"] == "reply" and metadata["operation_id"] == "reply-op"
            assert metadata["parent_event_id"] == "old-event"
            assert metadata["event_id"] == h.plugin._handle_event_id(child)
            assert metadata["actor_generation"] == "gen1"
            assert metadata["content_sha256"] == sha256(b"Private note").hexdigest()
            key = evidence["verification_key"]
            assert key["key_id"] != replacement_key and key["retired_at"] is not None
            canonical = json.dumps(
                metadata, sort_keys=True, ensure_ascii=True, separators=(",", ":")
            ).encode("ascii")
            assert verify_plugin_attestation(key["public_key"], canonical, evidence["signature"])
            assert not verify_plugin_attestation(
                key["public_key"], canonical + b" ", evidence["signature"]
            )

    asyncio.run(exercise())


def test_failed_trace_finalization_reconciles_without_resending(
    implementation: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Recover a committed outcome after an interrupted signing step."""

    async def exercise() -> None:
        """Retry the same operation and observe read-only provider calls."""

        async with harness(implementation, monkeypatch, tmp_path) as h:
            payload = {
                "operation_id": "send-recovery",
                "to": ["a2"],
                "text": "Synthetic trace recovery",
            }
            route = "/v1/plugins/team/chat/messages"
            trace_type = type(h.plugin._trace_store())
            with monkeypatch.context() as broken:
                broken.setattr(
                    trace_type,
                    "_sign_pending",
                    Mock(side_effect=implementation.ProviderError("message_trace_unavailable")),
                )
                failed = await h.http.post(route, json=payload)
                assert failed.status_code == 503
                assert failed.json()["detail"]["dispatch_outcome"] == "unknown"
                handle = h.plugin._mint_handle("outgoing")
                pending = await h.http.get(f"/v1/plugins/team/messages/{handle}/trace")
                assert pending.json()["records"] == [{"state": "pending", "operation": "send"}]
            recovered = await h.http.get(
                "/v1/plugins/team/chat/operations/" + payload["operation_id"]
            )
            assert recovered.status_code == 200
            assert recovered.json()["status"] == "stored"
            operations = [operation for operation, _ in h.service.m_calls]
            assert operations.count("chat.send") == 1
            assert "binding" in operations
            assert "chat.deliveries" not in operations
            handle = recovered.json()["handle"]
            evidence = await h.http.get(f"/v1/plugins/team/messages/{handle}/trace")
            assert [row["state"] for row in evidence.json()["records"]] == ["verified"]

    asyncio.run(exercise())


def test_trace_cursors_cannot_select_evidence_for_a_second_event(
    implementation: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Page through distinct signed observations only within the selected message."""

    async def exercise() -> None:
        """Record two independently signed observations and continue one event page."""

        async with harness(implementation, monkeypatch, tmp_path) as h:
            for identifier in ("queued-evidence", "presented-evidence"):
                intent = h.plugin._trace_begin(
                    None,
                    "progress",
                    identifier,
                    event_id="event1",
                    evidence_kind="harness_observed",
                )
                h.plugin._trace_finish(intent, "event1", {"evidence_id": identifier})
            first_handle = h.plugin._mint_handle("event1")
            second_handle = h.plugin._mint_handle("event2")
            route = "/v1/plugins/team/messages"
            first = await h.http.get(f"{route}/{first_handle}/trace", params={"limit": 1})
            assert first.status_code == 200
            document = first.json()
            assert document["records"][0]["metadata"]["operation_id"] == "queued-evidence"
            cursor = document["next_cursor"]
            second = await h.http.get(f"{route}/{first_handle}/trace", params={"cursor": cursor})
            assert second.json()["records"][0]["metadata"]["operation_id"] == "presented-evidence"
            assert second.json()["next_cursor"] is None
            foreign = await h.http.get(f"{route}/{second_handle}/trace", params={"cursor": cursor})
            assert foreign.status_code == 422 and "signature" not in foreign.text

    asyncio.run(exercise())


def test_trace_signing_must_be_available_before_a_chat_operation(
    implementation: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A signing initialization failure leaves the native operation unsent."""

    async def exercise() -> None:
        """Use an unsafe state directory and exercise the actual chat route."""

        async with harness(implementation, monkeypatch, tmp_path) as h:
            path = tmp_path / "message-trace"
            path.mkdir()
            path.chmod(0o755)
            result = await h.http.post(
                "/v1/plugins/team/chat/messages",
                json={
                    "operation_id": "send-fails-closed",
                    "to": ["a2"],
                    "text": "Synthetic failure",
                },
            )
            assert result.status_code == 503
            assert result.json()["detail"]["dispatch_outcome"] == "not_sent"
            assert all(operation != "chat.send" for operation, _ in h.service.m_calls)

    asyncio.run(exercise())


def test_trace_recovers_a_lost_provider_result_via_native_idempotency(
    implementation: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Resolve an unconfirmed transport outcome using the retained native operation ID."""

    async def exercise() -> None:
        """Lose the first committed result and use the same operation for recovery."""

        async with harness(implementation, monkeypatch, tmp_path) as h:
            h.service.m_lose_chat_response = True
            payload = {
                "operation_id": "send-reconcile",
                "to": ["a2"],
                "text": "Synthetic lost response recovery",
            }
            route = "/v1/plugins/team/chat/messages"
            failed = await h.http.post(route, json=payload)
            assert failed.status_code == 503 and len(h.service.m_chat_operations) == 1
            assert failed.json()["detail"]["dispatch_outcome"] == "unknown"
            recovered = await h.http.get(
                "/v1/plugins/team/chat/operations/" + payload["operation_id"]
            )
            assert recovered.status_code == 200 and recovered.json()["status"] == "stored"
            assert len(h.service.m_chat_operations) == 1
            handle = recovered.json()["handle"]
            evidence = await h.http.get(f"/v1/plugins/team/messages/{handle}/trace")
            assert [row["state"] for row in evidence.json()["records"]] == ["verified"]

    asyncio.run(exercise())


def test_stale_binding_and_foreign_reference_fail_before_provider(
    implementation: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Never interpret stale handles through a newly selected owner binding."""

    async def exercise() -> None:
        """Submit invalid operation targeting while observing provider mutations."""

        async with harness(implementation, monkeypatch, tmp_path) as h:
            monkeypatch.setattr(h.plugin, "m_connection_token", None)
            refused = await h.http.post(
                "/v1/plugins/team/chat/messages",
                json={"operation_id": "stale", "text": "never sent", "to": ["a2"]},
            )
            assert refused.status_code == 409
            foreign = await h.http.post(
                "/v1/plugins/team/chat/messages/msg_team.nonexistent/replies",
                json={"operation_id": "foreign", "text": "never sent"},
            )
            assert foreign.status_code == 409
            assert all(kind not in {"chat.send", "chat.reply"} for kind, _ in h.service.m_calls)

    asyncio.run(exercise())


def test_expired_handle_requires_exact_history_selection(
    implementation: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Issue a fresh handle only for an explicitly selected Actor-visible event."""

    async def exercise() -> None:
        async with harness(implementation, monkeypatch, tmp_path) as h:
            monkeypatch.setattr(implementation, "_HANDLE_TTL_SECONDS", 0.0)
            expired = h.plugin._mint_handle("event1")
            stale = await h.http.get(f"/v1/plugins/team/chat/messages/{expired}")
            assert stale.status_code == 409
            assert stale.json()["detail"]["error_code"] == "message_handle_stale"
            assert not any(op == "chat.history" for op, _ in h.service.m_calls)
            monkeypatch.setattr(implementation, "_HANDLE_TTL_SECONDS", 60.0)
            h.service.m_history = {"messages": [event("event1")], "has_more": False}
            selected = await h.http.get("/v1/plugins/team/chat/history")
            refreshed = selected.json()["messages"][0]["handle"]
            assert selected.status_code == 200 and refreshed != expired
            assert (
                await h.http.get(f"/v1/plugins/team/chat/messages/{refreshed}")
            ).status_code == 200

    asyncio.run(exercise())


@pytest.mark.parametrize(
    "status,outcome,expected",
    [
        (503, "not_sent", "failed"),
        (503, "unknown", "uncertain"),
    ],
)
def test_refused_dispatch_reports_failure_without_replay(
    implementation: Any,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    status: int,
    outcome: str,
    expected: str,
) -> None:
    """Readiness recovery alone never dispatches a formerly refused payload."""

    async def exercise() -> None:
        """Fail one provider attempt then let the body become ready."""

        async with harness(implementation, monkeypatch, tmp_path) as h:
            h.context.events.dispatch.side_effect = PluginDispatchError(
                error_code="invalid_event",
                status_code=status,
                retryable=True,
                dispatch_outcome=outcome,
            )
            h.service.arrive(event("event1"))
            await eventually(lambda: len(h.service.m_outcomes) == 1)
            assert h.service.m_outcomes[0]["outcome"] == expected
            h.context.events.dispatch.side_effect = None
            await asyncio.sleep(0.08)
            assert h.context.events.dispatch.await_count == 1
            assert sorted(p.name for p in tmp_path.iterdir()) == ["reference-key"]

    asyncio.run(exercise())


@pytest.mark.parametrize("native_queued", [False, True])
def test_count_notice_leaves_original_chat_available(
    implementation: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, native_queued: bool
) -> None:
    """Settle count-only admission independently of the two addressed messages."""

    async def exercise() -> None:
        async with harness(implementation, monkeypatch, tmp_path) as h:
            if native_queued:
                h.context.events.dispatch.return_value = PluginDispatchResult(
                    source_event_id="notice",
                    native_admission="queued",
                    native_prompt_id="hermes-admission-1",
                )
            original = event("event1")
            original["data"]["text"] = "/compact"
            h.service.arrive(original, event("event2"))
            await eventually(lambda: len(h.service.m_outcomes) == 1)
            assert h.service.m_outcomes[0]["outcome"] == "accepted"
            notice = h.context.events.dispatch.call_args.args[0]
            assert notice.text is None
            assert notice.presentation.model_dump() == {"unread_count": 2}
            h.context.events.dispatch.assert_awaited_once()
            inbox = (await h.http.get("/v1/plugins/team/chat/inbox")).json()
            assert len(inbox["messages"]) == 2
            handle = inbox["messages"][0]["handle"]
            detail = await h.http.get(f"/v1/plugins/team/chat/messages/{handle}/body")
            assert detail.text == "/compact"

    asyncio.run(exercise())


def test_notice_deadline_cancels_sdk_dispatch(
    implementation: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Cancellation reaches the SDK's request fence before a late body handoff."""

    async def exercise() -> None:
        """Use a pending dispatcher to observe deadline cancellation."""

        cancelled = asyncio.Event()

        async def pending(_event: Any, **_kwargs: Any) -> Any:
            """Represent a handoff that cannot confirm before expiry."""

            try:
                await asyncio.Event().wait()
            finally:
                cancelled.set()

        async with harness(implementation, monkeypatch, tmp_path) as h:
            h.context.events.dispatch.side_effect = pending
            h.plugin.m_config = h.plugin.m_config.model_copy(
                update={"request_timeout_seconds": 0.06}
            )
            h.service.arrive(event("event1"))
            await eventually(lambda: len(h.service.m_outcomes) == 1)
            assert cancelled.is_set()
            assert h.service.m_outcomes[0]["outcome"] == "uncertain"

    asyncio.run(exercise())


def test_deferred_notice_rechecks_the_same_watermark_with_a_fresh_start_id(
    implementation: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Preserve unread state through a definitive late readiness loss."""

    async def exercise() -> None:
        async with harness(implementation, monkeypatch, tmp_path) as h:
            h.context.events.dispatch.side_effect = [
                PluginDispatchError(error_code="not_ready", status_code=409, retryable=True),
                PluginDispatchResult(source_event_id="event1"),
            ]
            h.service.arrive(event("event1"), event("event2"))
            await eventually(lambda: len(h.service.m_outcomes) == 2)
            deferred, accepted = h.service.m_outcomes
            assert deferred["outcome"] == "deferred" and accepted["outcome"] == "accepted"
            assert deferred["dispatch_id"] != accepted["dispatch_id"]
            assert deferred["watermark"] == accepted["watermark"] == 2

    asyncio.run(exercise())


def test_a_notice_start_response_cannot_extend_the_native_handoff_deadline(
    implementation: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A late provider start result must never authorize an expired native handoff."""

    async def exercise() -> None:
        async with harness(implementation, monkeypatch, tmp_path) as h:
            original = Client.request
            first = True

            async def delayed(
                client: Client, operation: str, arguments: dict[str, Any]
            ) -> dict[str, Any]:
                """Commit the first start, then delay that response past the provider fence."""

                nonlocal first
                result = await original(client, operation, arguments)
                if operation == "chat.notice.start" and first:
                    first = False
                    await asyncio.sleep(1.02)
                return result

            monkeypatch.setattr(Client, "request", delayed)
            h.plugin.m_provider_capabilities["limits"]["max_handoff_seconds"] = 1
            h.service.arrive(event("event1"))
            await eventually(lambda: len(h.service.m_outcomes) == 2)
            deferred, accepted = h.service.m_outcomes
            assert deferred["outcome"] == "deferred"
            assert deferred["error_code"] == "dispatch_timeout"
            assert accepted["outcome"] == "accepted"
            h.context.events.dispatch.assert_awaited_once()

    asyncio.run(exercise())


def test_transport_switch_waits_for_active_handoff_and_fences_handles(
    implementation: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Apply a revision, drain the old start, and acquire a push lease after release."""

    async def exercise() -> None:
        async with harness(implementation, monkeypatch, tmp_path) as h:
            route = "/v1/plugins/team/delivery"
            initial = (await h.http.get(route)).json()
            assert initial["effective"]["transport"] == "pull"
            started, finish = asyncio.Event(), asyncio.Event()

            async def dispatch(_event: Any, **_kwargs: Any) -> Any:
                started.set()
                await finish.wait()
                return PluginDispatchResult(source_event_id="event1")

            h.context.events.dispatch.side_effect = dispatch
            h.service.arrive(event("event1"))
            async with asyncio.timeout(2):
                await started.wait()
            old_token = h.plugin.m_connection_token
            old_handle = h.plugin._mint_handle("event1")
            settings = {"transport": "push", "push_policy": "asap"}
            transition = await h.http.put(route, json={"revision": 0, "settings": settings})
            assert transition.status_code == 200
            assert transition.json()["desired"]["transport"] == "push"
            assert transition.json()["effective"]["transport"] == "pull"
            assert transition.json()["transition"] == "applying"
            conflict = await h.http.put(route, json={"revision": 0, "settings": settings})
            assert conflict.status_code == 409
            finish.set()
            await eventually(
                lambda: (
                    h.plugin.m_effective is not None and h.plugin.m_effective.transport == "push"
                )
            )
            assert h.service.m_outcomes[0]["outcome"] == "accepted"
            assert h.plugin.m_connection_token != old_token
            operations = [op for op, _ in h.service.m_calls]
            assert operations.index("chat.notice.settle") < operations.index("lease.release")
            assert [
                args["transport"] for op, args in h.service.m_calls if op == "lease.acquire"
            ] == ["pull", "push"]
            old = await h.http.get(f"/v1/plugins/team/chat/messages/{old_handle}")
            assert (
                old.status_code == 409
                and old.json()["detail"]["error_code"] == "message_handle_stale"
            )

            h.context.events.wait_until_ready.side_effect = None
            h.service.arrive(event("event2"), event("event3"))
            await eventually(lambda: len(h.service.m_outcomes) == 2)
            assert [receipt["watermark"] for receipt in h.service.m_outcomes] == [1, 3]

    asyncio.run(exercise())


def test_notice_admission_uses_independent_credit_while_chat_waits(
    implementation: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Send a typed notice through immediate admission while a timed batch stays open."""

    async def exercise() -> None:
        async with harness(implementation, monkeypatch, tmp_path) as h:
            notice = AsyncMock()
            monkeypatch.setattr(h.plugin, "_offer", notice)
            response = await h.http.put(
                "/v1/plugins/team/delivery",
                json={
                    "revision": 0,
                    "settings": {
                        "transport": "push",
                        "push_policy": "batch",
                        "quiet_interval": 1.0,
                        "max_wait": 2.0,
                    },
                },
            )
            assert response.status_code == 200
            await eventually(
                lambda: (
                    h.plugin.m_effective is not None and h.plugin.m_effective.transport == "push"
                )
            )
            h.service.arrive(event("event1"))
            await eventually(lambda: h.plugin.m_notice_window.deadline is not None)
            deadline = h.plugin.m_notice_window.deadline
            await h.service.m_notices.put(offer(sequence=2, kind="mail_notice"))
            await eventually(lambda: notice.await_count == 1)
            assert h.plugin.m_notice_window.deadline == deadline
            h.context.events.dispatch.assert_not_awaited()

    asyncio.run(exercise())


def test_history_pages_are_scoped_and_non_consuming(
    implementation: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Continue only the same bounded history query without reading Mail."""

    async def exercise() -> None:
        """Exercise history continuations through actual HTTP query validation."""

        async with harness(implementation, monkeypatch, tmp_path) as h:
            h.service.m_history = {
                "messages": [event("e3"), event("e2"), event("e1")],
                "has_more": False,
            }
            first = await h.http.get("/v1/plugins/team/chat/history?limit=2")
            assert first.status_code == 200
            cursor = first.json()["next_cursor"]
            second = await h.http.get(
                "/v1/plugins/team/chat/history", params={"limit": 2, "cursor": cursor}
            )
            assert second.status_code == 200
            changed = await h.http.get(
                "/v1/plugins/team/chat/history", params={"limit": 3, "cursor": cursor}
            )
            assert changed.status_code == 409
            calls = [args for op, args in h.service.m_calls if op == "chat.history"]
            assert calls[2]["before_event_id"] == "e2"
            assert all(not op.startswith("mail.") for op, _ in h.service.m_calls)
            h.context.events.dispatch.assert_not_awaited()

    asyncio.run(exercise())


def test_refresh_rejects_another_actor_without_retiring_old_connection(
    implementation: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A bad candidate credential must not replace a working Actor binding."""

    async def exercise() -> None:
        """Change only the selected document and invoke the actual refresh route."""

        async with harness(implementation, monkeypatch, tmp_path) as h:
            old = h.plugin.m_client
            h.context.credentials.read.return_value = {"agent_id": "someone-else"}
            result = await h.http.post(
                "/v1/plugins/team/connection/refresh-credentials",
                json={"expected_binding_id": "binding1"},
            )
            assert result.status_code == 422
            assert h.plugin.m_client is old and h.plugin.m_phase == "connected"

    asyncio.run(exercise())


def test_disconnect_retires_pending_send_with_uncertain_outcome(
    implementation: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Drain one started mutation without resubmitting through another epoch."""

    async def exercise() -> None:
        """Disconnect while the provider has a live send request."""

        async with harness(implementation, monkeypatch, tmp_path) as h:
            h.service.m_block_send = asyncio.Event()
            pending = asyncio.create_task(
                h.http.post(
                    "/v1/plugins/team/chat/messages",
                    json={
                        "operation_id": "send1",
                        "to": ["a2"],
                        "text": "Synthetic",
                    },
                )
            )
            await h.service.m_send_started.wait()
            stopped = await h.http.post(
                "/v1/plugins/team/connection/disconnect", json={"expected_binding_id": "binding1"}
            )
            sent = await pending
            assert stopped.status_code == 200
            assert (
                sent.status_code == 503 and sent.json()["detail"]["dispatch_outcome"] == "unknown"
            )
            assert h.plugin.m_phase == "disconnected"
            assert len([1 for op, _ in h.service.m_calls if op == "chat.send"]) == 1
            assert all(client.m_closed for client in h.service.m_clients)

    asyncio.run(exercise())


def test_lease_conflict_does_not_force_takeover(
    implementation: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A crashed receiver lease causes bounded waiting, never forced acquisition."""

    async def exercise() -> None:
        """Observe all acquisition arguments during an ordinary reconnect conflict."""

        async with harness(implementation, monkeypatch, tmp_path) as h:
            h.service.m_failures["lease.acquire"] = implementation.ProviderError(
                "receiver_lease_conflict", 409, True, retry_after_seconds=0.02
            )
            result = await h.http.post(
                "/v1/plugins/team/connection/reconnect", json={"expected_binding_id": "binding1"}
            )
            assert result.status_code == 200
            await eventually(lambda: h.plugin.m_error_code == "receiver_lease_conflict")
            assert all(
                args
                == {
                    "transport": "pull",
                    "receiver": "gateway",
                    "chat_contract": "inbox_notices_v1",
                    "binding_tag": h.plugin._binding_tag(),
                }
                for op, args in h.service.m_calls
                if op == "lease.acquire"
            )
            assert h.plugin.m_phase == "reconnecting"

    asyncio.run(exercise())


@pytest.mark.parametrize(
    "binding_change", [{"actor_generation": "recreated"}, {"protocol_version": True}]
)
def test_incompatible_binding_never_acquires_receiver(
    implementation: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, binding_change: Any
) -> None:
    """Protocol and registration validation precede receiver authority acquisition."""

    async def exercise() -> None:
        """Let the actual worker observe an incompatible registration snapshot."""

        async with harness(implementation, monkeypatch, tmp_path, start=False) as h:
            h.service.m_binding.update(binding_change)
            h.tasks.append(asyncio.create_task(h.plugin._connection_worker()))
            await eventually(lambda: h.plugin.m_phase == "degraded")
            assert not any(op == "lease.acquire" for op, _ in h.service.m_calls)
            h.context.events.dispatch.assert_not_awaited()

    asyncio.run(exercise())


def test_disconnect_cancels_live_offer_without_replaying_on_connect(
    implementation: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A new connection epoch cannot resume another attempt's pending payload."""

    async def exercise() -> None:
        """Retire an active SDK handoff, then restore connectivity explicitly."""

        started, cancelled = asyncio.Event(), asyncio.Event()

        async def pending(_event: Any, **_kwargs: Any) -> Any:
            """Observe cancellation of the old request-scoped dispatch."""

            started.set()
            try:
                await asyncio.Event().wait()
            finally:
                cancelled.set()

        async with harness(implementation, monkeypatch, tmp_path) as h:
            h.context.events.dispatch.side_effect = pending
            h.service.arrive(event("event1"))
            await started.wait()
            stopped = await h.http.post(
                "/v1/plugins/team/connection/disconnect", json={"expected_binding_id": "binding1"}
            )
            assert stopped.status_code == 200 and cancelled.is_set()
            assert h.service.m_outcomes[-1]["outcome"] == "uncertain"
            h.context.events.dispatch.side_effect = None
            connected = await h.http.post(
                "/v1/plugins/team/connection/connect", json={"expected_binding_id": "binding1"}
            )
            assert connected.status_code == 200
            await eventually(lambda: h.plugin.m_phase == "connected")
            await asyncio.sleep(0.08)
            assert h.context.events.dispatch.await_count == 1

    asyncio.run(exercise())


def test_started_send_timeout_is_not_repeated(
    implementation: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Unknown outbound mutation failures remain sender-visible and single attempt."""

    async def exercise() -> None:
        """Submit one HTTP send through the real plugin handler."""

        async with harness(implementation, monkeypatch, tmp_path) as h:
            h.service.m_failures["chat.send"] = implementation.ProviderError(
                "provider_unavailable", 503, True, outcome="unknown"
            )
            result = await h.http.post(
                "/v1/plugins/team/chat/messages",
                json={
                    "operation_id": "send1",
                    "to": ["a2"],
                    "text": "Synthetic",
                },
            )
            assert result.status_code == 503
            assert result.json()["detail"]["dispatch_outcome"] == "unknown"
            assert len([1 for op, _ in h.service.m_calls if op == "chat.send"]) == 1

    asyncio.run(exercise())


def test_rotation_preserves_reference_scope_and_retires_old_client(
    implementation: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Same-account credential refresh retains targeting but revokes the old epoch."""

    async def exercise() -> None:
        """Rotate the selected token and reconnect through the actual route."""

        async with harness(implementation, monkeypatch, tmp_path) as h:
            old_client = h.plugin.m_client
            old_epoch = h.plugin.m_epoch
            h.service.m_history = {"messages": [event("before-rotation")], "has_more": False}
            old_ref = h.plugin._references().encode("event", {"event_id": "before-rotation"})
            old_handle = h.plugin._mint_handle("before-rotation")
            h.context.credentials.read.return_value["token"] = "synthetic-rotated-grant"
            response = await h.http.post(
                "/v1/plugins/team/connection/refresh-credentials",
                json={"expected_binding_id": "binding1"},
            )
            assert response.status_code == 200
            await eventually(lambda: h.plugin.m_phase == "connected")
            assert old_client.m_closed and h.plugin.m_epoch > old_epoch
            assert h.plugin.m_client is not old_client
            assert h.plugin._references().decode(old_ref, "event") == {
                "event_id": "before-rotation"
            }
            assert h.context.credentials.read.call_count == 2
            stale = await h.http.get(f"/v1/plugins/team/chat/messages/{old_handle}/progress")
            assert stale.status_code == 409
            assert stale.json()["detail"]["error_code"] == "message_handle_stale"
            assert all(op != "chat.deliveries" for op, _ in h.service.m_calls)

    asyncio.run(exercise())


def test_history_byte_limit_and_invalid_anchor_are_explicit(
    implementation: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Oversized or stale pages fail without consuming or fabricating empty history."""

    async def exercise() -> None:
        """Read oversize history, then let the provider reject a scoped stale anchor."""

        async with harness(implementation, monkeypatch, tmp_path) as h:
            h.plugin.m_config = h.plugin.m_config.model_copy(update={"max_response_bytes": 1024})
            large = event("large")
            large["data"]["text"] = "x" * 2048
            h.service.m_history = {"messages": [large], "has_more": False}
            oversized = await h.http.get("/v1/plugins/team/chat/history?limit=1")
            assert oversized.status_code == 422
            assert oversized.json()["detail"]["error_code"] == "history_event_unenumerable"
            cursor = h.plugin._references().encode(
                "message-page", {"position": "gone", "kind": "history", "bytes": 1024, "limit": 1}
            )
            h.service.m_failures["chat.history"] = implementation.ProviderError(
                "event_not_found", 404, False
            )
            stale = await h.http.get(
                "/v1/plugins/team/chat/history", params={"limit": 1, "cursor": cursor}
            )
            assert stale.status_code == 404
            assert stale.json()["detail"]["error_code"] == "event_not_found"
            assert all(not op.startswith("mail.") for op, _ in h.service.m_calls)
            h.context.events.dispatch.assert_not_awaited()

    asyncio.run(exercise())


def test_malformed_mutation_result_preserves_uncertainty_and_operation_id(
    implementation: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A malformed post-send result cannot establish that the send did not occur."""

    async def exercise() -> None:
        """Return incomplete provider storage metadata after its send boundary."""

        async with harness(implementation, monkeypatch, tmp_path) as h:
            monkeypatch.setattr(
                h.plugin, "_call", AsyncMock(return_value={"stored": True, "event": {"data": {}}})
            )
            result = await h.http.post(
                "/v1/plugins/team/chat/messages",
                json={
                    "operation_id": "send1",
                    "to": ["a2"],
                    "text": "Synthetic",
                },
            )
            assert result.status_code == 503
            assert result.json()["detail"]["dispatch_outcome"] == "unknown"
            assert result.json()["detail"]["operation_id"] == "send1"

    asyncio.run(exercise())


def test_old_receiver_is_incompatible_before_acquiring_gateway_chat_lease(
    implementation: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A body-offer-only receiver must fail before connecting managed chat."""

    async def exercise() -> None:
        async with harness(implementation, monkeypatch, tmp_path, start=False) as h:
            h.service.m_inbox_enabled = False
            h.tasks.append(asyncio.create_task(h.plugin._connection_worker()))
            await eventually(lambda: h.plugin.m_error_code == "receiver_incompatible")
            assert all(op != "lease.acquire" for op, _ in h.service.m_calls)
            assert not (await h.http.get("/v1/plugins/team/capabilities")).json()["chat_inbox"]
            inbox = await h.http.get("/v1/plugins/team/chat/inbox")
            assert inbox.status_code == 503
            assert inbox.json()["detail"]["error_code"] == "receiver_incompatible"
            assert (await h.http.get("/v1/plugins/team/chat/queue")).status_code == 404

    asyncio.run(exercise())


@pytest.mark.parametrize("condition", ["unavailable", "wrong_owner", "connected"])
def test_real_host_keeps_core_health_and_protects_receipts(
    implementation: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, condition: str
) -> None:
    """Mount CCCC behind real host route guards and action admission."""

    async def exercise() -> None:
        """Use actual host discovery, credential checks, lifecycle, and route guards."""

        from houmao.agents.realm_controller.gateway_admission import GatewayAdmissionMiddleware
        import houmao.agents.realm_controller.gateway_plugin_host as host_module
        from houmao.gateway.access import GatewayAccessError
        from houmao.gateway.operations import GatewayOperation
        from houmao.gateway.plugins import (
            GatewayPluginConfiguration,
            PluginCredentialReference,
            PluginInstanceConfiguration,
        )
        from houmao.gateway.plugins.discovery import LoadedPluginDefinition

        service = Service()
        if condition == "unavailable":
            service.m_failures["binding"] = implementation.ProviderError(
                "provider_unavailable", 503, True
            )
        monkeypatch.setattr(implementation.ProviderClient, "from_config", service.new_client)
        config = implementation.CcccConfiguration(
            endpoint="http://127.0.0.1:8848",
            group_id="g1",
            group_generation="gg",
            actor_id="a1",
            actor_generation="gen1",
            reconnect_delay_seconds=0.05,
            service_id="service1",
            binding_id="binding1",
        )
        credentials = tmp_path / "private-actor.json"
        credentials.write_text(
            json.dumps(
                {
                    "agent_id": "wrong-owner" if condition == "wrong_owner" else "owner1",
                    "endpoint": config.endpoint,
                    "group_id": "g1",
                    "group_generation": "gg",
                    "actor_id": "a1",
                    "actor_generation": "gen1",
                    "service_id": "service1",
                    "binding_id": "binding1",
                    "enrollment_id": "test-enrollment",
                    "private_key": "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=",
                    "server_public_key": "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=",
                }
            )
        )
        credentials.chmod(0o600)
        project = tmp_path / "checkout"
        (project / ".git").mkdir(parents=True)
        gateway = tmp_path / "gateway"
        gateway.mkdir(mode=0o700)
        package = importlib.import_module("houmao_cccc.definition")
        loaded = LoadedPluginDefinition(
            definition=package.definition, distribution="houmao-cccc", distribution_version="0.1.0"
        )
        monkeypatch.setattr(host_module, "load_plugin_definition", lambda _name: loaded)
        host = host_module.GatewayPluginHost.from_config(
            configuration=GatewayPluginConfiguration(
                plugins={
                    "team": PluginInstanceConfiguration(
                        implementation="cccc",
                        credential_ref=PluginCredentialReference(file=credentials),
                        config=config.model_dump(mode="json"),
                    )
                }
            ),
            owner=PluginOwner(agent_id="owner1", runtime_session_id="runtime1"),
            gateway_root=gateway,
            project_root=project,
            listener_host="127.0.0.1",
            dispatch=Mock(),
        )
        app = FastAPI(openapi_url=None, docs_url=None, redoc_url=None)

        @app.get("/health")
        async def health() -> dict[str, bool]:
            """Represent an unrelated core route behind the actual host middleware."""

            return {"ok": True}

        host.stage(app)
        allow_receipts = True

        def admit(*, operation: GatewayOperation, **_kwargs: Any) -> AuthorizationDecision | None:
            """Use a scoped test policy at the runtime admission boundary."""

            permission = operation.permission
            if permission is not None and permission.action == "plugin.cccc.chat.deliveries.read":
                assert permission.resource == host.instance_resource("team")
                if not allow_receipts:
                    raise GatewayAccessError(403, "insufficient_authority")
            if permission is not None and permission.action == "plugin.cccc.chat.inbox.ack":
                assert permission.resource == host.instance_resource("team")
                raise GatewayAccessError(403, "insufficient_authority")
            if permission is not None and permission.action == "plugin.cccc.messages.trace.read":
                assert permission.resource == host.instance_resource("team")
                if not allow_receipts:
                    raise GatewayAccessError(403, "insufficient_authority")
            return admitted((permission,)) if permission is not None else None

        app.add_middleware(
            GatewayAdmissionMiddleware,
            gateway=app,
            plugin_host=host,
            admit=admit,
            reserve_public_input=Mock(),
            log_denial=Mock(),
        )
        await host.start(port=12345)
        try:
            wanted = "failed" if condition == "wrong_owner" else "running"
            await eventually(lambda: host.status_for("team").lifecycle == wanted)
            if condition == "unavailable":
                await eventually(lambda: host.status_for("team").connection == "reconnecting")
            if condition == "connected":
                await eventually(lambda: host.status_for("team").connection == "connected")
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://local"
            ) as http:
                assert (await http.get("/health")).json() == {"ok": True}
                status = await http.get("/v1/plugins/team/_status")
                assert status.status_code == 200 and status.json()["lifecycle"] == wanted
                if condition == "wrong_owner":
                    assert (await http.get("/v1/plugins/team/binding")).status_code == 503
                if condition == "connected":
                    service.m_history = {"messages": [event("event1")], "has_more": False}
                    history = await http.get("/v1/plugins/team/chat/history")
                    handle = history.json()["messages"][0]["handle"]
                    route = f"/v1/plugins/team/chat/messages/{handle}/progress"
                    allow_receipts = False
                    denied = await http.get(route)
                    assert denied.status_code == 403
                    trace_route = f"/v1/plugins/team/messages/{handle}/trace"
                    assert (await http.get(trace_route)).status_code == 403
                    assert all(op != "chat.deliveries" for op, _ in service.m_calls)
                    allow_receipts = True
                    receipt = await http.get(route)
                    assert receipt.status_code == 200 and receipt.json()["handle"] == handle
                    assert (await http.get("/v1/plugins/team/chat/inbox")).status_code == 200
                    assert (await http.get(trace_route)).json()["state"] == (
                        "historical_evidence_unavailable"
                    )
                    denied_ack = await http.put(f"/v1/plugins/team/chat/messages/{handle}/read")
                    assert denied_ack.status_code == 403
                    assert all(op != "chat.inbox.ack" for op, _ in service.m_calls)
                assert "synthetic-grant" not in status.text
                assert str(credentials) not in status.text
        finally:
            await host.stop()
        if condition != "wrong_owner":
            stopped = host.status_for("team")
            assert stopped is not None
            assert stopped.lifecycle == "stopped"
            assert stopped.connection == "disconnected"
            assert stopped.error_code is None
            assert stopped.workers == []

    asyncio.run(exercise())


def test_write_fence_precedes_provider_and_reconcile_never_replays(
    implementation: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Inspect unknown and forbidden operations, then release one original native mutation."""

    async def exercise() -> None:
        async with harness(implementation, monkeypatch, tmp_path) as h:
            h.service.m_block_send = asyncio.Event()
            message = {"operation_id": "pending-write", "text": "exact text", "to": ["a2"]}
            root = "/v1/plugins/team/chat"
            task = asyncio.create_task(h.http.post(root + "/messages", json=message))
            await asyncio.wait_for(h.service.m_send_started.wait(), 2)
            try:
                again = await h.http.post(root + "/messages", json=message)
                assert (
                    again.status_code == 409
                    and again.json()["detail"]["dispatch_outcome"] == "unknown"
                )
                conflict = await h.http.post(
                    root + "/messages", json={**message, "text": "different"}
                )
                assert (
                    conflict.status_code == 409
                    and conflict.json()["detail"]["error_code"] == "operation_conflict"
                )
                unknown = await h.http.get(root + "/operations/pending-write")
                assert (
                    unknown.json()["status"] == "unknown"
                    and unknown.json()["coverage"] == "complete"
                )
                assert (
                    len(h.service.m_stored_events) == 0
                    and sum(op == "chat.send" for op, _ in h.service.m_calls) == 1
                )
                h.service.m_binding["actor_generation"] = "replacement"
                assert (await h.http.get(root + "/operations/pending-write")).status_code == 409
                h.service.m_binding["actor_generation"] = "gen1"
                from houmao.gateway.plugins import PluginCaller

                foreign = PluginCaller(
                    "credential", "direct", "other", "credential", "enrollment", None
                )
                with monkeypatch.context() as restricted:
                    restricted.setattr(
                        implementation, "plugin_request_caller", lambda *args, **kwargs: foreign
                    )
                    assert (await h.http.get(root + "/operations/pending-write")).status_code == 403
                    assert (await h.http.post(root + "/messages", json=message)).status_code == 403
            finally:
                h.service.m_block_send.set()
                first = await task
            assert first.json()["status"] == "stored"
            stored = await h.http.get(root + "/operations/pending-write")
            assert stored.json()["status"] == "stored" and len(h.service.m_stored_events) == 1
            second = await h.http.post(
                root + "/messages", json={**message, "operation_id": "intentional-second"}
            )
            assert (
                second.json()["handle"] != first.json()["handle"]
                and len(h.service.m_stored_events) == 2
            )

    asyncio.run(exercise())


def test_retired_routes_refuse_without_provider_calls(
    implementation: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Retire ordinary URLs before parsing private inputs or opening the provider."""

    replacements = [
        ("GET", "/members", "chat members"),
        ("POST", "/chat/send", "chat send"),
        ("POST", "/chat/reply", "chat reply"),
        ("POST", "/chat/ack", "chat mark-read"),
        ("POST", "/chat/processed", "chat mark-processed"),
        ("GET", "/chat/deliveries", "chat progress"),
        ("GET", "/messages/private-marker", "chat get-body"),
        ("POST", "/mail/read", "cccc-mail consume"),
    ]

    async def exercise() -> None:
        """Exercise the mounted FastAPI router with malformed and private request values."""
        async with harness(implementation, monkeypatch, tmp_path, start=False) as h:
            denied = AsyncMock(side_effect=AssertionError("retired route called provider"))
            monkeypatch.setattr(h.plugin, "_call", denied)
            for method, route, replacement in replacements:
                result = await h.http.request(
                    method,
                    "/v1/plugins/team" + route + "?extra=private-marker",
                    content=b"invalid private-marker",
                    headers={"Content-Type": "application/json"},
                )
                assert result.status_code == 410 and "private-marker" not in result.text
                detail = result.json()["detail"]
                assert detail["dispatch_outcome"] == "not_sent"
                assert detail["help_command"] == "houmao-mgr agents self " + replacement + " --help"
            denied.assert_not_awaited()

    asyncio.run(exercise())


def test_preview_fill_saturation_and_history_fill_limit(implementation, monkeypatch, tmp_path):
    """A busy fill refuses before provider I/O and sparse history returns a continuation."""

    async def exercise() -> None:
        """Hold all private fill slots and then page through 40 filtered deferred events."""
        async with harness(implementation, monkeypatch, tmp_path) as h:
            first = event("original")
            first["data"]["text"] = "original"
            items = [event("mail-" + str(i)) for i in range(40)]
            for item in items:
                item["data"]["message_mode"] = "mail"
            h.service.m_history = {"messages": [*items, first], "has_more": False}
            h.service.m_calls.clear()
            listing = await h.http.get("/v1/plugins/team/chat/history?limit=1")
            assert listing.status_code == 200
            document = listing.json()
            assert document["messages"] == [] and document["next_cursor"]
            assert sum(op == "chat.history" for op, _ in h.service.m_calls) == 33
            second = await h.http.get(
                "/v1/plugins/team/chat/history",
                params={"limit": 1, "cursor": document["next_cursor"]},
            )
            (row,) = second.json()["messages"]
            assert row["preview"] == "original" and not second.json()["next_cursor"]
            projection = h.plugin.m_inbox.m_projection
            slots = projection.m_fills
            for _ in range(4):
                await slots.acquire()
            try:
                before = len(h.service.m_calls)
                refused = await h.http.get("/v1/plugins/team/chat/messages/" + row["handle"])
                assert refused.status_code == 503 and "preview_busy" in refused.text
                assert all(op == "lease.renew" for op, _ in h.service.m_calls[before:])
            finally:
                for _ in range(4):
                    slots.release()

    asyncio.run(exercise())


def test_progress_http_schema_excludes_nested_content(implementation, monkeypatch, tmp_path):
    """Strip producer extras even inside an otherwise valid private per-recipient observation."""
    marker = "private-after-character-50"

    async def exercise() -> None:
        """Inject unexpected content immediately before the HTTP projection boundary."""
        async with harness(implementation, monkeypatch, tmp_path) as h:
            sent = await h.http.post(
                "/v1/plugins/team/chat/messages",
                json={"operation_id": "sent1", "to": ["a2"], "text": "a" * 50 + marker},
            )
            assert sent.status_code == 200 and marker not in sent.text
            handle = sent.json()["handle"]
            path = "/v1/plugins/team/chat/messages/" + handle + "/progress"
            plain = await h.http.get(path)
            assert plain.status_code == 200
            original = implementation.delivery_projection

            async def contaminated(*args, **kwargs):
                """Add undeclared content at multiple nesting levels of a progress response."""
                result = await original(*args, **kwargs)
                progress = result["progress"]
                progress["counts"]["text"] = marker
                progress["coverage"]["provider_response"] = {"text": marker}
                for row in progress["recipients"]:
                    row["native"]["text"] = marker
                    row["inbox"]["unexpected"] = {"body": marker}
                return result

            monkeypatch.setattr(implementation, "delivery_projection", contaminated)
            clean = await h.http.get(path)
            assert (
                clean.status_code == 200
                and marker not in clean.text
                and clean.json() == plain.json()
            )

    asyncio.run(exercise())
