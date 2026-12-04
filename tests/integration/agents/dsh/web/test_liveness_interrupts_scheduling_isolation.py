"""End-to-end integration tests for DSH Web liveness, interrupts, scheduling, and 0o711 isolation."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
import importlib
import json
from pathlib import Path
import sqlite3
import time
from typing import Any

import pytest

from houmao.agents.mailbox_runtime_models import FilesystemMailboxResolvedConfig
from houmao.agents.realm_controller.gateway_models import (
    GatewayMailNotifierPutV1,
    GatewayReminderCreateBatchV1,
    GatewayReminderDefinitionV1,
)
from houmao.agents.realm_controller.manifest import (
    load_session_manifest,
    mutate_session_mailbox_binding,
)
from tests.fixtures.gateway_access import gateway_fixture_client
from tests.integration.agents.dsh.conftest import ControlledModelGate
from tests.integration.agents.dsh.web.controlled_model import controlled_browser_model
from tests.integration.agents.dsh.web.test_gateway_native import _runtime, _stop, _wait
from tests.unit.agents.realm_controller.test_gateway_support import _deliver_unread_mailbox_message


def _audit_outcomes(queue_path: Path) -> list[str]:
    """Return ordered mail-notifier audit outcomes from the gateway SQLite queue."""

    with sqlite3.connect(queue_path) as connection:
        return [
            str(row[0])
            for row in connection.execute(
                "SELECT outcome FROM gateway_notifier_audit ORDER BY audit_id"
            )
        ]


def _gateway_events(events_path: Path) -> list[dict[str, Any]]:
    """Load structured JSONL gateway audit events."""

    if not events_path.is_file():
        return []
    return [
        json.loads(line)
        for line in events_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def _mark_attempt_uncertain(queue_path: Path, request_id: str) -> None:
    """Transition an active managed_prompt_attempts row into uncertain state."""

    with sqlite3.connect(queue_path) as connection:
        updated = connection.execute(
            """
            UPDATE managed_prompt_attempts
            SET state = 'uncertain', settled_at_utc = NULL, evidence = 'observer_disconnected'
            WHERE request_id = ?
            """,
            (request_id,),
        ).rowcount
    assert updated == 1, f"Expected managed_prompt_attempts row for {request_id}"


def test_dsh_web_live_activity_blocked_reconciliation_interrupt_reminder_pause_and_recovery(
    tmp_path: Path,
    dsh_executable: Path,
    isolated_tmux: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify live activity, interrupt during blocked_reconciliation, reminder pause, and recovery."""

    assert isolated_tmux.is_absolute()
    with controlled_browser_model() as model:
        runtime, backend = _runtime(
            tmp_path, dsh_executable, model.endpoint, monkeypatch, isolated_tmux
        )
        runtime.start()
        try:
            client = gateway_fixture_client(runtime)
            assert runtime.m_manifest_path is not None

            # Start an active streaming turn with explicit per-prompt timeouts.
            accepted = client.post(
                "/v1/control/prompt",
                json={
                    "prompt": "BROWSER_BLOCK verify live activity and blocked interrupt",
                    "turn_timeout_seconds": 600.0,
                    "inactivity_timeout_seconds": 120.0,
                },
            )
            assert accepted.status_code == 200, accepted.text
            operation_id = accepted.json()["operation_id"]
            assert isinstance(operation_id, str) and operation_id
            assert model.active.wait(timeout=15), "Controlled streaming turn did not become active"

            # Register an overdue repeating continuation reminder while the turn is running.
            past_due = (datetime.now(UTC) - timedelta(seconds=30)).isoformat()
            created = runtime.create_reminders(
                GatewayReminderCreateBatchV1(
                    reminders=[
                        GatewayReminderDefinitionV1(
                            mode="repeat",
                            title="Overdue continuation",
                            prompt="OVERDUE_REMINDER_MUST_NOT_FIRE",
                            ranking=1,
                            deliver_at_utc=past_due,
                            interval_seconds=60,
                            paused=False,
                        )
                    ]
                )
            )
            reminder_id = created.reminders[0].reminder_id

            # Poll live state while mid-stream: bounded activity must appear on Web state and status.
            deadline = time.monotonic() + 15
            web_state_payload: dict[str, Any] = {}
            status_payload: dict[str, Any] = {}
            while time.monotonic() < deadline:
                web_resp = client.get("/v1/control/web/state")
                status_resp = client.get("/v1/status")
                assert web_resp.status_code == 200, web_resp.text
                assert status_resp.status_code == 200, status_resp.text
                web_state_payload = web_resp.json()
                status_payload = status_resp.json()
                if (
                    web_state_payload.get("activity") is not None
                    and status_payload.get("observation", {}).get("activity_phase") is not None
                ):
                    break
                time.sleep(0.05)
            else:
                pytest.fail(
                    f"Live mid-turn activity was not projected: web={web_state_payload} status={status_payload}"
                )

            activity = web_state_payload["activity"]
            assert activity["phase"] in {"starting", "thinking", "responding", "tool_running"}
            assert activity["activity_sequence"] >= 1
            assert isinstance(activity["last_activity_at_utc"], str)
            assert activity["active_tool_count"] >= 0
            obs = status_payload["observation"]
            assert obs["activity_phase"] == activity["phase"]
            assert obs["activity_sequence"] >= 1
            assert isinstance(obs["last_activity_at_utc"], str)

            # Confirm raw streamed text was never persisted to native-evidence.jsonl.
            evidence_path = Path(backend.state.evidence_path)
            if evidence_path.is_file():
                assert "Controlled active browser progress" not in evidence_path.read_text(
                    encoding="utf-8"
                )

            # Force the active attempt into uncertain (blocked_reconciliation) without ending the turn.
            _mark_attempt_uncertain(runtime.m_paths.queue_path, operation_id)
            blocked_status = client.get("/v1/status")
            assert blocked_status.status_code == 200
            assert blocked_status.json()["request_admission"] == "blocked_reconciliation"

            # Ordinary prompt admission must stay rejected while blocked_reconciliation.
            blocked_prompt = client.post(
                "/v1/control/prompt", json={"prompt": "blocked during reconciliation"}
            )
            assert blocked_prompt.status_code == 409

            # Emergency POST /v1/control/interrupt succeeds during blocked_reconciliation and
            # pauses the overdue reminder by default before cancellation settles.
            interrupt_resp = client.post("/v1/control/interrupt", json={})
            assert interrupt_resp.status_code == 200, interrupt_resp.text
            assert interrupt_resp.json()["state"] == "completed"
            assert runtime.get_reminder(reminder_id=reminder_id).paused is True

            # Release the synthetic model stream so native abort finishes cleanly.
            model.release.set()
            _wait(runtime)

            # Verify reminder_paused_by_interrupt audit event was emitted and reminder did NOT fire.
            events = _gateway_events(runtime.m_paths.events_path)
            assert any(
                event.get("kind") == "reminder_paused_by_interrupt"
                and reminder_id in event.get("paused_reminder_ids", [])
                for event in events
            )
            time.sleep(0.6)
            assert len(model.requests) == 1
            assert "OVERDUE_REMINDER_MUST_NOT_FIRE" not in json.dumps(model.requests)

            # Now prove attributable DSH Web receipt recovery reopens blocked_reconciliation:
            # remove web-result.json and mark the attempt uncertain, then query status.
            turn_dir = (
                runtime.m_manifest_path.parent
                / f"{runtime.m_manifest_path.stem}.turn-artifacts"
                / operation_id
            )
            result_path = turn_dir / "web-result.json"
            result_path.unlink(missing_ok=True)
            _mark_attempt_uncertain(runtime.m_paths.queue_path, operation_id)
            recovered_status = client.get("/v1/status")
            assert recovered_status.status_code == 200, recovered_status.text
            assert recovered_status.json()["request_admission"] == "open"
            assert result_path.is_file()
            assert json.loads(result_path.read_text(encoding="utf-8"))["outcome"] == "interrupted"
            # Recovery never replayed the prompt.
            assert len(model.requests) == 1
        finally:
            model.release.set()
            _stop(runtime, backend)


