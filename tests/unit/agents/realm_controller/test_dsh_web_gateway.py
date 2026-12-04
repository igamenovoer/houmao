"""Hermetic native Web gateway admission and terminal capability boundaries."""

from __future__ import annotations

from pathlib import Path
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
import json
import sqlite3
import subprocess
from types import SimpleNamespace
import threading
import time
from unittest.mock import Mock

from fastapi import HTTPException
import pytest

from houmao.agents.realm_controller.errors import BackendExecutionError, GatewayError
from houmao.agents.realm_controller.backends.dsh_web_client import DshWebError
from houmao.ag_ui.mapper import AgUiEventMapper
from houmao.ag_ui.runtime import ag_ui_target_transport_family_for_backend
from houmao.agents.realm_controller.gateway_models import (
    GatewayAttachBackendMetadataHeadlessV1,
    GatewayAttachBackendMetadataServiceV1,
    GatewayAttachContractV1,
    GatewayControlInputRequestV1,
    GatewayInterruptControlRequestV1,
    GatewayPromptControlRequestV1,
    GatewayReminderCreateBatchV1,
    GatewayReminderDefinitionV1,
    GatewayReminderPutV1,
    GatewayRequestCreateV1,
    GatewayWebActiveTurnV1,
    GatewayStatusV1,
    GatewayTuiTrackingTimingConfigV1,
    GatewayTuiTrackingTimingOverridesV1,
)
from houmao.agents.realm_controller import runtime as runtime_module
from houmao.agents.realm_controller.gateway_service import (
    GatewayServiceRuntime,
    _GatewayTargetState,
    _LocalHeadlessGatewayAdapter,
    _ManagedServiceGatewayAdapter,
    _NativeWebGatewayAdapter,
)
from houmao.agents.realm_controller.managed_control import (
    ManagedControlCapabilitiesV1,
    ServiceTurnActivityV1,
)
from houmao.agents.realm_controller.native_surface import WebNativeSurfaceV1
from houmao.agents.realm_controller.web_observation import WebObservation
from houmao.agents.realm_controller.models import SessionEvent
from houmao.agents.realm_controller.gateway_storage import (
    _ensure_queue_database,
    queue_depth_from_sqlite,
)
from houmao.mailbox.notifier_admission import ReminderOrigin
from houmao.gateway.plugins import PluginDispatchError, PluginEvent
from tests.unit.agents.realm_controller.test_dsh_web_observation import _metadata, _page, _state


@pytest.mark.parametrize("execution_mode", ["detached_process", "tmux_auxiliary_window"])
@pytest.mark.parametrize(
    ("backend", "timing_flags"),
    [
        ("dsh_web", False),
        ("kimi_web", False),
        ("hermes_tui", False),
        ("dsh_acp", True),
        ("hermes_service", True),
        ("hermes_headless", True),
        ("local_interactive", True),
    ],
)
def test_gateway_launch_modes_forward_timings_for_the_selected_backend(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    execution_mode: str,
    backend: str,
    timing_flags: bool,
) -> None:
    """Pass resolved timings only when the selected gateway process accepts them."""

    captured: list[object] = []
    controller = SimpleNamespace(
        launch_plan=SimpleNamespace(backend=backend, working_directory=tmp_path),
        _require_tmux_session_name=lambda: "owned-supervisor",
    )
    paths = SimpleNamespace(gateway_root=tmp_path, log_path=tmp_path / "gateway.log")

    def capture_process(argv: object, **_kwargs: object) -> None:
        """Inspect the child command without spawning a process or touching tmux."""

        captured.append(argv)
        raise OSError("controlled stop before process launch")

    if execution_mode == "detached_process":
        monkeypatch.setattr(runtime_module.subprocess, "Popen", capture_process)
        with pytest.raises(OSError, match="controlled stop"):
            runtime_module._start_gateway_process(
                controller=controller,
                paths=paths,
                host="127.0.0.1",
                port=0,
                execution_mode=execution_mode,
                tui_tracking_timings=GatewayTuiTrackingTimingConfigV1(),
            )
    else:

        def capture_tmux(argv: list[str]) -> subprocess.CompletedProcess[str]:
            """Capture the isolated supervisor command without invoking tmux."""

            captured.append(argv[-1])
            return subprocess.CompletedProcess(argv, 0, stdout="@2\t2\t%4\n", stderr="")

        monkeypatch.setattr(runtime_module, "run_tmux_shared", capture_tmux)
        monkeypatch.setattr(
            runtime_module.TmuxServer,
            "observe_session",
            lambda _server, name: (
                runtime_module.TmuxPaneRecord("%0", name, "@0", "0", "agent", "0", True),
            ),
        )
        runtime_module._launch_same_session_gateway_window(
            controller=controller,
            session_name="owned-supervisor",
            paths=paths,
            host="127.0.0.1",
            port=0,
            tui_tracking_timings=GatewayTuiTrackingTimingConfigV1(),
        )
    assert len(captured) == 1
    assert ("--tui-watch-poll-interval-seconds" in str(captured[0])) == timing_flags


