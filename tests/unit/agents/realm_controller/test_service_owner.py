"""Exercise persistent-owner boundaries with a deterministic native peer."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import shlex
import socket
import stat
import threading
import time
from types import SimpleNamespace
from typing import Any

import pytest

from houmao.agents.realm_controller import runtime
from houmao.agents.realm_controller.backends import service_owner, service_runtime
from houmao.agents.realm_controller.backends.dispatch_control import (
    HeadlessDispatchControl,
    _dispatch_origin_birth_token,
)
from houmao.agents.realm_controller.backends.service_owner import ServiceOwner
from houmao.agents.realm_controller.backends.service_runtime import (
    HermesStartupPhase,
    ManagedServiceSession,
    ManagedServiceSessionState,
    ServiceDescriptor,
    ServiceOperationContext,
    ServiceOwnerConfig,
    ServicePromptResult,
    ServiceRequest,
    ServiceRequestSnapshot,
    _read_hermes_startup_phase,
    read_service_record,
    service_turn_dir,
    verify_service_socket,
    write_service_record,
)
from houmao.agents.realm_controller.backends.tmux_runtime import TmuxCommandError
from houmao.agents.realm_controller.errors import BackendExecutionError
from houmao.agents.realm_controller.managed_control import (
    ManagedControlObservationV1,
    ServiceTurnActivityV1,
)
from houmao.agents.realm_controller.models import LaunchPlan, RoleInjectionPlan, SessionEvent
from houmao.agents.realm_controller.owner_admission import OwnerPromptClaim


class _Peer:
    """Control prompt progress without changing the native session or connection."""

    def __init__(self) -> None:
        self.native_session_id = "native-session"
        self.connection_ready = True
        self.process_id = os.getpid()
        self.process_birth_token = _dispatch_origin_birth_token(self.process_id)
        self.m_submitted: list[str] = []
        self.m_cancelled: list[str] = []
        self.m_before_write = threading.Event()
        self.m_allow_write = threading.Event()
        self.m_after_write = threading.Event()
        self.m_finish = threading.Event()
        self.m_fail_after_write = False

    def prompt(
        self, prompt: str, *, execution_model: Any, operation: ServiceOperationContext
    ) -> ServicePromptResult:
        """Wait immediately before and after the bounded native mutation."""

        assert execution_model is None
        self.m_before_write.set()
        assert self.m_allow_write.wait(5.0)
        operation.authorize_native_write()
        self.m_submitted.append(operation.request_id)
        operation.confirm_native_handoff(f"turn-{len(self.m_submitted)}")
        operation.publish_event(SessionEvent(kind="assistant", message="observed", turn_index=1))
        self.m_after_write.set()
        if self.m_fail_after_write:
            self.connection_ready = False
            raise OSError("synthetic native EOF")
        assert self.m_finish.wait(5.0)
        return ServicePromptResult(
            outcome="interrupted" if operation.request_id in self.m_cancelled else "completed",
            native_turn_id=f"turn-{len(self.m_submitted)}",
        )

    def cancel(self, operation_id: str) -> bool:
        """Settle only the captured fixture operation."""

        self.m_cancelled.append(operation_id)
        self.m_finish.set()
        return True

    def close(self) -> None:
        """Simulate closure of this exact native connection."""

        self.connection_ready = False


@pytest.mark.parametrize("publication_fails", [False, True])
def test_service_publishes_before_starting_private_supervisor(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, publication_fails: bool
) -> None:
    """Startup checks the scoped session environment before entering the supervisor."""

    plan = LaunchPlan(
        backend="codex_app_server",
        tool="codex",
        executable="codex",
        args=["app-server"],
        working_directory=tmp_path,
        home_path=tmp_path / "home",
        home_env_var="CODEX_HOME",
        env={"REVIEW_FLAG": "enabled", "PROVIDER_KEY": "synthetic-private"},
        env_var_names=["REVIEW_FLAG", "PROVIDER_KEY"],
        public_env={"REVIEW_FLAG": "enabled"},
        role_injection=RoleInjectionPlan(
            method="native_home_system_prompt", role_name="r", prompt="role"
        ),
        metadata={
            "managed_service_identity": {
                "agent_id": "agent",
                "runtime_session_id": "runtime",
                "generation": "generation",
            },
            "tmux_socket_path": str(tmp_path / "owner.sock"),
        },
    )
    monkeypatch.setenv("PATH", "/undeclared-manager-path")
    calls: list[str] = []

    def publish(*, session_name: str, launch_plan: LaunchPlan) -> None:
        assert session_name == "owned-test-service"
        assert launch_plan.public_env == {"REVIEW_FLAG": "enabled"}
        calls.append("publish")
        if publication_fails:
            raise TmuxCommandError("Failed to publish tmux launch variable REVIEW_FLAG")

    def run_tmux(args: list[str]) -> SimpleNamespace:
        if args[0] == "respawn-pane":
            calls.append("spawn")
            assert "synthetic-private" not in args[-1]
            artifact = Path(shlex.split(args[-1])[-1])
            assert stat.S_IMODE(artifact.stat().st_mode) == 0o600
            payload = json.loads(artifact.read_text())
            assert payload["publishable_env_var_names"] == ["REVIEW_FLAG"]
            assert payload["environment"] == {
                **plan.env,
                "HOUMAO_SELF_TMUX_SOCKET": str(tmp_path / "owner.sock"),
                "HOUMAO_SELF_TMUX_SESSION": "owned-test-service",
            }
            return SimpleNamespace(returncode=1)
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(service_runtime, "tmux_session_exists", lambda **_: False)
    monkeypatch.setattr(service_runtime, "create_tmux_session", lambda **_: None)
    monkeypatch.setattr(
        service_runtime, "cleanup_tmux_session", lambda **_: calls.append("cleanup")
    )
    monkeypatch.setattr(
        service_runtime,
        "prepare_headless_agent_window",
        lambda **_: SimpleNamespace(pane_id="%1", window_id="@1"),
    )
    monkeypatch.setattr(service_runtime, "publish_tmux_launch_environment", publish)
    monkeypatch.setattr(service_runtime, "run_tmux", run_tmux)
    error = "REVIEW_FLAG" if publication_fails else "Service supervisor could not be launched"
    with pytest.raises(BackendExecutionError, match=error):
        ManagedServiceSession.from_launch_plan(
            launch_plan=plan,
            role_name="r",
            session_manifest_path=tmp_path / "manifest.json",
            tmux_session_name="owned-test-service",
            provider_start=True,
        )

    assert calls == ["publish", *([] if publication_fails else ["spawn"]), "cleanup"]
    assert not list(tmp_path.glob("service/*/startup.json"))


def _owner(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, bare: bool = False
) -> tuple[ServiceOwner, _Peer, Path]:
    """Supply the registry authority and use the real request permission at both boundaries."""

    manifest = tmp_path / "manifest.json"
    manifest.write_text('{"registry_generation_id":"generation"}')
    peer = _Peer()
    config = ServiceOwnerConfig(
        backend="dsh_acp",
        executable="unused",
        arguments=[],
        working_directory=tmp_path,
        home_path=tmp_path,
        environment={},
        metadata={},
        root=tmp_path,
        manifest_path=manifest,
        agent_id="agent",
        runtime_session_id="runtime",
        generation_id="generation",
        service_incarnation="incarnation",
    )
    authority = SimpleNamespace(
        gateway_mode="bare" if bare else "managed",
        runtime=SimpleNamespace(session_id="runtime"),
        backend="dsh_acp",
        mode="service",
        backend_state={
            "service_incarnation": "incarnation",
            "native_session_id": peer.native_session_id,
        },
    )
    monkeypatch.setattr(
        runtime, "require_active_managed_control_manifest", lambda *a, **k: authority
    )
    monkeypatch.setattr(OwnerPromptClaim, "active", lambda _: True)
    monkeypatch.setattr(OwnerPromptClaim, "handoff", lambda _: None)
    monkeypatch.setattr(OwnerPromptClaim, "finish", lambda *a, **k: None)
    return ServiceOwner(config, peer), peer, manifest


def test_hermes_readiness_publication_marker_is_diagnostic(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A supervisor entering publication still needs a ready native connection."""

    owner, peer, _ = _owner(tmp_path, monkeypatch)
    config = owner.m_config.model_copy(update={"backend": "hermes_service"})
    monkeypatch.setattr(service_owner.signal, "signal", lambda *_: None)
    peer.connection_ready = False
    with pytest.raises(BackendExecutionError, match="did not initialize"):
        service_owner._serve(config, peer)
    assert _read_hermes_startup_phase(config) is HermesStartupPhase.PUBLISH_READY
    assert not (config.root / "descriptor.json").exists()
    assert ServiceOwner(config, peer).observe().can_accept_prompt_now is False


