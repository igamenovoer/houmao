"""Manager Web inspection and timing validation preserve the native surface boundary."""

from contextlib import nullcontext
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from click.testing import CliRunner
import pytest

from houmao.agents.realm_controller.backends.dsh_web import DshWebSession
from houmao.agents.realm_controller.backends.kimi_web import KimiWebSession
from houmao.agents.realm_controller.gateway_models import (
    GatewayAcceptedRequestV1,
    GatewayInterruptControlRequestV1,
    GatewayPromptControlResultV1,
)
from houmao.agents.realm_controller.managed_control import ManagedControlCapabilitiesV1
from houmao.agents.realm_controller.models import SessionEvent
from houmao.srv_ctrl.commands.agents.gateway import gateway_group
from houmao.srv_ctrl.commands.main import cli
from houmao.agents.realm_controller.manifest import write_session_manifest
from houmao.execution.tmux import TmuxServer
from houmao.srv_ctrl.commands import managed_agent_observation, managed_agents
from tests.unit.agents.realm_controller.test_dsh_web_models import _manifest
from tests.unit.agents.realm_controller.test_dsh_web_observation import _page, _state
from tests.unit.agents.realm_controller.test_gateway_support import _sample_headless_plan
from tests.unit.srv_ctrl.test_managed_agents import _observation_target


@pytest.mark.parametrize("available", [True, False])
def test_manager_native_web_detail_uses_fresh_structured_state_without_terminal_or_headless_fabrication(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    available: bool,
) -> None:
    """Native inspection reads the recorded Web owner without probing its supervisor."""

    manifest = tmp_path / "manifest.json"
    write_session_manifest(manifest, {**_manifest(tmp_path), "gateway_mode": "bare"})
    plan = replace(
        _sample_headless_plan(tmp_path), backend="dsh_web", tool="dsh", native_surface_kind="web"
    )
    target = _observation_target(manifest)
    identity = target.identity
    assert identity.transport == "web" and identity.native_surface.kind == "web"
    backend = object.__new__(DshWebSession)
    payload = _state()
    payload["interaction_waits"] = ["question"]
    payload["admission"] = {
        "ready_only": False,
        "if_no_pending": False,
        "always": True,
        "reason": "question",
    }
    monkeypatch.setattr(
        backend,
        "observe_web_state_read_only",
        Mock(return_value=payload)
        if available
        else Mock(side_effect=RuntimeError("private credential error")),
    )
    monkeypatch.setattr(backend, "observe_web_history_read_only", lambda **_: _page(1))
    open_native_adapter = Mock(
        return_value=SimpleNamespace(
            agent_id="owner",
            registry_generation_id="generation",
            execution_binding=None,
            launch_plan=plan,
            execution_scope=nullcontext,
            backend_session=backend,
        )
    )
    monkeypatch.setattr(managed_agent_observation, "resume_runtime_session", open_native_adapter)
    monkeypatch.setattr(
        TmuxServer, "observe_session", Mock(side_effect=AssertionError("Supervisor inaccessible"))
    )
    detail = managed_agents.managed_agent_detail_payload(target)
    assert detail.detail.transport == "web"
    assert detail.summary_state.availability == ("available" if available else "unavailable")
    assert detail.summary_state.turn.phase == ("blocked" if available else "unknown")
    assert detail.detail.state is not None
    assert not detail.detail.state.can_accept_prompt_now
    assert "parsed_surface" not in detail.detail.model_dump()
    assert "canonical_terminal_state_route" not in detail.detail.model_dump()
    assert "private credential" not in detail.model_dump_json()
    assert detail.summary_state.control.source == "web_native"
    if available:
        assert detail.summary_state.control.freshness == "current"
        assert detail.summary_state.control.observed_at_utc is not None
    else:
        assert detail.summary_state.control.freshness == "unknown"
        assert detail.summary_state.control.observed_at_utc is None
    open_native_adapter.assert_called_once_with(session_manifest_path=manifest, read_only=True)