@pytest.mark.parametrize("explicit_timings", [False, True])
@pytest.mark.parametrize(
    ("backend", "tool", "adapter"),
    [
        ("dsh_web", "dsh", _NativeWebGatewayAdapter),
        ("dsh_acp", "dsh", _ManagedServiceGatewayAdapter),
        ("hermes_service", "hermes", _ManagedServiceGatewayAdapter),
        ("hermes_headless", "hermes", _LocalHeadlessGatewayAdapter),
        ("local_interactive", "codex", _LocalHeadlessGatewayAdapter),
    ],
)
def test_gateway_process_loads_backend_and_accepted_timings(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    backend: str,
    tool: str,
    adapter: type,
    explicit_timings: bool,
) -> None:
    """Use the actual attach schema, adapter, and process startup timing policy."""

    native_surface = None
    if adapter is _NativeWebGatewayAdapter:
        metadata = _metadata()
        native_surface = WebNativeSurfaceV1(
            origin=metadata.origin, native_session_id=metadata.identity.native_session_id
        )
    elif adapter is _ManagedServiceGatewayAdapter:
        metadata = GatewayAttachBackendMetadataServiceV1(tool=tool)
    else:
        metadata = GatewayAttachBackendMetadataHeadlessV1(tool=tool)
    contract = GatewayAttachContractV1(
        attach_identity="agent",
        backend=backend,
        tmux_session_name="agent",
        working_directory=str(tmp_path),
        manifest_path=str(tmp_path / "manifest.json"),
        backend_metadata=metadata,
        native_surface=native_surface,
    )
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.resolve_internal_gateway_attach_contract",
        lambda _: contract,
    )
    timings = (
        GatewayTuiTrackingTimingOverridesV1(watch_poll_interval_seconds=0.25)
        if explicit_timings
        else None
    )

    def build() -> GatewayServiceRuntime:
        """Start gateway initialization from the selected attach contract."""

        return GatewayServiceRuntime.from_gateway_root(
            gateway_root=tmp_path, host="127.0.0.1", port=12345, tui_tracking_timings=timings
        )

    if backend == "dsh_web" and explicit_timings:
        with pytest.raises(GatewayError, match="TUI tracking timings are unsupported for Web"):
            build()
    else:
        gateway = build()
        assert isinstance(gateway.m_adapter, adapter)
        assert gateway.m_tui_tracking_timings.watch_poll_interval_seconds == (
            0.25 if explicit_timings else 0.5
        )


