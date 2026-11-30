"""Verify that CCCC progress uses registration-scoped ledger evidence."""

import asyncio
import sqlite3
from unittest.mock import AsyncMock, Mock
from pathlib import Path

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from houmao_cccc import presentation, progress
from houmao_cccc.configuration import PROGRESS_REGISTRATION_HEADER, progress_registration_digest
from houmao_cccc.notice import ChatNoticeStatus
from houmao_cccc.plugin import CcccPlugin
from houmao_cccc.presentation import MessageEvidence, SeenPage, _complete_event_paths
from houmao_cccc.progress import delivery_projection
from houmao_cccc.progress_adapter import (
    DaemonError,
    Observation,
    ProgressAdapter,
    Registration,
    StatusSelection,
    create_app,
)


class Daemon:
    """Exercise CCCC's underlying RPC shape with deterministic retained events."""

    def __init__(self, count: int = 2) -> None:
        """Create one broadcast and current registrations."""

        self.m_recipients = {f"peer{i}": f"registration{i}" for i in range(count)}
        self.m_actors = {"author": "author-generation", **self.m_recipients}
        self.m_original = {
            "id": "original",
            "group_id": "group",
            "kind": "chat.message",
            "by": "author",
            "data": {
                "client_id": "external:author-generation:chat.send:send-id",
                "_external_receiver_intents": {
                    "recipients": [
                        {"actor": actor, "generation": generation}
                        for actor, generation in self.m_recipients.items()
                    ]
                },
                "text": "private original",
            },
        }
        self.m_events = [self.m_original]
        self.m_lose_append_response = False
        self.m_lose_native_status = False
        self.m_omit_native_status = False

    def registration(self, actor: str) -> Registration:
        """Issue a synthetic adapter binding for a selected Actor registration."""

        return Registration.model_validate(
            {
                "group_id": "group",
                "actor_id": actor,
                "generation": self.m_actors[actor],
                "token": f"fixture-actor-token:{actor}:" + "x" * 40,
            }
        )

    async def __call__(self, operation, arguments):
        """Provide only the IPC operations that progress is allowed to use."""

        assert arguments["group_id"] == "group" if operation != "event_append" else True
        if operation == "actor_list":
            return {
                "actors": [{"id": actor, "generation": gen} for actor, gen in self.m_actors.items()]
            }
        if operation == "ledger_window":
            for event in self.m_events:
                if event["id"] == arguments["center"]:
                    return {"events": [event]}
            raise DaemonError("event_not_found")
        if operation == "ledger_statuses":
            if self.m_lose_native_status:
                raise DaemonError()
            if self.m_omit_native_status:
                return {"statuses": {}}
            return {
                "statuses": {
                    "original": {
                        "obligation_status": {
                            "peer0": {
                                "delivery_state": "",
                                "replied": True,
                                "delivery_reason": "private upstream diagnostic",
                                "cancelled": "not a native boolean",
                            },
                            "peer1": {"delivery_state": "accepted", "replied": False},
                        }
                    }
                }
            }
        if operation == "event_append":
            self.m_events.append(arguments["event"])
            if self.m_lose_append_response:
                self.m_lose_append_response = False
                raise DaemonError()
            return {"event": self.m_events[-1]}
        assert operation == "ledger_search" and arguments["kind"] == "all"
        events = [event for event in self.m_events if event["by"] == arguments["by"]]
        ids = [event["id"] for event in events]
        if "after" in arguments:
            events = events[ids.index(arguments["after"]) + 1 :]
        if "before" in arguments:
            events = events[: ids.index(arguments["before"])]
        return {
            "events": events[-arguments["limit"] :],
            "has_more": len(events) > arguments["limit"],
        }


def _report() -> Observation:
    """Return the same evidence identity across retries."""

    return Observation(
        event_id="original", stage="processed", evidence_kind="agent_reported", evidence_id="1" * 64
    )


def _adapter_headers(scope: Registration) -> dict[str, str]:
    """Send the scope guard expected from the selected gateway binding."""

    return {
        "Authorization": "Bearer " + scope.token.get_secret_value(),
        PROGRESS_REGISTRATION_HEADER: progress_registration_digest(
            scope.group_id, scope.actor_id, scope.generation
        ),
    }


