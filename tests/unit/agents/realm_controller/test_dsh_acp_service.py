"""Exercise shared native settings and stale cancellation on the DSH service adapter."""

from __future__ import annotations

from concurrent.futures import Future
import json
from pathlib import Path
import time
from typing import Any
from unittest.mock import Mock

import pytest

from houmao.agents.model_selection import ModelConfig
from houmao.agents.realm_controller.backends.dsh_acp_connection import DshAcpProtocolError
from houmao.agents.realm_controller.backends.dsh_acp_service import DshAcpServiceProvider
from houmao.agents.realm_controller.backends import dsh_acp_service
from houmao.agents.realm_controller.backends.service_runtime import (
    ServiceOperationContext,
    ServiceOwnerConfig,
    ServicePromptResult,
)


def _model_options(current: str) -> list[dict[str, Any]]:
    """Advertise the same opaque IDs and provider grouping as native DSH ACP."""

    return [
        {
            "id": "model",
            "type": "select",
            "currentValue": json.dumps(["route", current]),
            "options": [
                {
                    "group": "route",
                    "options": [
                        {"value": json.dumps(["route", value])}
                        for value in ("default", "alternate")
                    ],
                }
            ],
        }
    ]


@pytest.fixture
def provider(tmp_path: Path) -> DshAcpServiceProvider:
    """Construct a service ready for deterministic protocol sequences."""

    selected = DshAcpServiceProvider(
        ServiceOwnerConfig(
            backend="dsh_acp",
            executable="unused",
            arguments=[],
            working_directory=tmp_path,
            home_path=tmp_path,
            environment={},
            metadata={},
            root=tmp_path,
            manifest_path=tmp_path / "manifest.json",
            agent_id="agent",
            runtime_session_id="runtime",
            generation_id="generation",
            service_incarnation="incarnation",
        )
    )
    selected.m_connection = Mock(healthy=True)
    selected.m_session_id = "native"
    selected.m_route = "route"
    selected.m_options = _model_options("default")
    return selected


@pytest.mark.parametrize("failure", [None, "set", "restore", "unresolved_set"])
def test_service_restores_session_settings_before_releasing_slot(
    provider: DshAcpServiceProvider,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    failure: str | None,
) -> None:
    """Original settings survive a rejected set or a correlated cancelled prompt."""

    settings_calls: list[str] = []

    def request(method: str, parameters: dict[str, Any]) -> Future[dict[str, Any]]:
        """Simulate a native set that can fail after reaching the provider."""

        assert method == "session/set_config_option"
        assert parameters["sessionId"] == "native"
        value = json.loads(parameters["value"])[1]
        settings_calls.append(value)
        future: Future[dict[str, Any]] = Future()
        if failure == "unresolved_set" and value == "alternate":
            return future
        if (failure, value) in {("set", "alternate"), ("restore", "default")}:
            future.set_exception(DshAcpProtocolError("native setting reply was lost"))
        else:
            future.set_result({"configOptions": _model_options(value)})
        return future

    assert provider.m_connection is not None
    provider.m_connection.request.side_effect = request
    monkeypatch.setattr(dsh_acp_service, "_SETUP_TIMEOUT", 0.01)

    def cancelled(
        _prompt: str, _operation: ServiceOperationContext, *, already_authorized: bool
    ) -> ServicePromptResult:
        """Report real cancellation semantics while the temporary setting owns the slot."""

        assert provider.m_active_request == "first"
        assert provider.m_options == _model_options("alternate")
        assert already_authorized
        return ServicePromptResult(outcome="interrupted", native_turn_id="1")

    monkeypatch.setattr(provider, "_run_prompt", cancelled)
    operation = ServiceOperationContext("first", tmp_path / "first", Mock(), Mock(), Mock())
    result = provider.prompt(
        "controlled", execution_model=ModelConfig(name="alternate"), operation=operation
    )
    assert (
        result.outcome
        == {
            None: "interrupted",
            "set": "failed",
            "restore": "uncertain",
            "unresolved_set": "uncertain",
        }[failure]
    )
    assert settings_calls == (
        ["alternate"] if failure == "unresolved_set" else ["alternate", "default"]
    )
    assert provider.connection_ready is (failure not in {"restore", "unresolved_set"})
    if provider.connection_ready:
        assert provider.m_options == _model_options("default")
    assert provider.m_active_request is None