def _runtime(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[GatewayServiceRuntime, _NativeWebGatewayAdapter, Mock]:
    """Create a semantic gateway with controlled native authority and no tmux access."""

    native = WebObservation(metadata=_metadata(), state=_state, history=lambda **_: _page(1))
    state = native.refresh()
    adapter = object.__new__(_NativeWebGatewayAdapter)
    adapter.m_attach_contract = SimpleNamespace(backend="dsh_web", native_surface=None)
    adapter.m_attempts = {}
    monkeypatch.setattr(
        adapter,
        "capture_plugin_execution_identity",
        lambda: ("generation", "host", "body", "native"),
    )
    cancelled = Mock()
    monkeypatch.setattr(adapter, "cancel_plugin_event", cancelled)
    runtime = object.__new__(GatewayServiceRuntime)
    runtime.m_adapter = adapter
    runtime.m_attach_contract = adapter.m_attach_contract
    runtime.m_lock = threading.Lock()
    runtime.m_reminder_condition = threading.Condition(runtime.m_lock)
    runtime.m_notifier_condition = threading.Condition(runtime.m_lock)
    runtime.m_notifier_pending_channels = {}
    runtime.m_notifier_cycle_active = False
    runtime.m_notifier_next_poll_at = {}
    runtime.m_notifier_idle_retry_after = {}
    runtime.m_reminders = {}
    runtime.m_active_reminder_id = None
    runtime.m_log_lock = threading.Lock()
    runtime.m_rate_limited_logs = {}
    runtime.m_diagnostic_logger = SimpleNamespace(emit=lambda **_: None)
    runtime.m_stop_event = threading.Event()
    runtime.m_worker_thread = threading.current_thread()
    runtime.m_host = "127.0.0.1"
    runtime.m_plugin_host = None
    runtime.m_plugin_dispatch_pending = False
    runtime.m_current_epoch = 1
    runtime.m_direct_prompt_thread = None
    runtime.m_direct_prompt_turn_id = None
    runtime.m_headless_next_prompt_override = None
    runtime.m_tui_tracking = None
    runtime.m_usage_manifest_path = tmp_path / "manifest.json"
    runtime.m_paths = SimpleNamespace(
        events_path=tmp_path / "events.jsonl",
        queue_path=tmp_path / "queue.sqlite",
        logs_dir=tmp_path / "logs",
        log_path=tmp_path / "logs" / "gateway.log",
    )
    _ensure_queue_database(runtime.m_paths.queue_path)
    status = GatewayStatusV1(
        attach_identity="runtime",
        backend="dsh_acp",
        tmux_session_name="supervisor",
        gateway_health="healthy",
        managed_agent_connectivity="connected",
        managed_agent_recovery="idle",
        request_admission="open",
        terminal_surface_eligibility="unknown",
        active_execution="idle",
        queue_depth=0,
        gateway_host="127.0.0.1",
        gateway_port=43123,
        managed_agent_instance_epoch=1,
        web=state,
        native_surface_kind="web",
        native_surface_eligibility="ready",
    )
    monkeypatch.setattr(runtime, "_refresh_status_snapshot", lambda **_: status)
    monkeypatch.setattr(runtime, "_active_execution_state", lambda: "idle")
    monkeypatch.setattr(runtime, "_next_direct_headless_turn_id_locked", lambda: "operation-one")
    return runtime, adapter, cancelled


def _event() -> PluginEvent:
    """Build a routine owner-bound service notification."""

    return PluginEvent(source_event_id="event-one", text="controlled notification")


def test_web_plugin_event_confirms_native_ready_only_handoff_without_terminal_tracking(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An ordinary notification confirms native insertion without creating a replay queue."""

    runtime, adapter, cancelled = _runtime(tmp_path, monkeypatch)
    dispatched = Mock()

    def submit(**kwargs: object) -> None:
        """Confirm only after checking the actual native insertion boundary."""

        dispatched(**kwargs)
        control = kwargs["control"]
        control.require_allowed()
        control.confirm_handoff()

    monkeypatch.setattr(adapter, "submit_plugin_event", submit)
    result = runtime.dispatch_plugin_event(
        _event(), instance_id="owner", binding_id="bound", timeout_seconds=1, is_active=lambda: True
    )
    assert result.source_event_id == "event-one"
    assert dispatched.call_count == 1
    assert dispatched.call_args.kwargs["session_selection"] is None
    assert not cancelled.called
    assert not runtime.m_plugin_dispatch_pending


@pytest.mark.parametrize("posture", ["active", "inbox", "approval", "unknown"])
def test_web_ordinary_event_refuses_closed_native_admission_before_any_dispatch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, posture: str
) -> None:
    """Browser work, pending input, questions, and unknown authority never enter a gateway queue."""

    runtime, adapter, cancelled = _runtime(tmp_path, monkeypatch)
    status = runtime._refresh_status_snapshot(active_execution="idle")
    payload = _state()
    payload["admission"] = {
        "ready_only": False,
        "if_no_pending": False,
        "always": True,
        "reason": posture,
    }
    if posture == "active":
        payload["active_turn"] = {"turn": 5, "start_sequence": 19}
    elif posture == "inbox":
        payload["pending_inbox"] = [
            {
                "message_id": "human",
                "placement": "next_turn",
                "operation_id": None,
                "operator": None,
            }
        ]
    elif posture == "approval":
        payload["interaction_waits"] = ["approval"]
    else:
        payload["available"] = False
    observed = WebObservation(
        metadata=_metadata(), state=lambda: payload, history=lambda **_: _page(1)
    ).refresh()
    status.web = observed
    if posture == "unknown":
        status.managed_agent_connectivity = "unavailable"
    dispatch = Mock()
    monkeypatch.setattr(adapter, "submit_plugin_event", dispatch)
    with pytest.raises(PluginDispatchError):
        runtime.dispatch_plugin_event(
            _event(),
            instance_id="owner",
            binding_id="bound",
            timeout_seconds=1,
            is_active=lambda: True,
        )
    dispatch.assert_not_called()
    cancelled.assert_not_called()
    assert runtime.m_direct_prompt_thread is None
    with pytest.raises(HTTPException) as rejected:
        runtime.create_request(
            GatewayRequestCreateV1(kind="submit_prompt", payload={"prompt": "ordinary request"})
        )
    assert rejected.value.status_code == (503 if posture == "unknown" else 409)


@pytest.mark.parametrize("failure", ["human_won", "replacement", "expiry"])
def test_web_ordinary_event_native_refusal_or_execution_loss_never_replays(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failure: str
) -> None:
    """A readiness race, replacement, or lost lifetime produces immediate refusal."""

    runtime, adapter, cancelled = _runtime(tmp_path, monkeypatch)
    inserted: list[str] = []
    identities = [("generation", "host", "body", "native")]
    monkeypatch.setattr(adapter, "capture_plugin_execution_identity", lambda: identities[-1])

    def submit(**kwargs: object) -> None:
        """Fail at the guarded native boundary before any inbox insertion."""

        if failure == "replacement":
            identities.append(("generation", "newhost", "newbody", "native"))
        elif failure == "expiry":
            kwargs["control"].cancel()
        kwargs["control"].require_allowed()
        raise BackendExecutionError("Native human work won the true-idle claim")

    dispatch = Mock(side_effect=submit)
    monkeypatch.setattr(adapter, "submit_plugin_event", dispatch)
    with pytest.raises(PluginDispatchError):
        runtime.dispatch_plugin_event(
            _event(),
            instance_id="owner",
            binding_id="bound",
            timeout_seconds=0.2,
            is_active=lambda: True,
        )
    assert inserted == []
    assert dispatch.call_count == 1
    assert cancelled.call_count == 1
    worker = runtime.m_direct_prompt_thread
    if worker is not None:
        worker.join(timeout=1)
    assert runtime.m_direct_prompt_turn_id is None


@pytest.mark.parametrize("policy", ["ready_only", "if_no_pending", "always"])
def test_web_explicit_operator_policy_is_forwarded_only_when_requested(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, policy: str
) -> None:
    """Direct operator requests preserve the native policy instead of upgrading ordinary events."""

    runtime, adapter, _ = _runtime(tmp_path, monkeypatch)
    dispatched = Mock()

    def submit(**kwargs: object) -> None:
        """Acknowledge insertion separately from any later native terminal turn."""

        dispatched(**kwargs)
        kwargs["control"].confirm_handoff()

    monkeypatch.setattr(adapter, "submit_scoped_web_prompt", submit)
    result = runtime.control_prompt(
        GatewayPromptControlRequestV1(prompt="operator", admission_policy=policy)
    )
    assert result.operation_id == "operation-one"
    assert result.admission_policy == policy
    assert dispatched.call_args.kwargs["operator"] is True
    assert dispatched.call_args.kwargs["admission_policy"] == policy


def test_web_gateway_reports_a_redacted_native_control_refusal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Expose only the sanitized native diagnostic alongside the gateway refusal code."""

    runtime, adapter, cancelled = _runtime(tmp_path, monkeypatch)
    submit = Mock(
        side_effect=DshWebError("not_ready", "Human turn active. Bearer private-provider-key")
    )
    monkeypatch.setattr(adapter, "submit_scoped_web_prompt", submit)
    with pytest.raises(HTTPException) as failed:
        runtime.control_prompt(GatewayPromptControlRequestV1(prompt="operator"))
    assert failed.value.status_code == 409
    assert failed.value.detail["error_code"] == "dispatch_failed"
    detail = failed.value.detail["detail"]
    assert "not_ready: Human turn active" in detail
    assert "[REDACTED]" in detail and "private-provider-key" not in detail
    submit.assert_called_once()
    cancelled.assert_called_once()


def test_web_new_session_is_explicit_ready_only_and_uses_guarded_backend_reset(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An explicit new request forwards reset intent under the unchanged owned host."""

    runtime, adapter, _ = _runtime(tmp_path, monkeypatch)
    identities = [("generation", "host", "body", "native")]
    monkeypatch.setattr(adapter, "capture_plugin_execution_identity", lambda: identities[-1])
    dispatched = Mock()

    def submit(**kwargs: object) -> None:
        """Simulate the exact new binding returned by guarded native reset."""

        dispatched(**kwargs)
        identities.append(("generation", "host", "new-body", "new-native"))
        kwargs["control"].confirm_handoff()

    monkeypatch.setattr(adapter, "submit_scoped_web_prompt", submit)
    result = runtime.control_prompt(
        GatewayPromptControlRequestV1(
            prompt="new conversation",
            chat_session={"mode": "new"},
        )
    )
    assert result.sent
    assert dispatched.call_args.kwargs["session_selection"].mode == "new"
    assert dispatched.call_args.kwargs["operator"] is True
    with pytest.raises(HTTPException) as caught:
        runtime.control_prompt(
            GatewayPromptControlRequestV1(
                prompt="must refuse",
                admission_policy="always",
                chat_session={"mode": "new"},
            )
        )
    assert caught.value.status_code == 422
    assert dispatched.call_count == 1


@pytest.mark.parametrize("route", ["keys", "state", "history", "note"])
def test_web_terminal_routes_explicitly_report_supported_native_inspection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, route: str
) -> None:
    """Unsupported terminal operations never touch a supervisor pane."""

    runtime, _, _ = _runtime(tmp_path, monkeypatch)
    with pytest.raises(HTTPException) as caught:
        if route == "keys":
            runtime.send_control_input(GatewayControlInputRequestV1(sequence="<[C-c]>"))
        elif route == "state":
            runtime.get_tui_state()
        elif route == "history":
            runtime.get_tui_history(limit=10)
        else:
            runtime.note_tui_prompt_submission(prompt="forbidden")
    assert caught.value.status_code == 501
    assert caught.value.detail["error_code"] == "unsupported_capability"
    assert caught.value.detail["supported_state_route"] == "/v1/control/web/state"


def test_web_ag_ui_activity_preserves_shared_native_state_without_output_ownership_claim() -> None:
    """Common consumers receive a Web activity snapshot instead of terminal text."""

    state = WebObservation(
        metadata=_metadata(), state=_state, history=lambda **_: _page(1)
    ).refresh()
    mapper = AgUiEventMapper(thread_id="thread", run_id="run", parent_run_id=None)
    events = mapper.map_web_observation(state, sequence_index=0)
    assert ag_ui_target_transport_family_for_backend("dsh_web") == "web"
    assert len(events) == 1
    event = events[0].model_dump(mode="json")
    assert event["activity_type"] == "houmao.web.state"
    assert '"source": "houmao.web"' in event["content"]
    assert '"native_session_id": "native"' in event["content"]
    assert "editing_input" not in event["content"]


def test_web_public_request_returns_after_native_admission_and_stores_only_operation_metadata(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Accepted Web requests observe admitted execution instead of entering a replay queue."""

    runtime, adapter, _ = _runtime(tmp_path, monkeypatch)
    finish = threading.Event()
    workers = []
    dispatched = Mock()

    def submit(**kwargs: object) -> None:
        """Keep real completion pending after the native handoff acknowledgement."""

        workers.append(threading.current_thread())
        dispatched(**kwargs)
        kwargs["control"].confirm_handoff()
        assert finish.wait(2)

    monkeypatch.setattr(adapter, "submit_scoped_web_prompt", submit)
    try:
        accepted = runtime.create_request(
            GatewayRequestCreateV1(
                kind="submit_prompt", payload={"prompt": "private executable input"}
            )
        )
        assert accepted.queue_depth == 0
        with sqlite3.connect(runtime.m_paths.queue_path) as connection:
            row = connection.execute(
                "SELECT state,payload_json FROM gateway_requests WHERE request_id=?",
                (accepted.request_id,),
            ).fetchone()
        assert row[0] == "observing"
        assert "private executable input" not in row[1] and "prompt" not in row[1]
        assert queue_depth_from_sqlite(runtime.m_paths.queue_path) == 0
        assert dispatched.call_args.kwargs["operator"] is False
        assert dispatched.call_args.kwargs["admission_policy"] == "ready_only"
        runtime._mark_running_requests_failed()
    finally:
        finish.set()
        for worker in workers:
            worker.join(timeout=2)
    with sqlite3.connect(runtime.m_paths.queue_path) as connection:
        assert connection.execute("SELECT state FROM gateway_requests").fetchone()[0] == "uncertain"
    assert dispatched.call_count == 1


@pytest.mark.parametrize(
    "entrypoint", ["direct", "request", "plugin", "projected", "projected_mismatch"]
)
def test_kimi_web_reports_a_native_queue_race_without_replaying(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, entrypoint: str
) -> None:
    """One stock native queue acknowledgement remains visible to the caller."""

    runtime, adapter, _ = _runtime(tmp_path, monkeypatch)
    metadata = _metadata().model_copy(update={"tool": "kimi"})
    adapter.m_attach_contract.backend = "kimi_web"
    adapter.m_attach_contract.backend_metadata = metadata
    finish = threading.Event()
    calls: list[str] = []
    workers: list[threading.Thread] = []
    claim = Mock(generation_id="generation", mode="web")

    def reserve(*, request_id: str, **_kwargs: object) -> object:
        """Record this operation as the only existing managed owner attempt."""

        claim.turn_dir = tmp_path / "manifest.turn-artifacts" / request_id
        return claim

    def submit(*, turn_id: str, control: object, **_kwargs: object) -> None:
        """Acknowledge Kimi accepting the competing input as queued."""

        workers.append(threading.current_thread())
        calls.append(turn_id)
        claim.turn_dir.mkdir(parents=True)
        (claim.turn_dir / "web-receipt.json").write_text(
            json.dumps(
                {
                    "operation_id": turn_id,
                    "identity": metadata.identity.model_dump(mode="json"),
                    "status": "queued",
                    "message_id": "msg_native-queue",
                }
            )
        )
        control.confirm_durable_handoff()
        if entrypoint in {"projected", "projected_mismatch"}:
            (claim.turn_dir / "web-handoff.json").write_text(
                json.dumps(
                    {
                        "operation_id": turn_id,
                        "identity": metadata.identity.model_dump(mode="json"),
                        "message_id": (
                            "msg_native-queue" if entrypoint == "projected" else "another-prompt"
                        ),
                    }
                )
            )
        assert finish.wait(2)

    monkeypatch.setattr(runtime, "_reserve_prompt", reserve)
    monkeypatch.setattr(adapter, "submit_scoped_web_prompt", submit)
    try:
        if entrypoint == "direct":
            result = runtime.control_prompt(GatewayPromptControlRequestV1(prompt="ordinary"))
            assert result.outcome == "queued" and result.sent is False
        elif entrypoint == "request":
            request = GatewayRequestCreateV1(
                kind="submit_prompt", payload={"prompt": "ordinary", "turn_id": "run-queue"}
            )
            result = runtime.create_request(request)
            assert result.native_admission == "queued"
            assert result.request_id == "run-queue" and result.queue_depth == 0
        elif entrypoint == "plugin":
            result = runtime.dispatch_plugin_event(
                _event(),
                instance_id="owner",
                binding_id="bound",
                timeout_seconds=1,
                is_active=lambda: True,
            )
            assert result.native_admission == "queued"
        elif entrypoint == "projected":
            admission = runtime._dispatch_immediate(
                prompt="ordinary",
                source_id="batch",
                timeout_seconds=1,
                is_active=lambda: True,
                require_native_handoff=True,
            )
            assert admission == ("handed_off", "msg_native-queue")
        else:
            with pytest.raises(PluginDispatchError) as caught:
                runtime._dispatch_immediate(
                    prompt="ordinary",
                    source_id="batch",
                    timeout_seconds=0.2,
                    is_active=lambda: True,
                    require_native_handoff=True,
                )
            assert caught.value.dispatch_outcome == "unknown"
        if entrypoint in {"direct", "request", "plugin"}:
            assert result.native_prompt_id == "msg_native-queue"
        assert len(calls) == 1
        assert queue_depth_from_sqlite(runtime.m_paths.queue_path) == 0
    finally:
        finish.set()
        for worker in workers:
            worker.join(timeout=2)


@pytest.mark.parametrize("outcome", ["completed", "failed", "interrupted", None])
def test_web_public_request_completion_uses_proven_native_terminal_outcome(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, outcome: str | None
) -> None:
    """Admission success does not turn failed or missing native terminal evidence into success."""

    runtime, adapter, _ = _runtime(tmp_path, monkeypatch)
    adapter.m_agent_def_dir = tmp_path
    adapter.m_manifest_path = tmp_path / "manifest.json"
    backend = Mock()
    control = None
    finish = threading.Event()
    finished = threading.Event()

    def configure(selected: object) -> None:
        """Capture the actual adapter's request-scoped native control."""

        nonlocal control
        control = selected

    def send(*, turn_artifact_dir_name: str, **_kwargs: object) -> list[SessionEvent]:
        """Return native terminal evidence after independently confirming insertion."""

        assert control is not None
        control.confirm_handoff()
        assert finish.wait(2)
        if outcome is None:
            return []
        observed = runtime._refresh_status_snapshot(active_execution="idle").web
        assert observed is not None
        identity = observed.identity.model_dump(mode="json")
        artifact_dir = tmp_path / "manifest.turn-artifacts" / turn_artifact_dir_name
        artifact_dir.mkdir(parents=True)
        (artifact_dir / "web-result.json").write_text(
            json.dumps(
                {
                    "operation_id": turn_artifact_dir_name,
                    "outcome": outcome,
                    "identity": identity,
                    "receipt": {
                        "operation_id": turn_artifact_dir_name,
                        "identity": identity,
                        "status": "terminal",
                        "turns": [1],
                    },
                }
            )
        )
        return [
            SessionEvent(
                kind="done", message="Native result", turn_index=1, payload={"outcome": outcome}
            )
        ]

    backend.configure_request_dispatch.side_effect = configure
    backend.close_control_connection.side_effect = finished.set
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.resume_runtime_session",
        lambda **_: SimpleNamespace(backend_session=backend, send_web_prompt=send),
    )
    accepted = runtime.create_request(
        GatewayRequestCreateV1(kind="submit_prompt", payload={"prompt": "admitted input"})
    )
    worker = runtime.m_direct_prompt_thread
    finish.set()
    assert finished.wait(2)
    if worker is not None:
        worker.join(timeout=2)
    with sqlite3.connect(runtime.m_paths.queue_path) as connection:
        state, durable_result = connection.execute(
            "SELECT state,result_json FROM gateway_requests WHERE request_id=?",
            (accepted.request_id,),
        ).fetchone()
    if outcome is None:
        assert state == "uncertain"
        assert json.loads(durable_result)["outcome"] == "uncertain"
    else:
        assert state == ("completed" if outcome == "completed" else "failed")
        assert json.loads(durable_result) == {
            "operation_id": accepted.request_id,
            "source": "web_native",
            "outcome": outcome,
            "native_session_id": "native",
            "native_turn_ids": ["1"],
            "identity": _metadata().identity.model_dump(mode="json"),
        }


def test_web_public_interrupt_is_immediate_and_never_becomes_later_cancellation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A control request completes now, without an executable gateway queue entry."""

    runtime, adapter, _ = _runtime(tmp_path, monkeypatch)
    status = runtime._refresh_status_snapshot(active_execution="idle")
    status.web.active_turn = GatewayWebActiveTurnV1(turn=3, start_sequence=19)
    interrupt = Mock()
    monkeypatch.setattr(adapter, "interrupt_captured", interrupt)
    result = runtime.create_request(GatewayRequestCreateV1(kind="interrupt", payload={}))
    interrupt.assert_called_once()
    assert interrupt.call_args.args[0].active_turn.start_sequence == 19
    assert result.queue_depth == 0
    with sqlite3.connect(runtime.m_paths.queue_path) as connection:
        state, payload = connection.execute(
            "SELECT state,payload_json FROM gateway_requests"
        ).fetchone()
    assert state == "completed" and "operation_id" in json.loads(payload)
    assert runtime.m_direct_prompt_thread is None


def test_web_mailbox_cycles_use_immediate_native_admission_and_metadata_only_storage(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Periodic owner-bound reminders release their effect lease at native acknowledgement."""

    runtime, adapter, _ = _runtime(tmp_path, monkeypatch)
    delivered = Mock()
    workers = []
    held = threading.Event()
    release = threading.Event()

    @contextmanager
    def lease(_request_id: str):
        """Keep the captured origin admitted only through immediate handoff."""

        held.set()
        try:
            yield
        finally:
            held.clear()

    def submit(**kwargs: object) -> None:
        """Confirm native insertion while the immutable origin effect lease is held."""

        workers.append(threading.current_thread())
        assert held.is_set()
        delivered(**kwargs)
        kwargs["control"].confirm_handoff()
        assert release.wait(2)

    monkeypatch.setattr(runtime, "_mail_reminder_effect_lease", lease)
    monkeypatch.setattr(adapter, "submit_scoped_web_prompt", submit)
    for cycle in ("cycle-one", "cycle-two"):
        release.clear()
        try:
            with runtime.m_lock:
                request_id = runtime._enqueue_internal_prompt(
                    prompt="private mailbox reminder",
                    scope_key="owner/offline/binding",
                    cycle_key=cycle,
                    origin=ReminderOrigin("owner", "offline", "binding", "revision"),
                    execution_identity=("generation", "host", "body", "native"),
                )
            assert request_id is not None and not held.is_set()
            with sqlite3.connect(runtime.m_paths.queue_path) as connection:
                payload = connection.execute(
                    "SELECT payload_json FROM gateway_requests WHERE request_id=?", (request_id,)
                ).fetchone()[0]
            assert "private mailbox reminder" not in payload and "prompt" not in payload
        finally:
            release.set()
            workers[-1].join(timeout=2)
    assert delivered.call_count == 2
    assert all(
        call.kwargs["operator"] is False and call.kwargs["admission_policy"] == "ready_only"
        for call in delivered.call_args_list
    )
    with runtime.m_lock:
        assert (
            runtime._enqueue_internal_prompt(
                prompt="duplicate",
                scope_key="owner/offline/binding",
                cycle_key="cycle-two",
                origin=ReminderOrigin("owner", "offline", "binding", "revision"),
            )
            is None
        )
    assert delivered.call_count == 2


def test_web_owner_observation_projects_live_activity_and_clears_when_disconnected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`GatewayServiceRuntime._owner_observation` projects Web activity onto flat status fields."""

    runtime, _, _ = _runtime(tmp_path, monkeypatch)
    activity_ts = datetime.now(UTC).isoformat()
    payload = _state()
    payload["active_turn"] = {"turn": 6, "start_sequence": 21}
    payload["admission"]["ready_only"] = False
    payload["activity"] = {
        "phase": "thinking",
        "last_activity_at_utc": activity_ts,
        "activity_sequence": 11,
        "active_tool_count": 2,
        "thought_chunks_seen": 19,
        "message_chunks_seen": 0,
    }
    web_state = WebObservation(
        metadata=_metadata(), state=lambda: payload, history=lambda **_: _page(1)
    ).refresh()
    assert web_state.activity == ServiceTurnActivityV1(
        phase="thinking",
        last_activity_at_utc=activity_ts,
        activity_sequence=11,
        active_tool_count=2,
        thought_chunks_seen=19,
        message_chunks_seen=0,
    )
    manifest = SimpleNamespace(mode="web", backend="dsh_web")
    capabilities = ManagedControlCapabilitiesV1(
        tool="dsh",
        mode="web",
        backend="dsh_web",
        operations=(
            "state",
            "stop",
            "relaunch",
            "prompt",
            "interrupt",
            "events",
            "usage",
            "human_handoff",
        ),
        evidence_source="web_native",
        correlation="native_turn",
    )
    attempt = SimpleNamespace(request_id="req-live-web")
    connected = runtime._owner_observation(
        manifest=manifest,
        capabilities=capabilities,
        target=_GatewayTargetState(
            instance_id="inst",
            connectivity="connected",
            terminal_surface_eligibility="unknown",
            prompt_admission_open=True,
            web=web_state,
        ),
        attempt=attempt,
        owner_available=True,
        ready=False,
    )
    assert connected is not None
    assert connected.activity_phase == "thinking"
    assert connected.last_activity_at_utc == activity_ts
    assert connected.activity_sequence == 11
    assert connected.active_tool_count == 2
    assert connected.active_request_id == "req-live-web"
    assert connected.active_turn_id == "6"

    disconnected = runtime._owner_observation(
        manifest=manifest,
        capabilities=capabilities,
        target=_GatewayTargetState(
            instance_id="inst",
            connectivity="unavailable",
            terminal_surface_eligibility="unknown",
            prompt_admission_open=False,
            web=web_state,
        ),
        attempt=attempt,
        owner_available=True,
        ready=False,
    )
    assert disconnected is not None
    assert disconnected.activity_phase is None
    assert disconnected.last_activity_at_utc is None
    assert disconnected.activity_sequence is None
    assert disconnected.active_tool_count is None


def test_web_prompt_timeout_forwarding_and_kimi_web_inactivity_rejection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """DSH Web forwards both timeouts; Kimi Web forwards turn timeout and rejects inactivity."""

    runtime, adapter, _ = _runtime(tmp_path, monkeypatch)
    dispatched: list[dict[str, object]] = []

    def submit(**kwargs: object) -> None:
        dispatched.append(dict(kwargs))
        kwargs["control"].confirm_handoff()

    monkeypatch.setattr(adapter, "submit_scoped_web_prompt", submit)

    dsh_direct = runtime.control_prompt(
        GatewayPromptControlRequestV1(
            prompt="long dsh reasoning",
            turn_timeout_seconds=600.0,
            inactivity_timeout_seconds=120.0,
        )
    )
    assert dsh_direct.sent is True
    assert dispatched[-1]["turn_timeout_seconds"] == 600.0
    assert dispatched[-1]["inactivity_timeout_seconds"] == 120.0

    dsh_req = runtime.create_request(
        GatewayRequestCreateV1(
            kind="submit_prompt",
            payload={
                "prompt": "dsh request",
                "turn_timeout_seconds": 450.0,
                "inactivity_timeout_seconds": 90.0,
            },
        )
    )
    assert dsh_req.state == "accepted"
    assert dispatched[-1]["turn_timeout_seconds"] == 450.0
    assert dispatched[-1]["inactivity_timeout_seconds"] == 90.0

    # Verify adapter forwarding into controller.send_web_prompt passes None defaults and set overrides directly.
    adapter.m_manifest_path = tmp_path / "manifest.json"
    send_calls: list[dict[str, object]] = []
    fake_backend = Mock()

    def fake_send_web_prompt(**kwargs: object) -> list[SessionEvent]:
        send_calls.append(dict(kwargs))
        return [
            SessionEvent(kind="done", message="ok", turn_index=1, payload={"outcome": "completed"})
        ]

    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.resume_runtime_session",
        lambda **_: SimpleNamespace(
            backend_session=fake_backend, send_web_prompt=fake_send_web_prompt
        ),
    )
    adapter.submit_web_prompt(
        prompt="default unbounded",
        admission_policy="ready_only",
        operator=True,
    )
    assert send_calls[-1]["turn_timeout_seconds"] is None
    assert send_calls[-1]["inactivity_timeout_seconds"] is None

    adapter.submit_web_prompt(
        prompt="bounded web",
        admission_policy="ready_only",
        operator=True,
        turn_timeout_seconds=300.0,
        inactivity_timeout_seconds=45.0,
    )
    assert send_calls[-1]["turn_timeout_seconds"] == 300.0
    assert send_calls[-1]["inactivity_timeout_seconds"] == 45.0

    # Switch backend to kimi_web: turn_timeout_seconds allowed, inactivity_timeout_seconds -> HTTP 422.
    adapter.m_attach_contract.backend = "kimi_web"
    adapter.m_attach_contract.backend_metadata = _metadata().model_copy(update={"tool": "kimi"})
    kimi_claim = Mock(generation_id="generation", mode="web")

    def reserve(*, request_id: str, **_kwargs: object) -> object:
        kimi_claim.turn_dir = tmp_path / "manifest.turn-artifacts" / request_id
        return kimi_claim

    def kimi_submit(*, turn_id: str, control: object, **kwargs: object) -> None:
        dispatched.append({"turn_id": turn_id, **kwargs})
        kimi_claim.turn_dir.mkdir(parents=True, exist_ok=True)
        (kimi_claim.turn_dir / "web-receipt.json").write_text(
            json.dumps(
                {
                    "operation_id": turn_id,
                    "identity": _metadata().identity.model_dump(mode="json"),
                    "status": "queued",
                    "message_id": "msg-kimi-1",
                }
            )
        )
        control.confirm_durable_handoff()

    monkeypatch.setattr(runtime, "_reserve_prompt", reserve)
    monkeypatch.setattr(adapter, "submit_scoped_web_prompt", kimi_submit)

    kimi_ok = runtime.control_prompt(
        GatewayPromptControlRequestV1(prompt="kimi bounded", turn_timeout_seconds=180.0)
    )
    assert kimi_ok.operation_id is not None
    assert dispatched[-1]["turn_timeout_seconds"] == 180.0
    assert dispatched[-1]["inactivity_timeout_seconds"] is None

    before_count = len(dispatched)
    with pytest.raises(HTTPException) as direct_err:
        runtime.control_prompt(
            GatewayPromptControlRequestV1(
                prompt="kimi inactivity rejected",
                inactivity_timeout_seconds=60.0,
            )
        )
    assert direct_err.value.status_code == 422
    assert direct_err.value.detail["error_code"] == "unsupported_control"

    with pytest.raises(HTTPException) as req_err:
        runtime.create_request(
            GatewayRequestCreateV1(
                kind="submit_prompt",
                payload={"prompt": "kimi inactivity rejected", "inactivity_timeout_seconds": 60.0},
            )
        )
    assert req_err.value.status_code == 422
    assert len(dispatched) == before_count


@pytest.mark.parametrize("backend", ["dsh_web", "kimi_web"])
def test_web_interrupt_succeeds_during_blocked_reconciliation_and_503_when_disconnected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, backend: str
) -> None:
    """Connected verified Web hosts allow interrupt during blocked_reconciliation while prompts stay blocked."""

    runtime, adapter, _ = _runtime(tmp_path, monkeypatch)
    adapter.m_attach_contract.backend = backend
    status = runtime._refresh_status_snapshot(active_execution="idle")
    status.request_admission = "blocked_reconciliation"
    status.managed_agent_connectivity = "connected"
    status.web.active_turn = GatewayWebActiveTurnV1(turn=7, start_sequence=42)
    status.web.can_accept_prompt_now = False

    # Prompts remain blocked under blocked_reconciliation.
    with pytest.raises(HTTPException) as blocked_prompt:
        runtime.control_prompt(GatewayPromptControlRequestV1(prompt="blocked"))
    assert blocked_prompt.value.status_code == 409

    with pytest.raises(HTTPException) as blocked_req:
        runtime.create_request(
            GatewayRequestCreateV1(kind="submit_prompt", payload={"prompt": "blocked"})
        )
    assert blocked_req.value.status_code == 409

    # Emergency interrupt reaches the captured active turn.
    interrupt = Mock()
    monkeypatch.setattr(adapter, "interrupt_captured", interrupt)
    result = runtime.control_interrupt(GatewayInterruptControlRequestV1())
    assert result.state == "completed"
    interrupt.assert_called_once()
    assert interrupt.call_args.args[0].active_turn.start_sequence == 42

    # Idle interrupt during blocked_reconciliation returns clean completed without lifting block.
    interrupt.reset_mock()
    status.web.active_turn = None
    idle_result = runtime.control_interrupt(GatewayInterruptControlRequestV1())
    assert idle_result.state == "completed"
    interrupt.assert_called_once()
    assert interrupt.call_args.args[0].active_turn is None
    with pytest.raises(HTTPException) as still_blocked:
        runtime.create_request(
            GatewayRequestCreateV1(kind="submit_prompt", payload={"prompt": "still blocked"})
        )
    assert still_blocked.value.status_code == 409

    # Disconnected Web host still fails with HTTP 503.
    status.managed_agent_connectivity = "unavailable"
    with pytest.raises(HTTPException) as disconnected_err:
        runtime.control_interrupt(GatewayInterruptControlRequestV1())
    assert disconnected_err.value.status_code == 503


def test_control_interrupt_pauses_reminders_before_cancel_settles_with_opt_out_and_resume(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Explicit interrupt pauses active reminders by default, supports opt-out, and allows resume."""

    runtime, adapter, _ = _runtime(tmp_path, monkeypatch)
    runtime.m_attach_contract.attach_identity = "web-owner"
    status = runtime._refresh_status_snapshot(active_execution="idle")
    status.web.active_turn = GatewayWebActiveTurnV1(turn=4, start_sequence=15)

    past_due = (datetime.now(UTC) - timedelta(seconds=30)).isoformat()
    created = runtime.create_reminders(
        GatewayReminderCreateBatchV1(
            reminders=[
                GatewayReminderDefinitionV1(
                    mode="repeat",
                    title="Continue work",
                    prompt="keep going",
                    ranking=1,
                    deliver_at_utc=past_due,
                    interval_seconds=60,
                    paused=False,
                ),
                GatewayReminderDefinitionV1(
                    mode="repeat",
                    title="Already paused",
                    prompt="stay paused",
                    ranking=2,
                    deliver_at_utc=past_due,
                    interval_seconds=60,
                    paused=True,
                ),
            ]
        )
    )
    active_id = created.reminders[0].reminder_id
    already_paused_id = created.reminders[1].reminder_id

    observed_paused_during_cancel: list[bool] = []

    def check_paused_before_cancel(_state: object, *, operation_id: str) -> None:
        """Verify reminder pause took effect before native cancellation ran."""

        del operation_id
        observed_paused_during_cancel.append(runtime.m_reminders[active_id].paused)

    monkeypatch.setattr(adapter, "interrupt_captured", check_paused_before_cancel)
    receipt = runtime.control_interrupt(GatewayInterruptControlRequestV1())
    assert receipt.state == "completed"
    assert observed_paused_during_cancel == [True]
    assert runtime.get_reminder(reminder_id=active_id).paused is True
    assert runtime.get_reminder(reminder_id=already_paused_id).paused is True

    events = [
        json.loads(line)
        for line in runtime.m_paths.events_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    pause_events = [
        event for event in events if event.get("kind") == "reminder_paused_by_interrupt"
    ]
    assert len(pause_events) == 1
    assert pause_events[0]["operation_id"] == receipt.request_id
    assert pause_events[0]["paused_reminder_ids"] == [active_id]

    # Disconnected interrupt must not pause a resumed reminder.
    resumed = runtime.put_reminder(
        reminder_id=active_id,
        request_payload=GatewayReminderPutV1(
            mode="repeat",
            title="Continue work",
            prompt="keep going",
            ranking=1,
            deliver_at_utc=past_due,
            interval_seconds=60,
            paused=False,
        ),
    )
    assert resumed.paused is False

    # Explicit opt-out keeps the active reminder armed.
    observed_paused_during_cancel.clear()
    opt_out_receipt = runtime.control_interrupt(
        GatewayInterruptControlRequestV1(pause_reminders=False)
    )
    assert opt_out_receipt.state == "completed"
    assert observed_paused_during_cancel == [False]
    assert runtime.get_reminder(reminder_id=active_id).paused is False

    # Disconnected host returns 503 without pausing reminders.
    status.managed_agent_connectivity = "unavailable"
    with pytest.raises(HTTPException) as disconnected:
        runtime.control_interrupt(GatewayInterruptControlRequestV1())
    assert disconnected.value.status_code == 503
    assert runtime.get_reminder(reminder_id=active_id).paused is False


def test_web_reminder_loop_yields_to_active_notifier_cycle_then_runs_after_release(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Overdue Web reminders yield while a mail-notifier cycle is active and run once released."""

    runtime, _, _ = _runtime(tmp_path, monkeypatch)
    runtime.m_attach_contract.attach_identity = "web-owner"
    past_due = (datetime.now(UTC) - timedelta(seconds=10)).isoformat()
    runtime.create_reminders(
        GatewayReminderCreateBatchV1(
            reminders=[
                GatewayReminderDefinitionV1(
                    mode="one_off",
                    title="Continuation",
                    prompt="continue",
                    ranking=1,
                    deliver_at_utc=past_due,
                    paused=False,
                )
            ]
        )
    )
    delivered = threading.Event()
    submitted: list[str] = []

    def fake_submit(**kwargs: object) -> None:
        submitted.append(str(kwargs["prompt"]))
        delivered.set()

    monkeypatch.setattr(runtime, "_submit_prompt_via_adapter", fake_submit)
    runtime.m_notifier_cycle_active = True
    thread = threading.Thread(target=runtime._reminder_loop, daemon=True)
    thread.start()
    try:
        # While notifier cycle is active, overdue reminder must yield and record notifier_priority.
        deadline = time.monotonic() + 2.0
        deferred_seen = False
        while time.monotonic() < deadline:
            if runtime.m_paths.events_path.is_file():
                lines = [
                    json.loads(line)
                    for line in runtime.m_paths.events_path.read_text(encoding="utf-8").splitlines()
                    if line.strip()
                ]
                if any(
                    item.get("kind") == "reminder_deferred"
                    and "mail-notifier" in str(item.get("detail", ""))
                    for item in lines
                ):
                    deferred_seen = True
                    break
            time.sleep(0.02)
        assert deferred_seen
        assert submitted == []

        # Releasing the active notifier cycle wakes the reminder immediately.
        with runtime.m_lock:
            runtime.m_notifier_cycle_active = False
            runtime._notify_idle_schedulers_locked()
        assert delivered.wait(2.0)
        assert submitted == ["continue"]
    finally:
        runtime.m_stop_event.set()
        with runtime.m_lock:
            runtime._notify_idle_schedulers_locked()
        thread.join(timeout=2.0)
