"""Unit tests for manager CLI support of `codex_app_server_tui` and legacy Codex fallback."""

from __future__ import annotations

from datetime import UTC, datetime
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Literal

import click
from click.testing import CliRunner
import pytest

from houmao.agents.realm_controller.backends.codex_app_server_tui import (
    CodexAppServerTuiSession,
)
from houmao.agents.realm_controller.backends.dispatch_control import HeadlessDispatchControl
from houmao.agents.realm_controller.managed_control import (
    ManagedControlObservationV1,
    managed_control_capabilities,
)
from houmao.agents.realm_controller.manifest import (
    SessionManifestRequest,
    build_session_manifest_payload,
    load_session_manifest,
    parse_session_manifest_payload,
    write_session_manifest,
)
from houmao.agents.realm_controller.models import (
    BackendKind,
    LaunchPlan,
    RoleInjectionPlan,
    SessionControlResult,
    SessionEvent,
)
from houmao.agents.realm_controller.owner_admission import OwnerAdmissionError
from houmao.agents.realm_controller.registry_models import RegistryLifecycleV1
from houmao.agents.realm_controller.run_modes import (
    CODEX_LEGACY_TUI_TRACKING_ENV_VAR,
    CODEX_LEGACY_TUI_TRACKING_WARNING,
)
from houmao.server.models import (
    HoumaoProbeSnapshot,
    HoumaoStabilityMetadata,
    HoumaoTerminalStateResponse,
    HoumaoTrackedDiagnostics,
    HoumaoTrackedLastTurn,
    HoumaoTrackedSessionIdentity,
    HoumaoTrackedSurface,
    HoumaoTrackedTurn,
)
from houmao.srv_ctrl.commands.agents import core as agents_core
from houmao.srv_ctrl.commands.agents.core import (
    _emit_current_session_restart,
    build_local_launch_completion,
    launch_managed_agent_locally,
    render_local_launch_completion,
)
from houmao.srv_ctrl.commands.main import cli as houmao_mgr_cli
from houmao.srv_ctrl.commands import managed_agent_observation as observation_module
from houmao.srv_ctrl.commands import managed_agents as managed_agents_module
from houmao.srv_ctrl.commands.managed_agents import (
    ManagedAgentTarget,
    interrupt_managed_agent,
    managed_agent_detail_payload,
    managed_agent_state_payload,
    prompt_managed_agent,
    restart_managed_agent,
    start_managed_agent,
    stop_managed_agent,
)
from houmao.srv_ctrl.commands import project_easy as project_easy_module
from houmao.srv_ctrl.commands.renderers.agents import _agent_state_fields
from tests.unit.passive_server.test_discovery import _make_record


def _sample_codex_launch_plan(
    *,
    tmp_path: Path,
    backend: BackendKind,
) -> LaunchPlan:
    """Build a minimal Codex launch plan for CLI unit tests."""

    return LaunchPlan(
        backend=backend,
        tool="codex",
        executable="codex",
        args=[],
        working_directory=tmp_path.resolve(),
        home_env_var="CODEX_HOME",
        home_path=(tmp_path / "codex-home").resolve(),
        env={},
        env_var_names=[],
        role_injection=RoleInjectionPlan(
            method="native_developer_instructions",
            role_name="researcher",
            prompt="You are a careful researcher.",
        ),
    )


def _write_codex_manifest(
    *,
    tmp_path: Path,
    backend: BackendKind,
    gateway_mode: Literal["managed", "bare"] = "bare",
    agent_id: str = "agent-codex-1",
    agent_name: str = "codex-worker",
) -> Path:
    """Write a schema-valid Codex TUI session manifest for inspection and control tests."""

    launch_plan = _sample_codex_launch_plan(tmp_path=tmp_path, backend=backend)
    manifest_path = (tmp_path / "session-root" / "manifest.json").resolve()
    payload = build_session_manifest_payload(
        SessionManifestRequest(
            launch_plan=launch_plan,
            gateway_mode=gateway_mode,
            role_name="researcher",
            brain_manifest_path=(tmp_path / "brain_manifest.json").resolve(),
            backend_state={
                "turn_index": 0,
                "role_bootstrap_applied": True,
                "working_directory": str(tmp_path.resolve()),
                "tmux_window_name": "agent",
            },
            agent_name=agent_name,
            agent_id=agent_id,
            tmux_session_name="HOUMAO-codex-worker",
            session_id="session-codex-1",
            agent_def_dir=(tmp_path / "agent-def").resolve(),
            memory_root=(tmp_path / ".houmao" / "memory" / "agents" / agent_id).resolve(),
            memo_file=(
                tmp_path / ".houmao" / "memory" / "agents" / agent_id / "houmao-memo.md"
            ).resolve(),
            pages_dir=(tmp_path / ".houmao" / "memory" / "agents" / agent_id / "pages").resolve(),
        )
    )
    payload["registry_generation_id"] = "gen-codex-1"
    payload["runtime"]["registry_generation_id"] = "gen-codex-1"
    assert payload["tmux"] is not None
    payload["tmux"]["socket_path"] = str((tmp_path / "isolated.sock").resolve())
    payload["tmux"]["primary_window_name"] = "agent"
    write_session_manifest(manifest_path, payload)
    return manifest_path


