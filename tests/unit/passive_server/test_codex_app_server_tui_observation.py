"""Codex app-server TUI inspection through verified native passive-server routes."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
import logging
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from houmao.agents.realm_controller.managed_control import ManagedControlObservationV1
from houmao.agents.realm_controller.native_surface import TerminalNativeSurfaceV1
from houmao.agents.realm_controller.registry_models import (
    RegistryMailboxesV1,
    RegistryMailboxSlotV1,
)
from houmao.agents.realm_controller.run_modes import CODEX_LEGACY_TUI_TRACKING_WARNING
from houmao.passive_server.app import create_app
from houmao.passive_server.config import PassiveServerConfig
from houmao.passive_server.discovery import DiscoveredAgent, _summary_from_record
from houmao.passive_server.models import DiscoveredAgentSummary
from houmao.passive_server.service import PassiveServerService
from tests.unit.passive_server.contract_client import AdmittedPassiveClient
from tests.unit.passive_server.test_discovery import _make_record


def _codex_native_agent(tmp_path: Path) -> DiscoveredAgent:
    """Build a discovered codex_app_server_tui agent with a saved terminal handoff pane."""

    terminal = TerminalNativeSurfaceV1(tmux_session_name="HOUMAO-codex", pane_id="%5")
    manifest_path = str(tmp_path / "manifest.json")
    summary = DiscoveredAgentSummary(
        agent_id="codex-agent",
        agent_name="codex-agent",
        generation_id="generation-1",
        tool="codex",
        backend="codex_app_server_tui",
        mode="tui",
        tmux_session_name=terminal.tmux_session_name,
        manifest_path=manifest_path,
        session_root=str(tmp_path),
        has_gateway=False,
        has_mailbox=False,
        published_at=datetime.now(UTC).isoformat(),
        lease_expires_at=(datetime.now(UTC) + timedelta(hours=1)).isoformat(),
        native_surface_kind="terminal",
        native_surface=terminal,
    )
    record = SimpleNamespace(
        agent_id=summary.agent_id,
        agent_name=summary.agent_name,
        generation_id=summary.generation_id,
        mode=summary.mode,
        identity=SimpleNamespace(tool=summary.tool, backend=summary.backend),
        execution_binding=None,
        native_surface=terminal,
        runtime=SimpleNamespace(manifest_path=manifest_path),
        mailboxes=RegistryMailboxesV1(
            offline=RegistryMailboxSlotV1(revision="offline", binding=None),
            online=RegistryMailboxSlotV1(revision="online", binding=None),
        ),
        canonical_mail_identity=None,
        gateway=None,
    )
    return DiscoveredAgent(record=record, summary=summary, observed_tool_version="0.173.0")


def test_codex_app_server_tui_projects_native_state_detail_and_unavailable_handoff(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Serve native compact/detail state without AgentTuiObserver and preserve pane handoff."""

    config = PassiveServerConfig(runtime_root=tmp_path, registry_root=tmp_path / "registry")
    service = PassiveServerService(config)
    agent = _codex_native_agent(tmp_path)
    service.m_discovery.index.replace({"codex-agent": agent})

    tracker = Mock(side_effect=AssertionError("codex_app_server_tui must bypass terminal parsing"))
    monkeypatch.setattr("houmao.passive_server.observation.AgentTuiObserver", tracker)
    service.m_observation._reconcile_observers([agent])
    assert service.m_observation.get_observer("codex-agent") is None
    tracker.assert_not_called()

    monkeypatch.setattr(service.m_headless, "resolve_managed_matches", lambda _: [])
    monkeypatch.setattr(service, "_persisted_gateway_detail", lambda _: None)

    native = ManagedControlObservationV1(
        source="tui_native",
        freshness="current",
        owner_available=True,
        connection_ready=True,
        can_accept_prompt_now=True,
        native_session_id="thread-codex-1",
        terminal_attachment="attached",
    )
    manifest = SimpleNamespace(
        gateway_mode="managed",
        agent_id="codex-agent",
        registry_generation_id="generation-1",
        runtime=SimpleNamespace(execution_binding=None, session_id="runtime-session-codex"),
    )
    from tests.unit.passive_server.test_app_contracts import _stub_gateway_status

    monkeypatch.setattr(
        "houmao.passive_server.service.load_registry_mode_authority", lambda _: manifest
    )
    gateway = Mock()
    gateway.status.side_effect = lambda: _stub_gateway_status().model_copy(
        update={"observation": native}
    )
    monkeypatch.setattr(service, "_gateway_client_for_agent", lambda _: gateway)

    client = AdmittedPassiveClient(create_app(service=service, config=config))
    base = "/houmao/agents/codex-agent"

    for route in ("state", "managed-state"):
        compact = client.get(f"{base}/{route}")
        assert compact.status_code == 200
        payload = compact.json()
        assert payload["availability"] == "available"
        assert payload["identity"]["mode"] == "tui"
        assert payload["identity"]["backend"] == "codex_app_server_tui"
        assert payload["turn"]["phase"] == "ready"
        assert payload["control"]["source"] == "tui_native"
        assert payload["control"]["can_accept_prompt_now"] is True
        assert payload["control"]["terminal_attachment"] == "attached"
        assert "probe_snapshot" not in payload
        assert "parsed_surface" not in payload

    for route in ("state/detail", "managed-state/detail"):
        response = client.get(f"{base}/{route}")
        assert response.status_code == 200
        detail = response.json()
        assert detail["identity"]["mode"] == "tui"
        assert detail["identity"]["backend"] == "codex_app_server_tui"
        assert detail["identity"]["native_surface"]["pane_id"] == "%5"
        assert detail["identity"]["runtime_session_id"] == "runtime-session-codex"
        assert detail["detail"] == {"transport": "native_tui", "state": native.model_dump()}
        assert "probe_snapshot" not in detail
        assert "parsed_surface" not in detail

    for route in ("history", "managed-history", "gateway/tui/state", "gateway/tui/history"):
        response = client.get(f"{base}/{route}")
        assert response.status_code == 501
        assert "Hermes TUI" not in response.json()["detail"]
    note_response = client.post(f"{base}/gateway/tui/note-prompt", json={"prompt": "hi"})
    assert note_response.status_code == 501
    assert "Hermes TUI" not in note_response.json()["detail"]

    native = native.model_copy(
        update={
            "can_accept_prompt_now": False,
            "active_turn_id": "turn-42",
            "activity_phase": "tool_running",
            "terminal_attachment": "detached",
        }
    )
    for route in ("state", "managed-state"):
        summary = client.get(f"{base}/{route}").json()
        assert summary["availability"] == "available"
        assert summary["turn"]["phase"] == "active"
        assert summary["turn"]["active_turn_id"] == "turn-42"
        assert summary["control"]["activity_phase"] == "tool_running"
        assert summary["control"]["can_accept_prompt_now"] is False
        assert summary["control"]["terminal_attachment"] == "detached"
    active_detail = client.get(f"{base}/state/detail").json()
    assert active_detail["detail"] == {"transport": "native_tui", "state": native.model_dump()}

    native = native.model_copy(
        update={
            "approval_pending": True,
            "activity_phase": "awaiting_permission",
        }
    )
    approval_summary = client.get(f"{base}/state").json()
    assert approval_summary["turn"]["phase"] == "active"
    assert approval_summary["control"]["approval_pending"] is True
    assert approval_summary["control"]["activity_phase"] == "awaiting_permission"

    gateway.status.side_effect = OSError("app-server owner stopped")
    unavailable_compact = client.get(f"{base}/state").json()
    assert unavailable_compact["availability"] == "unavailable"
    assert unavailable_compact["turn"]["phase"] == "unknown"
    assert unavailable_compact["identity"]["native_surface"]["pane_id"] == "%5"
    assert unavailable_compact["control"]["can_accept_prompt_now"] is False
    assert unavailable_compact["control"]["terminal_attachment"] == "unverified"

    unavailable_detail = client.get(f"{base}/state/detail").json()
    assert unavailable_detail["summary_state"]["availability"] == "unavailable"
    assert unavailable_detail["identity"]["runtime_session_id"] is None
    assert unavailable_detail["identity"]["native_surface"]["pane_id"] == "%5"
    assert unavailable_detail["detail"]["transport"] == "native_tui"
    assert unavailable_detail["detail"]["state"]["can_accept_prompt_now"] is False
    assert unavailable_detail["detail"]["state"]["terminal_attachment"] == "unverified"
    tracker.assert_not_called()


