"""Gateway unit tests for structured Codex app-server TUI and legacy Codex tracking."""

from __future__ import annotations

from contextlib import nullcontext
import json
import logging
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Literal
from unittest.mock import Mock

from fastapi import HTTPException
import pytest

from houmao.agents.realm_controller.backends.codex_app_server_tui import (
    CodexAppServerTuiSession,
)
from houmao.agents.realm_controller.backends.service_runtime import ServiceRequestSnapshot
from houmao.agents.realm_controller.errors import GatewayError
from houmao.agents.realm_controller.gateway_models import (
    GatewayAttachBackendMetadataCaoV1,
    GatewayAttachBackendMetadataHeadlessV1,
    GatewayAttachContractV1,
    GatewayChatSessionSelectorV1,
    GatewayControlInputRequestV1,
    GatewayExecutionModelV1,
    GatewayExecutionOverrideV1,
    GatewayInterruptControlRequestV1,
    GatewayPromptControlRequestV1,
    GatewayRequestCreateV1,
    GatewayRequestPayloadSubmitPromptV1,
    GatewayTuiTrackingTimingOverridesV1,
)
from houmao.agents.realm_controller.gateway_service import (
    GatewayServiceRuntime,
    _CodexAppServerTuiGatewayAdapter,
    _RestBackedGatewayAdapter,
)
from houmao.agents.realm_controller.gateway_storage import _ensure_queue_database
from houmao.agents.realm_controller.managed_control import ManagedControlObservationV1
from houmao.agents.realm_controller.models import (
    SessionControlResult,
    SessionEvent,
)
from houmao.agents.realm_controller.native_surface import TerminalNativeSurfaceV1
from houmao.agents.realm_controller.owner_admission import (
    OwnerAdmissionError,
    OwnerPromptAttempt,
)
from houmao.agents.realm_controller.run_modes import (
    CODEX_LEGACY_TUI_TRACKING_ENV_VAR,
    CODEX_LEGACY_TUI_TRACKING_WARNING,
)


def _codex_native_observation(
    *,
    terminal_attachment: Literal["attached", "detached", "unverified"] = "attached",
    can_accept_prompt_now: bool = True,
    connection_ready: bool = True,
    owner_available: bool = True,
    active_request_id: str | None = None,
    active_turn_id: str | None = None,
    approval_pending: bool | None = None,
    activity_phase: Literal[
        "starting",
        "thinking",
        "tool_running",
        "responding",
        "awaiting_permission",
        "cancelling",
    ]
    | None = None,
) -> ManagedControlObservationV1:
    """Build one canonical ``tui_native`` observation for ``codex_app_server_tui``."""

    return ManagedControlObservationV1(
        source="tui_native",
        freshness="current" if connection_ready else "unknown",
        observed_at_utc="2026-12-04T12:00:00Z",
        owner_available=owner_available,
        connection_ready=connection_ready,
        can_accept_prompt_now=can_accept_prompt_now,
        service_incarnation="inc-codex-1",
        native_session_id="thread-codex-1",
        active_request_id=active_request_id,
        active_turn_id=active_turn_id,
        approval_pending=approval_pending,
        activity_phase=activity_phase,
        last_activity_at_utc="2026-12-04T12:00:00Z",
        activity_sequence=3,
        active_tool_count=0,
        terminal_attachment=terminal_attachment,
    )