def _target_from_manifest(
    manifest_path: Path,
    *,
    mode: Literal["local", "local_stopped", "local_degraded", "local_stale"] = "local",
    lifecycle_state: Literal["active", "stopped"] = "active",
) -> ManagedAgentTarget:
    """Build a ManagedAgentTarget backed by one synthetic manifest and registry record."""

    raw = load_session_manifest(manifest_path).payload
    manifest = parse_session_manifest_payload(raw, source=str(manifest_path))
    assert manifest.registry_generation_id is not None
    assert manifest.agent_name is not None
    assert manifest.tmux is not None
    record = _make_record(
        agent_id=manifest.agent_id,
        agent_name=manifest.agent_name,
        generation_id=manifest.registry_generation_id,
        tool=manifest.tool,
        backend=manifest.backend,
        native_surface=manifest.native_surface,
        session_name=manifest.tmux.session_name,
        manifest_path=str(manifest_path),
        session_root=str(manifest_path.parent),
    )
    now_iso = datetime.now(UTC).isoformat(timespec="seconds")
    record = record.model_copy(
        update={
            "lifecycle": RegistryLifecycleV1(
                state=lifecycle_state,
                relaunchable=True,
                state_updated_at=now_iso,
                stopped_at=now_iso if lifecycle_state == "stopped" else None,
            ),
            "terminal": record.terminal.model_copy(
                update={"socket_path": manifest.tmux.socket_path}
            ),
        }
    )
    return ManagedAgentTarget(
        mode=mode,
        agent_ref=manifest.agent_id,
        identity=managed_agents_module._identity_from_record(record, manifest=manifest),
        record=record,
    )


def _install_codex_launch_stubs(
    monkeypatch: pytest.MonkeyPatch,
    *,
    tmp_path: Path,
    manifest_path: Path,
    captured: dict[str, Any],
    startup_warnings: tuple[str, ...] = (),
) -> None:
    """Install hermetic stubs around `launch_managed_agent_locally` for Codex launch tests."""

    runtime_root = (tmp_path / "runtime").resolve()
    jobs_root = (tmp_path / "jobs").resolve()
    mailbox_root = (tmp_path / "mailbox").resolve()
    overlay_root = (tmp_path / "overlay").resolve()
    source_dir = (tmp_path / "agents").resolve()
    for directory in (runtime_root, jobs_root, mailbox_root, overlay_root, source_dir):
        directory.mkdir(parents=True, exist_ok=True)

    monkeypatch.setattr(
        agents_core,
        "ensure_project_aware_local_roots",
        lambda **kwargs: SimpleNamespace(
            runtime_root=runtime_root,
            jobs_root=jobs_root,
            mailbox_root=mailbox_root,
            overlay_root=overlay_root,
            overlay_root_source="discovered",
            overlay_discovery_mode="ancestor",
            created_overlay=False,
            project_overlay=None,
        ),
    )
    monkeypatch.setattr(
        agents_core,
        "resolve_native_launch_target",
        lambda **kwargs: SimpleNamespace(
            agent_def_dir=source_dir,
            preset=SimpleNamespace(
                tool_params={},
                tool="codex",
                skills=(),
                setup="default",
                auth="work",
                launch_overrides=None,
                operator_prompt_mode=None,
                launch_env_records=None,
                mailboxes=None,
                extra=None,
            ),
            preset_path=source_dir / "presets" / "researcher-codex-default.yaml",
            role_name="researcher",
            role_prompt="You are a careful researcher.",
            tool="codex",
        ),
    )
    monkeypatch.setattr(
        agents_core,
        "validate_brain_inputs",
        lambda *args, **kwargs: SimpleNamespace(adapter=SimpleNamespace(launch_executable="codex")),
    )
    monkeypatch.setattr(
        agents_core,
        "build_brain_home",
        lambda request: SimpleNamespace(
            manifest_path=manifest_path,
            acquired_hermes_profile=None,
        ),
    )
    monkeypatch.setattr(
        agents_core,
        "resolve_tmux_server",
        lambda *args, **kwargs: SimpleNamespace(socket_path=None, allow_start=True),
    )

    def _fake_start_runtime_session(**kwargs: Any) -> SimpleNamespace:
        """Capture resolved backend and return a minimal controller stub."""

        captured.update(kwargs)
        return SimpleNamespace(
            agent_identity="codex-worker",
            agent_id="agent-codex-1",
            tmux_session_name="HOUMAO-codex-worker",
            manifest_path=manifest_path,
            startup_warnings=startup_warnings,
        )

    monkeypatch.setattr(agents_core, "start_runtime_session", _fake_start_runtime_session)