def test_dsh_web_busy_skip_mail_wakes_ahead_of_overdue_reminder_on_idle_transition(
    tmp_path: Path,
    dsh_executable: Path,
    controlled_messages_server: tuple[str, list[dict[str, Any]]],
    controlled_model_gate: ControlledModelGate,
    isolated_tmux: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Deferred busy_skip mail wakes promptly on idle and runs ahead of overdue reminders."""

    assert isolated_tmux.is_absolute()
    endpoint, requests = controlled_messages_server
    runtime, backend = _runtime(tmp_path, dsh_executable, endpoint, monkeypatch, isolated_tmux)
    address = "arb-web@agents.localhost"
    _deliver_unread_mailbox_message(
        tmp_path,
        recipient_principal_id="owner1",
        recipient_address=address,
        subject="Urgent idle wakeup mail",
    )
    with sqlite3.connect(tmp_path / "mailbox/index.sqlite") as connection:
        registration = connection.execute(
            "SELECT registration_id FROM mailbox_registrations WHERE address=? AND status='active'",
            (address,),
        ).fetchone()
    assert registration is not None
    mailbox = FilesystemMailboxResolvedConfig(
        transport="filesystem",
        principal_id="owner1",
        address=address,
        filesystem_root=tmp_path / "mailbox",
        bindings_version="arb-web-mail-revision",
        agent_id="owner1",
        binding_id=registration[0],
    )
    assert runtime.m_manifest_path is not None
    current = load_session_manifest(runtime.m_manifest_path).payload
    mutate_session_mailbox_binding(
        runtime.m_manifest_path,
        channel="offline",
        expected_revision=current["launch_plan"]["mailboxes"]["offline"]["revision"],
        binding=mailbox,
        agent_id="owner1",
        session_id="runtime1",
    )
    runtime.start()
    try:
        client = gateway_fixture_client(runtime)
        controlled_model_gate.armed = True

        # Start an active turn and hold it inside the controlled model server.
        started = client.post("/v1/control/prompt", json={"prompt": "HOLD_ACTIVE_TURN"})
        assert started.status_code == 200, started.text
        assert controlled_model_gate.entered.wait(timeout=15), "Held turn never reached model"

        # Register an overdue repeating reminder while busy.
        past_due = (datetime.now(UTC) - timedelta(seconds=30)).isoformat()
        runtime.create_reminders(
            GatewayReminderCreateBatchV1(
                reminders=[
                    GatewayReminderDefinitionV1(
                        mode="repeat",
                        title="Low priority continuation",
                        prompt="LOW_PRIORITY_CONTINUATION_REMINDER",
                        ranking=1,
                        deliver_at_utc=past_due,
                        interval_seconds=120,
                        paused=False,
                    )
                ]
            )
        )

        # Enable offline mail notifier with a 60s poll interval and trigger one busy poll now.
        runtime.put_mail_notifier(
            GatewayMailNotifierPutV1(interval_seconds=60, mode="any_inbox"),
            channel="offline",
        )
        runtime._run_notifier_cycle(channel="offline")
        assert "busy_skip" in _audit_outcomes(runtime.m_paths.queue_path)
        with runtime.m_lock:
            assert "offline" in runtime.m_notifier_pending_channels

        # Release the held turn and allow subsequent turns to complete immediately.
        controlled_model_gate.armed = False
        controlled_model_gate.release.set()

        # Both the idle-woken mail notification AND the subsequent overdue reminder should run,
        # well before the 60s poll interval, with mail strictly BEFORE the overdue reminder.
        deadline = time.monotonic() + 25
        while len(requests) < 3:
            if time.monotonic() >= deadline:
                pytest.fail(
                    f"Expected held turn + mail wake + reminder (got {len(requests)} requests, "
                    f"audit={_audit_outcomes(runtime.m_paths.queue_path)})"
                )
            time.sleep(0.05)

        runtime.delete_mail_notifier(channel="offline")
        _wait(runtime)

        first_msg = json.dumps(requests[0]["messages"])
        second_msg = json.dumps(requests[1]["messages"])
        third_msg = json.dumps(requests[2]["messages"])
        assert "HOLD_ACTIVE_TURN" in first_msg
        assert "Mail channel: offline." in second_msg
        assert "LOW_PRIORITY_CONTINUATION_REMINDER" not in second_msg
        assert "LOW_PRIORITY_CONTINUATION_REMINDER" in third_msg
        outcomes = _audit_outcomes(runtime.m_paths.queue_path)
        assert outcomes.index("busy_skip") < outcomes.index("enqueued")
    finally:
        controlled_model_gate.armed = False
        controlled_model_gate.release.set()
        _stop(runtime, backend)


def test_fixture_run_dir_preserves_0o711_across_manager_errors_and_explicit_help(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Fixture writes, manager usage errors, and --help calls preserve 0o711 on run_dir."""

    repo = Path(__file__).resolve().parents[5]
    helper = repo / "scripts/agents/test-fixtures"
    monkeypatch.syspath_prepend(str(helper))
    auth = importlib.import_module("fixturelib.auth")
    prepare = importlib.import_module("fixturelib.prepare")

    run_dir = tmp_path / "isolated-nonroot-run"
    run_dir.mkdir(mode=0o700)
    run_dir.chmod(0o711)
    env = {
        "HOUMAO_GLOBAL_REGISTRY_DIR": str(run_dir / "registry"),
        "HOUMAO_GLOBAL_RUNTIME_DIR": str(run_dir / "runtime"),
        "HOUMAO_PROJECT_OVERLAY_DIR": str(run_dir / "workdir/.houmao"),
    }

    # Private run metadata writes preserve 0o711 on run_dir and keep files 0o600.
    auth.write_json(run_dir / "run.json", {"run_dir": str(run_dir), "status": "launched"})
    auth.write_json(run_dir / "report.json", {"status": "launched"})
    assert run_dir.stat().st_mode & 0o777 == 0o711
    assert (run_dir / "run.json").stat().st_mode & 0o777 == 0o600
    assert (run_dir / "report.json").stat().st_mode & 0o777 == 0o600

    # Explicit --help succeeds cleanly without failing JSON decode or creating diagnostics.
    help_result = prepare.manager_root_call(
        ["agents", "self", "email", "list", "--help"],
        env=env,
    )
    assert help_result["command_path"] == ["houmao-mgr", "agents", "self", "email", "list"]
    assert isinstance(help_result["help"], str) and "Usage:" in help_result["help"]
    assert not (run_dir / "diagnostics").exists()
    assert run_dir.stat().st_mode & 0o777 == 0o711

    # Real manager usage error writes redacted 0o600 diagnostic inside 0o700 run_dir/diagnostics/
    # without stripping 0o711 traverse bits from run_dir.
    with pytest.raises(prepare.ManagedCommandError) as failure:
        prepare.manager_root_call(
            ["agents", "single", "--agent-id", "nonexistent-integration-agent", "state"],
            env=env,
        )
    ref = failure.value.diagnostic_reference()
    assert ref["manager_exit_code"] != 0
    diag_path = Path(str(ref["diagnostic_path"]))
    assert diag_path.parent == run_dir / "diagnostics"
    assert diag_path.parent.stat().st_mode & 0o777 == 0o700
    assert diag_path.stat().st_mode & 0o777 == 0o600
    assert run_dir.stat().st_mode & 0o777 == 0o711