def test_service_cancel_never_reaches_the_next_prompt(provider: DshAcpServiceProvider) -> None:
    """A stale or settled request cannot issue a native session-scoped cancellation."""

    old: Future[dict[str, Any]] = Future()
    new: Future[dict[str, Any]] = Future()
    provider.m_active_request = "old"
    provider.m_pending = old
    old.set_result({"stopReason": "end_turn"})
    assert not provider.cancel("old")
    provider.m_active_request = "new"
    provider.m_pending = new
    assert not provider.cancel("old")
    assert provider.cancel("new")
    assert provider.cancel("new")
    assert provider.m_connection is not None
    provider.m_connection.notify.assert_called_once_with("session/cancel", {"sessionId": "native"})


def test_native_arm_rechecks_revocation_and_incarnation_at_followup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The owned protocol write alone cannot admit an expired or retired native arm."""

    manifest = tmp_path / "manifest.json"
    backend = {"service_incarnation": "incarnation", "native_session_id": "native"}
    payload = {
        "backend": "dsh_acp",
        "registry_generation_id": "generation",
        "backend_state": backend,
    }
    manifest.write_text(json.dumps(payload))
    arm = tmp_path / "arm.json"
    proof = {
        "version": 1,
        "generation": "generation",
        "service_incarnation": "incarnation",
        "request_id": "request",
        "native_session_id": "native",
        "process_id": 123,
        "process_birth_token": "native-birth",
        "owner_pid": 101,
        "owner_birth_token": "owner-birth",
        "expires_at": time.time() + 15,
    }
    arm.write_text(json.dumps(proof))
    guard = tmp_path / "manifest.turn-artifacts/request/.dispatch-permission.json"
    guard.parent.mkdir(parents=True)
    permission = {
        "active": True,
        "expires_at": time.time() + 15,
        "origin_pid": 111,
        "origin_birth_token": "caller-birth",
        "registry_generation_id": "generation",
        "manifest_path": str(manifest),
        "attempt_id": "request",
    }
    guard.write_text(json.dumps(permission))
    monkeypatch.setattr(
        dsh_acp_service,
        "_dispatch_origin_birth_token",
        {101: "owner-birth", 123: "native-birth"}.get,
    )
    monkeypatch.setattr(dsh_acp_service.OwnerPromptClaim, "active", lambda _: True)
    monkeypatch.setattr(
        dsh_acp_service,
        "headless_dispatch_permission_allowed",
        lambda path: json.loads(path.read_text())["active"],
    )
    args = [str(arm), str(manifest), "generation", "incarnation", "request", "native", "123"]
    assert dsh_acp_service._verify_native_arm(args)
    guard.write_text(json.dumps({**permission, "active": False}))
    assert not dsh_acp_service._verify_native_arm(args)
    guard.write_text(json.dumps(permission))
    backend["service_incarnation"] = "replacement"
    manifest.write_text(json.dumps(payload))
    assert not dsh_acp_service._verify_native_arm(args)


def test_dsh_service_streams_live_notifications_and_honors_cancel_first_timeouts(
    provider: DshAcpServiceProvider,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Emit live mid-turn activity and cancel cleanly on configured timeouts before uncertainty."""

    import threading
    from houmao.agents.realm_controller.managed_control import ServiceTurnActivityV1
    from houmao.agents.realm_controller.models import SessionEvent

    assert provider.m_connection is not None
    provider.m_connection.process = Mock(pid=4321)
    provider.m_connection.process_birth_token = "child-birth"
    monkeypatch.setattr(provider, "_start_usage", lambda _op: None)
    monkeypatch.setattr(provider, "_handoff", lambda _op: True)
    monkeypatch.setattr(
        provider,
        "_flushed_events",
        lambda _op, *, expected_reason: (
            [SessionEvent(kind="assistant", message=f"settled-{expected_reason}", turn_index=1)],
            "1",
        ),
    )

    observed: list[ServiceTurnActivityV1] = []
    turn_dir = tmp_path / "manifest.turn-artifacts" / "req-live"
    pending_live: Future[dict[str, Any]] = Future()

    def _start_live(method: str, params: dict[str, Any]) -> Future[dict[str, Any]]:
        assert method == "session/prompt"
        assert params["sessionId"] == "native"

        def _emit_frames() -> None:
            provider._on_notification(
                {
                    "method": "session/update",
                    "params": {
                        "sessionId": "native",
                        "update": {
                            "sessionUpdate": "agent_thought_chunk",
                            "content": {"type": "text", "text": "thinking"},
                        },
                    },
                },
                64,
            )
            provider._on_notification(
                {
                    "method": "session/update",
                    "params": {
                        "sessionId": "native",
                        "update": {
                            "sessionUpdate": "tool_call",
                            "toolCallId": "tool-1",
                            "status": "in_progress",
                        },
                    },
                },
                64,
            )
            # Silent tool execution longer than inactivity_timeout_seconds must not cancel.
            time.sleep(0.18)
            provider._on_notification(
                {
                    "method": "session/update",
                    "params": {
                        "sessionId": "native",
                        "update": {
                            "sessionUpdate": "tool_call_update",
                            "toolCallId": "tool-1",
                            "status": "completed",
                        },
                    },
                },
                64,
            )
            provider._on_notification(
                {
                    "method": "session/update",
                    "params": {
                        "sessionId": "native",
                        "update": {"sessionUpdate": "usage_update"},
                    },
                },
                32,
            )
            pending_live.set_result({"stopReason": "end_turn"})

        threading.Thread(target=_emit_frames, daemon=True).start()
        return pending_live

    provider.m_connection.request.side_effect = _start_live
    op_live = ServiceOperationContext(
        request_id="req-live",
        turn_dir=turn_dir,
        authorize_native_write=Mock(),
        record_handoff=Mock(),
        publish_event=Mock(),
        report_activity=observed.append,
        inactivity_timeout_seconds=0.08,
    )
    live_result = provider.prompt("analyze", execution_model=None, operation=op_live)
    assert live_result.outcome == "completed"
    phases = [snap.phase for snap in observed]
    assert "thinking" in phases
    assert "tool_running" in phases
    assert max(snap.active_tool_count for snap in observed) == 1
    assert observed[-1].active_tool_count == 0

    # Configured wall-clock timeout sends session/cancel and settles as interrupted.
    pending_timeout: Future[dict[str, Any]] = Future()
    cancel_calls: list[tuple[str, dict[str, Any]]] = []

    def _notify(method: str, params: dict[str, Any]) -> None:
        cancel_calls.append((method, params))
        if method == "session/cancel":
            pending_timeout.set_result({"stopReason": "cancelled"})

    provider.m_connection.notify.side_effect = _notify
    provider.m_connection.request.side_effect = lambda _m, _p: pending_timeout
    op_timeout = ServiceOperationContext(
        request_id="req-timeout",
        turn_dir=tmp_path / "manifest.turn-artifacts" / "req-timeout",
        authorize_native_write=Mock(),
        record_handoff=Mock(),
        publish_event=Mock(),
        turn_timeout_seconds=0.08,
    )
    timeout_result = provider.prompt("slow", execution_model=None, operation=op_timeout)
    assert timeout_result.outcome == "interrupted"
    assert cancel_calls == [("session/cancel", {"sessionId": "native"})]
    assert any(
        event.payload and event.payload.get("timeout_reason") == "turn_timeout"
        for event in timeout_result.events
    )
    assert provider.connection_ready is True

    # Peer ignoring cancel degrades to uncertain after _CANCEL_TIMEOUT.
    monkeypatch.setattr(dsh_acp_service, "_CANCEL_TIMEOUT", 0.1)
    pending_stuck: Future[dict[str, Any]] = Future()
    provider.m_connection.notify.side_effect = lambda _m, _p: None
    provider.m_connection.request.side_effect = lambda _m, _p: pending_stuck
    op_stuck = ServiceOperationContext(
        request_id="req-stuck",
        turn_dir=tmp_path / "manifest.turn-artifacts" / "req-stuck",
        authorize_native_write=Mock(),
        record_handoff=Mock(),
        publish_event=Mock(),
        turn_timeout_seconds=0.06,
    )
    stuck_result = provider.prompt("stuck", execution_model=None, operation=op_stuck)
    assert stuck_result.outcome == "uncertain"
    assert provider.connection_ready is False