class _StubCodexTuiBackend(CodexAppServerTuiSession):
    """Lightweight subclass of ``CodexAppServerTuiSession`` for hermetic gateway tests."""

    def __init__(self, *, observation: ManagedControlObservationV1) -> None:
        """Store mutable stub observations, recorded RPC calls, and durable snapshots."""

        self.m_observation = observation
        self.m_dispatch_controls: list[object | None] = []
        self.m_prompt_calls: list[dict[str, object]] = []
        self.m_interrupt_calls: list[str | None] = []
        self.m_snapshots: dict[str, ServiceRequestSnapshot] = {}
        self.m_model_inputs: dict[str, str] = {}
        self.m_reconcile_result: bool = False

    def observe_managed_tui(self) -> ManagedControlObservationV1:
        """Return the configured native TUI observation."""

        return self.m_observation

    def configure_request_dispatch(self, control: object | None) -> None:
        """Record dispatch-control wiring around prompt invocation."""

        self.m_dispatch_controls.append(control)

    def send_prompt(
        self,
        prompt: str,
        *,
        turn_artifact_dir_name: str | None = None,
        session_selection: Any = None,
        execution_model: Any = None,
        turn_timeout_seconds: float | None = None,
        inactivity_timeout_seconds: float | None = None,
        on_progress: Any = None,
    ) -> list[SessionEvent]:
        """Record prompt RPC arguments and store a completed snapshot for the request."""

        del on_progress
        self.m_prompt_calls.append(
            {
                "prompt": prompt,
                "turn_artifact_dir_name": turn_artifact_dir_name,
                "session_selection": session_selection,
                "execution_model": execution_model,
                "turn_timeout_seconds": turn_timeout_seconds,
                "inactivity_timeout_seconds": inactivity_timeout_seconds,
            }
        )
        request_id = turn_artifact_dir_name or "request-unknown"
        if request_id not in self.m_snapshots:
            self.m_snapshots[request_id] = ServiceRequestSnapshot(
                request_id=request_id,
                generation_id="gen-codex-1",
                service_incarnation="inc-codex-1",
                native_session_id="thread-codex-1",
                native_turn_id="turn-codex-99",
                state="completed",
                accepted_at_utc="2026-12-04T12:00:01Z",
                handoff_at_utc="2026-12-04T12:00:01Z",
                completed_at_utc="2026-12-04T12:00:02Z",
                events=[
                    SessionEvent(
                        kind="assistant_message",
                        message="done from codex app-server tui",
                        turn_index=1,
                    )
                ],
            )
        return list(self.m_snapshots[request_id].events)

    def read_request(self, request_id: str) -> ServiceRequestSnapshot | None:
        """Return the stored durable request snapshot for one request ID."""

        return self.m_snapshots.get(request_id)

    def reconcile_owner_attempt(self, attempt: OwnerPromptAttempt) -> bool:
        """Return the configured reconciliation result for one persisted TUI claim."""

        del attempt
        return self.m_reconcile_result

    def interrupt(self, operation_id: str | None = None) -> SessionControlResult:
        """Record one native RPC interrupt request and report success."""

        self.m_interrupt_calls.append(operation_id)
        return SessionControlResult(action="interrupt", status="ok", detail="interrupted")

    def model_input_observations(self, digests: frozenset[str]) -> dict[str, str]:
        """Return matching opt-in model-input observations."""

        return {digest: text for digest, text in self.m_model_inputs.items() if digest in digests}


class _FakeOwnerClaim:
    """In-memory ``OwnerPromptClaim`` stand-in for hermetic gateway control tests."""

    def __init__(
        self,
        *,
        manifest_path: Path,
        request_id: str,
        generation_id: str = "gen-codex-1",
        mode: Literal["tui", "service"] = "tui",
    ) -> None:
        """Initialize active claim state and recorded transitions."""

        self.manifest_path = manifest_path
        self.generation_id = generation_id
        self.request_id = request_id
        self.mode = mode
        self.handed_off = False
        self.finished: list[tuple[str, str]] = []

    def active(self) -> bool:
        """Report whether the claim has not settled yet."""

        return not self.finished

    def handoff(self) -> None:
        """Record native handoff confirmation."""

        self.handed_off = True

    def finish(self, state: str, *, evidence: str) -> None:
        """Record terminal claim settlement."""

        self.finished.append((state, evidence))


