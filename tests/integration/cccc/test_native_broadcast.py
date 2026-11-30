"""Exercise a 100-member Group through actual receiver and adapter operations."""

from __future__ import annotations

import asyncio
import os
from collections import Counter
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from pathlib import Path
import secrets
import socket
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

from fastapi import FastAPI, Request
import httpx
from pydantic import SecretStr
import uvicorn

from houmao.gateway.access_models import GatewayOwner, GatewayTarget
from houmao.gateway.authorization_models import (
    AuthorizationActor,
    AuthorizationDecision,
    Permission,
)
from houmao.gateway.plugins import (
    PluginChatInboxNotice,
    PluginDispatchResult,
    PluginEvent,
    PluginOwner,
    PluginPromptReadiness,
)
from houmao_cccc.configuration import CcccConfiguration
from houmao_cccc.plugin import CcccPlugin
from houmao_cccc.progress_adapter import (
    AUTHOR,
    KIND,
    DaemonCall,
    Registration,
    create_app,
    unix_daemon,
)
from tests.integration.cccc.test_receiver_provider import _result, actors as actors


async def _wait(predicate: Callable[[], bool]) -> None:
    """Wait within a fixed window for an explicit gateway condition."""

    async with asyncio.timeout(10):
        while not predicate():
            await asyncio.sleep(0.01)


@asynccontextmanager
async def _adapter(
    daemon: DaemonCall, root: Path, registrations: list[Registration]
) -> AsyncIterator[str]:
    """Run the actual authenticated adapter on a private test listener."""

    app = create_app(daemon, root, registrations)
    server = uvicorn.Server(uvicorn.Config(app, log_level="error", access_log=False))
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        port = listener.getsockname()[1]
        task = asyncio.create_task(server.serve(sockets=[listener]))
        try:
            await _wait(lambda: server.started or task.done())
            assert server.started
            yield f"http://127.0.0.1:{port}"
        finally:
            server.should_exit = True
            await task


@asynccontextmanager
async def _gateway(
    endpoint: str,
    adapter_url: str,
    root: Path,
    grant: dict[str, Any],
    registration: Registration,
    prompts: list[str],
) -> AsyncIterator[tuple[CcccPlugin, httpx.AsyncClient]]:
    """Run the receiver lifecycle with a stand-in for the authorized agent body."""

    actor = registration.actor_id
    owner = PluginOwner(agent_id=actor, runtime_session_id=f"runtime-{actor}")
    config = CcccConfiguration(
        endpoint=endpoint,
        progress_endpoint=adapter_url,
        group_id=registration.group_id,
        actor_id=actor,
        actor_generation=registration.generation,
    )
    root.mkdir(mode=0o700, exist_ok=True)
    tasks: list[asyncio.Task[None]] = []

    async def ready(*, timeout_seconds: float) -> PluginPromptReadiness:
        """Identify the current stand-in body for notice admission."""

        return PluginPromptReadiness(owner, (owner.runtime_session_id,))

    async def dispatch(
        event: PluginEvent, *, readiness: PluginPromptReadiness | None = None
    ) -> PluginDispatchResult:
        """Record ordinary count notices at the plugin dispatch boundary."""

        assert readiness is not None and event.text is None
        assert isinstance(event.presentation, PluginChatInboxNotice)
        assert event.presentation.unread_count == 1
        prompts.append(actor)
        return PluginDispatchResult(
            source_event_id=event.source_event_id, native_admission="handed_off"
        )

    context = SimpleNamespace(
        owner=owner,
        instance_id="cccc",
        binding_id=f"binding-{actor}",
        listener=None,
        state=SimpleNamespace(path=lambda name: root / name),
        credentials=SimpleNamespace(
            read=lambda: {
                "agent_id": actor,
                "endpoint": endpoint,
                "group_id": registration.group_id,
                "actor_id": actor,
                "actor_generation": registration.generation,
                "token": grant["token"],
                "progress_token": registration.token.get_secret_value(),
            }
        ),
        events=SimpleNamespace(wait_until_ready=ready, dispatch=dispatch),
        workers=SimpleNamespace(
            start_soon=lambda _name, worker: tasks.append(asyncio.create_task(worker()))
        ),
        report_connection=lambda *args, **kwargs: None,
        log=lambda *args, **kwargs: None,
    )
    plugin = CcccPlugin.from_config(context, config)
    app = FastAPI()

    @app.middleware("http")
    async def _admit(request: Request, call_next: Any) -> Any:
        """Supply the fixture body's preverified managed-self admission."""

        request.state.gateway_grant = AuthorizationDecision(
            actor=AuthorizationActor(
                kind="self",
                principal_id=actor,
                key_id="SHA256:" + "a" * 43,
                generation_id=owner.runtime_session_id,
            ),
            target=GatewayTarget(
                owner=GatewayOwner(agent_id=actor, context_id="qualification"),
                incarnation=owner.runtime_session_id,
            ),
            listener_id="listener",
            permissions=tuple(
                Permission(
                    action=f"plugin.cccc.chat.{action}", resource=f"plugin:cccc:binding-{actor}"
                )
                for action in (
                    "send",
                    "reply",
                    "retry",
                    "history.read",
                    "deliveries.read",
                    "inbox.read",
                    "inbox.ack",
                    "processed",
                )
            ),
            basis="self",
            policy_id="qualification",
            policy_revision=0,
        )
        return await call_next(request)

    app.include_router(plugin.router)
    async with (
        plugin.lifespan(),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://gateway"
        ) as gateway,
    ):
        try:
            await _wait(lambda: plugin.m_phase == "connected")
            yield plugin, gateway
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)


