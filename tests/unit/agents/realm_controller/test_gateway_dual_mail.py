"""Dual-channel gateway admission, status, and periodic reminder contracts."""

from contextlib import closing
from dataclasses import replace
from datetime import UTC, datetime, timedelta
import json
from pathlib import Path
import sqlite3
import threading
import time

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi.testclient import TestClient
import pytest

from houmao.agents.mailbox_runtime_models import StalwartMailboxResolvedConfig
from houmao.mailbox.errors import GatewayMailboxError
from houmao.mailbox.stalwart import (
    runtime_stalwart_credential_path,
    materialize_stalwart_session_credential,
)
from houmao.agents.realm_controller.gateway_models import (
    GatewayReminderCreateBatchV1,
    GatewayReminderDefinitionV1,
)
from houmao.agents.realm_controller.gateway_service import GatewayServiceRuntime, create_app
from houmao.agents.realm_controller.gateway_storage import (
    read_gateway_mail_notifier_record,
    read_gateway_notifier_audit_records,
    write_gateway_mail_notifier_record,
)
from houmao.agents.realm_controller.manifest import (
    default_manifest_path,
    load_session_manifest,
    mutate_session_mailbox_binding,
)
from houmao.gateway.access import public_key_text
from houmao.mailbox.policy import (
    GatewayMailPolicyRequest,
    MailPolicyReceipt,
    MailPolicyUpdate,
    SignedMailPolicyUpdate,
    apply_mail_policy,
    initialize_mail_policy,
    read_mail_policy_receipt,
    set_mail_policy_owner,
    sign_mail_policy_update,
)
from houmao.mailbox.stalwart_policy import StalwartPolicyConnector
from tests.fixtures.gateway_access import (
    FixtureProofAuth,
    enroll_fixture_admin,
    enroll_fixture_caller,
    fixture_admin_key,
    gateway_fixture_client,
)
from tests.unit.agents.realm_controller.test_gateway_support import (
    _FakeCaoRestClient,
    _deliver_unread_mailbox_message,
    _sample_cao_plan_with_stalwart_mailbox,
    _seed_cao_gateway_root,
    _test_binding_id,
)

pytestmark = pytest.mark.usefixtures("gateway_fixture_access")


def _runtime(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, dual: bool = True, enabled: bool = True
) -> GatewayServiceRuntime:
    """Prepare launch-owned slots and a fake body, without starting workers."""

    root = _seed_cao_gateway_root(tmp_path, mailbox_enabled=enabled)
    if dual:
        manifest_path = default_manifest_path(tmp_path, "cao_rest", "cao-rest-1")
        payload = load_session_manifest(manifest_path).payload
        binding = _sample_cao_plan_with_stalwart_mailbox(tmp_path).mailboxes.online.binding
        assert isinstance(binding, StalwartMailboxResolvedConfig)
        credential = runtime_stalwart_credential_path(tmp_path, binding.credential_ref)
        credential.parent.mkdir(parents=True, exist_ok=True)
        credential.write_text(json.dumps({"password": "hermetic-fixture-password"}))
        credential.chmod(0o600)
        materialize_stalwart_session_credential(
            runtime_root=tmp_path,
            session_root=manifest_path.parent,
            credential_ref=binding.credential_ref,
        )
        mutate_session_mailbox_binding(
            manifest_path,
            channel="online",
            expected_revision=payload["launch_plan"]["mailboxes"]["online"]["revision"],
            binding=replace(binding, credential_file=credential),
            agent_id=payload["agent_id"],
            session_id="cao-rest-1",
        )
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.CaoRestClient",
        lambda *args, **kwargs: _FakeCaoRestClient(base_url="http://localhost:9889"),
    )
    return GatewayServiceRuntime.from_gateway_root(gateway_root=root, host="127.0.0.1", port=43123)