@pytest.fixture
def codex_tui_gateway_contract(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> GatewayAttachContractV1:
    """Supply a verified attach contract for ``codex_app_server_tui``."""

    contract = GatewayAttachContractV1(
        attach_identity="codex-structured-tui",
        backend="codex_app_server_tui",
        tmux_session_name="codex-structured-tui",
        working_directory=str(tmp_path),
        backend_metadata=GatewayAttachBackendMetadataHeadlessV1(tool="codex"),
        manifest_path=str(tmp_path / "manifest.json"),
        native_surface=TerminalNativeSurfaceV1(
            tmux_session_name="codex-structured-tui", pane_id="%7"
        ),
    )
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.resolve_internal_gateway_attach_contract",
        lambda paths: contract,
    )
    return contract


@pytest.fixture
def codex_tui_gateway(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    codex_tui_gateway_contract: GatewayAttachContractV1,
) -> tuple[GatewayServiceRuntime, _StubCodexTuiBackend]:
    """Build a real ``GatewayServiceRuntime`` wired to a stub ``CodexAppServerTuiSession``."""

    runtime = GatewayServiceRuntime.from_gateway_root(
        gateway_root=tmp_path, host="127.0.0.1", port=12346
    )
    _ensure_queue_database(runtime.m_paths.queue_path)
    manifest = SimpleNamespace(
        tool="codex",
        backend="codex_app_server_tui",
        mode="tui",
        registry_generation_id="gen-codex-1",
        native_surface=codex_tui_gateway_contract.native_surface,
    )
    backend = _StubCodexTuiBackend(observation=_codex_native_observation())
    controller = SimpleNamespace(
        registry_generation_id="gen-codex-1",
        backend_session=backend,
        observe_managed_tui=backend.observe_managed_tui,
        execution_scope=lambda: nullcontext(),
    )
    adapter = runtime.m_adapter
    assert isinstance(adapter, _CodexAppServerTuiGatewayAdapter)
    monkeypatch.setattr(adapter, "_resume_controller", lambda: controller)
    monkeypatch.setattr(runtime, "_verified_owner_manifest", lambda **kwargs: manifest)
    monkeypatch.setattr(runtime, "_owner_prompt_attempt", lambda _: None)
    monkeypatch.setattr(runtime, "_owner_effect", lambda _manifest: nullcontext())
    return runtime, backend


def test_codex_app_server_tui_gateway_refuses_parser_timing_at_startup(
    tmp_path: Path, codex_tui_gateway_contract: GatewayAttachContractV1
) -> None:
    """Reject parser timing overrides at startup with a backend-neutral structured-TUI error."""

    assert codex_tui_gateway_contract.backend == "codex_app_server_tui"
    with pytest.raises(
        GatewayError, match="TUI tracking timings are unsupported for structured native TUI"
    ) as exc_info:
        GatewayServiceRuntime.from_gateway_root(
            gateway_root=tmp_path,
            host="127.0.0.1",
            port=12346,
            tui_tracking_timings=GatewayTuiTrackingTimingOverridesV1(
                watch_poll_interval_seconds=0.2
            ),
        )
    assert "Hermes" not in str(exc_info.value)


@pytest.mark.parametrize("attachment", ["attached", "detached", "unverified"])
def test_codex_app_server_tui_gateway_projects_native_observation_and_terminal_attachment(
    codex_tui_gateway: tuple[GatewayServiceRuntime, _StubCodexTuiBackend],
    monkeypatch: pytest.MonkeyPatch,
    attachment: Literal["attached", "detached", "unverified"],
) -> None:
    """Project ``tui_native`` readiness independently of tmux attachment without parser tracking."""

    runtime, backend = codex_tui_gateway
    tracker = Mock(side_effect=AssertionError("codex_app_server_tui must not start a parser"))
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.SingleSessionTrackingRuntime", tracker
    )
    backend.m_observation = _codex_native_observation(terminal_attachment=attachment)

    runtime._start_tui_tracking_locked()
    status = runtime.status()

    assert status.mode == "tui"
    assert status.backend == "codex_app_server_tui"
    assert status.managed_agent_connectivity == "connected"
    assert status.request_admission == "open"
    assert status.service is None
    assert status.observation is not None
    assert status.observation.source == "tui_native"
    assert status.observation.connection_ready is True
    assert status.observation.can_accept_prompt_now is True
    assert status.observation.native_session_id == "thread-codex-1"
    assert status.observation.terminal_attachment == attachment
    assert isinstance(status.native_surface, TerminalNativeSurfaceV1)
    assert status.native_surface.pane_id == "%7"
    tracker.assert_not_called()
    assert runtime.m_tui_tracking is None


