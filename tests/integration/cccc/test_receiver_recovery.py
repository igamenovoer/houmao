"""Exercise retained receiver authority across actual CCCC process failures.

Select a patched binary with ``HOUMAO_CCCC_TEST_BINARY`` and an external private
scratch parent with ``HOUMAO_CCCC_RECOVERY_ROOT``. Each test owns its process,
loopback port, and disposable home. No shared development service is stopped.
"""

from __future__ import annotations

import asyncio
import json
import os
import socket
import subprocess
import tempfile
import time
import uuid
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import httpx
import pytest
from houmao_cccc.progress_adapter import unix_daemon

from tests.integration.cccc.test_receiver_provider import _BINDING_TAG, _gateway_args


def _result(response: httpx.Response) -> dict[str, Any]:
    """Extract successful data without exposing grant-bearing responses on failure."""

    assert response.status_code == 200, f"Provider returned HTTP {response.status_code}"
    envelope = response.json()
    assert envelope.get("ok"), "Provider returned an unsuccessful envelope"
    return dict(envelope["result"])


class _Provider:
    """Own one isolated real provider and its explicitly provisioned Actors."""

    def __init__(self) -> None:
        """Declare the owned lifecycle and HTTP resources."""

        self.m_binary: Path = Path()
        self.m_root: Path = Path()
        self.m_endpoint: str = ""
        self.m_environment: dict[str, str] = {}
        self.m_process: subprocess.Popen[bytes] | None = None
        self.m_client: httpx.Client | None = None
        self.m_group: str = ""
        self.m_grants: dict[str, dict[str, Any]] = {}

    @classmethod
    def create(cls, binary: Path, root: Path) -> _Provider:
        """Start a private process and provision three independent receiver grants."""

        provider = cls()
        provider.m_binary = binary
        provider.m_root = root
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        provider.m_endpoint = f"http://127.0.0.1:{port}"
        provider.m_environment = {
            key: value for key, value in os.environ.items() if not key.startswith("CCCC_")
        }
        provider.m_environment.update(CCCC_HOME=str(root / "data"), CCCC_WEB_HOST="127.0.0.1")
        provider.m_client = httpx.Client(
            base_url=provider.m_endpoint,
            headers={"Origin": provider.m_endpoint, "Referer": provider.m_endpoint + "/"},
            trust_env=False,
            follow_redirects=False,
            timeout=10,
        )
        try:
            provider.start()
            provider.m_group = _result(
                provider.client.post(
                    "/api/v1/groups", json={"title": "recovery-" + uuid.uuid4().hex}
                )
            )["group_id"]
            for actor in ("sender", "receiver", "other"):
                provider.add_actor(actor)
            return provider
        except BaseException:
            provider.close()
            raise

    @property
    def client(self) -> httpx.Client:
        """Return the open client for this process's local operator surface."""

        assert self.m_client is not None
        return self.m_client

    @property
    def group(self) -> str:
        """Return the isolated Group registration."""

        return self.m_group

    def start(self) -> None:
        """Launch the combined daemon/Web host and wait for actual daemon health."""

        assert self.m_process is None
        descriptor = os.open(
            self.m_root / "provider.log", os.O_CREAT | os.O_APPEND | os.O_WRONLY, 0o600
        )
        with os.fdopen(descriptor, "ab") as log:
            self.m_process = subprocess.Popen(
                [
                    str(self.m_binary),
                    "--headless",
                    "--host",
                    "127.0.0.1",
                    "--port",
                    self.m_endpoint.rsplit(":", 1)[1],
                ],
                cwd=self.m_root,
                env=self.m_environment,
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            assert self.m_process.poll() is None, "Owned provider exited during startup"
            try:
                if self.client.get("/api/v1/health").status_code == 200:
                    return
            except httpx.TransportError:
                pass
            time.sleep(0.1)
        raise AssertionError("Owned provider did not become ready")

    def crash(self) -> None:
        """Kill only the spawned host, including its embedded daemon, without cleanup."""

        assert self.m_process is not None
        self.m_process.kill()
        self.m_process.wait(timeout=10)
        self.m_process = None

    def close(self) -> None:
        """Release only resources created by this test."""

        if self.m_process is not None:
            self.m_process.terminate()
            try:
                self.m_process.wait(timeout=15)
            except subprocess.TimeoutExpired:
                self.m_process.kill()
                self.m_process.wait(timeout=10)
            self.m_process = None
        if self.m_client is not None:
            self.m_client.close()
            self.m_client = None

    def add_actor(self, actor: str) -> dict[str, Any]:
        """Register an inert Actor and explicitly convert it into an external receiver."""

        _result(
            self.client.post(
                f"/api/v1/groups/{self.group}/actors",
                json={"actor_id": actor, "runtime": "custom", "command": ["/bin/true"]},
            )
        )
        return self.issue_grant(actor)

    def issue_grant(self, actor: str) -> dict[str, Any]:
        """Issue a normal Actor grant through the selected local operator surface."""

        grant = _result(
            self.client.post(
                "/api/v1/external-receiver/v2/grants",
                json={"group_id": self.group, "actor_id": actor},
            )
        )
        self.m_grants[actor] = grant
        return grant

    def rpc(
        self,
        actor: str,
        operation: str,
        arguments: dict[str, Any] | None = None,
        *,
        grant: dict[str, Any] | None = None,
    ) -> httpx.Response:
        """Call the Actor protocol with the current or deliberately selected old grant."""

        selected = grant if grant is not None else self.m_grants[actor]
        return self.client.post(
            "/api/v1/external-receiver/v2/rpc",
            headers={"Authorization": "Bearer " + selected["token"]},
            json={"operation": operation, "arguments": arguments or {}},
        )

    def lease(self, actor: str) -> dict[str, Any]:
        """Acquire a notice-only gateway lease."""

        lease = _result(self.rpc(actor, "lease.acquire", _gateway_args()))
        assert lease["expires_in_seconds"] == 45
        return {key: lease[key] for key in ("lease_id", "lease_generation")}

    def status(self, actor: str, lease: dict[str, Any]) -> dict[str, Any]:
        """Read the authoritative counts and notice coverage."""

        return _result(self.rpc(actor, "chat.inbox.status", {**lease, "binding_tag": _BINDING_TAG}))

    def inbox(self, actor: str) -> dict[str, Any]:
        """List the actor's retained unread chat without consuming it."""

        return _result(self.rpc(actor, "chat.inbox.list", {"binding_tag": _BINDING_TAG}))

    def start_dispatch(self, actor: str, lease: dict[str, Any]) -> dict[str, Any]:
        """Durably authorize one notice for the current arrival watermark."""

        args = {
            **lease,
            "binding_tag": _BINDING_TAG,
            "dispatch_id": uuid.uuid4().hex,
            "watermark": self.status(actor, lease)["watermark"],
        }
        result = _result(self.rpc(actor, "chat.notice.start", args))
        assert result["outcome"] == "started" and result["watermark"] == args["watermark"]
        return args

    def settle(self, actor: str, dispatch: dict[str, Any], outcome: str) -> httpx.Response:
        """Settle a registered notice without repeating its start-only argument."""

        args = {key: value for key, value in dispatch.items() if key != "watermark"}
        return self.rpc(actor, "chat.notice.settle", {**args, "outcome": outcome})

    def send(self, *recipients: str) -> str:
        """Store a fresh sender-authored source event and return its durable identity."""

        sent = _result(
            self.rpc(
                "sender",
                "chat.send",
                {
                    "operation_id": uuid.uuid4().hex,
                    "to": list(recipients or ("receiver",)),
                    "text": "synthetic recovery payload",
                    "mode": "send",
                },
            )
        )
        return str(sent["event"]["id"])

    def receipts(self, event: str) -> list[dict[str, Any]]:
        """Read authoritative attempt metadata through its source author's grant."""

        return list(
            _result(self.rpc("sender", "chat.deliveries", {"event_id": event}))["deliveries"]
        )


@pytest.fixture
def provider() -> Iterator[_Provider]:
    """Require explicit binary/root inputs and remove only this test's private home."""

    binary_setting = os.environ.get("HOUMAO_CCCC_TEST_BINARY")
    root_setting = os.environ.get("HOUMAO_CCCC_RECOVERY_ROOT")
    assert binary_setting, "Recovery qualification requires HOUMAO_CCCC_TEST_BINARY"
    assert root_setting, "Recovery qualification requires HOUMAO_CCCC_RECOVERY_ROOT"
    binary = Path(binary_setting).expanduser().resolve()
    root = Path(root_setting).expanduser().resolve()
    checkout = Path(__file__).resolve().parents[3]
    assert not root.is_relative_to(checkout), "Recovery state must stay outside the checkout"
    assert binary.is_file() and os.access(binary, os.X_OK), (
        "Select an executable patched CCCC binary"
    )
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    with tempfile.TemporaryDirectory(prefix="receiver-recovery-", dir=root) as directory:
        instance = _Provider.create(binary, Path(directory))
        try:
            yield instance
        finally:
            instance.close()


def test_actual_daemon_restart_retains_authority_without_replaying_notice(
    provider: _Provider,
) -> None:
    """A process crash fences an uncertain wake-up while retaining the exact unread message."""

    lease = provider.lease("receiver")
    event = provider.send()
    started = provider.start_dispatch("receiver", lease)
    provider.crash()
    provider.start()

    assert _result(provider.rpc("receiver", "binding"))["actor_id"] == "receiver"
    assert provider.rpc("receiver", "lease.acquire", _gateway_args()).status_code == 409
    assert provider.inbox("receiver")["messages"][0]["event_id"] == event
    status = provider.status("receiver", lease)
    assert status["covered_watermark"] == status["watermark"]
    assert provider.receipts(event)[0]["notice"]["outcome"] == "uncertain"
    assert provider.settle("receiver", started, "accepted").status_code == 409
    retry = {"event_id": event, "actor_ids": ["receiver"]}
    assert provider.rpc("sender", "chat.retry", retry).status_code == 409

    _result(provider.rpc("sender", "chat.retry", {**retry, "allow_uncertain_retry": True}))
    assert provider.status("receiver", lease)["retry_pending"]
    replacement = provider.start_dispatch("receiver", lease)
    assert replacement["dispatch_id"] != started["dispatch_id"]
    _result(provider.settle("receiver", replacement, "accepted"))
    notices = [
        item["notice"]["outcome"]
        for item in provider.receipts(event)
        if item.get("record_kind") == "notice"
    ]
    assert notices == ["accepted", "uncertain"]
    assert provider.inbox("receiver")["unread_count"] == 1
    history = _result(provider.rpc("sender", "chat.history", {"event_id": event}))
    assert history["messages"][0]["id"] == event


def test_real_lease_expiry_fences_late_notice_settlement(provider: _Provider) -> None:
    """Wait for the negotiated 45-second lease rather than editing retained provider state."""

    started = time.monotonic()
    lease = provider.lease("receiver")
    event = provider.send()
    dispatch = provider.start_dispatch("receiver", lease)
    assert provider.rpc("receiver", "lease.acquire", _gateway_args()).status_code == 409
    deadline = started + 50
    while time.monotonic() < deadline:
        response = provider.rpc("receiver", "lease.acquire", _gateway_args())
        if response.status_code == 200:
            replacement = _result(response)
            break
        assert response.status_code == 409, "Unexpected failure while awaiting natural lease expiry"
        time.sleep(0.4)
    else:
        raise AssertionError("The negotiated receiver lease did not expire")
    assert time.monotonic() - started >= 44.5
    assert replacement["lease_generation"] > lease["lease_generation"]
    assert provider.settle("receiver", dispatch, "accepted").status_code == 409
    assert provider.inbox("receiver")["unread_count"] == 1
    assert provider.receipts(event)[0]["notice"]["outcome"] == "uncertain"


def test_grant_revocation_retires_authority_without_replay(provider: _Provider) -> None:
    """Grant rotation preserves inbox data and an unsettled notice's uncertainty."""

    lease = provider.lease("receiver")
    event = provider.send()
    provider.start_dispatch("receiver", lease)
    grant = provider.m_grants["receiver"]
    _result(provider.client.delete("/api/v1/external-receiver/v2/grants/" + grant["grant_id"]))
    assert provider.rpc("receiver", "binding", grant=grant).status_code == 401
    provider.issue_grant("receiver")
    replacement = provider.lease("receiver")
    assert provider.status("receiver", replacement)["unread_count"] == 1
    assert provider.receipts(event)[0]["notice"]["outcome"] == "uncertain"


def test_actor_recreation_invalidates_previous_registration(provider: _Provider) -> None:
    """A reused Actor name gets a new generation and cannot inherit the old receipt."""

    old = provider.m_grants["receiver"]
    provider.lease("receiver")
    event = provider.send()
    args = {"binding_tag": _BINDING_TAG, "event_id": event}
    final_page = _result(provider.rpc("receiver", "chat.inbox.details", args))
    _result(provider.client.delete(f"/api/v1/groups/{provider.group}/actors/receiver"))
    new = provider.add_actor("receiver")
    assert new["actor_generation"] != old["actor_generation"]
    assert provider.rpc("receiver", "binding", grant=old).status_code in {401, 422}
    replacement = provider.lease("receiver")
    assert provider.status("receiver", replacement)["unread_count"] == 0
    request = {"binding_tag": _BINDING_TAG, "receipt": final_page["receipt"]}
    assert provider.rpc("receiver", "chat.inbox.ack", request).status_code == 409
    assert provider.receipts(event)[0]["actor_generation"] == old["actor_generation"]


def test_recreated_sender_cannot_retry_previous_registration_event(provider: _Provider) -> None:
    """Native visibility fences the previous sender before retry authority is considered."""

    lease = provider.lease("receiver")
    event = provider.send()
    notice = provider.start_dispatch("receiver", lease)
    _result(provider.settle("receiver", notice, "refused"))
    old = provider.m_grants["sender"]
    _result(provider.client.delete(f"/api/v1/groups/{provider.group}/actors/sender"))
    replacement = provider.add_actor("sender")
    assert replacement["actor_generation"] != old["actor_generation"]
    provider.lease("sender")
    response = provider.rpc(
        "sender",
        "chat.retry",
        {"event_id": event, "actor_ids": ["receiver"], "binding_tag": _BINDING_TAG},
    )
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "event_not_found"
    assert provider.status("receiver", lease)["retry_pending"] is False


def test_lost_ack_and_detail_responses_are_recipient_scoped(provider: _Provider) -> None:
    """Retry the same exact receipt after a crash while another recipient stays unread."""

    provider.lease("receiver")
    provider.lease("other")
    event = provider.send("receiver", "other")
    detail_args = {"binding_tag": _BINDING_TAG, "event_id": event, "max_bytes": 1024}
    ignored = provider.rpc("receiver", "chat.inbox.details", detail_args)
    assert ignored.status_code == 200
    assert provider.inbox("receiver")["unread_count"] == 1
    page = _result(provider.rpc("receiver", "chat.inbox.details", detail_args))
    assert page["text"] == "synthetic recovery payload" and page["complete"]
    receipt = {"binding_tag": _BINDING_TAG, "receipt": page["receipt"]}
    assert provider.rpc("other", "chat.inbox.ack", receipt).status_code == 409

    def acknowledge(_: int) -> int:
        """Return only the status of each repeated exact acknowledgment."""

        return provider.rpc("receiver", "chat.inbox.ack", receipt).status_code

    # Drop both responses, then test recovery of the one durable read transition.
    with ThreadPoolExecutor(max_workers=2) as callers:
        assert list(callers.map(acknowledge, range(2))) == [200, 200]
    provider.crash()
    provider.start()
    assert _result(provider.rpc("receiver", "chat.inbox.ack", receipt))["event_id"] == event
    assert provider.inbox("receiver")["unread_count"] == 0
    assert provider.inbox("other")["unread_count"] == 1
    assert {item["actor_id"]: item["inbox_state"] for item in provider.receipts(event)} == {
        "receiver": "available_read",
        "other": "available_unread",
    }
    reply_args = {"event_id": event, "operation_id": uuid.uuid4().hex, "text": "Reviewed"}
    reply = _result(provider.rpc("receiver", "chat.reply", reply_args))
    assert reply["event"]["data"]["reply_to"] == event
    assert {row["actor_id"] for row in reply["deliveries"]} == {"sender"}
    repeat = _result(provider.rpc("receiver", "chat.reply", reply_args))
    assert repeat["duplicate"] and repeat["event"]["id"] == reply["event"]["id"]


def test_group_stop_retires_intake_without_controlling_external_body(provider: _Provider) -> None:
    """CCCC Group lifecycle stops receiver intake while an independently owned body remains alive."""

    body = subprocess.Popen(["/bin/sleep", "120"], stdin=subprocess.DEVNULL)
    try:
        lease = provider.lease("receiver")
        event = provider.send()
        provider.start_dispatch("receiver", lease)
        _result(provider.client.post(f"/api/v1/groups/{provider.group}/stop"))
        assert body.poll() is None
        assert provider.rpc("receiver", "lease.renew", lease).status_code == 503
        row = provider.receipts(event)[0]
        assert row["notice"]["outcome"] == "uncertain"
        assert row["inbox_state"] == "available_unread"
        snapshot = json.dumps(_result(provider.client.get(f"/api/v1/groups/{provider.group}")))
        assert '"external_receiver": true' in snapshot
        assert '"command": []' in snapshot
    finally:
        body.terminate()
        body.wait(timeout=10)


def test_first_delivery_recovers_from_chat_commit_before_state_projection(
    provider: _Provider,
) -> None:
    """Replay the retained chat with the exact pre-send receiver state after a crash."""

    lease = provider.lease("receiver")
    state_path = (
        provider.m_root / "data" / "groups" / provider.group / "state" / "external_receiver.json"
    )
    before = state_path.read_bytes()
    event = provider.send()
    original = provider.receipts(event)[0]
    assert original["inbox_state"] == "available_unread"
    provider.crash()
    state_path.write_bytes(before)
    provider.start()
    assert provider.inbox("receiver")["messages"][0]["event_id"] == event
    assert provider.receipts(event) == [original]
    _result(provider.rpc("receiver", "lease.release", lease))
    replacement = provider.lease("receiver")
    assert provider.status("receiver", replacement)["unread_count"] == 1
    assert provider.receipts(event) == [original]
    denied = provider.rpc("receiver", "chat.inbox.status", {**lease, "binding_tag": _BINDING_TAG})
    assert denied.status_code == 409


def test_notice_start_defer_and_settlement_are_fenced(provider: _Provider) -> None:
    """A definite refusal can resume under a fresh count and cannot settle the old start."""

    lease = provider.lease("receiver")
    events = [provider.send(), provider.send()]
    first = provider.start_dispatch("receiver", lease)
    replay = _result(provider.rpc("receiver", "chat.notice.start", first))
    assert replay["outcome"] == "started" and replay["unread_count"] == 2
    altered = {**first, "watermark": first["watermark"] - 1}
    assert provider.rpc("receiver", "chat.notice.start", altered).status_code == 409
    original = _result(provider.settle("receiver", first, "deferred"))
    assert _result(provider.settle("receiver", first, "deferred")) == original
    events.append(provider.send())
    second = provider.start_dispatch("receiver", lease)
    assert second["dispatch_id"] != first["dispatch_id"]
    assert second["watermark"] > first["watermark"]
    assert provider.settle("receiver", first, "accepted").status_code == 409
    settled = _result(provider.settle("receiver", second, "accepted"))
    assert settled["unread_count"] == 3
    provider.crash()
    provider.start()
    assert provider.status("receiver", lease)["covered_watermark"] == second["watermark"]
    assert [provider.receipts(event)[0]["notice"]["outcome"] for event in events] == [
        "accepted",
        "accepted",
        "accepted",
    ]
    assert provider.inbox("receiver")["unread_count"] == 3


def test_legacy_receiver_image_imports_only_pending_chat(provider: _Provider) -> None:
    """Restart from legacy receiver state without replaying historical exposure."""

    dispositions = {
        "pending": ("pending", None, "available_unread"),
        "accepted": ("accepted", None, "unknown"),
        "acknowledged": ("gateway_tool_read", None, "available_read"),
        "uncertain": ("uncertain", "handoff_timeout", "unknown"),
        "expired": ("failed", "pending_expired", "retention_expired"),
    }
    events = {provider.send(): disposition for disposition in dispositions.values()}
    state_path = (
        provider.m_root / "data" / "groups" / provider.group / "state" / "external_receiver.json"
    )
    provider.crash()
    state = json.loads(state_path.read_bytes())
    state.pop("inbox_key")
    state.pop("inbox_notices")
    for attempt in state["attempts"]:
        prior_state, error, _ = events[attempt["event_id"]]
        attempt.pop("inbox")
        attempt["state"] = prior_state
        attempt["error_code"] = error
    state_path.write_text(json.dumps(state))
    provider.start()

    lease = provider.lease("receiver")
    [pending] = provider.inbox("receiver")["messages"]
    assert pending["event_id"] == next(iter(events))
    assert provider.status("receiver", lease)["unread_count"] == 1
    for event, (old_state, old_error, inbox_state) in events.items():
        [record] = provider.receipts(event)
        assert (record["state"], record["error_code"], record["inbox_state"]) == (
            old_state,
            old_error,
            inbox_state,
        )
        visible = _result(provider.rpc("receiver", "chat.history", {"event_id": event}))
        assert visible["messages"][0]["id"] == event
    provider.crash()
    provider.start()
    assert provider.status("receiver", lease)["unread_count"] == 1
    legacy_uncertain = next(event for event, entry in events.items() if entry[0] == "uncertain")
    args = {
        "event_id": legacy_uncertain,
        "actor_ids": ["receiver"],
        "allow_uncertain_retry": True,
    }
    unleased = provider.rpc("sender", "chat.retry", {**args, "binding_tag": _BINDING_TAG})
    assert unleased.status_code == 409
    assert unleased.json()["error"]["code"] == "receiver_lease_lost"
    provider.lease("sender")
    managed = provider.rpc("sender", "chat.retry", {**args, "binding_tag": _BINDING_TAG})
    assert managed.status_code == 409
    assert managed.json()["error"]["code"] == "inbox_retry_conflict"
    assert provider.status("receiver", lease)["unread_count"] == 1
    assert len(provider.receipts(legacy_uncertain)) == 1

    direct_retry = _result(provider.rpc("sender", "chat.retry", args))
    assert any(record["state"] == "pending" for record in direct_retry["deliveries"])
    _result(provider.rpc("receiver", "lease.release", lease))
    direct = _result(
        provider.rpc("receiver", "lease.acquire", {"transport": "pull", "receiver": "direct"})
    )
    offers = _result(
        provider.rpc(
            "receiver",
            "lease.next",
            {key: direct[key] for key in ("lease_id", "lease_generation")},
        )
    )["offers"]
    assert [offer["event_id"] for offer in offers] == [pending["event_id"], legacy_uncertain]


def test_direct_receipt_expiry_fences_old_generation_and_leaves_no_replay(
    provider: _Provider,
) -> None:
    """Expire one singleton claim while preserving each sibling's independent decision."""

    grant = _result(
        provider.rpc("receiver", "lease.acquire", {"transport": "pull", "receiver": "direct"})
    )
    lease = {key: grant[key] for key in ("lease_id", "lease_generation")}
    events = [provider.send() for _ in range(3)]
    batches = [
        _result(provider.rpc("receiver", "lease.next", {**lease, "limit": 1})) for _ in events
    ]
    assert [[offer["event_id"] for offer in batch["offers"]] for batch in batches] == [
        [event] for event in events
    ]
    _result(provider.rpc("receiver", "lease.release", lease))
    middle = {"receipt": batches[1]["receipt"]}
    acknowledged = _result(provider.rpc("receiver", "chat.ack", middle))
    state_path = (
        provider.m_root / "data" / "groups" / provider.group / "state" / "external_receiver.json"
    )
    provider.crash()
    # Restore the same receipt image with only its clock deadline elapsed.
    state = json.loads(state_path.read_bytes())
    read = next(item for item in state["direct_reads"] if item["receipt"] == batches[0]["receipt"])
    read["expires_ms"] = 0
    for attempt in state["attempts"]:
        if attempt["id"] in read["attempt_ids"]:
            attempt["deadline_ms"] = 0
    state_path.write_text(json.dumps(state))
    provider.start()
    receipt = {"receipt": batches[0]["receipt"]}
    expired = provider.rpc("receiver", "chat.ack", receipt)
    assert expired.status_code == 422 and expired.json()["error"]["code"] == "receipt_expired"
    assert _result(provider.rpc("receiver", "chat.ack", middle)) == acknowledged
    new_lease = provider.lease("receiver")
    assert provider.status("receiver", new_lease)["unread_count"] == 2
    sibling = {"receipt": batches[2]["receipt"]}
    assert _result(provider.rpc("receiver", "chat.ack", sibling))["acknowledged"] is True
    assert provider.status("receiver", new_lease)["unread_count"] == 1
    row = provider.receipts(events[0])[0]
    assert row["state"] == "uncertain" and row["inbox_state"] == "available_unread"
    daemon = unix_daemon(provider.m_root / "data" / "daemon" / "ccccd.sock")
    native = asyncio.run(
        daemon("ledger_statuses", {"group_id": provider.group, "event_ids": [events[0]]})
    )
    assert native["statuses"][events[0]]["obligation_status"]["receiver"]["delivery_state"] == (
        "ambiguous"
    )
    for event in events[1:]:
        row = provider.receipts(event)[0]
        assert row["state"] == "direct_read" and row["inbox_state"] == "available_read"
    _result(provider.client.delete(f"/api/v1/groups/{provider.group}/actors/receiver"))
    provider.add_actor("receiver")
    assert provider.rpc("receiver", "chat.ack", receipt).status_code == 404


def test_pending_capacity_and_age_have_distinct_provider_receipts(provider: _Provider) -> None:
    """Exercise retained full-queue and expired-work images through the real provider."""

    caps = _result(provider.rpc("receiver", "capabilities"))["limits"]
    event = provider.send()
    state_path = (
        provider.m_root / "data" / "groups" / provider.group / "state" / "external_receiver.json"
    )
    provider.crash()
    state = json.loads(state_path.read_bytes())
    [pending] = state["attempts"]
    # Unrelated pending entries fill the selection budget without 1,023 RPCs.
    for sequence in range(2, caps["max_pending_messages"] + 1):
        state["attempts"].append(
            {
                **pending,
                "id": uuid.uuid4().hex,
                "event_id": uuid.uuid4().hex,
                "sequence": sequence,
            }
        )
    state["sequence"] = caps["max_pending_messages"]
    state_path.write_text(json.dumps(state))
    provider.start()
    refused = provider.send()
    receipt = provider.receipts(refused)[0]
    assert receipt["state"] == "refused" and receipt["error_code"] == "pending_capacity"
    assert receipt["inbox_state"] == "retention_refused"
    provider.crash()

    state = json.loads(state_path.read_bytes())
    # Keep genuine entries for the provider's age-boundary check.
    state["attempts"] = [
        attempt for attempt in state["attempts"] if attempt["event_id"] in {event, refused}
    ]
    for attempt in state["attempts"]:
        if attempt["event_id"] == event:
            attempt["expiry_ms"] = 0
    state_path.write_text(json.dumps(state))
    provider.start()
    receipt = provider.receipts(event)[0]
    assert receipt["state"] == "failed" and receipt["error_code"] == "pending_expired"
    assert receipt["inbox_state"] == "retention_expired"