def test_empty_summary_and_explicit_channel_binding_admission(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runtime = _runtime(tmp_path, monkeypatch, dual=False, enabled=False)
    client = gateway_fixture_client(runtime)
    response = client.get("/v1/email/status")
    assert response.status_code == 200
    assert response.json()["offline"] is None
    assert response.json()["online"] is None
    assert response.json()["canonical_mail_identity"] is None
    assert client.post("/v1/mail/list", json={}).status_code == 404
    assert client.get("/v1/email/offline/messages", params={}).status_code == 422
    assert (
        client.get("/v1/email/guess/messages", params={"expected_binding_id": "x"}).status_code
        == 422
    )


def test_online_outage_preserves_canonical_identity_and_offline_operations(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runtime = _runtime(tmp_path, monkeypatch)
    client = gateway_fixture_client(runtime)
    binding = runtime._load_mailbox_config(channel="online")
    assert isinstance(binding, StalwartMailboxResolvedConfig)
    assert binding.credential_file is not None
    binding.credential_file.unlink()
    summary = client.get("/v1/email/status").json()
    assert summary["canonical_mail_identity"]["channel"] == "online"
    assert summary["online"]["available"] is False
    assert summary["offline"]["available"] is True
    assert "post" in summary["offline"]["supported_operations"]
    assert "post" not in summary["online"]["supported_operations"]
    assert (
        client.get(
            "/v1/email/offline/messages",
            params={
                "expected_binding_id": summary["offline"]["binding_id"],
            },
        ).status_code
        == 200
    )


def test_fresh_send_conflict_has_no_backend_side_effects(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runtime = _runtime(tmp_path, monkeypatch)
    client = gateway_fixture_client(runtime)
    before = list((tmp_path / "mailbox" / "messages").rglob("*.md"))
    response = client.post(
        "/v1/email/offline/send",
        json={
            "expected_binding_id": "obsolete-registration",
            "to": ["HOUMAO-gpu@agents.localhost"],
            "subject": "must not send",
            "body_content": "body",
        },
    )
    assert response.status_code == 409
    assert response.json()["detail"]["error_code"] == "mail_binding_conflict"
    assert list((tmp_path / "mailbox" / "messages").rglob("*.md")) == before


def test_mail_policy_http_requires_gateway_admin_and_independent_owner_proof(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Exercise real gateway admission and the backend's separately trusted owner key."""

    runtime = _runtime(tmp_path, monkeypatch)
    client = TestClient(create_app(runtime=runtime), base_url=runtime.owner_connect_url)
    assert runtime.m_deployment is not None
    runtime.m_deployment = runtime.m_deployment.model_copy(
        update={"stalwart_policy_url": "https://policy.example.invalid"}
    )
    binding_id = runtime._load_mailbox_config(channel="online").binding_id
    backend_id = "test-mail-authority"
    policy_path = tmp_path / "mail-policy.sqlite"
    mailbox_owner = Ed25519PrivateKey.generate()
    foreign_signer = Ed25519PrivateKey.generate()
    with closing(sqlite3.connect(policy_path)) as db, db:
        initialize_mail_policy(db)
        set_mail_policy_owner(db, binding_id, public_key_text(mailbox_owner.public_key()))
    relayed: list[SignedMailPolicyUpdate] = []

    def apply(
        _connector: StalwartPolicyConnector, signed: SignedMailPolicyUpdate
    ) -> MailPolicyReceipt:
        """Apply exactly what the gateway relays inside the backend's writer fence."""

        relayed.append(signed)
        with closing(sqlite3.connect(policy_path)) as db, db:
            return apply_mail_policy(
                db, backend_id=backend_id, binding_id=binding_id, request=signed
            )

    monkeypatch.setattr(StalwartPolicyConnector, "apply", apply)
    path = "/v1/mail/online/policy/apply"
    update = MailPolicyUpdate(
        backend_id=backend_id,
        binding_id=binding_id,
        expected_revision=0,
        operation_id="rule-apply-first",
        blocked_senders=("blocked@example.test",),
    )

    def request_payload(
        signed: SignedMailPolicyUpdate, *, expected: str = binding_id
    ) -> dict[str, object]:
        """Build the public relay document with an independent binding pin."""

        return GatewayMailPolicyRequest(
            expected_binding_id=expected, signed_update=signed
        ).model_dump(mode="json")

    signed = sign_mail_policy_update(update, mailbox_owner)
    assert (
        client.post(path, json=request_payload(signed, expected="replacement")).status_code == 409
    )
    wrong_binding = sign_mail_policy_update(
        update.model_copy(update={"binding_id": "replacement"}), mailbox_owner
    )
    assert client.post(path, json=request_payload(wrong_binding)).status_code == 409
    assert relayed == []

    forged = sign_mail_policy_update(update, foreign_signer)
    rejected = client.post(path, json=request_payload(forged))
    assert rejected.status_code == 403
    assert rejected.json()["detail"]["error_code"] == "owner_authority_required"
    opened = client.post(path, json=request_payload(signed))
    assert opened.status_code == 200, opened.text
    assert MailPolicyReceipt.model_validate(opened.json()) == MailPolicyReceipt(
        status="applied", operation_id=update.operation_id, revision=1
    )
    assert relayed == [forged, signed]

    admin, admin_signer = fixture_admin_key(tmp_path, "relay-admin")
    enroll_fixture_admin(client, admin, admin_signer)
    caller, caller_signer = fixture_admin_key(tmp_path, "relay-requester")
    enroll_fixture_caller(runtime, caller, permissions=())
    second = sign_mail_policy_update(
        update.model_copy(update={"expected_revision": 1, "operation_id": "rule-apply-second"}),
        mailbox_owner,
    )
    assert client.post(path, json=request_payload(second)).status_code == 401
    assert (
        client.post(
            path, json=request_payload(second), auth=FixtureProofAuth(caller_signer)
        ).status_code
        == 403
    )
    assert relayed == [forged, signed]
    admin_auth = FixtureProofAuth(admin_signer)
    forged_second = sign_mail_policy_update(second.update, foreign_signer)
    rejected = client.post(path, json=request_payload(forged_second), auth=admin_auth)
    assert rejected.status_code == 403
    assert rejected.json()["detail"]["error_code"] == "owner_authority_required"
    keyed = client.post(path, json=request_payload(second), auth=admin_auth)
    assert keyed.status_code == 200, keyed.text
    assert keyed.json()["revision"] == 2
    assert relayed == [forged, signed, forged_second, second]
    with closing(sqlite3.connect(policy_path)) as db:
        committed = read_mail_policy_receipt(
            db, binding_id=binding_id, operation_id=second.update.operation_id
        )
    assert committed is not None
    assert committed == MailPolicyReceipt.model_validate(keyed.json())


@pytest.mark.parametrize(("mode", "action"), [("any_inbox", "archive"), ("unread_only", "read")])
def test_queued_mail_reminder_refuses_stale_inbox_before_native_handoff(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode: str, action: str
) -> None:
    """Make a queued Inbox sample ineligible and verify that no prompt reaches the body."""

    runtime = _runtime(tmp_path, monkeypatch, dual=False)
    message_id = _deliver_unread_mailbox_message(tmp_path)
    adapter = runtime._mailbox_adapter_locked(channel="offline")
    reference = adapter.scope.encode(f"filesystem:{message_id}")
    client = gateway_fixture_client(runtime)
    monkeypatch.setattr(runtime, "_notifier_block_detail_locked", lambda **kwargs: None)
    activated = client.put("/v1/mail-notifier/offline", json={"interval_seconds": 60, "mode": mode})
    assert activated.status_code == 200, activated.text
    runtime._run_notifier_cycle(channel="offline")
    queued = runtime._take_next_request()
    assert queued is not None and queued.request_kind == "mail_notifier_prompt"
    with runtime._mail_reminder_effect_lease(queued.request_id):
        pass

    body: dict[str, object] = {"expected_binding_id": adapter.scope.binding_id}
    body.update(
        {"message_refs": [reference]} if action == "archive" else {"message_ref": reference}
    )
    changed = client.post(f"/v1/email/offline/{action}", json=body)
    assert changed.status_code == 200, changed.text
    submitted: list[object] = []
    monkeypatch.setattr(runtime, "_submit_prompt_via_adapter", lambda **kw: submitted.append(kw))
    runtime._execute_request(request_record=queued)
    assert submitted == []
    with closing(sqlite3.connect(runtime.m_paths.queue_path)) as db:
        state, error_detail = db.execute(
            "SELECT state, error_detail FROM gateway_requests WHERE request_id = ?",
            (queued.request_id,),
        ).fetchone()
    assert state == "failed"
    assert "Inbox sample changed before dispatch" in error_detail


def test_channels_keep_independent_configuration_and_periodic_reminders(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runtime = _runtime(tmp_path, monkeypatch)
    _deliver_unread_mailbox_message(tmp_path)
    client = gateway_fixture_client(runtime)

    from tests.unit.mailbox.fake_notifier_client import install_notifier_client

    install_notifier_client(monkeypatch)
    now = ["2026-11-14T00:01:01Z"]
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.now_utc_iso", lambda: now[0]
    )
    monkeypatch.setattr(runtime, "_notifier_block_detail_locked", lambda **kwargs: None)
    for channel, mode in (("offline", "any_inbox"), ("online", "unread_only")):
        result = client.put(
            f"/v1/mail-notifier/{channel}",
            json={
                "interval_seconds": 60,
                "mode": mode,
                "appendix_text": f"{channel} appendix",
            },
        )
        assert result.status_code == 200
    for index in range(2):
        now[0] = f"2026-11-14T00:0{index + 1}:01Z"
        for channel in ("offline", "online"):
            runtime._run_notifier_cycle(channel=channel)
            with sqlite3.connect(runtime.m_paths.queue_path) as connection:
                # Model a body finishing this round before the next eligible cycle.
                connection.execute("UPDATE gateway_requests SET state = 'completed'")
    audit = read_gateway_notifier_audit_records(runtime.m_paths.queue_path)
    for channel in ("offline", "online"):
        key = runtime._mail_notifier_scope_key(channel)
        assert (
            len([row for row in audit if row.scope_key == key and row.outcome == "enqueued"]) == 2
        )
    client.delete("/v1/mail-notifier/online")
    offline = client.get("/v1/mail-notifier/offline").json()
    online = client.get("/v1/mail-notifier/online").json()
    assert offline["enabled"] is True
    assert offline["mode"] == "any_inbox"
    assert offline["appendix_text"] == "offline appendix"
    assert online["enabled"] is False
    assert online["appendix_text"] == "online appendix"
    record = read_gateway_mail_notifier_record(
        runtime.m_paths.queue_path, scope_key=runtime._mail_notifier_scope_key("offline")
    )
    assert record.last_notification_at_utc is not None


def test_mail_network_io_does_not_hold_terminal_control_lock(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runtime = _runtime(tmp_path, monkeypatch)
    acquired = threading.Event()

    from tests.unit.mailbox.fake_notifier_client import (
        FakeNotifierJmapClient,
        install_notifier_client,
    )

    class FakeJmap(FakeNotifierJmapClient):
        def query_metadata_page(self, **kwargs):
            def acquire() -> None:
                with runtime.m_lock:
                    acquired.set()

            thread = threading.Thread(target=acquire)
            thread.start()
            assert acquired.wait(1)
            thread.join(1)
            return super().query_metadata_page(**kwargs)

    install_notifier_client(monkeypatch, FakeJmap)
    response = gateway_fixture_client(runtime).get(
        "/v1/email/online/messages",
        params={
            "expected_binding_id": _test_binding_id(tmp_path, "online"),
        },
    )
    assert response.status_code == 200
    assert acquired.is_set()


def test_online_canonical_change_preserves_offline_compaction_eligibility(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runtime = _runtime(tmp_path, monkeypatch, dual=False)
    message_id = _deliver_unread_mailbox_message(tmp_path)
    adapter = runtime._mailbox_adapter_locked(channel="offline")
    reference = adapter.scope.encode(f"filesystem:{message_id}")
    key = runtime._mail_notifier_scope_key("offline")
    # Model a completed compaction in the current continuous eligibility stretch.
    write_gateway_mail_notifier_record(
        runtime.m_paths.queue_path,
        scope_key=key,
        enabled=True,
        interval_seconds=60,
        pre_notification_context_action="compact",
        compacted_eligible_message_refs=(reference,),
    )
    manifest_path = default_manifest_path(tmp_path, "cao_rest", "cao-rest-1")
    payload = load_session_manifest(manifest_path).payload
    online = _sample_cao_plan_with_stalwart_mailbox(tmp_path).mailboxes.online.binding
    assert isinstance(online, StalwartMailboxResolvedConfig)
    mutate_session_mailbox_binding(
        manifest_path,
        channel="online",
        expected_revision=payload["launch_plan"]["mailboxes"]["online"]["revision"],
        binding=online,
        agent_id=payload["agent_id"],
        session_id="cao-rest-1",
    )
    assert runtime._mail_notifier_scope_key("offline") == key
    compact_calls: list[str] = []
    monkeypatch.setattr(
        runtime, "_dispatch_tui_compaction_only", lambda **kwargs: compact_calls.append("compact")
    )
    monkeypatch.setattr(runtime, "_notifier_block_detail_locked", lambda **kwargs: None)
    runtime._run_notifier_cycle(channel="offline")
    assert compact_calls == []
    record = read_gateway_mail_notifier_record(runtime.m_paths.queue_path, scope_key=key)
    assert record.compacted_eligible_message_refs == (reference,)
    assert record.last_notification_at_utc is not None


def test_busy_skip_mail_wakes_promptly_on_idle_ahead_of_overdue_reminder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A busy-skipped mail channel wakes on idle transition and preempts an overdue reminder."""

    runtime = _runtime(tmp_path, monkeypatch, dual=False)
    _deliver_unread_mailbox_message(tmp_path)
    client = gateway_fixture_client(runtime)
    activated = client.put(
        "/v1/mail-notifier/offline",
        json={"interval_seconds": 60, "mode": "any_inbox"},
    )
    assert activated.status_code == 200, activated.text

    busy = {"active": True}
    monkeypatch.setattr(
        runtime, "_active_execution_state", lambda: "running" if busy["active"] else "idle"
    )
    monkeypatch.setattr(
        runtime,
        "_notifier_block_detail_locked",
        lambda *, status: (
            "busy"
            if busy["active"]
            or status.active_execution != "idle"
            or status.queue_depth > 0
            or status.request_admission != "open"
            else None
        ),
    )

    # First poll while busy records busy_skip and arms the in-memory pending wakeup.
    runtime._run_notifier_cycle(channel="offline")
    assert "offline" in runtime.m_notifier_pending_channels
    assert "offline" not in runtime.m_notifier_idle_retry_after

    past_due = (datetime.now(UTC) - timedelta(seconds=15)).isoformat()
    runtime.create_reminders(
        GatewayReminderCreateBatchV1(
            reminders=[
                GatewayReminderDefinitionV1(
                    mode="repeat",
                    title="Overdue continuation",
                    prompt="reminder prompt",
                    ranking=1,
                    deliver_at_utc=past_due,
                    interval_seconds=60,
                    paused=False,
                )
            ]
        )
    )
    reminder_runs: list[str] = []
    monkeypatch.setattr(
        runtime,
        "_submit_prompt_via_adapter",
        lambda **kw: reminder_runs.append(str(kw["prompt"])),
    )

    notifier_thread = threading.Thread(target=runtime._notifier_loop, daemon=True)
    reminder_thread = threading.Thread(target=runtime._reminder_loop, daemon=True)
    notifier_thread.start()
    reminder_thread.start()
    try:
        # Transition to idle; notifier must wake far earlier than the 60s poll interval and win.
        with runtime.m_lock:
            busy["active"] = False
            runtime._notify_idle_schedulers_locked()

        deadline = time.monotonic() + 3.0
        enqueued = False
        while time.monotonic() < deadline:
            audit = read_gateway_notifier_audit_records(runtime.m_paths.queue_path)
            if any(row.outcome == "enqueued" for row in audit):
                enqueued = True
                break
            time.sleep(0.02)
        assert enqueued
        assert "offline" not in runtime.m_notifier_pending_channels
        # Give reminder loop a brief window to confirm it stays deferred behind the queued mail.
        time.sleep(0.15)
        assert reminder_runs == []
    finally:
        runtime.m_stop_event.set()
        with runtime.m_lock:
            runtime._notify_idle_schedulers_locked()
        notifier_thread.join(timeout=2.0)
        reminder_thread.join(timeout=2.0)


def test_empty_inbox_after_busy_skip_clears_pending_and_releases_overdue_reminder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """When live re-verification finds the inbox empty on idle, waiting reminders run immediately."""

    runtime = _runtime(tmp_path, monkeypatch, dual=False)
    message_id = _deliver_unread_mailbox_message(tmp_path)
    adapter = runtime._mailbox_adapter_locked(channel="offline")
    reference = adapter.scope.encode(f"filesystem:{message_id}")
    client = gateway_fixture_client(runtime)
    assert (
        client.put(
            "/v1/mail-notifier/offline",
            json={"interval_seconds": 60, "mode": "any_inbox"},
        ).status_code
        == 200
    )

    busy = {"active": True}
    monkeypatch.setattr(
        runtime, "_active_execution_state", lambda: "running" if busy["active"] else "idle"
    )
    monkeypatch.setattr(
        runtime,
        "_notifier_block_detail_locked",
        lambda *, status: (
            "busy"
            if busy["active"] or status.active_execution != "idle" or status.queue_depth > 0
            else None
        ),
    )

    runtime._run_notifier_cycle(channel="offline")
    assert "offline" in runtime.m_notifier_pending_channels

    # Archive the message before idle transition so live verification observes empty inbox.
    archived = client.post(
        "/v1/email/offline/archive",
        json={"expected_binding_id": adapter.scope.binding_id, "message_refs": [reference]},
    )
    assert archived.status_code == 200, archived.text

    past_due = (datetime.now(UTC) - timedelta(seconds=15)).isoformat()
    runtime.create_reminders(
        GatewayReminderCreateBatchV1(
            reminders=[
                GatewayReminderDefinitionV1(
                    mode="one_off",
                    title="Fallback reminder",
                    prompt="fallback continuation",
                    ranking=1,
                    deliver_at_utc=past_due,
                    paused=False,
                )
            ]
        )
    )
    reminder_ran = threading.Event()
    reminder_prompts: list[str] = []

    def fake_submit(**kw: object) -> None:
        reminder_prompts.append(str(kw["prompt"]))
        reminder_ran.set()

    monkeypatch.setattr(runtime, "_submit_prompt_via_adapter", fake_submit)

    notifier_thread = threading.Thread(target=runtime._notifier_loop, daemon=True)
    reminder_thread = threading.Thread(target=runtime._reminder_loop, daemon=True)
    notifier_thread.start()
    reminder_thread.start()
    try:
        with runtime.m_lock:
            busy["active"] = False
            runtime._notify_idle_schedulers_locked()

        assert reminder_ran.wait(3.0)
        assert reminder_prompts == ["fallback continuation"]
        assert "offline" not in runtime.m_notifier_pending_channels
        audit = read_gateway_notifier_audit_records(runtime.m_paths.queue_path)
        outcomes = [row.outcome for row in audit]
        assert outcomes == ["busy_skip", "empty"]
    finally:
        runtime.m_stop_event.set()
        with runtime.m_lock:
            runtime._notify_idle_schedulers_locked()
        notifier_thread.join(timeout=2.0)
        reminder_thread.join(timeout=2.0)


def test_delete_notifier_binding_change_and_idle_backoff_clear_or_throttle_pending_wakeup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Disabling, rebinding, or hitting persistent busy/error clears or throttles idle wakeups."""

    runtime = _runtime(tmp_path, monkeypatch, dual=False)
    _deliver_unread_mailbox_message(tmp_path)
    client = gateway_fixture_client(runtime)
    assert (
        client.put(
            "/v1/mail-notifier/offline",
            json={"interval_seconds": 60, "mode": "any_inbox"},
        ).status_code
        == 200
    )
    monkeypatch.setattr(runtime, "_notifier_block_detail_locked", lambda **_: "still busy")

    # 1. Busy skip sets pending wakeup; delete_mail_notifier clears it immediately.
    runtime._run_notifier_cycle(channel="offline")
    assert "offline" in runtime.m_notifier_pending_channels
    with runtime.m_lock:
        assert runtime._notifier_claims_idle_priority_locked(time.monotonic()) is True
    assert client.delete("/v1/mail-notifier/offline").status_code == 200
    assert "offline" not in runtime.m_notifier_pending_channels
    with runtime.m_lock:
        assert runtime._notifier_claims_idle_priority_locked(time.monotonic()) is False

    # 2. Re-enable, hit busy_skip, then idle-woken busy_skip applies 1.0s backoff.
    assert (
        client.put(
            "/v1/mail-notifier/offline",
            json={"interval_seconds": 60, "mode": "any_inbox"},
        ).status_code
        == 200
    )
    runtime._run_notifier_cycle(channel="offline")
    assert "offline" in runtime.m_notifier_pending_channels
    runtime._run_notifier_cycle(channel="offline", triggered_by_idle=True)
    retry_after = runtime.m_notifier_idle_retry_after.get("offline")
    assert retry_after is not None and retry_after > time.monotonic()
    with runtime.m_lock:
        assert runtime._notifier_claims_idle_priority_locked(time.monotonic()) is False
        assert runtime._notifier_claims_idle_priority_locked(retry_after + 0.01) is True

    # 3. Poll error while pending also applies 1.0s backoff without spinning.
    runtime.m_notifier_idle_retry_after.pop("offline", None)
    offline_adapter = runtime._mailbox_adapter_locked(channel="offline")
    monkeypatch.setattr(
        offline_adapter,
        "list_page",
        lambda **_: (_ for _ in ()).throw(GatewayMailboxError("transient backend error")),
    )
    runtime._run_notifier_cycle(channel="offline", triggered_by_idle=True)
    error_retry_after = runtime.m_notifier_idle_retry_after.get("offline")
    assert error_retry_after is not None and error_retry_after > time.monotonic()

    # 4. Replacing the mailbox binding evicts stale pending wakeup for the retired scope.
    runtime.m_notifier_idle_retry_after.pop("offline", None)
    manifest_path = default_manifest_path(tmp_path, "cao_rest", "cao-rest-1")
    payload = load_session_manifest(manifest_path).payload
    old_offline = runtime._load_mailbox_config(channel="offline")
    mutate_session_mailbox_binding(
        manifest_path,
        channel="offline",
        expected_revision=payload["launch_plan"]["mailboxes"]["offline"]["revision"],
        binding=replace(old_offline, binding_id="replacement-binding-id"),
        agent_id=payload["agent_id"],
        session_id="cao-rest-1",
    )
    with runtime.m_lock:
        assert runtime._notifier_claims_idle_priority_locked(time.monotonic()) is False
    assert "offline" not in runtime.m_notifier_pending_channels


def test_due_scheduled_mail_poll_preempts_overdue_reminder_and_non_web_interrupt_pauses_reminders(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Due scheduled mail polls claim idle priority ahead of reminders and non-Web interrupts pause reminders."""

    runtime = _runtime(tmp_path, monkeypatch, dual=False)
    _deliver_unread_mailbox_message(tmp_path)
    client = gateway_fixture_client(runtime)
    assert (
        client.put(
            "/v1/mail-notifier/offline",
            json={"interval_seconds": 60, "mode": "any_inbox"},
        ).status_code
        == 200
    )
    monkeypatch.setattr(
        runtime,
        "_notifier_block_detail_locked",
        lambda *, status: (
            "busy"
            if status.active_execution != "idle"
            or status.queue_depth > 0
            or status.request_admission != "open"
            else None
        ),
    )

    past_due = (datetime.now(UTC) - timedelta(seconds=15)).isoformat()
    created = runtime.create_reminders(
        GatewayReminderCreateBatchV1(
            reminders=[
                GatewayReminderDefinitionV1(
                    mode="repeat",
                    title="Overdue continuation",
                    prompt="reminder prompt",
                    ranking=1,
                    deliver_at_utc=past_due,
                    interval_seconds=60,
                    paused=False,
                )
            ]
        )
    )
    reminder_id = created.reminders[0].reminder_id

    # Mark scheduled poll as immediately due (without prior busy_skip) and confirm priority.
    with runtime.m_lock:
        runtime.m_notifier_next_poll_at["offline"] = time.monotonic() - 1.0
        assert runtime._notifier_claims_idle_priority_locked(time.monotonic()) is True

    # Non-Web HTTP POST /v1/control/interrupt pauses active reminders by default before cancelling.
    observed_paused: list[bool] = []
    monkeypatch.setattr(
        runtime.m_adapter,
        "interrupt",
        lambda: observed_paused.append(runtime.m_reminders[reminder_id].paused),
    )
    resp = client.post("/v1/control/interrupt", json={})
    assert resp.status_code == 200, resp.text
    assert observed_paused == [True]
    assert runtime.get_reminder(reminder_id=reminder_id).paused is True


@pytest.mark.parametrize("discard_reason", ["config_changed", "revision_changed", "commit_failed"])
def test_discarded_due_notifier_poll_advances_next_poll_and_releases_reminder_priority(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, discard_reason: str
) -> None:
    """Discarded due polls after I/O advance `m_notifier_next_poll_at` and release reminder priority."""

    runtime = _runtime(tmp_path, monkeypatch, dual=discard_reason == "commit_failed")
    _deliver_unread_mailbox_message(tmp_path)
    client = gateway_fixture_client(runtime)
    channel = "online" if discard_reason == "commit_failed" else "offline"
    assert (
        client.put(
            f"/v1/mail-notifier/{channel}",
            json={"interval_seconds": 60, "mode": "any_inbox"},
        ).status_code
        == 200
    )

    scope_key = runtime._mail_notifier_scope_key(channel)
    with runtime.m_lock:
        runtime.m_notifier_pending_channels[channel] = scope_key
        runtime.m_notifier_next_poll_at[channel] = time.monotonic() - 1.0
        assert runtime._notifier_claims_idle_priority_locked(time.monotonic()) is True

    if discard_reason == "commit_failed":
        from tests.unit.mailbox.fake_notifier_client import install_notifier_client
        from houmao.mailbox import observation as observation_module

        install_notifier_client(monkeypatch)
        real_observe = observation_module.observe_online

        def observe_with_failed_commit(**kwargs: object) -> object:
            observed = real_observe(**kwargs)
            monkeypatch.setattr(observed.authority, "commit_observation", lambda *_, **__: False)
            return observed

        monkeypatch.setattr(observation_module, "observe_online", observe_with_failed_commit)
    else:
        adapter = runtime._mailbox_adapter_locked(channel="offline")
        real_list_page = adapter.list_page

        def mutate_during_io(**kwargs: object) -> object:
            page = real_list_page(**kwargs)
            if discard_reason == "config_changed":
                write_gateway_mail_notifier_record(
                    runtime.m_paths.queue_path,
                    scope_key=scope_key,
                    enabled=True,
                    interval_seconds=60,
                    mode="unread_only",
                )
            else:
                manifest_path = default_manifest_path(tmp_path, "cao_rest", "cao-rest-1")
                payload = load_session_manifest(manifest_path).payload
                old_offline = runtime._load_mailbox_config(channel="offline")
                mutate_session_mailbox_binding(
                    manifest_path,
                    channel="offline",
                    expected_revision=payload["launch_plan"]["mailboxes"]["offline"]["revision"],
                    binding=old_offline,
                    agent_id=payload["agent_id"],
                    session_id="cao-rest-1",
                )
            return page

        monkeypatch.setattr(adapter, "list_page", mutate_during_io)

    before = time.monotonic()
    runtime._run_notifier_cycle(channel=channel)
    with runtime.m_lock:
        next_poll = runtime.m_notifier_next_poll_at.get(channel)
        assert next_poll is not None and next_poll > before + 30.0
        assert channel not in runtime.m_notifier_pending_channels
        assert runtime._notifier_claims_idle_priority_locked(time.monotonic()) is False