def test_codex_app_server_tui_gateway_never_falls_back_to_parser_when_owner_is_lost(
    codex_tui_gateway: tuple[GatewayServiceRuntime, _StubCodexTuiBackend],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Keep terminal handoff and block semantic admission when the native owner is unreachable."""

    runtime, _ = codex_tui_gateway
    tracker = Mock(side_effect=AssertionError("codex_app_server_tui must not start a parser"))
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.SingleSessionTrackingRuntime", tracker
    )
    adapter = runtime.m_adapter
    assert isinstance(adapter, _CodexAppServerTuiGatewayAdapter)
    monkeypatch.setattr(
        adapter, "_resume_controller", Mock(side_effect=GatewayError("owner unreachable"))
    )
    reserve = Mock()
    monkeypatch.setattr(runtime, "_reserve_prompt", reserve)

    runtime._start_tui_tracking_locked()
    status = runtime.status()
    assert status.managed_agent_connectivity == "unavailable"
    assert status.request_admission == "blocked_unavailable"
    assert status.observation is not None
    assert status.observation.source == "tui_native"
    assert status.observation.connection_ready is False
    assert status.observation.can_accept_prompt_now is False
    assert status.observation.terminal_attachment == "unverified"
    assert isinstance(status.native_surface, TerminalNativeSurfaceV1)
    assert status.native_surface.pane_id == "%7"
    with pytest.raises(HTTPException) as unavailable:
        runtime.control_prompt(GatewayPromptControlRequestV1(prompt="hello"))
    assert unavailable.value.status_code == 503
    reserve.assert_not_called()
    tracker.assert_not_called()


def test_codex_app_server_tui_gateway_rejects_parser_routes_and_send_keys_with_501(
    codex_tui_gateway: tuple[GatewayServiceRuntime, _StubCodexTuiBackend],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Reject parser-only ``/v1/tui/*`` routes and ``send_keys`` with backend-neutral HTTP 501."""

    runtime, _ = codex_tui_gateway
    adapter = runtime.m_adapter
    assert isinstance(adapter, _CodexAppServerTuiGatewayAdapter)
    send_mock = Mock()
    monkeypatch.setattr(adapter, "send_control_input", send_mock)

    for call in (
        runtime.get_tui_state,
        lambda: runtime.get_tui_history(limit=10),
        lambda: runtime.note_tui_prompt_submission(prompt="note"),
        lambda: runtime.send_control_input(GatewayControlInputRequestV1(sequence="Enter")),
    ):
        with pytest.raises(HTTPException) as refused:
            call()
        assert refused.value.status_code == 501
        assert refused.value.detail["error_code"] == "unsupported_capability"
        assert refused.value.detail["supported_state_route"] == "/v1/status"
        assert "Hermes" not in refused.value.detail["detail"]

    send_mock.assert_not_called()
    support = adapter.describe_control_input_support()
    assert support.supported is False
    assert support.detail is not None and "Hermes" not in support.detail


def test_codex_app_server_tui_gateway_refuses_busy_external_turn_and_as_is_approval_pending(
    codex_tui_gateway: tuple[GatewayServiceRuntime, _StubCodexTuiBackend],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Block managed prompts and notifier admission during external turns and ``as_is`` approvals."""

    runtime, backend = codex_tui_gateway
    reserve = Mock()
    monkeypatch.setattr(runtime, "_reserve_prompt", reserve)

    # Active human/external turn in tmux.
    backend.m_observation = _codex_native_observation(
        can_accept_prompt_now=False,
        active_turn_id="external-turn-1",
        activity_phase="responding",
    )
    busy_status = runtime.status()
    assert busy_status.active_execution == "running"
    with pytest.raises(HTTPException) as busy_exc:
        runtime.control_prompt(GatewayPromptControlRequestV1(prompt="managed prompt"))
    assert busy_exc.value.status_code == 409
    assert busy_exc.value.detail["error_code"] == "not_ready"
    assert "Hermes" not in busy_exc.value.detail["detail"]
    defer_detail = runtime._notifier_block_detail_locked(
        status=busy_status.model_copy(update={"active_execution": "idle"})
    )
    assert defer_detail is not None
    assert "Hermes" not in defer_detail

    # Pending as-is approval in tmux.
    backend.m_observation = _codex_native_observation(
        can_accept_prompt_now=False,
        approval_pending=True,
        activity_phase="awaiting_permission",
    )
    approval_status = runtime.status()
    assert approval_status.active_execution == "running"
    with pytest.raises(HTTPException) as approval_exc:
        runtime.control_prompt(GatewayPromptControlRequestV1(prompt="managed prompt"))
    assert approval_exc.value.status_code == 409
    assert approval_exc.value.detail["error_code"] == "not_ready"
    assert "awaiting native approval" in approval_exc.value.detail["detail"]
    assert "Hermes" not in approval_exc.value.detail["detail"]
    reserve.assert_not_called()


def test_codex_app_server_tui_gateway_validates_session_model_and_dispatches_with_timeouts(
    codex_tui_gateway: tuple[GatewayServiceRuntime, _StubCodexTuiBackend],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Enforce bound-thread/model rules while propagating timeout overrides over ServiceOwner RPC."""

    runtime, backend = codex_tui_gateway
    reserve = Mock()
    monkeypatch.setattr(runtime, "_reserve_prompt", reserve)

    with pytest.raises(HTTPException) as new_session:
        runtime.control_prompt(
            GatewayPromptControlRequestV1(
                prompt="hello", chat_session=GatewayChatSessionSelectorV1(mode="new")
            )
        )
    assert new_session.value.status_code == 422
    assert new_session.value.detail["error_code"] == "invalid_chat_session"

    with pytest.raises(HTTPException) as wrong_exact:
        runtime.control_prompt(
            GatewayPromptControlRequestV1(
                prompt="hello",
                chat_session=GatewayChatSessionSelectorV1(mode="exact", id="thread-other"),
            )
        )
    assert wrong_exact.value.status_code == 422
    assert wrong_exact.value.detail["error_code"] == "invalid_chat_session"

    with pytest.raises(HTTPException) as wrong_policy:
        runtime.control_prompt(
            GatewayPromptControlRequestV1(prompt="hello", admission_policy="if_no_pending")
        )
    assert wrong_policy.value.status_code == 422
    assert wrong_policy.value.detail["error_code"] == "invalid_admission_policy"

    with pytest.raises(HTTPException) as model_override:
        runtime.control_prompt(
            GatewayPromptControlRequestV1(
                prompt="hello",
                execution=GatewayExecutionOverrideV1(model=GatewayExecutionModelV1(name="o3")),
            )
        )
    assert model_override.value.status_code == 422
    assert model_override.value.detail["error_code"] == "invalid_execution"
    assert "current thread" in model_override.value.detail["detail"]
    reserve.assert_not_called()

    # Valid bound-thread direct submission with timeout overrides.
    assert runtime.m_manifest_path is not None
    claim = _FakeOwnerClaim(manifest_path=runtime.m_manifest_path, request_id="turn-direct-1")
    monkeypatch.setattr(runtime, "_next_direct_headless_turn_id_locked", lambda: "turn-direct-1")
    monkeypatch.setattr(runtime, "_reserve_prompt", lambda **kwargs: claim)
    monkeypatch.setattr(runtime, "fence_access", lambda *args, **kwargs: None)
    monkeypatch.setattr(runtime, "_native_access_is_current", lambda _auth: True)

    result = runtime.control_prompt(
        GatewayPromptControlRequestV1(
            prompt="run structured prompt",
            chat_session=GatewayChatSessionSelectorV1(mode="exact", id="thread-codex-1"),
            turn_timeout_seconds=45.0,
            inactivity_timeout_seconds=12.0,
        )
    )
    assert result.operation_id == "turn-direct-1"
    assert result.outcome == "queued"
    direct_thread = runtime.m_direct_prompt_thread
    if direct_thread is not None:
        direct_thread.join(timeout=5.0)

    assert len(backend.m_prompt_calls) == 1
    call = backend.m_prompt_calls[0]
    assert call["prompt"] == "run structured prompt"
    assert call["turn_artifact_dir_name"] == "turn-direct-1"
    assert call["session_selection"].session_id == "thread-codex-1"
    assert call["turn_timeout_seconds"] == 45.0
    assert call["inactivity_timeout_seconds"] == 12.0


@pytest.mark.parametrize(
    ("error_code", "expected_state", "expected_evidence", "expected_event_kind"),
    [
        ("not_ready", "failed", "request_refused_before_dispatch", "control_prompt_refused"),
        ("unavailable", "uncertain", "native_result_unavailable", "control_prompt_uncertain"),
    ],
)
def test_codex_app_server_tui_direct_prompt_settles_claim_on_owner_admission_error(
    codex_tui_gateway: tuple[GatewayServiceRuntime, _StubCodexTuiBackend],
    monkeypatch: pytest.MonkeyPatch,
    error_code: Literal["not_ready", "unavailable"],
    expected_state: str,
    expected_evidence: str,
    expected_event_kind: str,
) -> None:
    """Settle the owner claim and log an event when direct dispatch raises OwnerAdmissionError."""

    runtime, backend = codex_tui_gateway
    assert runtime.m_manifest_path is not None
    claim = _FakeOwnerClaim(manifest_path=runtime.m_manifest_path, request_id="turn-refused-1")
    logged_lines: list[str] = []
    monkeypatch.setattr(runtime, "_next_direct_headless_turn_id_locked", lambda: "turn-refused-1")
    monkeypatch.setattr(runtime, "_reserve_prompt", lambda **kwargs: claim)
    monkeypatch.setattr(runtime, "fence_access", lambda *args, **kwargs: None)
    monkeypatch.setattr(runtime, "_native_access_is_current", lambda _auth: True)
    monkeypatch.setattr(runtime, "_log", logged_lines.append)
    monkeypatch.setattr(
        backend,
        "send_prompt",
        Mock(side_effect=OwnerAdmissionError(error_code, "bound thread became busy")),
    )

    result = runtime.control_prompt(GatewayPromptControlRequestV1(prompt="race prompt"))
    assert result.operation_id == "turn-refused-1"
    direct_thread = runtime.m_direct_prompt_thread
    if direct_thread is not None:
        direct_thread.join(timeout=5.0)

    assert claim.finished == [(expected_state, expected_evidence)]
    assert claim.active() is False
    assert runtime.m_direct_prompt_thread is None
    assert runtime.m_direct_prompt_turn_id is None
    events = [
        json.loads(line)
        for line in runtime.m_paths.events_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert any(
        event.get("kind") == expected_event_kind
        and event.get("turn_id") == "turn-refused-1"
        and event.get("error_code") == error_code
        for event in events
    )
    assert any("turn-refused-1" in line and error_code in line for line in logged_lines)


def test_codex_app_server_tui_gateway_queue_ag_ui_interrupt_and_aux_helpers(
    codex_tui_gateway: tuple[GatewayServiceRuntime, _StubCodexTuiBackend],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify queued execution, AG-UI request projection, native interrupt, and helper seams."""

    runtime, backend = codex_tui_gateway
    assert runtime.m_manifest_path is not None
    runtime.m_current_epoch = 1
    runtime.m_current_instance_id = "codex-structured-tui"

    created_claims: dict[str, _FakeOwnerClaim] = {}

    def _reserve(*, request_id: str | None, **kwargs: object) -> _FakeOwnerClaim:
        """Create one fake ``tui`` prompt claim per request ID."""

        del kwargs
        rid = request_id or "req-generated"
        claim = _FakeOwnerClaim(manifest_path=runtime.m_manifest_path, request_id=rid, mode="tui")
        created_claims[rid] = claim
        return claim

    monkeypatch.setattr(runtime, "_reserve_prompt", _reserve)
    monkeypatch.setattr(runtime, "fence_access", lambda *args, **kwargs: None)
    monkeypatch.setattr(runtime, "_native_access_is_current", lambda _auth: True)

    accepted = runtime.create_request(
        GatewayRequestCreateV1(
            kind="submit_prompt",
            payload=GatewayRequestPayloadSubmitPromptV1(
                prompt="queued structured prompt",
                turn_timeout_seconds=30.0,
            ),
        )
    )
    record = runtime._take_next_request()
    assert record is not None
    assert record.request_id == accepted.request_id
    runtime._execute_request(request_record=record)

    assert runtime.ag_ui_target_transport_family() == "native_tui"
    ag_ui_state = runtime.ag_ui_request_state(accepted.request_id)
    assert ag_ui_state is not None
    assert ag_ui_state.state == "completed"
    assert ag_ui_state.result is not None
    assert ag_ui_state.result["source"] == "tui_native"
    assert ag_ui_state.result["native_turn_ids"] == ["turn-codex-99"]
    assert ag_ui_state.service_request is not None
    assert ag_ui_state.service_request.request_id == accepted.request_id

    # Interrupt rejects queued mode and rejects immediate when no managed attempt is active.
    with pytest.raises(HTTPException) as queued_interrupt:
        runtime.control_interrupt(GatewayInterruptControlRequestV1(dispatch="queued"))
    assert queued_interrupt.value.status_code == 422

    with pytest.raises(HTTPException) as idle_interrupt:
        runtime.control_interrupt(GatewayInterruptControlRequestV1(dispatch="immediate"))
    assert idle_interrupt.value.status_code == 409

    active_attempt = OwnerPromptAttempt(
        request_id="req-active-1",
        manifest_path=runtime.m_manifest_path,
        generation_id="gen-codex-1",
        mode="tui",
        origin="gateway_prompt",
        state="handed_off",
        reserved_at_utc="2026-12-04T12:00:00Z",
        handoff_at_utc="2026-12-04T12:00:01Z",
        settled_at_utc=None,
        caller_pid=100,
        caller_birth_token="birth-1",
        evidence="tui_native",
    )
    monkeypatch.setattr(runtime, "_owner_prompt_attempt", lambda _: active_attempt)
    interrupted = runtime.control_interrupt(GatewayInterruptControlRequestV1(dispatch="immediate"))
    assert interrupted.state == "completed"
    assert backend.m_interrupt_calls == ["req-active-1"]
    interrupt_state = runtime.ag_ui_request_state(interrupted.request_id)
    assert interrupt_state is not None
    assert interrupt_state.result is not None
    assert interrupt_state.result["source"] == "tui_native"

    # Model-input observation, attempt reconciliation, usage registration, and compact guard.
    backend.m_model_inputs = {"sha256:abc": "observed input"}
    assert runtime.observe_plugin_model_input(frozenset({"sha256:abc"})) == {
        "sha256:abc": "observed input"
    }
    backend.m_reconcile_result = True
    assert runtime._reconcile_tui_prompt(active_attempt) is True
    assert runtime._register_usage_prompt(turn_id="req-usage-1") is None
    assert (
        runtime._notifier_pre_notification_context_action_support_error_locked("compact")
        is not None
    )


def test_legacy_codex_local_interactive_relaunch_gated_and_tracking_warns(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Refuse legacy Codex relaunch when env var is unset while warning on read-only tracking."""

    monkeypatch.delenv(CODEX_LEGACY_TUI_TRACKING_ENV_VAR, raising=False)

    # Part A: _RestBackedGatewayAdapter._attempt_relaunch_recovery gates legacy Codex relaunch.
    relaunch_mock = Mock(
        return_value=SessionControlResult(action="relaunch", status="ok", detail="relaunched")
    )
    fake_controller = SimpleNamespace(
        launch_plan=SimpleNamespace(tool="codex", backend="local_interactive"),
        relaunch=relaunch_mock,
    )
    manifest_file = tmp_path / "legacy-manifest.json"
    manifest_file.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.resume_runtime_session",
        lambda **kwargs: fake_controller,
    )
    rest_contract = GatewayAttachContractV1(
        attach_identity="legacy-codex-agent",
        backend="cao_rest",
        tmux_session_name="legacy-codex-agent",
        working_directory=str(tmp_path),
        backend_metadata=GatewayAttachBackendMetadataCaoV1(
            api_base_url="http://127.0.0.1:9889",
            terminal_id="term-legacy-1",
            tmux_window_name="agent",
            profile_name="legacy-profile",
            profile_path=str(tmp_path / "profile.md"),
            parsing_mode="cao_only",
        ),
        manifest_path=str(manifest_file),
    )
    rest_adapter = _RestBackedGatewayAdapter(attach_contract=rest_contract)
    assert rest_adapter._attempt_relaunch_recovery() is False
    relaunch_mock.assert_not_called()

    monkeypatch.setenv(CODEX_LEGACY_TUI_TRACKING_ENV_VAR, "1")
    with caplog.at_level(logging.WARNING):
        assert rest_adapter._attempt_relaunch_recovery() is True
    relaunch_mock.assert_called_once()
    assert any(
        CODEX_LEGACY_TUI_TRACKING_WARNING in record.getMessage() for record in caplog.records
    )
    caplog.clear()
    monkeypatch.delenv(CODEX_LEGACY_TUI_TRACKING_ENV_VAR, raising=False)

    # Part B: pre-existing legacy Codex local_interactive tracking logs retirement warning and stays stoppable.
    legacy_contract = GatewayAttachContractV1(
        attach_identity="legacy-codex-local",
        backend="local_interactive",
        tmux_session_name="legacy-codex-local",
        working_directory=str(tmp_path),
        backend_metadata=GatewayAttachBackendMetadataHeadlessV1(tool="codex"),
        manifest_path=str(tmp_path / "missing-manifest.json"),
    )
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.resolve_internal_gateway_attach_contract",
        lambda paths: legacy_contract,
    )
    fake_tracker = SimpleNamespace(
        start=Mock(),
        stop=Mock(),
        current_state=Mock(return_value="legacy-state-snapshot"),
    )
    tracker_ctor = Mock(return_value=fake_tracker)
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.SingleSessionTrackingRuntime",
        tracker_ctor,
    )
    runtime = GatewayServiceRuntime.from_gateway_root(
        gateway_root=tmp_path / "legacy-gw", host="127.0.0.1", port=12347
    )
    logged_lines: list[str] = []
    monkeypatch.setattr(runtime, "_log", logged_lines.append)

    with caplog.at_level(logging.WARNING):
        runtime._start_tui_tracking_locked()

    tracker_ctor.assert_called_once()
    fake_tracker.start.assert_called_once()
    assert runtime.get_tui_state() == "legacy-state-snapshot"
    assert any(CODEX_LEGACY_TUI_TRACKING_WARNING in line for line in logged_lines)
    assert any(
        CODEX_LEGACY_TUI_TRACKING_WARNING in record.getMessage() for record in caplog.records
    )

    runtime.shutdown()
    fake_tracker.stop.assert_called_once()