async def _status(plugin: CcccPlugin) -> dict[str, Any]:
    """Read the actual provider's arrival and notice watermark for the gateway."""

    assert plugin.m_lease is not None
    return await plugin._call("chat.inbox.status", plugin._notice_arguments(plugin.m_lease))


async def _covered(plugin: CcccPlugin) -> dict[str, Any]:
    """Wait for the observed ordinary wake-up to settle before testing silence."""

    async with asyncio.timeout(10):
        while True:
            status = await _status(plugin)
            if status["watermark"] > 0 and status["covered_watermark"] == status["watermark"]:
                return status
            await asyncio.sleep(0.01)


def _document(response: httpx.Response) -> dict[str, Any]:
    """Read a standalone gateway result whose HTTP status confirms success."""

    assert response.is_success, response.text
    return response.json()


def test_broadcast_ack_progress_and_retries_are_silent(
    actors: tuple[Any, ...], tmp_path: Path
) -> None:
    """Observe 99 normal wake-ups, then one substantive reply and its original wake-up."""

    client, group, active = actors
    grants = {grant["actor_id"]: grant for grant in active}
    for index in range(1, 99):
        actor = f"peer-{index:02d}"
        _result(
            client.post(
                f"/api/v1/groups/{group}/actors",
                json={
                    "actor_id": actor,
                    "runtime": "custom",
                    "command": ["/bin/true"],
                },
            )
        )
        grants[actor] = _result(
            client.post(
                "/api/v1/external-receiver/v2/grants",
                json={
                    "group_id": group,
                    "actor_id": actor,
                },
            )
        )
    recipients = [actor for actor in grants if actor != "sender"]
    assert len(grants) == 100 and len(recipients) == 99
    registrations = {
        actor: Registration(
            group_id=group,
            actor_id=actor,
            generation=grant["actor_generation"],
            token=SecretStr(secrets.token_urlsafe(32)),
        )
        for actor, grant in grants.items()
    }
    daemon = unix_daemon(Path(os.environ["HOUMAO_CCCC_TEST_SOCKET"]))
    endpoint = str(client.base_url).rstrip("/")
    prompts: list[str] = []

    async def exercise() -> None:
        """Use the original IDs to reconcile provider, gateway, and ledger facts."""

        async with _adapter(daemon, tmp_path / "adapter", list(registrations.values())) as address:

            def gateway(actor: str) -> Any:
                """Select one Actor and its independent owner-private gateway state."""

                return _gateway(
                    endpoint,
                    address,
                    tmp_path / actor,
                    grants[actor],
                    registrations[actor],
                    prompts,
                )

            async with gateway("sender") as (author_plugin, author):
                sent = _document(
                    await author.post(
                        "/chat/messages",
                        json={
                            "request_reply": True,
                            "operation_id": uuid4().hex,
                            "to": recipients,
                            "text": "Please inspect the fixture.",
                        },
                    )
                )
                assert sent["status"] == "stored"
                event_id = author_plugin._handle_event_id(sent["handle"])
                slots = asyncio.Semaphore(8)

                async def acknowledge_and_report(actor: str) -> None:
                    """Verify silence after one registration's ordinary count notice."""

                    async with slots, gateway(actor) as (peer_plugin, peer):
                        before = await _covered(peer_plugin)
                        assert before["unread_count"] == 1 and prompts.count(actor) == 1
                        (header,) = _document(await peer.get("/chat/inbox"))["messages"]
                        assert peer_plugin._handle_event_id(header["handle"]) == event_id
                        target = "/chat/messages/" + header["handle"]
                        ack = _document(await peer.put(target + "/read"))
                        assert ack == {"handle": header["handle"], "status": "read"}
                        cleared = await _status(peer_plugin)
                        assert cleared["unread_count"] == 0
                        assert cleared["watermark"] == before["watermark"]
                        report = _document(await peer.put(target + "/processed"))
                        assert report["status"] == "processed"
                        assert _document(await peer.put(target + "/read")) == ack
                        assert _document(await peer.put(target + "/processed")) == report
                        assert await _status(peer_plugin) == cleared

                async with asyncio.TaskGroup() as tasks:
                    for actor in recipients:
                        tasks.create_task(acknowledge_and_report(actor))

                retry = _document(
                    await author.post(
                        "/chat/retry",
                        json={
                            "expected_binding_id": author_plugin._context().binding_id,
                            "handle": sent["handle"],
                            "actor_ids": recipients,
                        },
                    )
                )
                assert retry["event"]["id"] == event_id
                assert all(row["inbox_state"] == "available_read" for row in retry["deliveries"])
                combined = _document(
                    await author.get(
                        "/chat/messages/" + sent["handle"] + "/progress", params={"limit": 100}
                    )
                )
                assert combined["progress"]["counts"]["processed"] == 99
                wakeups = [
                    row for row in combined["deliveries"] if row.get("record_kind") == "notice"
                ]
                assert {row["actor_id"] for row in wakeups} == set(recipients)
                assert len(wakeups) == 99
                expected_prompts = Counter(recipients)
                assert Counter(prompts) == expected_prompts

                rows = combined["progress"]["recipients"]
                cursor = combined["progress"]["next_cursor"]
                seen_cursors: set[str] = set()
                while cursor is not None:
                    assert cursor not in seen_cursors and len(seen_cursors) < 99
                    seen_cursors.add(cursor)
                    page = _document(
                        await author.get(
                            "/chat/messages/" + sent["handle"] + "/progress",
                            params={
                                "limit": 100,
                                "cursor": cursor,
                            },
                        )
                    )["progress"]
                    assert page["recipient_count"] == 99
                    rows.extend(page["recipients"])
                    cursor = page["next_cursor"]
                assert len(rows) == 99
                assert {(row["actor_id"], row["actor_generation"]) for row in rows} == {
                    (actor, registrations[actor].generation) for actor in recipients
                }

                async def verify_recipient(actor: str) -> None:
                    """Compare the sender's recipient filter with the original registration."""

                    async with slots:
                        view = _document(
                            await author.get(
                                "/chat/messages/" + sent["handle"] + "/progress",
                                params={
                                    "recipient": actor,
                                    "limit": 100,
                                },
                            )
                        )["progress"]
                    (row,) = view["recipients"]
                    assert (row["actor_id"], row["actor_generation"]) == (
                        actor,
                        registrations[actor].generation,
                    )
                    assert row["milestones"] == {"processed": {"evidence_kind": "agent_reported"}}
                    assert row["inbox"] == {
                        "inbox_state": "available_read",
                        "retrieved": True,
                        "acknowledged": True,
                    }
                    assert row["native"].get("delivery_state", "") == ""

                async with asyncio.TaskGroup() as tasks:
                    for actor in recipients:
                        tasks.create_task(verify_recipient(actor))

                chat = await daemon("ledger_search", {"group_id": group, "kind": "chat"})
                assert [row["id"] for row in chat["events"]] == [event_id]
                vendor = await daemon(
                    "ledger_search", {"group_id": group, "kind": "all", "by": AUTHOR, "limit": 100}
                )
                events = vendor["events"]
                assert len(events) == 99 and vendor["has_more"] is False
                assert {row["data"]["recipient_actor_id"] for row in events} == set(recipients)
                assert all(
                    row["kind"] == KIND and row["data"]["source_event_id"] == event_id
                    for row in events
                )

                async with gateway(recipients[0]) as (peer_plugin, peer):
                    cleared = await _status(peer_plugin)
                    assert cleared["unread_count"] == 0 and cleared["retry_pending"] is False
                    exact = _document(await peer.get("/chat/history", params={"limit": 1}))
                    handle = exact["messages"][0]["handle"]
                    response = _document(
                        await peer.post(
                            "/chat/messages/" + handle + "/replies",
                            json={
                                "operation_id": uuid4().hex,
                                "text": "I checked the fixture.",
                            },
                        )
                    )
                    assert response["status"] == "stored"
                    native = await peer_plugin._call("chat.history", {"limit": 1})
                    (reply,) = native["messages"]
                    assert reply["id"] == peer_plugin._handle_event_id(response["handle"])
                    assert reply["data"]["reply_to"] == event_id
                    assert reply["data"]["to"] == ["sender"]
                    await _covered(author_plugin)
                    expected_prompts["sender"] = 1
                    assert Counter(prompts) == expected_prompts
                    (header,) = _document(await author.get("/chat/inbox"))["messages"]
                    assert author_plugin._handle_event_id(header["handle"]) == reply["id"]
                    target = "/chat/messages/" + header["handle"]
                    assert _document(await author.put(target + "/read"))["status"] == "read"
                    assert _document(await author.put(target + "/read"))["status"] == "read"
                    assert (await _status(author_plugin))["unread_count"] == 0
                    assert await _status(peer_plugin) == cleared

                assert Counter(prompts) == expected_prompts
                chat = await daemon("ledger_search", {"group_id": group, "kind": "chat"})
                assert [row["id"] for row in chat["events"]] == [event_id, reply["id"]]

    asyncio.run(exercise())