def test_retired_gateway_attach_refuses_before_web_controller_resolution(monkeypatch) -> None:
    """Reject even retired timing overrides before reaching an owner or its supervisor."""

    resolver = Mock(side_effect=AssertionError("Unexpected target resolution"))
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.agents.gateway.resolve_managed_agent_target", resolver
    )
    result = CliRunner().invoke(
        cli,
        [
            "agents",
            "single",
            "--agent-id",
            "owner",
            "gateway",
            "attach",
            "--gateway-tui-watch-poll-interval-seconds",
            "0.1",
        ],
    )
    assert result.exit_code and "--no-gateway" in result.stderr
    resolver.assert_not_called()


def test_control_prompt_cli_and_bare_web_timeout_validation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`control prompt` forwards timeout flags and enforces DSH vs Kimi Web timeout support."""

    forwarded: list[dict[str, object]] = []

    def fake_prompt(target: object, **kwargs: object) -> GatewayPromptControlResultV1:
        """Capture manager prompt kwargs without touching a live runtime."""

        forwarded.append({"target": target, **kwargs})
        return GatewayPromptControlResultV1(
            admission_policy="ready_only",
            detail="Prompt dispatched.",
        )

    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.agents.core.resolve_managed_agent_target",
        lambda **_: SimpleNamespace(agent_ref="owner"),
    )
    monkeypatch.setattr("houmao.srv_ctrl.commands.agents.core.prompt_managed_agent", fake_prompt)

    runner = CliRunner()
    result = runner.invoke(
        cli,
        [
            "agents",
            "single",
            "--agent-id",
            "owner",
            "control",
            "prompt",
            "--text",
            "run long step",
            "--turn-timeout-seconds",
            "600",
            "--inactivity-timeout-seconds",
            "120",
        ],
    )
    assert result.exit_code == 0, result.output
    assert len(forwarded) == 1
    assert forwarded[0]["turn_timeout_seconds"] == 600.0
    assert forwarded[0]["inactivity_timeout_seconds"] == 120.0

    # Verify bare-mode timeout gating distinguishes DSH Web vs Kimi Web vs other modes.
    manifest = tmp_path / "manifest.json"
    write_session_manifest(manifest, {**_manifest(tmp_path), "gateway_mode": "bare"})
    target = _observation_target(manifest)
    sent_calls: list[dict[str, object]] = []

    def make_controller(backend_session: object, backend_name: str) -> SimpleNamespace:
        """Build a minimal bare local controller stub."""

        caps = ManagedControlCapabilitiesV1(
            tool="dsh" if backend_name == "dsh_web" else "kimi",
            mode="web",
            backend=backend_name,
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
        return SimpleNamespace(
            backend_session=backend_session,
            manifest_path=manifest,
            control_capabilities=lambda: caps,
            require_managed_control_owner=lambda: SimpleNamespace(
                registry_generation_id="generation", gateway_mode="bare"
            ),
            send_prompt=lambda prompt, **kw: (
                sent_calls.append({"prompt": prompt, **kw})
                or [
                    SessionEvent(
                        kind="done", message="ok", turn_index=1, payload={"outcome": "completed"}
                    )
                ]
            ),
        )

    dsh_controller = make_controller(object.__new__(DshWebSession), "dsh_web")
    monkeypatch.setattr(
        managed_agents, "_require_live_local_controller", lambda *_, **__: dsh_controller
    )
    managed_agents.prompt_managed_agent(
        target,
        prompt="dsh bare",
        turn_timeout_seconds=600.0,
        inactivity_timeout_seconds=90.0,
    )
    assert sent_calls[-1]["turn_timeout_seconds"] == 600.0
    assert sent_calls[-1]["inactivity_timeout_seconds"] == 90.0

    kimi_controller = make_controller(object.__new__(KimiWebSession), "kimi_web")
    monkeypatch.setattr(
        managed_agents, "_require_live_local_controller", lambda *_, **__: kimi_controller
    )
    managed_agents.prompt_managed_agent(
        target,
        prompt="kimi bare",
        turn_timeout_seconds=300.0,
    )
    assert sent_calls[-1]["turn_timeout_seconds"] == 300.0
    assert sent_calls[-1]["inactivity_timeout_seconds"] is None

    with pytest.raises(managed_agents.click.ClickException, match="Inactivity timeout overrides"):
        managed_agents.prompt_managed_agent(
            target,
            prompt="kimi bare bad",
            inactivity_timeout_seconds=60.0,
        )


def test_control_interrupt_cli_forwards_pause_reminders_option(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`control interrupt` and `gateway interrupt` forward `--pause-reminders/--no-pause-reminders`."""

    captured: list[dict[str, object]] = []

    def fake_interrupt(
        target: object,
        *,
        dispatch: str = "immediate",
        pause_reminders: bool = True,
    ) -> GatewayAcceptedRequestV1:
        """Capture interrupt dispatch and reminder-pause flags."""

        captured.append(
            {"target": target, "dispatch": dispatch, "pause_reminders": pause_reminders}
        )
        return GatewayAcceptedRequestV1(
            request_id="req-int",
            request_kind="interrupt",
            state="completed",
            accepted_at_utc="2026-12-04T02:00:00Z",
            queue_depth=0,
            managed_agent_instance_epoch=1,
        )

    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.agents.core.resolve_managed_agent_target",
        lambda **_: SimpleNamespace(agent_ref="owner"),
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.agents.core.interrupt_managed_agent", fake_interrupt
    )

    runner = CliRunner()
    for extra_args, expected_pause in (
        ([], True),
        (["--no-pause-reminders"], False),
        (["--pause-reminders"], True),
    ):
        res = runner.invoke(
            cli,
            ["agents", "single", "--agent-id", "owner", "control", "interrupt", *extra_args],
        )
        assert res.exit_code == 0, res.output
        assert captured[-1]["pause_reminders"] is expected_pause

    gw_captured: list[bool] = []
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.agents.gateway._resolve_gateway_command_target",
        lambda **_: SimpleNamespace(agent_ref="owner"),
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.agents.gateway.gateway_interrupt",
        lambda _target, *, pause_reminders=True: (
            gw_captured.append(pause_reminders)
            or GatewayAcceptedRequestV1(
                request_id="req-gw-int",
                request_kind="interrupt",
                state="completed",
                accepted_at_utc="2026-12-04T02:00:00Z",
                queue_depth=0,
                managed_agent_instance_epoch=1,
            )
        ),
    )
    gw_res = runner.invoke(gateway_group, ["interrupt", "--no-pause-reminders"])
    assert gw_res.exit_code == 0, gw_res.output
    assert gw_captured == [False]

    # Verify gateway_interrupt constructs GatewayInterruptControlRequestV1 accurately.
    sent_models: list[GatewayInterruptControlRequestV1] = []
    server_target = managed_agents.ManagedAgentTarget(
        mode="server",
        agent_ref="owner",
        identity=SimpleNamespace(tracked_agent_id="owner"),
        client=SimpleNamespace(
            interrupt_managed_agent_gateway=lambda _ref, model: (
                sent_models.append(model)
                or GatewayAcceptedRequestV1(
                    request_id="req-srv",
                    request_kind="interrupt",
                    state="completed",
                    accepted_at_utc="2026-12-04T02:00:00Z",
                    queue_depth=0,
                    managed_agent_instance_epoch=1,
                )
            )
        ),
    )
    managed_agents.gateway_interrupt(server_target, pause_reminders=False)
    managed_agents.gateway_interrupt(server_target)
    assert [(m.dispatch, m.pause_reminders) for m in sent_models] == [
        ("immediate", False),
        ("immediate", True),
    ]

    # Verify executor argument schema and forwarding support pause_reminders without leaking to prompt.
    from pydantic import ValidationError
    from houmao.execution.arguments import InterruptArguments, PromptArguments

    assert InterruptArguments().pause_reminders is True
    assert InterruptArguments(pause_reminders=False).pause_reminders is False
    with pytest.raises(ValidationError):
        PromptArguments(prompt="hi", pause_reminders=False)  # type: ignore[call-arg]

    exec_calls: list[tuple[str, dict[str, object]]] = []
    monkeypatch.setattr(
        managed_agents,
        "_executor_payload",
        lambda _target, op, payload: exec_calls.append((op, dict(payload))) or payload,
    )
    exec_target = managed_agents.ManagedAgentTarget(
        mode="executor",
        agent_ref="owner",
        identity=SimpleNamespace(tracked_agent_id="owner"),
    )
    managed_agents.interrupt_managed_agent(exec_target, pause_reminders=False)
    assert exec_calls == [("interrupt", {"dispatch": "immediate", "pause_reminders": False})]