def test_legacy_codex_local_interactive_logs_warning_and_serves_read_only_http_state(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Log retirement warning when attaching legacy Codex observer and serve read-only routes."""

    config = PassiveServerConfig(runtime_root=tmp_path, registry_root=tmp_path / "registry")
    service = PassiveServerService(config)
    legacy_record = _make_record(
        agent_id="codex-legacy",
        agent_name="codex-legacy",
        session_name="HOUMAO-codex-legacy",
        tool="codex",
        backend="local_interactive",
        native_surface=TerminalNativeSurfaceV1(
            tmux_session_name="HOUMAO-codex-legacy", pane_id="%9"
        ),
    )
    legacy_agent = DiscoveredAgent(
        record=legacy_record,
        summary=_summary_from_record(legacy_record),
        observed_tool_version="0.173.0",
    )
    service.m_discovery.index.replace({"codex-legacy": legacy_agent})
    monkeypatch.setattr(service.m_headless, "resolve_managed_matches", lambda _: [])
    monkeypatch.setattr(service, "_persisted_gateway_detail", lambda _: None)

    caplog.set_level(logging.WARNING, logger="houmao.passive_server.observation")
    with pytest.warns(DeprecationWarning, match="codex_app_server_tui"):
        service.m_observation._reconcile_observers([legacy_agent])

    observation_warnings = [
        record for record in caplog.records if record.name == "houmao.passive_server.observation"
    ]
    assert len(observation_warnings) == 1
    assert CODEX_LEGACY_TUI_TRACKING_WARNING in observation_warnings[0].getMessage()

    client = AdmittedPassiveClient(create_app(service=service, config=config))
    compact = client.get("/houmao/agents/codex-legacy/state")
    assert compact.status_code == 200
    assert compact.json()["agent_id"] == "codex-legacy"
    assert "probe_snapshot" not in compact.json()
    assert "parsed_surface" not in compact.json()

    detail = client.get("/houmao/agents/codex-legacy/state/detail")
    assert detail.status_code == 200
    assert detail.json()["agent_id"] == "codex-legacy"
    assert "probe_snapshot" in detail.json()
    assert "parsed_surface" in detail.json()