def test_default_codex_tui_launch_selects_app_server_tui_without_warnings(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Ordinary Codex TUI launch defaults to `codex_app_server_tui` without deprecation warnings."""

    monkeypatch.delenv(CODEX_LEGACY_TUI_TRACKING_ENV_VAR, raising=False)
    manifest_path = _write_codex_manifest(tmp_path=tmp_path, backend="codex_app_server_tui")
    captured: dict[str, Any] = {}
    _install_codex_launch_stubs(
        monkeypatch,
        tmp_path=tmp_path,
        manifest_path=manifest_path,
        captured=captured,
    )

    result = launch_managed_agent_locally(
        agents="researcher",
        agent_name="codex-worker",
        agent_id="agent-codex-1",
        auth=None,
        session_name=None,
        mode="tui",
        provider="codex",
        working_directory=tmp_path,
        source_agent_def_dir=tmp_path / "agents",
        source_env={},
        headless_display_style="plain",
        headless_display_detail="concise",
        gateway_auto_attach=True,
    )

    assert captured["mode"] == "tui"
    assert captured["backend"] == "codex_app_server_tui"
    completion = build_local_launch_completion(
        launch_result=result,
        agent_name="codex-worker",
        session_name=None,
    )
    assert completion.payload["backend"] == "codex_app_server_tui"
    assert completion.payload["mode"] == "tui"
    assert "attach_command" in completion.payload
    assert "warnings" not in completion.payload


def test_env_forced_legacy_codex_launch_surfaces_retirement_warning(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Env-forced legacy Codex launch resolves `local_interactive` and prints warning to stderr."""

    manifest_path = _write_codex_manifest(tmp_path=tmp_path, backend="local_interactive")
    captured: dict[str, Any] = {}
    _install_codex_launch_stubs(
        monkeypatch,
        tmp_path=tmp_path,
        manifest_path=manifest_path,
        captured=captured,
        startup_warnings=(CODEX_LEGACY_TUI_TRACKING_WARNING,),
    )

    with caplog.at_level("WARNING"):
        result = launch_managed_agent_locally(
            agents="researcher",
            agent_name="codex-worker",
            agent_id="agent-codex-1",
            auth=None,
            session_name=None,
            mode="tui",
            provider="codex",
            working_directory=tmp_path,
            source_agent_def_dir=tmp_path / "agents",
            source_env={CODEX_LEGACY_TUI_TRACKING_ENV_VAR: "1"},
            headless_display_style="plain",
            headless_display_detail="concise",
            gateway_auto_attach=True,
        )

    assert captured["backend"] == "local_interactive"
    assert any("deprecated" in record.message.lower() for record in caplog.records)

    completion = build_local_launch_completion(
        launch_result=result,
        agent_name="codex-worker",
        session_name=None,
    )
    assert completion.payload["backend"] == "local_interactive"
    assert completion.payload["warnings"] == [CODEX_LEGACY_TUI_TRACKING_WARNING]

    from houmao.srv_ctrl.commands.output import OutputContext

    @click.command()
    def _render_cmd() -> None:
        """Render one launch completion inside a Click JSON context."""

        ctx = click.get_current_context()
        ctx.obj = {"output": OutputContext(style="json")}
        render_local_launch_completion(completion=completion)

    monkeypatch.setattr(agents_core, "_caller_has_interactive_terminal", lambda: False)
    cli_result = CliRunner().invoke(_render_cmd)
    assert cli_result.exit_code == 0
    assert CODEX_LEGACY_TUI_TRACKING_WARNING in cli_result.stderr
    parsed = json.loads(cli_result.stdout)
    assert parsed["backend"] == "local_interactive"
    assert len(parsed["warnings"]) == 1
    assert CODEX_LEGACY_TUI_TRACKING_WARNING in parsed["warnings"][0]


def test_bare_codex_app_server_tui_prompt_and_interrupt(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Bare `CodexAppServerTuiSession` wires dispatch guards for prompt and routes interrupt."""

    manifest_path = _write_codex_manifest(
        tmp_path=tmp_path, backend="codex_app_server_tui", gateway_mode="bare"
    )
    manifest = parse_session_manifest_payload(
        load_session_manifest(manifest_path).payload, source=str(manifest_path)
    )
    backend = CodexAppServerTuiSession()
    dispatch_controls: list[HeadlessDispatchControl | None] = []
    monkeypatch.setattr(
        backend,
        "configure_request_dispatch",
        lambda control: dispatch_controls.append(control),
    )
    sent_calls: list[dict[str, Any]] = []
    interrupt_calls: list[str] = []

    def _send_prompt(prompt: str, **kwargs: Any) -> list[SessionEvent]:
        """Verify dispatch guard is active while sending bare structured TUI prompt."""

        assert isinstance(dispatch_controls[-1], HeadlessDispatchControl)
        sent_calls.append({"prompt": prompt, **kwargs})
        return [
            SessionEvent(
                kind="done",
                message="Native service outcome: completed",
                turn_index=1,
                payload={"outcome": "completed", "request_id": kwargs["turn_artifact_dir_name"]},
            )
        ]

    def _interrupt() -> SessionControlResult:
        """Record bare structured TUI interrupt."""

        interrupt_calls.append("interrupt")
        return SessionControlResult(status="ok", action="interrupt", detail="Cancelled turn.")

    controller = SimpleNamespace(
        manifest_path=manifest_path,
        backend_session=backend,
        control_capabilities=lambda: managed_control_capabilities(
            tool="codex",
            mode="tui",
            backend="codex_app_server_tui",
            native_surface=manifest.native_surface,
        ),
        require_managed_control_owner=lambda: manifest,
        send_prompt=_send_prompt,
        interrupt=_interrupt,
    )
    target = ManagedAgentTarget(
        mode="local",
        agent_ref=manifest.agent_id,
        identity=_target_from_manifest(manifest_path).identity,
        controller=controller,
    )

    response = prompt_managed_agent(
        target,
        prompt="inspect git status",
        turn_timeout_seconds=120.0,
        inactivity_timeout_seconds=30.0,
    )
    assert response.success is True
    assert response.delivery_state == "completed"
    assert response.evidence_source == "tui_native"
    assert len(sent_calls) == 1
    assert sent_calls[0]["prompt"] == "inspect git status"
    assert sent_calls[0]["turn_timeout_seconds"] == 120.0
    assert sent_calls[0]["inactivity_timeout_seconds"] == 30.0
    assert str(sent_calls[0]["turn_artifact_dir_name"]).startswith("bare-")
    assert len(dispatch_controls) == 2
    assert dispatch_controls[-1] is None

    interrupt_response = interrupt_managed_agent(target)
    assert interrupt_response.success is True
    assert interrupt_response.detail == "Cancelled turn."
    assert interrupt_calls == ["interrupt"]


def test_bare_codex_app_server_tui_owner_admission_error_becomes_click_exception(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Bare `CodexAppServerTuiSession` busy/admission refusals fail cleanly with ClickException."""

    manifest_path = _write_codex_manifest(
        tmp_path=tmp_path, backend="codex_app_server_tui", gateway_mode="bare"
    )
    manifest = parse_session_manifest_payload(
        load_session_manifest(manifest_path).payload, source=str(manifest_path)
    )
    backend = CodexAppServerTuiSession()
    cleared: list[object] = []
    monkeypatch.setattr(
        backend, "configure_request_dispatch", lambda control: cleared.append(control)
    )

    def _busy_send_prompt(*args: Any, **kwargs: Any) -> list[SessionEvent]:
        """Simulate a human-turn admission refusal on bare structured TUI."""

        raise OwnerAdmissionError("busy", "Bound Codex thread is busy with an active human turn.")

    controller = SimpleNamespace(
        manifest_path=manifest_path,
        backend_session=backend,
        control_capabilities=lambda: managed_control_capabilities(
            tool="codex",
            mode="tui",
            backend="codex_app_server_tui",
            native_surface=manifest.native_surface,
        ),
        require_managed_control_owner=lambda: manifest,
        send_prompt=_busy_send_prompt,
    )
    target = ManagedAgentTarget(
        mode="local",
        agent_ref=manifest.agent_id,
        identity=_target_from_manifest(manifest_path).identity,
        controller=controller,
    )

    with pytest.raises(click.ClickException, match="active human turn"):
        prompt_managed_agent(target, prompt="hello")
    assert cleared[-1] is None


def test_codex_app_server_tui_observation_projects_native_state_without_parser(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Observation projects `tui_native` and independent `terminal_attachment` without parser fallback."""

    manifest_path = _write_codex_manifest(
        tmp_path=tmp_path, backend="codex_app_server_tui", gateway_mode="bare"
    )
    target = _target_from_manifest(manifest_path)

    def _forbid_parser(*args: Any, **kwargs: Any) -> Any:
        """Fail if observation tries to construct a terminal screen-scraping parser."""

        pytest.fail("codex_app_server_tui must never invoke SingleSessionTrackingRuntime")

    observation = ManagedControlObservationV1(
        source="tui_native",
        freshness="current",
        observed_at_utc="2026-12-04T12:00:00+00:00",
        owner_available=True,
        connection_ready=True,
        can_accept_prompt_now=True,
        service_incarnation="inc-codex-1",
        native_session_id="thread-codex-1",
        terminal_attachment="detached",
    )
    monkeypatch.setattr(observation_module, "SingleSessionTrackingRuntime", _forbid_parser)
    monkeypatch.setattr(
        observation_module,
        "_native_controller",
        lambda *_args, **_kwargs: SimpleNamespace(observe_managed_tui=lambda: observation),
    )

    detail = managed_agent_detail_payload(target)
    state = detail.summary_state

    assert detail.detail.transport == "native_tui"
    assert state.availability == "available"
    assert state.control is not None
    assert state.control.source == "tui_native"
    assert state.control.connection_ready is True
    assert state.control.terminal_attachment == "detached"
    assert state.capabilities is not None
    assert "send_keys" not in state.capabilities.operations
    assert not any(
        item.kind == "codex_legacy_tui_tracking_deprecated" for item in state.diagnostics
    )

    rendered = dict(_agent_state_fields(state.model_dump(mode="json"), owner_policy=None))
    assert rendered["evidence_source"] == "tui_native"
    assert rendered["terminal_attachment"] == "detached"

    # Stopped / unavailable structured TUI also stays native_tui with unverified attachment.
    stopped_target = _target_from_manifest(
        manifest_path, mode="local_stopped", lifecycle_state="stopped"
    )
    stopped_detail = managed_agent_detail_payload(stopped_target)
    assert stopped_detail.detail.transport == "native_tui"
    assert stopped_detail.summary_state.control is not None
    assert stopped_detail.summary_state.control.source == "tui_native"
    assert stopped_detail.summary_state.control.terminal_attachment == "unverified"


def test_legacy_codex_state_inspection_succeeds_without_env_and_surfaces_warning(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Persisted legacy Codex `local_interactive` state inspection works unset and warns operator."""

    monkeypatch.delenv(CODEX_LEGACY_TUI_TRACKING_ENV_VAR, raising=False)
    manifest_path = _write_codex_manifest(
        tmp_path=tmp_path, backend="local_interactive", gateway_mode="bare"
    )
    target = _target_from_manifest(manifest_path)

    sample_tui_state = HoumaoTerminalStateResponse(
        terminal_id="term-legacy-1",
        tracked_session=HoumaoTrackedSessionIdentity(
            tracked_session_id=target.identity.tracked_agent_id,
            session_name="HOUMAO-codex-worker",
            tool="codex",
            tmux_session_name="HOUMAO-codex-worker",
            tmux_window_name="agent",
            agent_name="codex-worker",
            agent_id="agent-codex-1",
            manifest_path=str(manifest_path),
            session_root=str(manifest_path.parent),
        ),
        diagnostics=HoumaoTrackedDiagnostics(
            availability="available",
            transport_state="tmux_up",
            process_state="tui_up",
            parse_status="parsed",
        ),
        probe_snapshot=HoumaoProbeSnapshot(
            observed_at_utc="2026-12-04T12:00:00+00:00",
            pane_id="%1",
            pane_pid=4242,
        ),
        parsed_surface=None,
        surface=HoumaoTrackedSurface(
            accepting_input="yes",
            editing_input="no",
            ready_posture="yes",
            pending_input="no",
        ),
        turn=HoumaoTrackedTurn(phase="ready"),
        last_turn=HoumaoTrackedLastTurn(
            result="none",
            source="none",
            updated_at_utc="2026-12-04T12:00:00+00:00",
        ),
        stability=HoumaoStabilityMetadata(
            signature="ready",
            stable=True,
            stable_for_seconds=2.0,
            stable_since_utc="2026-12-04T12:00:00+00:00",
        ),
        recent_transitions=[],
    )
    monkeypatch.setattr(observation_module, "_observe_tui", lambda **_: sample_tui_state)

    with caplog.at_level("WARNING"):
        state = managed_agent_state_payload(target)

    assert state.availability == "available"
    assert any(
        item.kind == "codex_legacy_tui_tracking_deprecated"
        and CODEX_LEGACY_TUI_TRACKING_WARNING in item.message
        for item in state.diagnostics
    )
    assert any("deprecated" in record.message.lower() for record in caplog.records)

    monkeypatch.setattr(
        agents_core,
        "resolve_managed_agent_target",
        lambda **kwargs: target,
    )
    cli_result = CliRunner().invoke(
        houmao_mgr_cli,
        ["--print-json", "agents", "single", "--agent-id", "agent-codex-1", "state"],
    )
    assert cli_result.exit_code == 0
    assert CODEX_LEGACY_TUI_TRACKING_WARNING in cli_result.stderr
    parsed = json.loads(cli_result.stdout)
    assert parsed["availability"] == "available"
    assert any(
        item["kind"] == "codex_legacy_tui_tracking_deprecated" for item in parsed["diagnostics"]
    )

    monkeypatch.setattr(
        agents_core,
        "resolve_current_session_managed_agent_target",
        lambda: target,
    )
    self_result = CliRunner().invoke(
        houmao_mgr_cli,
        ["--print-json", "agents", "self", "state"],
    )
    assert self_result.exit_code == 0
    assert CODEX_LEGACY_TUI_TRACKING_WARNING in self_result.stderr
    self_parsed = json.loads(self_result.stdout)
    assert self_parsed["availability"] == "available"


def test_legacy_codex_stop_succeeds_without_env_and_surfaces_warning(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Persisted legacy Codex `local_interactive` stop works unset across live, degraded, and server paths."""

    monkeypatch.delenv(CODEX_LEGACY_TUI_TRACKING_ENV_VAR, raising=False)
    manifest_path = _write_codex_manifest(tmp_path=tmp_path, backend="local_interactive")
    base_target = _target_from_manifest(manifest_path)

    # 1. Live local stop using controller warnings (single deduplicated stderr line).
    stop_calls: list[bool] = []
    controller = SimpleNamespace(
        manifest_path=manifest_path,
        launch_plan=_sample_codex_launch_plan(tmp_path=tmp_path, backend="local_interactive"),
        startup_warnings=(CODEX_LEGACY_TUI_TRACKING_WARNING,),
        consume_operation_warnings=lambda: (CODEX_LEGACY_TUI_TRACKING_WARNING,),
        stop=lambda *, force_cleanup=True: (
            stop_calls.append(force_cleanup)
            or SessionControlResult(status="ok", action="stop", detail="Stopped.")
        ),
    )
    live_target = ManagedAgentTarget(
        mode="local",
        agent_ref=base_target.agent_ref,
        identity=base_target.identity,
        controller=controller,
        record=base_target.record,
    )
    response = stop_managed_agent(live_target)
    captured = capsys.readouterr()
    assert response.success is True
    assert stop_calls == [True]
    assert captured.err.count(CODEX_LEGACY_TUI_TRACKING_WARNING) == 1

    # 2. Degraded/stale stop also succeeds without env var and warns operator.
    degraded_target = _target_from_manifest(manifest_path, mode="local_stale")
    monkeypatch.setattr(
        managed_agents_module,
        "_recover_broken_active_local_record",
        lambda _target: SimpleNamespace(
            detail="Recovered stale legacy agent.",
            manifest_path=str(manifest_path),
            session_root=str(manifest_path.parent),
        ),
    )
    degraded_response = stop_managed_agent(degraded_target)
    captured_degraded = capsys.readouterr()
    assert degraded_response.success is True
    assert CODEX_LEGACY_TUI_TRACKING_WARNING in captured_degraded.err


@pytest.mark.parametrize("target_mode", ["local", "local_stopped", "local_degraded", "local_stale"])
def test_legacy_codex_start_and_restart_reject_without_env_before_mutation(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    target_mode: Literal["local", "local_stopped", "local_degraded", "local_stale"],
) -> None:
    """Starting or restarting a legacy Codex `local_interactive` agent fails before mutating state when env is unset."""

    monkeypatch.delenv(CODEX_LEGACY_TUI_TRACKING_ENV_VAR, raising=False)
    manifest_path = _write_codex_manifest(tmp_path=tmp_path, backend="local_interactive")
    lifecycle: Literal["active", "stopped"] = (
        "stopped" if target_mode == "local_stopped" else "active"
    )
    target = _target_from_manifest(manifest_path, mode=target_mode, lifecycle_state=lifecycle)
    monkeypatch.setattr(
        managed_agents_module,
        "_recover_broken_active_local_record",
        lambda *_args, **_kwargs: pytest.fail("Legacy Codex restart must reject before recovery"),
    )
    monkeypatch.setattr(
        managed_agents_module,
        "_require_live_local_controller",
        lambda *_args, **_kwargs: pytest.fail(
            "Legacy Codex start/restart must reject before opening runtime controller"
        ),
    )
    monkeypatch.setattr(
        managed_agents_module,
        "_resume_stopped_controller_from_record",
        lambda *_args, **_kwargs: pytest.fail(
            "Legacy Codex start/restart must reject before reviving stopped controller"
        ),
    )

    with pytest.raises(click.ClickException) as exc_info:
        if target_mode == "local_stopped":
            start_managed_agent(target)
        else:
            restart_managed_agent(target)
    message = str(exc_info.value)
    assert "codex_app_server_tui" in message
    assert CODEX_LEGACY_TUI_TRACKING_ENV_VAR in message


def test_legacy_codex_restart_succeeds_with_env_and_surfaces_warning(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Setting `HOUMAO_CODEX_LEGACY_TUI_TRACKING=1` permits legacy Codex restart with a warning."""

    monkeypatch.setenv(CODEX_LEGACY_TUI_TRACKING_ENV_VAR, "1")
    manifest_path = _write_codex_manifest(tmp_path=tmp_path, backend="local_interactive")
    base_target = _target_from_manifest(manifest_path)
    restart_calls: list[str] = []
    controller = SimpleNamespace(
        manifest_path=manifest_path,
        launch_plan=_sample_codex_launch_plan(tmp_path=tmp_path, backend="local_interactive"),
        consume_operation_warnings=lambda: (CODEX_LEGACY_TUI_TRACKING_WARNING,),
        restart=lambda: (
            restart_calls.append("restart")
            or SessionControlResult(status="ok", action="relaunch", detail="Restarted legacy.")
        ),
    )
    target = ManagedAgentTarget(
        mode="local",
        agent_ref=base_target.agent_ref,
        identity=base_target.identity,
        controller=controller,
        record=base_target.record,
    )

    response = restart_managed_agent(target)
    captured = capsys.readouterr()
    assert response.success is True
    assert restart_calls == ["restart"]
    assert captured.err.count(CODEX_LEGACY_TUI_TRACKING_WARNING) == 1


def test_self_restart_gates_legacy_codex_and_surfaces_warning_when_forced(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """`agents self restart` refuses legacy Codex unset and warns when env opt-in is enabled."""

    manifest_path = _write_codex_manifest(tmp_path=tmp_path, backend="local_interactive")
    base_target = _target_from_manifest(manifest_path)
    restart_calls: list[str] = []
    controller = SimpleNamespace(
        agent_id="agent-codex-1",
        agent_identity="codex-worker",
        manifest_path=manifest_path,
        launch_plan=_sample_codex_launch_plan(tmp_path=tmp_path, backend="local_interactive"),
        consume_operation_warnings=lambda: (CODEX_LEGACY_TUI_TRACKING_WARNING,),
        restart=lambda: (
            restart_calls.append("restart")
            or SessionControlResult(status="ok", action="relaunch", detail="Refreshed legacy.")
        ),
    )
    monkeypatch.setattr(
        agents_core, "resolve_current_session_managed_agent_target", lambda: base_target
    )
    monkeypatch.setattr(
        agents_core, "_require_live_local_controller", lambda *_args, **_kwargs: controller
    )

    monkeypatch.delenv(CODEX_LEGACY_TUI_TRACKING_ENV_VAR, raising=False)
    with pytest.raises(click.ClickException) as exc_info:
        _emit_current_session_restart(None)
    assert "codex_app_server_tui" in str(exc_info.value)
    assert restart_calls == []

    monkeypatch.setenv(CODEX_LEGACY_TUI_TRACKING_ENV_VAR, "1")
    emitted: list[Any] = []
    monkeypatch.setattr(agents_core, "emit", lambda payload, **_kwargs: emitted.append(payload))

    @click.command()
    def _cmd() -> None:
        """Run current-session restart inside a Click invocation."""

        _emit_current_session_restart(None)

    cli_result = CliRunner().invoke(_cmd)
    assert cli_result.exit_code == 0
    assert restart_calls == ["restart"]
    assert cli_result.stderr.count(CODEX_LEGACY_TUI_TRACKING_WARNING) == 1
    assert len(emitted[0]["warnings"]) == 1
    assert CODEX_LEGACY_TUI_TRACKING_WARNING in emitted[0]["warnings"][0]


def test_project_easy_get_surfaces_legacy_codex_warning_without_env(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """`project agents get` succeeds without env var on legacy Codex and surfaces deprecation warning."""

    monkeypatch.delenv(CODEX_LEGACY_TUI_TRACKING_ENV_VAR, raising=False)
    manifest_path = _write_codex_manifest(tmp_path=tmp_path, backend="local_interactive")
    target = _target_from_manifest(manifest_path)
    overlay = SimpleNamespace(
        project_root=tmp_path.resolve(), overlay_root=(tmp_path / ".houmao").resolve()
    )
    roots = SimpleNamespace(
        project_overlay=overlay,
        overlay_root=overlay.overlay_root,
        overlay_root_source="discovered",
        overlay_discovery_mode="ancestor",
    )

    monkeypatch.setattr(project_easy_module, "_resolve_existing_project_roots", lambda: roots)
    monkeypatch.setattr(project_easy_module, "list_specialists", lambda **_: [])
    monkeypatch.setattr(project_easy_module, "resolve_managed_agent_target", lambda **_: target)
    monkeypatch.setattr(project_easy_module, "_manifest_belongs_to_overlay", lambda **_: True)
    monkeypatch.setattr(
        project_easy_module,
        "_instance_payload",
        lambda **_: {"name": "codex-worker", "backend": "local_interactive"},
    )
    monkeypatch.setattr(project_easy_module, "_selected_overlay_detail", lambda *_: "discovered")

    cli_result = CliRunner().invoke(
        houmao_mgr_cli,
        ["--print-json", "project", "agents", "get", "--name", "codex-worker"],
    )
    assert cli_result.exit_code == 0
    assert CODEX_LEGACY_TUI_TRACKING_WARNING in cli_result.stderr
    parsed = json.loads(cli_result.stdout)
    assert parsed["backend"] == "local_interactive"
    assert len(parsed["warnings"]) == 1
    assert CODEX_LEGACY_TUI_TRACKING_WARNING in parsed["warnings"][0]


def test_project_easy_launch_defaults_codex_tui_to_app_server_and_rejects_parser_timings(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """`project agents launch` selects `codex_app_server_tui` and rejects parser timing overrides."""

    monkeypatch.delenv(CODEX_LEGACY_TUI_TRACKING_ENV_VAR, raising=False)
    overlay = SimpleNamespace(
        project_root=tmp_path.resolve(),
        overlay_root=(tmp_path / ".houmao").resolve(),
    )
    specialist = SimpleNamespace(
        name="codex-coder",
        tool="codex",
        provider="codex",
        launch_payload={},
        resolved_preset_path=lambda _overlay: tmp_path / "preset.yaml",
    )

    monkeypatch.setattr(
        project_easy_module, "_ensure_project_overlay", lambda *, project_dir=None: overlay
    )
    monkeypatch.setattr(project_easy_module, "_load_specialist_or_click", lambda **_: specialist)
    monkeypatch.setattr(
        project_easy_module,
        "materialize_project_agent_catalog_projection",
        lambda _overlay: tmp_path / "agents",
    )
    monkeypatch.setattr(
        agents_core,
        "ensure_project_aware_local_roots",
        lambda **kwargs: SimpleNamespace(
            runtime_root=tmp_path / "runtime",
            jobs_root=tmp_path / "jobs",
            mailbox_root=tmp_path / "mailbox",
            overlay_root=overlay.overlay_root,
            overlay_root_source="discovered",
            overlay_discovery_mode="ancestor",
            created_overlay=False,
            project_overlay=None,
        ),
    )
    monkeypatch.setattr(
        agents_core,
        "resolve_native_launch_target",
        lambda **kwargs: SimpleNamespace(
            agent_def_dir=tmp_path / "agents",
            preset=SimpleNamespace(
                tool_params={},
                tool="codex",
                skills=(),
                setup="default",
                auth="work",
                launch_overrides=None,
                operator_prompt_mode=None,
                launch_env_records=None,
                mailboxes=None,
                extra=None,
            ),
            preset_path=tmp_path / "preset.yaml",
            role_name="codex-coder",
            role_prompt="You are a coder.",
            tool="codex",
        ),
    )
    monkeypatch.setattr(
        agents_core,
        "validate_brain_inputs",
        lambda *args, **kwargs: pytest.fail(
            "Parser timing override on codex_app_server_tui must fail before brain validation"
        ),
    )

    cli_result = CliRunner().invoke(
        houmao_mgr_cli,
        [
            "project",
            "agents",
            "launch",
            "--specialist",
            "codex-coder",
            "--name",
            "codex-worker",
            "--gateway-tui-watch-poll-interval-seconds",
            "0.25",
        ],
    )
    assert cli_result.exit_code != 0
    assert "codex_app_server_tui" in cli_result.output
    assert "parser timing overrides" in cli_result.output