def test_bare_service_uses_native_admission_without_owner_queue(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The caller/generation guard remains mandatory when the native service owns admission."""

    owner, peer, manifest = _owner(tmp_path, monkeypatch, bare=True)
    for method in ("active", "handoff", "finish"):
        monkeypatch.setattr(
            OwnerPromptClaim,
            method,
            lambda *a, **kw: pytest.fail("bare request touched the gateway ledger"),
        )
    _grant(manifest, "one-off")
    peer.m_allow_write.set()
    peer.m_finish.set()
    response = owner.handle(
        _request("prompt", attempt="one-off", prompt="literal"),
        caller_pid=os.getpid(),
        emit=lambda _: None,
    )
    assert response["request"]["state"] == "completed"
    assert peer.m_submitted == ["one-off"]
    assert not (manifest.parent / "gateway" / "queue.sqlite").exists()


def _grant(manifest: Path, attempt: str) -> HeadlessDispatchControl:
    """Prepare a payload-free grant bound to the invoking process and attempt."""

    directory = service_turn_dir(manifest, attempt)
    directory.mkdir(parents=True)
    control = HeadlessDispatchControl.from_callbacks(
        allowed=lambda: True,
        confirmed=lambda: None,
        deadline=time.monotonic() + 10,
        manifest_path=manifest,
        generation_id="generation",
    )
    control.prepare_bridge_permission(directory)
    return control


def _request(
    operation: Any, *, attempt: str | None = None, prompt: str | None = None
) -> ServiceRequest:
    """Create a finite operation for the fixture's exact incarnation."""

    return ServiceRequest(
        operation=operation,
        generation_id="generation",
        service_incarnation="incarnation",
        request_id=attempt,
        prompt=prompt,
    )


@pytest.mark.parametrize("fault", ["revoke", "provider_loss", "caller_response_loss"])
def test_service_owner_persists_exact_outcome_without_replay(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fault: str
) -> None:
    """Keep native work and its durable attribution independent of socket lifetime."""

    owner, peer, manifest = _owner(tmp_path, monkeypatch)
    permission = _grant(manifest, "request")
    notices: list[dict[str, Any]] = []
    peer.m_fail_after_write = fault == "provider_loss"
    emit = (lambda _: None) if fault == "caller_response_loss" else notices.append
    with ThreadPoolExecutor(max_workers=1) as pool:
        running = pool.submit(
            owner.handle,
            _request("prompt", attempt="request", prompt="private input"),
            caller_pid=os.getpid(),
            emit=emit,
        )
        assert peer.m_before_write.wait(5)
        before = owner.observe()
        assert before.active_request_id == "request" and before.can_accept_prompt_now is False
        assert before.active_turn_id is None
        if fault == "revoke":
            permission.cancel()
        peer.m_allow_write.set()
        if fault == "caller_response_loss":
            assert peer.m_after_write.wait(5)
            active = owner.observe()
            assert active.active_request_id == "request" and active.active_turn_id == "turn-1"
        peer.m_finish.set()
        result = running.result(timeout=6)["request"]

    path = service_turn_dir(manifest, "request") / "service-request.json"
    durable = ServiceRequestSnapshot.model_validate_json(read_service_record(path))
    assert durable.model_dump(mode="json") == result
    assert "private input" not in path.read_text()
    assert (
        durable.state
        == {"revoke": "failed", "provider_loss": "uncertain", "caller_response_loss": "completed"}[
            fault
        ]
    )
    assert peer.m_submitted == ([] if fault == "revoke" else ["request"])
    with pytest.raises(BackendExecutionError):
        owner.handle(
            _request("prompt", attempt="request", prompt="duplicate"),
            caller_pid=os.getpid(),
            emit=notices.append,
        )
    assert peer.m_submitted == ([] if fault == "revoke" else ["request"])


def test_service_cancellation_requires_exact_current_operation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A stale interrupt cannot cancel a successor sharing the same native session."""

    owner, peer, manifest = _owner(tmp_path, monkeypatch)
    _grant(manifest, "first")
    _grant(manifest, "second")
    peer.m_allow_write.set()
    with ThreadPoolExecutor(max_workers=1) as pool:
        first = pool.submit(
            owner.handle,
            _request("prompt", attempt="first", prompt="first"),
            caller_pid=os.getpid(),
            emit=lambda _: None,
        )
        assert peer.m_after_write.wait(5.0)
        owner.handle(
            _request("interrupt", attempt="first"), caller_pid=os.getpid(), emit=lambda _: None
        )
        assert first.result(timeout=5)["request"]["state"] == "interrupted"
        peer.m_after_write.clear()
        peer.m_finish.clear()
        second = pool.submit(
            owner.handle,
            _request("prompt", attempt="second", prompt="second"),
            caller_pid=os.getpid(),
            emit=lambda _: None,
        )
        assert peer.m_after_write.wait(5.0)
        with pytest.raises(BackendExecutionError, match="settled or changed"):
            owner.handle(
                _request("interrupt", attempt="first"), caller_pid=os.getpid(), emit=lambda _: None
            )
        assert peer.m_cancelled == ["first"]
        peer.m_finish.set()
        assert second.result(timeout=5)["request"]["state"] == "completed"


def test_service_lost_owner_marks_current_attempt_uncertain(tmp_path: Path) -> None:
    """Retain the active operation while withdrawing readiness and old completion."""

    session = ManagedServiceSession()
    session.m_manifest_path = tmp_path / "manifest.json"
    session.m_state = ManagedServiceSessionState(
        runtime_session_id="runtime",
        generation_id="generation",
        service_incarnation="incarnation",
        native_session_id="native-session",
        tmux_session_name="tmux",
        tmux_pane_id="%0",
        working_directory=str(tmp_path),
    )
    root = tmp_path / "service" / "incarnation"
    root.mkdir(parents=True)
    write_service_record(
        root / "last-observation.json",
        ManagedControlObservationV1(
            source="service_native",
            freshness="current",
            owner_available=True,
            connection_ready=True,
            can_accept_prompt_now=False,
            native_session_id="native-session",
            service_incarnation="incarnation",
            active_request_id="current",
            active_turn_id="turn-current",
            last_request_id="previous",
            last_outcome="completed",
        ),
    )
    observation = session.observe_managed_service()
    assert observation.freshness == "stale"
    assert observation.owner_available is False and observation.connection_ready is False
    assert observation.active_request_id == observation.last_request_id == "current"
    assert observation.last_outcome == "uncertain"


def test_service_descriptor_rejects_replaced_socket(tmp_path: Path) -> None:
    """Reject a newer socket even when the path and owning UID match."""

    directory = tmp_path / "socket"
    directory.mkdir(mode=0o700)
    path = directory / "owner.sock"
    birth = _dispatch_origin_birth_token(os.getpid())
    assert birth is not None
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as original:
        original.bind(str(path))
        path.chmod(0o600)
        entry = path.stat()
        descriptor = ServiceDescriptor(
            agent_id="agent",
            manifest_path=tmp_path / "manifest.json",
            runtime_session_id="runtime",
            generation_id="generation",
            service_incarnation="incarnation",
            native_session_id="native-session",
            owner_pid=os.getpid(),
            owner_birth_token=birth,
            native_pid=os.getpid(),
            native_birth_token=birth,
            socket_path=path,
            socket_device=entry.st_dev,
            socket_inode=entry.st_ino,
        )
        verify_service_socket(descriptor)
        with pytest.raises(ValueError, match="Stale or unsafe"):
            verify_service_socket(descriptor.model_copy(update={"owner_birth_token": "retired"}))
        path.unlink()
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as replacement:
            replacement.bind(str(path))
            path.chmod(0o600)
            with pytest.raises(ValueError, match="Stale or unsafe"):
                verify_service_socket(descriptor)


def test_service_owner_streams_progress_heartbeats_and_resolves_timeouts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Persist live activity, emit progress and heartbeats, and resolve layered timeouts."""

    owner, peer, manifest = _owner(tmp_path, monkeypatch)
    configured = owner.m_config.model_copy(
        update={"turn_timeout_seconds": 900.0, "inactivity_timeout_seconds": 120.0}
    )
    observed_timeouts: list[tuple[float | None, float | None]] = []

    class _StreamingPeer(_Peer):
        def prompt(
            self, prompt: str, *, execution_model: Any, operation: ServiceOperationContext
        ) -> ServicePromptResult:
            del prompt, execution_model
            observed_timeouts.append(
                (operation.turn_timeout_seconds, operation.inactivity_timeout_seconds)
            )
            operation.authorize_native_write()
            operation.confirm_native_handoff("turn-stream")
            operation.report_activity(
                ServiceTurnActivityV1(
                    phase="thinking",
                    last_activity_at_utc="2026-12-03T00:00:01.000000+00:00",
                    activity_sequence=1,
                    active_tool_count=0,
                    thought_chunks_seen=4,
                    message_chunks_seen=0,
                )
            )
            operation.report_activity(
                ServiceTurnActivityV1(
                    phase="tool_running",
                    last_activity_at_utc="2026-12-03T00:00:02.000000+00:00",
                    activity_sequence=2,
                    active_tool_count=1,
                    thought_chunks_seen=4,
                    message_chunks_seen=0,
                )
            )
            self.m_after_write.set()
            assert self.m_finish.wait(5.0)
            return ServicePromptResult(outcome="completed", native_turn_id="turn-stream")

    streaming_peer = _StreamingPeer()
    streaming_owner = ServiceOwner(configured, streaming_peer, heartbeat_interval_seconds=0.04)
    _grant(manifest, "req-stream")
    emitted: list[dict[str, Any]] = []

    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(
            streaming_owner.handle,
            ServiceRequest(
                operation="prompt",
                generation_id="generation",
                service_incarnation="incarnation",
                request_id="req-stream",
                prompt="optimize kernel",
                inactivity_timeout_seconds=45.0,
            ),
            caller_pid=os.getpid(),
            emit=emitted.append,
        )
        assert streaming_peer.m_after_write.wait(5.0)
        mid_obs = streaming_owner.observe()
        assert mid_obs.activity_phase == "tool_running"
        assert mid_obs.activity_sequence == 2
        assert mid_obs.active_tool_count == 1
        assert mid_obs.last_activity_at_utc == "2026-12-03T00:00:02.000000+00:00"
        time.sleep(0.14)
        streaming_peer.m_finish.set()
        settled = future.result(timeout=5.0)["request"]

    assert observed_timeouts == [(900.0, 45.0)]
    assert settled["state"] == "completed"
    assert settled["activity"]["phase"] == "tool_running"
    assert settled["activity"]["activity_sequence"] == 2
    progress_frames = [frame["progress"] for frame in emitted if "progress" in frame]
    heartbeat_frames = [frame["heartbeat"] for frame in emitted if "heartbeat" in frame]
    assert [frame["activity"]["phase"] for frame in progress_frames] == ["thinking", "tool_running"]
    assert len(heartbeat_frames) >= 2
    assert heartbeat_frames[-1]["activity_sequence"] == 2

    idle_obs = streaming_owner.observe()
    assert idle_obs.active_request_id is None
    assert idle_obs.activity_phase is None
    assert idle_obs.activity_sequence is None

    with pytest.raises(BackendExecutionError, match="Unexpected payload"):
        streaming_owner.handle(
            ServiceRequest(
                operation="observe",
                generation_id="generation",
                service_incarnation="incarnation",
                turn_timeout_seconds=30.0,
            ),
            caller_pid=os.getpid(),
            emit=lambda _: None,
        )


def test_service_exchange_survives_past_socket_watchdog_via_heartbeats_and_progress(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Keep a healthy long turn alive past the per-frame socket watchdog via heartbeats."""

    owner_base, _, manifest = _owner(tmp_path, monkeypatch)

    class _SlowPeer(_Peer):
        def prompt(
            self, prompt: str, *, execution_model: Any, operation: ServiceOperationContext
        ) -> ServicePromptResult:
            del prompt, execution_model
            operation.authorize_native_write()
            operation.confirm_native_handoff("turn-slow")
            operation.report_activity(
                ServiceTurnActivityV1(
                    phase="thinking",
                    last_activity_at_utc="2026-12-03T00:00:01.000000+00:00",
                    activity_sequence=1,
                    active_tool_count=0,
                    thought_chunks_seen=3,
                    message_chunks_seen=0,
                )
            )
            # Sleep > 2.5x the monkeypatched socket read watchdog while heartbeats flow.
            time.sleep(0.55)
            return ServicePromptResult(outcome="completed", native_turn_id="turn-slow")

    owner = ServiceOwner(owner_base.m_config, _SlowPeer(), heartbeat_interval_seconds=0.05)
    monkeypatch.setattr(service_runtime, "_PROMPT_SOCKET_READ_TIMEOUT", 0.2)
    _grant(manifest, "req-long")
    sock_dir = Path(f"/tmp/houmao-test-hb-{os.getpid()}-{time.monotonic_ns()}")
    sock_dir.mkdir(mode=0o700)
    sock_path = sock_dir / "owner.sock"
    birth = _dispatch_origin_birth_token(os.getpid())
    assert birth is not None
    server = service_owner._ServiceServer(sock_path, owner)
    sock_path.chmod(0o600)
    entry = sock_path.stat()
    descriptor = ServiceDescriptor(
        agent_id="agent",
        manifest_path=manifest,
        runtime_session_id="runtime",
        generation_id="generation",
        service_incarnation="incarnation",
        native_session_id="native-session",
        owner_pid=os.getpid(),
        owner_birth_token=birth,
        native_pid=os.getpid(),
        native_birth_token=birth,
        socket_path=sock_path,
        socket_device=entry.st_dev,
        socket_inode=entry.st_ino,
    )
    server_thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02})
    server_thread.start()
    session = ManagedServiceSession()
    progress_seen: list[ServiceTurnActivityV1] = []
    handoffs: list[bool] = []
    try:
        response = session._exchange(
            descriptor,
            "prompt",
            request_id="req-long",
            prompt="run long turn",
            handoff=lambda: handoffs.append(True),
            on_progress=progress_seen.append,
        )
        assert response["request"]["state"] == "completed"
        assert handoffs == [True]
        assert len(progress_seen) == 1
        assert progress_seen[0].phase == "thinking"
    finally:
        server.shutdown()
        server.server_close()
        server_thread.join(timeout=2.0)
        sock_path.unlink(missing_ok=True)
        sock_dir.rmdir()


def test_service_exchange_detects_silent_dead_owner_within_socket_watchdog(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Fail promptly when an owner stops sending frames rather than hanging indefinitely."""

    monkeypatch.setattr(service_runtime, "_PROMPT_SOCKET_READ_TIMEOUT", 0.15)
    sock_dir = Path(f"/tmp/houmao-test-dead-{os.getpid()}-{time.monotonic_ns()}")
    sock_dir.mkdir(mode=0o700)
    sock_path = sock_dir / "owner.sock"
    birth = _dispatch_origin_birth_token(os.getpid())
    assert birth is not None
    release = threading.Event()

    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as listener:
        listener.bind(str(sock_path))
        sock_path.chmod(0o600)
        listener.listen(1)
        entry = sock_path.stat()
        descriptor = ServiceDescriptor(
            agent_id="agent",
            manifest_path=tmp_path / "manifest.json",
            runtime_session_id="runtime",
            generation_id="generation",
            service_incarnation="incarnation",
            native_session_id="native-session",
            owner_pid=os.getpid(),
            owner_birth_token=birth,
            native_pid=os.getpid(),
            native_birth_token=birth,
            socket_path=sock_path,
            socket_device=entry.st_dev,
            socket_inode=entry.st_ino,
        )

        def _stall_server() -> None:
            conn, _ = listener.accept()
            with conn:
                conn.recv(4096)
                release.wait(2.0)

        thread = threading.Thread(target=_stall_server, daemon=True)
        thread.start()
        started = time.monotonic()
        try:
            with pytest.raises(BackendExecutionError, match="Service connection was lost"):
                ManagedServiceSession()._exchange(
                    descriptor, "prompt", request_id="req-dead", prompt="hello"
                )
            elapsed = time.monotonic() - started
            assert elapsed < 1.0
        finally:
            release.set()
            thread.join(timeout=2.0)
            sock_path.unlink(missing_ok=True)
            sock_dir.rmdir()


class _MultiClientPeer(_Peer):
    """Fake multi-client provider exposing structured observe() and external turn/approval state."""

    def __init__(self) -> None:
        super().__init__()
        self.m_external_turn_id: str | None = None
        self.m_approval_pending: bool = False
        self.m_can_accept_prompt_now: bool = True

    @property
    def can_accept_prompt_now(self) -> bool:
        """Expose native idle admission readiness."""

        return self.connection_ready and self.m_can_accept_prompt_now

    def observe(self) -> ManagedControlObservationV1:
        """Project multi-client native state including external turns and pending approvals."""

        return ManagedControlObservationV1(
            source="tui_native",
            freshness="current" if self.connection_ready else "unknown",
            owner_available=True,
            connection_ready=self.connection_ready,
            can_accept_prompt_now=(
                self.connection_ready
                and self.m_can_accept_prompt_now
                and self.m_external_turn_id is None
                and not self.m_approval_pending
            ),
            native_session_id=self.native_session_id,
            active_turn_id=self.m_external_turn_id,
            approval_pending=self.m_approval_pending,
            activity_phase="awaiting_permission" if self.m_approval_pending else None,
        )


def test_service_owner_admits_codex_app_server_tui_mode_and_projects_provider_observation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """ServiceOwner admits mode='tui' for codex_app_server_tui and surfaces live TUI evidence."""

    manifest = tmp_path / "manifest.json"
    manifest.write_text('{"registry_generation_id":"generation"}', encoding="utf-8")
    peer = _MultiClientPeer()
    config = ServiceOwnerConfig(
        backend="codex_app_server_tui",
        executable="unused",
        arguments=["app-server", "--listen", "unix://"],
        working_directory=tmp_path,
        home_path=tmp_path,
        environment={},
        metadata={},
        root=tmp_path,
        manifest_path=manifest,
        agent_id="agent",
        runtime_session_id="runtime",
        generation_id="generation",
        service_incarnation="incarnation",
    )
    owner = ServiceOwner(config, peer)
    observed_claims: list[tuple[str, str, str | None]] = []
    manifest_mode = "tui"

    def fake_authority(*_args: Any, **_kwargs: Any) -> Any:
        """Return a synthetic active manifest authority for claim-mode testing."""

        return SimpleNamespace(
            gateway_mode="managed",
            runtime=SimpleNamespace(session_id="runtime"),
            backend="codex_app_server_tui",
            mode=manifest_mode,
            backend_state={
                "service_incarnation": "incarnation",
                "native_session_id": "native-session",
            },
        )

    monkeypatch.setattr(runtime, "require_active_managed_control_manifest", fake_authority)
    monkeypatch.setattr(
        OwnerPromptClaim,
        "active",
        lambda self: observed_claims.append(("active", self.mode, None)) or True,
    )
    monkeypatch.setattr(
        OwnerPromptClaim,
        "handoff",
        lambda self: observed_claims.append(("handoff", self.mode, None)),
    )
    monkeypatch.setattr(
        OwnerPromptClaim,
        "finish",
        lambda self, outcome, *, evidence=None: observed_claims.append(
            ("finish", self.mode, f"{outcome}:{evidence}")
        ),
    )

    # 1. Idle observation uses source="tui_native".
    idle = owner.observe()
    assert idle.source == "tui_native"
    assert idle.connection_ready is True
    assert idle.can_accept_prompt_now is True
    assert idle.approval_pending is False
    assert idle.active_turn_id is None

    # 2. External human turn sets can_accept_prompt_now=False and exposes external active_turn_id.
    peer.m_external_turn_id = "human-turn-1"
    peer.m_can_accept_prompt_now = False
    busy = owner.observe()
    assert busy.connection_ready is True
    assert busy.can_accept_prompt_now is False
    assert busy.active_turn_id == "human-turn-1"
    assert busy.active_request_id is None

    # Prompt refuses cleanly before creating service-request.json when busy with an external turn.
    busy_dir = service_turn_dir(manifest, "req-busy")
    busy_dir.mkdir(parents=True)
    control_busy = HeadlessDispatchControl.from_callbacks(
        allowed=lambda: True,
        confirmed=lambda: None,
        deadline=time.monotonic() + 30.0,
        manifest_path=manifest,
        generation_id="generation",
    )
    control_busy.prepare_bridge_permission(busy_dir)
    with pytest.raises(BackendExecutionError, match="cannot admit"):
        owner.handle(
            ServiceRequest(
                operation="prompt",
                generation_id="generation",
                service_incarnation="incarnation",
                request_id="req-busy",
                prompt="blocked by human",
            ),
            caller_pid=os.getpid(),
            emit=lambda _: None,
        )
    assert not (busy_dir / "service-request.json").exists()

    # 3. Pending as_is approval exposes approval_pending=True and activity_phase="awaiting_permission".
    peer.m_approval_pending = True
    pending_obs = owner.observe()
    assert pending_obs.approval_pending is True
    assert pending_obs.activity_phase == "awaiting_permission"
    assert pending_obs.can_accept_prompt_now is False

    # Clear external turn and pending approval.
    peer.m_external_turn_id = None
    peer.m_approval_pending = False
    peer.m_can_accept_prompt_now = True

    # 4. Mismatched manifest mode ("service" instead of "tui") is rejected.
    manifest_mode = "service"
    wrong_dir = service_turn_dir(manifest, "req-wrong-mode")
    wrong_dir.mkdir(parents=True)
    control_wrong = HeadlessDispatchControl.from_callbacks(
        allowed=lambda: True,
        confirmed=lambda: None,
        deadline=time.monotonic() + 30.0,
        manifest_path=manifest,
        generation_id="generation",
    )
    control_wrong.prepare_bridge_permission(wrong_dir)
    with pytest.raises(BackendExecutionError, match="unavailable or revoked"):
        owner.handle(
            ServiceRequest(
                operation="prompt",
                generation_id="generation",
                service_incarnation="incarnation",
                request_id="req-wrong-mode",
                prompt="wrong mode",
            ),
            caller_pid=os.getpid(),
            emit=lambda _: None,
        )

    # 5. Matching mode="tui" admits the prompt and finishes the OwnerPromptClaim with mode="tui".
    manifest_mode = "tui"
    observed_claims.clear()
    ok_dir = service_turn_dir(manifest, "req-tui-ok")
    ok_dir.mkdir(parents=True)
    control_ok = HeadlessDispatchControl.from_callbacks(
        allowed=lambda: True,
        confirmed=lambda: None,
        deadline=time.monotonic() + 30.0,
        manifest_path=manifest,
        generation_id="generation",
    )
    control_ok.prepare_bridge_permission(ok_dir)
    peer.m_allow_write.set()
    peer.m_finish.set()
    response = owner.handle(
        ServiceRequest(
            operation="prompt",
            generation_id="generation",
            service_incarnation="incarnation",
            request_id="req-tui-ok",
            prompt="hello tui",
        ),
        caller_pid=os.getpid(),
        emit=lambda _: None,
    )
    assert response["request"]["state"] == "completed"
    assert ("active", "tui", None) in observed_claims
    assert ("handoff", "tui", None) in observed_claims
    assert ("finish", "tui", "completed:tui_native") in observed_claims


def test_detached_service_owner_starts_without_tmux_and_cleans_up_on_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Detached ServiceOwner for codex_app_server_tui never invokes tmux and records failure diagnostics."""

    home = tmp_path / "home"
    work = tmp_path / "work"
    home.mkdir(mode=0o700)
    work.mkdir(mode=0o700)
    plan = LaunchPlan(
        backend="codex_app_server_tui",
        tool="codex",
        executable="/nonexistent/codex",
        args=["app-server", "--listen", "unix://"],
        working_directory=work,
        home_path=home,
        home_env_var="CODEX_HOME",
        env={"CODEX_HOME": str(home)},
        env_var_names=["CODEX_HOME"],
        role_injection=RoleInjectionPlan(
            method="native_developer_instructions", role_name="r", prompt="role"
        ),
        metadata={
            "managed_service_identity": {
                "agent_id": "agent",
                "runtime_session_id": "runtime",
                "generation": "generation",
            },
            "codex_app_server": {
                "detected_version": "0.169.0",
                "operator_prompt_mode": "unattended",
                "multi_client": True,
            },
        },
    )

    def forbid_tmux(*_args: Any, **_kwargs: Any) -> Any:
        """Fail immediately if detached owner startup touches tmux."""

        raise AssertionError("Detached ServiceOwner must not invoke tmux")

    monkeypatch.setattr(service_runtime, "create_tmux_session", forbid_tmux)
    monkeypatch.setattr(service_runtime, "run_tmux", forbid_tmux)

    with pytest.raises(BackendExecutionError, match="invalid executable version"):
        ManagedServiceSession.from_launch_plan(
            launch_plan=plan,
            session_manifest_path=tmp_path / "manifest.json",
            provider_start=True,
        )

    failures = list((tmp_path / "service").glob("*/startup-failure.json"))
    assert len(failures) == 1
    assert json.loads(failures[0].read_text(encoding="utf-8")) == {
        "error": "ServiceStartupCompatibilityError",
        "check": "CODEX_EXECUTABLE_VERSION",
    }
    assert list((tmp_path / "service").glob("*/startup-owner.json"))
    assert not list((tmp_path / "service").glob("*/startup.json"))
    assert not list((tmp_path / "service").glob("*/descriptor.json"))