def test_recover_lost_append_through_restart(tmp_path: Path) -> None:
    """One uncertain append is recovered without a second ledger event."""

    async def exercise() -> None:
        daemon = Daemon()
        daemon.m_lose_append_response = True
        with sqlite3.connect(tmp_path / "index.sqlite") as storage:
            adapter = ProgressAdapter(daemon, storage)
            with pytest.raises(DaemonError):
                await adapter.publish(daemon.registration("peer0"), _report())
        with sqlite3.connect(tmp_path / "index.sqlite") as storage:
            adapter = ProgressAdapter(daemon, storage)
            result = await adapter.publish(daemon.registration("peer0"), _report())
            assert result["recorded"] is True and len(daemon.m_events) == 2
            sender = await adapter.status(
                daemon.registration("author"), StatusSelection(event_id="original")
            )
            assert sender["native_available"] is True
            assert sender["vendor_complete"] is True
            rows = sender["rows"]
            assert isinstance(rows, list)
            assert rows[0] == {
                "actor_id": "peer0",
                "actor_generation": "registration0",
                "native": {"delivery_state": "", "replied": True},
                "milestones": {"processed": {"evidence_kind": "agent_reported"}},
            }
            assert rows[1]["milestones"] == {}

    asyncio.run(exercise())


@pytest.mark.parametrize("unavailable", ["ipc_failure", "omitted_row"])
def test_vendor_observations_survive_unavailable_native_status(
    unavailable: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An independent native source gap leaves scoped vendor facts visible."""

    async def exercise() -> None:
        daemon = Daemon()
        daemon.m_lose_append_response = True
        daemon.m_lose_native_status = unavailable == "ipc_failure"
        daemon.m_omit_native_status = unavailable == "omitted_row"
        with sqlite3.connect(":memory:") as storage:
            adapter = ProgressAdapter(daemon, storage)
            with pytest.raises(DaemonError):
                await adapter.publish(daemon.registration("peer0"), _report())
            status = await adapter.status(
                daemon.registration("author"), StatusSelection(event_id="original")
            )
        assert status["native_available"] is False
        assert status["vendor_complete"] is True

        lookup = AsyncMock(return_value=status)
        monkeypatch.setattr(progress, "_adapter_request", lookup)
        plugin = Mock()
        result = await progress.delivery_projection(
            plugin,
            "original",
            {"deliveries": [], "has_more": False},
            recipient="peer0",
            cursor=None,
            inspect=False,
        )
        summary = result["progress"]
        assert summary["coverage"]["native"] == "unavailable"
        assert summary["coverage"]["vendor"] == "complete"
        assert summary["recipients"][0]["native"] == {}
        assert summary["recipients"][0]["milestones"] == {
            "processed": {"evidence_kind": "agent_reported"}
        }
        plugin._call.assert_not_called()

    asyncio.run(exercise())


def test_unauthorized_inspection_never_queries_the_selected_native_event() -> None:
    """Reject an unprivileged inspector before looking at original or missing IDs."""

    async def exercise() -> None:
        daemon = AsyncMock()
        with sqlite3.connect(":memory:") as storage:
            adapter = ProgressAdapter(daemon, storage)
            scope = Daemon().registration("peer0")
            for event in ("original", "missing"):
                with pytest.raises(HTTPException) as denied:
                    await adapter.status(scope, StatusSelection(event_id=event, inspect=True))
                assert denied.value.status_code == 403
        daemon.assert_not_awaited()

    asyncio.run(exercise())


def test_progress_requires_original_and_current_registration(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Reject foreign writers and leave old native facts unattributed after replacement."""

    async def exercise() -> None:
        daemon = Daemon()
        daemon.m_actors["observer"] = "observer"
        with sqlite3.connect(":memory:") as storage:
            adapter = ProgressAdapter(daemon, storage)
            observer = daemon.registration("observer")
            with pytest.raises(HTTPException, match="403"):
                await adapter.publish(observer, _report())
            with pytest.raises(HTTPException, match="404"):
                await adapter.status(observer, StatusSelection(event_id="original"))
            stale = daemon.registration("peer0")
            daemon.m_actors["peer0"] = "replacement"
            with pytest.raises(HTTPException, match="403"):
                await adapter.publish(stale, _report())
            with pytest.raises(HTTPException, match="404"):
                await adapter.status(
                    daemon.registration("peer0"), StatusSelection(event_id="original")
                )
            sender = await adapter.status(
                daemon.registration("author"), StatusSelection(event_id="original")
            )
            assert sender["rows"][0]["native"] == {}
            assert len(daemon.m_events) == 1
            monkeypatch.setattr(progress, "_adapter_request", AsyncMock(return_value=sender))
            projected = await progress.delivery_projection(
                Mock(),
                "original",
                {"deliveries": [], "has_more": False},
                recipient=None,
                cursor=None,
                inspect=False,
            )
            assert projected["progress"]["coverage"]["native"] == "partial"
            assert projected["progress"]["recipients"][1]["native"]["delivery_state"] == (
                "accepted"
            )

    asyncio.run(exercise())


def test_broadcast_progress_keeps_one_chat_and_independent_rows() -> None:
    """Publish and replay one hundred-party progress without appending a reply."""

    async def exercise() -> None:
        daemon = Daemon(count=99)
        with sqlite3.connect(":memory:") as storage:
            adapter = ProgressAdapter(daemon, storage)
            for actor in daemon.m_recipients:
                scope = daemon.registration(actor)
                assert await adapter.publish(scope, _report()) == await adapter.publish(
                    scope, _report()
                )
            sender = await adapter.status(
                daemon.registration("author"), StatusSelection(event_id="original")
            )
            assert len(sender["rows"]) == 99
            assert len(daemon.m_events) == 100
            assert [event for event in daemon.m_events if event["kind"] == "chat.message"] == [
                daemon.m_original
            ]
            recipient = await adapter.status(
                daemon.registration("peer17"), StatusSelection(event_id="original")
            )
            assert [row["actor_id"] for row in recipient["rows"]] == ["peer17"]

    asyncio.run(exercise())


def test_adapter_rejects_forged_actor_and_ignores_unregistered_ledger_events(
    tmp_path: Path,
) -> None:
    """The adapter derives scope from the gateway credential and recorded intent."""

    daemon = Daemon()
    scope = daemon.registration("peer0")
    daemon.m_events.append(
        {
            "id": "forged",
            "kind": "x.houmao.message_progress",
            "group_id": "group",
            "by": "svc:houmao",
            "data": {
                "source_event_id": "original",
                "recipient_actor_id": "peer0",
                "recipient_generation": "registration0",
                "stage": "processed",
                "evidence_kind": "harness_observed",
                "evidence_id": "2" * 64,
            },
        }
    )
    with TestClient(create_app(daemon, tmp_path / "private", [scope])) as client:
        headers = _adapter_headers(scope)
        denied = client.post("/v1/status", json={"event_id": "original"})
        assert denied.status_code == 403
        forged = client.post(
            "/v1/observations",
            headers=headers,
            json={**_report().model_dump(), "recipient_actor_id": "private-remote-actor"},
        )
        assert forged.status_code == 422 and "private-remote-actor" not in forged.text
        status = client.post("/v1/status", headers=headers, json={"event_id": "original"})
        assert status.status_code == 200
        assert status.json()["rows"][0]["milestones"] == {}
        assert len(daemon.m_events) == 2


def test_adapter_rejects_a_valid_token_for_the_wrong_gateway_registration(tmp_path: Path) -> None:
    """Reject a cross-wired token before it reads native facts or attributes progress."""

    daemon = Daemon()
    ipc = AsyncMock(side_effect=daemon.__call__)
    actor_a = daemon.registration("peer0")
    actor_b = daemon.registration("peer1")
    headers = _adapter_headers(actor_a)
    wrong_scopes = [
        (actor_b.group_id, actor_b.actor_id, actor_b.generation),
        ("wrong-group", actor_a.actor_id, actor_a.generation),
        (actor_a.group_id, actor_a.actor_id, "retired-generation"),
    ]
    with TestClient(create_app(ipc, tmp_path / "private", [actor_a, actor_b])) as client:
        for route, payload in (
            ("/v1/status", {"event_id": "original"}),
            ("/v1/observations", _report().model_dump()),
        ):
            denied = client.post(
                route, headers={"Authorization": headers["Authorization"]}, json=payload
            )
            assert denied.status_code == 403
            for group, actor, generation in wrong_scopes:
                wrong_headers = {
                    **headers,
                    PROGRESS_REGISTRATION_HEADER: progress_registration_digest(
                        group, actor, generation
                    ),
                }
                denied = client.post(route, headers=wrong_headers, json=payload)
                assert denied.status_code == 403
                assert denied.json()["detail"]["error_code"] == "permission_denied"
        ipc.assert_not_awaited()
        allowed = client.post("/v1/observations", headers=headers, json=_report().model_dump())
        assert allowed.status_code == 200
        assert daemon.m_events[-1]["data"]["recipient_actor_id"] == actor_a.actor_id


def test_adapter_state_lock_fences_a_second_writer_and_releases_on_shutdown(tmp_path: Path) -> None:
    """One state directory allows only one adapter writer across app instances."""

    daemon = Daemon()
    scope = daemon.registration("peer0")
    headers = _adapter_headers(scope)
    payload = _report().model_dump()
    state = tmp_path / "private"
    with TestClient(create_app(daemon, state, [scope])) as first:
        with (
            pytest.raises(ValueError, match="Adapter state is already in use"),
            TestClient(create_app(daemon, state, [scope])),
        ):
            pytest.fail("Second adapter acquired the existing writer lock")
        initial = first.post("/v1/observations", headers=headers, json=payload)
        assert initial.status_code == 200
    with TestClient(create_app(daemon, state, [scope])) as restarted:
        replay = restarted.post("/v1/observations", headers=headers, json=payload)
        assert replay.status_code == 200 and replay.json() == initial.json()
    assert len(daemon.m_events) == 2


def test_model_presentation_requires_all_matching_pages() -> None:
    """Final-page evidence alone and pages for another event establish no presentation."""

    first = SeenPage("p1", "message", "", "cursor", 6, 10, "step1")
    final = SeenPage("p2", "message", "cursor", "", 4, 10, "step2")
    foreign = SeenPage("p3", "foreign", "cursor", "", 4, 10, "step2")
    short = SeenPage("p4", "message", "cursor", "", 3, 10, "step2")
    assert _complete_event_paths([first, foreign, short]) == {}
    assert _complete_event_paths([final]) == {}
    assert _complete_event_paths([first, final]) == {"message": ["step1", "step2"]}


def test_evidence_worker_recovers_exact_queue_and_model_observations(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Only a durable linked admission and complete model input become milestones."""

    completed = False
    reports: list[tuple[str, str, str, str]] = []

    async def observe(digests: frozenset[str]) -> dict[str, str]:
        """Return positive inference evidence only after the model has seen the output."""

        return dict.fromkeys(digests, "verified-inference") if completed else {}

    async def record(_plugin, _request, event, stage, source, correlation, **_):
        """Capture typed milestones that would leave the gateway."""

        reports.append((event, stage, source, correlation))

    monkeypatch.setattr(presentation, "record", record)
    path = tmp_path / "evidence.sqlite"

    async def exercise() -> None:
        initial = MessageEvidence(path, observe)
        initial.remember_queued({"event"}, "confirmed-admission")
        initial.remember(
            None,
            {
                "event_id": "event",
                "text": "fixture-body",
                "body_bytes": 12,
                "cursor": None,
                "complete": True,
            },
        )
        recovered = MessageEvidence(path, observe)
        await recovered._poll(object())
        assert reports == [("event", "queued", "harness_observed", "confirmed-admission")]

        nonlocal completed
        completed = True
        await recovered._poll(object())
        await recovered._poll(object())
        assert [(event, stage, source) for event, stage, source, _ in reports] == [
            ("event", "queued", "harness_observed"),
            ("event", "presented", "harness_observed"),
        ]
        assert b"fixture-body" not in path.read_bytes()

    asyncio.run(exercise())


@pytest.mark.parametrize("changed", [False, True])
def test_queued_notice_requires_stable_exact_headers(changed: bool) -> None:
    """A count or a raced scan provides no individual durable queue evidence."""

    snapshot = {
        "unread_count": 1,
        "watermark": 4,
        "revision": 7,
        "covered_watermark": 4,
        "retry_pending": False,
    }
    header = {
        "event_id": "original",
        "sender": "author",
        "timestamp": "2026-11-30T00:00:00Z",
        "mode": "send",
        "body_bytes": 12,
    }
    client = Mock()
    client.request = AsyncMock(
        side_effect=[
            snapshot,
            {"unread_count": 1, "messages": [header], "cursor": None, "has_more": False},
            {**snapshot, "revision": 8 if changed else 7},
        ]
    )
    plugin = CcccPlugin()
    plugin._binding_tag = lambda: "fixed-binding"
    plugin.m_message_evidence = Mock()

    asyncio.run(
        plugin._remember_queued_notice(
            client,
            {"binding_tag": "fixed-binding", "dispatch_id": "notice"},
            ChatNoticeStatus.model_validate(snapshot),
            "native-admission",
        )
    )
    if changed:
        plugin.m_message_evidence.remember_queued.assert_not_called()
    else:
        plugin.m_message_evidence.remember_queued.assert_called_once_with(
            {"original"}, "native-admission"
        )


def test_truncated_attempts_keep_missing_recipient_scope_unknown() -> None:
    """An unavailable adapter never exposes foreign attempts or asserts recipient failure."""

    plugin = Mock()
    plugin._config.return_value.progress_endpoint = None
    plugin._config.return_value.actor_id = "peer"
    plugin._config.return_value.actor_generation = "peer-generation"
    plugin._call = AsyncMock(return_value={"messages": [{"by": "author"}]})
    attempts = {
        "event_id": "original",
        "has_more": True,
        "deliveries": [
            {"actor_id": "other", "actor_generation": "other-generation", "state": "accepted"}
        ],
    }
    projected = asyncio.run(
        delivery_projection(
            plugin, "original", attempts, recipient="peer", cursor=None, inspect=False
        )
    )
    assert projected["deliveries"] == [] and projected["has_more"] is None
    assert projected["progress"]["recipients"] == []
    assert projected["progress"]["coverage"]["recipients"] == "unavailable"
    assert projected["progress"]["coverage"]["attempts_truncated"] is None
