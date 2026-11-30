"""Manager Web inspection and timing validation preserve the native surface boundary."""

from contextlib import nullcontext
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from click.testing import CliRunner
import pytest

from houmao.agents.realm_controller.backends.dsh_web import DshWebSession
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
