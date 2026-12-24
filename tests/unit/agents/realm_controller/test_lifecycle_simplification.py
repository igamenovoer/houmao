"""Unit tests for simplified managed-agent lifecycle states, create, rebuild, start, and restart."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from importlib import resources
import json
from pathlib import Path
from typing import Any, Literal

import jsonschema
import pytest
from pydantic import ValidationError

from houmao.agents.agent_workspace import ensure_agent_memory, resolve_agent_memory
from houmao.agents.brain_builder import BuildRequest, build_brain_home
from houmao.agents.dsh_credentials import DshCredentialRoles, write_dsh_credential_roles
from houmao.agents.mailbox_runtime_models import (
    FilesystemMailboxDeclarativeConfig,
    MailboxesDeclarativeConfig,
)
from houmao.agents.realm_controller import runtime as runtime_module
from houmao.agents.realm_controller.backends.codex_app_server_tui import (
    CodexAppServerTuiSession,
    CodexAppServerTuiSessionState,
)
from houmao.agents.realm_controller.backends.dsh_web import (
    DshWebSession,
    DshWebSessionState,
)
from houmao.agents.realm_controller.backends.headless_base import HeadlessSessionState
from houmao.agents.realm_controller.backends.hermes_tui import (
    HermesTuiSession,
    HermesTuiSessionState,
)
from houmao.agents.realm_controller.backends.kimi_web import (
    KimiWebSession,
    KimiWebSessionState,
)
from houmao.agents.realm_controller.backends.service_runtime import (
    ManagedServiceSession,
    ManagedServiceSessionState,
)
from houmao.agents.realm_controller.boundary_models import SessionManifestTmuxSectionV1
from houmao.agents.realm_controller.errors import SessionManifestError
from houmao.agents.realm_controller.gateway_access_runtime import gateway_access_for_manifest
from houmao.agents.realm_controller.gateway_models import (
    BlueprintGatewayDefaults,
)
from houmao.agents.realm_controller.gateway_storage import (
    gateway_paths_from_manifest_path,
    load_gateway_desired_config,
    load_gateway_manifest,
    persist_gateway_desired_config,
    read_gateway_mail_notifier_record,
)
from houmao.agents.realm_controller.manifest import (
    SessionManifestRequest,
    build_session_manifest_payload,
    default_manifest_path,
    load_session_manifest,
    parse_session_manifest_payload,
    write_session_manifest,
)
from houmao.agents.realm_controller.models import (
    BackendKind,
    GatewayControlResult,
    LaunchPlan,
    RelaunchChatSessionSelection,
    RoleInjectionPlan,
    SessionControlResult,
)
from houmao.agents.realm_controller.registry_models import (
    ManagedAgentRegistryRecordV3,
    RegistryIdentityV1,
    RegistryLifecycleV1,
    RegistryLivenessV1,
    RegistryMailboxSlotV1,
    RegistryMailboxesV1,
    RegistryRuntimeV1,
    RegistryTerminalV2,
)
from houmao.agents.realm_controller.registry_storage import (
    load_managed_agent_record_by_agent_id,
    managed_lifecycle_lock,
    publish_live_agent_record,
    resolve_live_agent_record,
)
from houmao.agents.realm_controller.run_modes import mode_for_backend
from houmao.agents.realm_controller.runtime import (
    _STOPPED_SESSION_RELAUNCH_BACKENDS,
    _create_backend_session,
    build_prepared_backend_state,
    prepare_runtime_session,
    rebuild_stopped_session,
    resume_stopped_runtime_session,
)
from houmao.execution.context import execution_read_only_scope, observed_local_binding
from houmao.gateway.plugins import GatewayPluginConfiguration, PluginInstanceConfiguration
from houmao.mailbox.registry_config import associate_registry_store
from houmao.server.models import HoumaoManagedAgentIdentity


def _write(path: Path, text: str) -> None:
    """Create parent directories and write UTF-8 text."""

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _seed_claude_agent_defs(agent_def_dir: Path) -> None:
    """Create a minimal real Claude agent-definition tree suitable for build_brain_home."""

    _write(
        agent_def_dir / "tools/claude/adapter.yaml",
        """
schema_version: 1
tool: claude
home_selector:
  env_var: CLAUDE_CONFIG_DIR
launch:
  executable: claude
  args: []
  default_tool_params: {}
  env_injection:
    mode: export_from_env_file
setup_projection:
  destination: .
skills_projection:
  destination: skills
  mode: symlink
auth_projection:
  files_dir: files
  file_mappings: []
  env:
    source: env/vars.env
    allowlist:
      - ANTHROPIC_API_KEY
""".strip()
        + "\n",
    )
    _write(agent_def_dir / "tools/claude/setups/default/settings.json", '{"theme": "v1"}\n')
    _write(agent_def_dir / "tools/claude/setups/updated/settings.json", '{"theme": "v2"}\n')
    _write(
        agent_def_dir / "tools/claude/auth/personal-a/env/vars.env",
        "ANTHROPIC_API_KEY=synthetic-test-key\n",
    )
    _write(agent_def_dir / "skills/skill-a/SKILL.md", "# skill-a\n")
    _write(agent_def_dir / "skills/skill-b/SKILL.md", "# skill-b\n")
    _write(agent_def_dir / "roles/reviewer/system-prompt.md", "Original reviewer prompt\n")


def _seed_web_brain_manifest(tmp_path: Path, *, tool: str = "dsh") -> Path:
    """Create a synthetic brain manifest for Web mode tests."""

    env_file = tmp_path / "vars.env"
    env_file.write_text(
        "DEEPSEEK_BASE_URL_ANTHROPIC=https://api.deepseek.example/anthropic\n"
        "DEEPSEEK_API_KEY=synthetic-key\n",
        encoding="utf-8",
    )
    env_file.chmod(0o600)
    if tool == "dsh":
        write_dsh_credential_roles(
            env_file, DshCredentialRoles("DEEPSEEK_BASE_URL_ANTHROPIC", "DEEPSEEK_API_KEY")
        )
    home_dir = tmp_path / "web-home"
    (home_dir / "skills").mkdir(parents=True, exist_ok=True)
    if tool == "dsh":
        (home_dir / "houmao-tool-params.yaml").write_text(
            "\n".join(
                [
                    "provider:",
                    "  adapter: deepseek",
                    "  protocol: messages",
                    "  route: deepseek-official",
                    "  base_url_env: DEEPSEEK_BASE_URL_ANTHROPIC",
                    "  api_key_env: DEEPSEEK_API_KEY",
                    "models:",
                    "  - id: model-a",
                    "    context_window: 8192",
                    "    max_output_tokens: 512",
                    "    reasoning_efforts: false",
                    "skill_roots: []",
                    "mcp_servers: []",
                ]
            )
            + "\n",
            encoding="utf-8",
        )
    env_var = "DSH_HOME" if tool == "dsh" else "KIMI_CODE_HOME"
    fake_bin = tmp_path / "bin" / tool
    fake_bin.parent.mkdir(parents=True, exist_ok=True)
    fake_bin.write_text(
        f"#!/bin/sh\necho '{tool} 0.2.2'\n",
        encoding="utf-8",
    )
    fake_bin.chmod(0o755)
    executable = str(fake_bin)
    manifest_path = tmp_path / f"{tool}-brain.yaml"
    manifest_path.write_text(
        "\n".join(
            [
                "schema_version: 3",
                "inputs:",
                f"  tool: {tool}",
                "  skills: []",
                "  setup: default",
                "  auth: default",
                "  adapter_path: /tmp/tool-adapter.yaml",
                "  preset_path: null",
                "runtime:",
                f"  runtime_root: {tmp_path}",
                f"  home_id: {tool}-home",
                f"  home_path: {home_dir}",
                f"  launch_helper: {home_dir / 'launch.sh'}",
                f"  launch_executable: {executable}",
                "  launch_home_selector:",
                f"    env_var: {env_var}",
                f"    value: {home_dir}",
                "  launch_contract:",
                "    adapter_defaults:",
                "      args: []",
                "      tool_params: {}",
                "    requested_overrides:",
                "      preset: null",
                "      direct: null",
                "    tool_metadata:",
                "      tool_params: {}",
                "    construction_provenance:",
                "      adapter_path: /tmp/tool-adapter.yaml",
                "      preset_path: null",
                "      preset_overrides_present: false",
                "      direct_overrides_present: false",
                "credentials:",
                f"  auth_path: {tmp_path / 'auth'}",
                "  projected_files: []",
                "  env_contract:",
                f"    source_file: {env_file}",
                "    allowlisted_env_vars:",
                "      - DEEPSEEK_BASE_URL_ANTHROPIC",
                "      - DEEPSEEK_API_KEY",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    return manifest_path


class _FakeRevivalHeadlessSession:
    """In-memory stand-in for HeadlessInteractiveSession verifying start/restart semantics."""

    def __init__(
        self,
        *,
        tmux_session_name: str,
        launch_plan: LaunchPlan,
        fail_relaunch: bool = False,
    ) -> None:
        self.backend = launch_plan.backend
        self.m_launch_plan = launch_plan
        self.m_fail_relaunch = fail_relaunch
        self.m_prepared_revival_sessions: list[str] = []
        self.m_relaunch_chat_sessions: list[RelaunchChatSessionSelection | None] = []
        self.m_terminated = 0
        self.m_force_cleanup = False
        self.state = HeadlessSessionState(
            session_id=None,
            turn_index=0,
            role_bootstrap_applied=False,
            working_directory=str(launch_plan.working_directory),
            tmux_session_name=tmux_session_name,
            tmux_window_name="agent",
            tmux_window_id="@1",
            tmux_pane_id="%1",
        )

    def configure_stop_force_cleanup(self, *, force_cleanup: bool) -> None:
        self.m_force_cleanup = force_cleanup

    def set_tmux_binding(
        self, binding: SessionManifestTmuxSectionV1, repair: object = None
    ) -> None:
        del repair
        self.state.tmux_session_name = binding.session_name
        self.state.tmux_window_name = binding.primary_window_name
        self.state.tmux_window_id = binding.primary_window_id
        self.state.tmux_pane_id = binding.primary_pane_id

    def prepare_stopped_revival(self, *, tmux_session_name: str) -> None:
        self.m_prepared_revival_sessions.append(tmux_session_name)
        self.state.tmux_session_name = tmux_session_name
        self.state.tmux_window_name = "agent"
        self.state.tmux_window_id = "@9"
        self.state.tmux_pane_id = "%9"

    def update_launch_plan(self, launch_plan: LaunchPlan) -> None:
        self.m_launch_plan = launch_plan

    def relaunch(
        self, *, chat_session: RelaunchChatSessionSelection | None = None
    ) -> SessionControlResult:
        self.m_relaunch_chat_sessions.append(chat_session)
        if self.m_fail_relaunch:
            return SessionControlResult(
                status="error",
                action="relaunch",
                detail="synthetic backend startup failure",
            )
        return SessionControlResult(status="ok", action="relaunch", detail="started")

    def terminate(self) -> SessionControlResult:
        self.m_terminated += 1
        return SessionControlResult(status="ok", action="terminate", detail="stopped")

    def close(self) -> None:
        return None


# ---------------------------------------------------------------------------
# Task 1.1: LifecycleState & JSON schema simplification
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("state", "relaunchable", "stop_reason"),
    [
        ("active", True, None),
        ("stopped", True, "created"),
        ("stopped", True, "rebuilt"),
        ("stopped", True, "operator_stop"),
        ("retired", False, "removed"),
    ],
)
def test_registry_lifecycle_states_validate_active_stopped_and_retired(
    tmp_path: Path,
    state: Literal["active", "stopped", "retired"],
    relaunchable: bool,
    stop_reason: str | None,
) -> None:
    """Validate active, stopped (created/rebuilt/operator_stop), and retired records."""

    now = datetime.now(UTC)
    now_iso = now.isoformat(timespec="seconds")
    record = ManagedAgentRegistryRecordV3(
        agent_name="HOUMAO-reviewer",
        agent_id="reviewer-1",
        generation_id="gen-1",
        mode="web" if state != "active" else "headless",
        identity=RegistryIdentityV1(
            backend="dsh_web" if state != "active" else "claude_headless",
            tool="dsh" if state != "active" else "claude",
        ),
        native_surface=None,
        lifecycle=RegistryLifecycleV1(
            state=state,
            relaunchable=relaunchable,
            state_updated_at=now_iso,
            stopped_at=now_iso if state != "active" else None,
            stop_reason=stop_reason,
        ),
        runtime=RegistryRuntimeV1(
            manifest_path=str(tmp_path / "manifest.json"),
            session_root=str(tmp_path),
            agent_def_dir=str(tmp_path / "defs"),
        ),
        terminal=RegistryTerminalV2(
            current_session_name="HOUMAO-reviewer" if state == "active" else None,
            last_session_name="HOUMAO-reviewer",
            socket_path=str(tmp_path / "tmux.sock"),
        ),
        liveness=(
            RegistryLivenessV1(
                published_at=now_iso,
                lease_expires_at=(now + timedelta(hours=1)).isoformat(timespec="seconds"),
            )
            if state == "active"
            else None
        ),
        gateway=None,
        mailboxes=RegistryMailboxesV1(
            offline=RegistryMailboxSlotV1(revision="offline-empty", binding=None),
            online=RegistryMailboxSlotV1(revision="online-empty", binding=None),
        ),
        canonical_mail_identity=None,
    )
    schemas_dir = resources.files("houmao.agents.realm_controller.schemas")
    registry_schema = json.loads(
        (schemas_dir / "managed_agent_registry_record.v5.schema.json").read_text(encoding="utf-8")
    )
    jsonschema.validate(record.model_dump(mode="json"), registry_schema)
    assert record.lifecycle.state == state
    assert record.lifecycle.stop_reason == stop_reason


def test_relaunching_lifecycle_state_is_rejected_everywhere() -> None:
    """Reject retired `relaunching` across registry models, server models, and JSON schemas."""

    now_iso = datetime.now(UTC).isoformat(timespec="seconds")
    with pytest.raises(ValidationError):
        RegistryLifecycleV1.model_validate(
            {
                "state": "relaunching",
                "relaunchable": True,
                "state_updated_at": now_iso,
            }
        )

    with pytest.raises(ValidationError):
        HoumaoManagedAgentIdentity.model_validate(
            {
                "tracked_agent_id": "agent-1",
                "transport": "headless",
                "tool": "claude",
                "lifecycle_state": "relaunching",
            }
        )

    schemas_dir = resources.files("houmao.agents.realm_controller.schemas")
    v5_schema = json.loads(
        (schemas_dir / "managed_agent_registry_record.v5.schema.json").read_text(encoding="utf-8")
    )
    assert v5_schema["$defs"]["RegistryLifecycleV1"]["properties"]["state"]["enum"] == [
        "active",
        "stopped",
        "retired",
    ]
    ext_schema = json.loads(
        (schemas_dir / "external_managed_agent_registry_record.v1.schema.json").read_text(
            encoding="utf-8"
        )
    )
    ext_enum = ext_schema["$defs"]["HoumaoManagedAgentIdentity"]["properties"]["lifecycle_state"][
        "anyOf"
    ][0]["enum"]
    assert ext_enum == ["active", "stopped", "retired"]


# ---------------------------------------------------------------------------
# Task 1.2 & Task 2.3: Prepared manifest contract & backend state builder
# ---------------------------------------------------------------------------


def _sample_launch_plan(
    tmp_path: Path,
    *,
    tool: str,
    backend: BackendKind,
    socket_path: str,
) -> LaunchPlan:
    """Build a valid LaunchPlan for any backend in `_STOPPED_SESSION_RELAUNCH_BACKENDS`."""

    home = (tmp_path / f"home-{backend}").resolve()
    home.mkdir(parents=True, exist_ok=True)
    workdir = (tmp_path / "work").resolve()
    workdir.mkdir(parents=True, exist_ok=True)
    env_vars = {
        "claude": "CLAUDE_CONFIG_DIR",
        "codex": "CODEX_HOME",
        "kimi": "KIMI_CODE_HOME",
        "dsh": "DSH_HOME",
        "hermes": "HERMES_HOME",
    }
    home_env_var = env_vars[tool]
    mode = mode_for_backend(backend)
    native_surface_kind = "web" if mode == "web" else ("terminal" if mode == "tui" else None)
    binding = observed_local_binding(
        working_directory=workdir,
        runtime_root=(tmp_path / "runtime").resolve(),
        registry_root=(tmp_path / "registry").resolve(),
        tmux_socket=socket_path,
    )
    return LaunchPlan(
        backend=backend,
        native_surface_kind=native_surface_kind,
        tool=tool,
        executable="/bin/true",
        args=[],
        working_directory=workdir,
        home_env_var=home_env_var,
        home_path=home,
        env={home_env_var: str(home)},
        env_var_names=[home_env_var],
        role_injection=RoleInjectionPlan(
            method="bootstrap_message",
            role_name="reviewer",
            prompt="Review carefully",
        ),
        metadata={"tmux_socket_path": socket_path},
        execution_binding=binding,
    )


@pytest.mark.parametrize(
    ("tool", "backend"),
    [
        ("claude", "local_interactive"),
        ("codex", "codex_headless"),
        ("claude", "claude_headless"),
        ("kimi", "kimi_headless"),
        ("dsh", "dsh_headless"),
        ("hermes", "hermes_headless"),
        ("codex", "codex_app_server_tui"),
        ("hermes", "hermes_tui"),
        ("dsh", "dsh_web"),
        ("kimi", "kimi_web"),
        ("codex", "codex_app_server"),
        ("dsh", "dsh_acp"),
        ("kimi", "kimi_acp"),
        ("hermes", "hermes_service"),
    ],
)
def test_prepared_manifest_and_backend_revival_cover_every_supported_backend(
    tmp_path: Path,
    tool: str,
    backend: BackendKind,
) -> None:
    """Validate prepared backend_state, manifest persistence, and stopped_revival construction."""

    socket_path = str((tmp_path / "tmux.sock").resolve())
    plan = _sample_launch_plan(tmp_path, tool=tool, backend=backend, socket_path=socket_path)
    session_id = f"{backend}-session-1"
    generation_id = "gen-prepared-1"
    tmux_name = f"HOUMAO-reviewer-{backend}"

    backend_state = build_prepared_backend_state(
        launch_plan=plan,
        role_name="reviewer",
        session_id=session_id,
        generation_id=generation_id,
        tmux_session_name=tmux_name,
        tmux_socket_path=socket_path,
    )
    assert backend_state["prepared"] is True

    tmux_binding = SessionManifestTmuxSectionV1(
        session_name=tmux_name,
        socket_path=socket_path,
        primary_window_role=(
            "supervisor_logs" if plan.mode in {"service", "web"} else "managed_agent_surface"
        ),
    )
    payload = build_session_manifest_payload(
        SessionManifestRequest(
            launch_plan=plan,
            role_name="reviewer",
            brain_manifest_path=tmp_path / "brain.yaml",
            backend_state=backend_state,
            agent_name="reviewer",
            agent_id="agent-prepared-1",
            tmux_session_name=tmux_name,
            session_id=session_id,
            registry_generation_id=generation_id,
            agent_def_dir=tmp_path / "defs",
            tmux_binding=tmux_binding,
            has_started=False,
        )
    )
    assert payload["runtime"]["has_started"] is False
    assert payload["native_surface"] is None

    manifest_path = default_manifest_path(tmp_path / "runtime", backend, session_id)
    write_session_manifest(manifest_path, payload)
    loaded = load_session_manifest(manifest_path)
    parsed = parse_session_manifest_payload(loaded.payload, source=str(manifest_path))
    assert parsed.runtime.has_started is False
    assert parsed.native_surface is None
    assert parsed.is_prepared_backend_state is True

    # Verify JSON schema accepts prepared manifest (including runtime.has_started=False).
    schemas_dir = resources.files("houmao.agents.realm_controller.schemas")
    manifest_schema = json.loads(
        (schemas_dir / "session_manifest.v6.schema.json").read_text(encoding="utf-8")
    )
    schema_payload = json.loads(json.dumps(loaded.payload))
    schema_payload["runtime"].pop("launch_environment_file", None)
    jsonschema.validate(schema_payload, manifest_schema)

    # Verify _create_backend_session(..., stopped_revival=True) constructs cleanly without spawning.
    with execution_read_only_scope(True):
        session = _create_backend_session(
            launch_plan=plan,
            role_name="reviewer",
            role_prompt="Review carefully",
            agent_def_dir=None,
            cao_profile_store_dir=None,
            resume_state=parsed,
            session_manifest_path=manifest_path,
            agent_identity=f"{tmux_name}-revived",
            stopped_revival=True,
        )
    if backend == "codex_app_server_tui":
        assert isinstance(session, CodexAppServerTuiSession)
        assert session.state.prepared is True
        assert session.state.tmux_session_name == f"{tmux_name}-revived"
        assert session.terminate().status == "ok"
    elif backend == "hermes_tui":
        assert isinstance(session, HermesTuiSession)
        assert session.state.prepared is True
        assert session.state.session_name == f"{tmux_name}-revived"
        assert session.terminate().status == "ok"
    elif backend == "dsh_web":
        assert isinstance(session, DshWebSession)
        assert session.state.prepared is True
        assert session.state.tmux_session_name == f"{tmux_name}-revived"
        assert session.terminate().status == "ok"
    elif backend == "kimi_web":
        assert isinstance(session, KimiWebSession)
        assert session.state.prepared is True
        assert session.state.tmux_session_name == f"{tmux_name}-revived"
        assert session.terminate().status == "ok"
    elif plan.mode == "service":
        assert isinstance(session, ManagedServiceSession)
        assert session.state.prepared is True
        assert session.state.tmux_session_name == f"{tmux_name}-revived"
        assert session.terminate().status == "ok"


def test_prepared_backend_state_covers_complete_revivable_set_and_rejects_cao_rest(
    tmp_path: Path,
) -> None:
    """Reject unsupported non-revivable backends like `cao_rest`."""

    assert _STOPPED_SESSION_RELAUNCH_BACKENDS == frozenset(
        {
            "local_interactive",
            "codex_headless",
            "claude_headless",
            "kimi_headless",
            "dsh_headless",
            "hermes_headless",
            "codex_app_server_tui",
            "hermes_tui",
            "dsh_web",
            "kimi_web",
            "codex_app_server",
            "dsh_acp",
            "kimi_acp",
            "hermes_service",
        }
    )
    socket_path = str((tmp_path / "tmux.sock").resolve())
    plan = replace(
        _sample_launch_plan(
            tmp_path, tool="claude", backend="local_interactive", socket_path=socket_path
        ),
        backend="cao_rest",
    )
    with pytest.raises(SessionManifestError, match="Prepared backend state is only supported"):
        build_prepared_backend_state(
            launch_plan=plan,
            role_name="reviewer",
            session_id="cao-1",
            generation_id="gen-1",
            tmux_session_name="HOUMAO-cao",
            tmux_socket_path=socket_path,
        )


def test_manifest_defaults_missing_has_started_to_true_and_guards_web_transitions(
    tmp_path: Path,
) -> None:
    """Permit prepared->live Web transition while preserving live->live immutability."""

    socket_path = str((tmp_path / "tmux.sock").resolve())
    plan = _sample_launch_plan(tmp_path, tool="dsh", backend="dsh_web", socket_path=socket_path)
    session_id = "dsh_web-session-1"
    tmux_binding = SessionManifestTmuxSectionV1(
        session_name="HOUMAO-web",
        socket_path=socket_path,
        primary_window_role="supervisor_logs",
    )
    prepared_payload = build_session_manifest_payload(
        SessionManifestRequest(
            launch_plan=plan,
            role_name="reviewer",
            brain_manifest_path=tmp_path / "brain.yaml",
            backend_state=build_prepared_backend_state(
                launch_plan=plan,
                role_name="reviewer",
                session_id=session_id,
                generation_id="gen-1",
                tmux_session_name="HOUMAO-web",
                tmux_socket_path=socket_path,
            ),
            agent_name="reviewer",
            agent_id="web-agent-1",
            tmux_session_name="HOUMAO-web",
            session_id=session_id,
            registry_generation_id="gen-1",
            agent_def_dir=tmp_path / "defs",
            tmux_binding=tmux_binding,
            has_started=False,
        )
    )
    manifest_path = default_manifest_path(tmp_path / "runtime", "dsh_web", session_id)
    write_session_manifest(manifest_path, prepared_payload)

    # First prepared -> live transition succeeds.
    live_identity_1 = {
        "protocol_version": 1,
        "agent_id": "web-agent-1",
        "runtime_session_id": session_id,
        "generation": "gen-2",
        "host_incarnation": "host-1",
        "native_session_id": "native-1",
        "agent_incarnation": "agent-inc-1",
    }
    live_payload_1 = build_session_manifest_payload(
        SessionManifestRequest(
            launch_plan=plan,
            role_name="reviewer",
            brain_manifest_path=tmp_path / "brain.yaml",
            backend_state={
                "origin": "http://127.0.0.1:41234",
                "browser_url": "http://127.0.0.1:41234",
                "web_identity": live_identity_1,
                "turn_index": 0,
                "tmux_session_name": "HOUMAO-web",
                "tmux_pane_id": "%2",
                "tmux_window_id": "@2",
            },
            agent_name="reviewer",
            agent_id="web-agent-1",
            tmux_session_name="HOUMAO-web",
            session_id=session_id,
            registry_generation_id="gen-2",
            agent_def_dir=tmp_path / "defs",
            has_started=True,
        )
    )
    write_session_manifest(
        manifest_path,
        live_payload_1,
        expected_registry_generation_id="gen-1",
    )
    loaded = parse_session_manifest_payload(
        load_session_manifest(manifest_path).payload, source=str(manifest_path)
    )
    assert loaded.runtime.has_started is True
    assert loaded.native_surface is not None and loaded.native_surface.kind == "web"

    # Legacy payloads omitting runtime.has_started default to True on parse.
    legacy_raw = json.loads(manifest_path.read_text(encoding="utf-8"))
    legacy_raw["runtime"].pop("has_started")
    legacy_parsed = parse_session_manifest_payload(legacy_raw, source="legacy")
    assert legacy_parsed.runtime.has_started is True

    # Unapproved live-to-live Web identity change is still rejected.
    live_identity_2 = {**live_identity_1, "native_session_id": "native-hijack"}
    hijack_payload = build_session_manifest_payload(
        SessionManifestRequest(
            launch_plan=plan,
            role_name="reviewer",
            brain_manifest_path=tmp_path / "brain.yaml",
            backend_state={
                "origin": "http://127.0.0.1:41234",
                "browser_url": "http://127.0.0.1:41234",
                "web_identity": live_identity_2,
                "turn_index": 0,
                "tmux_session_name": "HOUMAO-web",
                "tmux_pane_id": "%2",
                "tmux_window_id": "@2",
            },
            agent_name="reviewer",
            agent_id="web-agent-1",
            tmux_session_name="HOUMAO-web",
            session_id=session_id,
            registry_generation_id="gen-2",
            agent_def_dir=tmp_path / "defs",
            has_started=True,
        )
    )
    with pytest.raises(SessionManifestError, match="Web execution binding changed"):
        write_session_manifest(manifest_path, hijack_payload)


# ---------------------------------------------------------------------------
# Task 2.1: GatewayDesiredConfigV1 persistence helper & prepare_runtime_session
# ---------------------------------------------------------------------------


def test_persist_gateway_desired_config_merges_overrides_without_clobbering(tmp_path: Path) -> None:
    """Verify shared desired-config persistence preserves unspecified saved settings."""

    manifest_path = default_manifest_path(tmp_path / "runtime", "claude_headless", "sess-1")
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    paths = gateway_paths_from_manifest_path(manifest_path)
    assert paths is not None

    plugins = GatewayPluginConfiguration(
        plugins={"ping": PluginInstanceConfiguration(implementation="builtin.ping", config={})}
    )
    first = persist_gateway_desired_config(
        paths,
        backend="claude_headless",
        host_override="127.0.0.1",
        port_override=18080,
        execution_mode_override="detached_process",
        plugin_config=plugins,
        blueprint_gateway_defaults=BlueprintGatewayDefaults(host="127.0.0.1", port=19999),
    )
    assert first.desired_host == "127.0.0.1"
    assert first.desired_port == 18080
    assert first.desired_execution_mode == "detached_process"
    assert first.desired_plugins == plugins

    # Updating only port preserves saved host, execution_mode, and plugins.
    second = persist_gateway_desired_config(
        paths,
        backend="claude_headless",
        port_override=18081,
    )
    assert second.desired_host == "127.0.0.1"
    assert second.desired_port == 18081
    assert second.desired_execution_mode == "detached_process"
    assert second.desired_plugins == plugins
    assert load_gateway_desired_config(paths.desired_config_path) == second


def test_prepare_runtime_session_persists_stopped_artifacts_with_zero_spawns(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Verify `prepare_runtime_session` writes manifest, gateway desired config, appendix, and stopped record without spawning."""

    agent_def_dir = tmp_path / "agent-defs"
    runtime_root = tmp_path / "runtime"
    registry_root = tmp_path / "registry"
    mailbox_root = tmp_path / "mailboxes"
    _seed_claude_agent_defs(agent_def_dir)
    associate_registry_store(registry_root, mailbox_root)
    monkeypatch.setenv("HOUMAO_GLOBAL_REGISTRY_DIR", str(registry_root))
    monkeypatch.setenv("HOUMAO_GLOBAL_RUNTIME_DIR", str(runtime_root))
    monkeypatch.setenv("HOUMAO_GLOBAL_MAILBOX_DIR", str(mailbox_root))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))

    def _forbid_spawn(*args: object, **kwargs: object) -> Any:
        raise AssertionError("prepare_runtime_session must not spawn tmux, providers, or gateways")

    monkeypatch.setattr(runtime_module, "list_tmux_sessions_shared", _forbid_spawn)
    monkeypatch.setattr(runtime_module, "_create_backend_session", _forbid_spawn)
    monkeypatch.setattr(runtime_module, "_start_gateway_process", _forbid_spawn)
    monkeypatch.setattr(runtime_module, "set_tmux_session_environment_shared", _forbid_spawn)

    built = build_brain_home(
        BuildRequest(
            agent_def_dir=agent_def_dir,
            runtime_root=runtime_root,
            tool="claude",
            skills=["skill-a"],
            setup="default",
            auth="personal-a",
            agent_name="reviewer",
            agent_id="reviewer-created-1",
            mailboxes=MailboxesDeclarativeConfig(
                offline=FilesystemMailboxDeclarativeConfig(
                    transport="filesystem",
                    filesystem_root=str(mailbox_root),
                )
            ),
        )
    )
    plugins = GatewayPluginConfiguration(
        plugins={"echo": PluginInstanceConfiguration(implementation="builtin.echo", config={})}
    )

    prepared = prepare_runtime_session(
        agent_def_dir=agent_def_dir,
        brain_manifest_path=built.manifest_path,
        role_name="reviewer",
        runtime_root=runtime_root,
        mode="tui",
        working_directory=tmp_path,
        agent_name="reviewer",
        agent_id="reviewer-created-1",
        gateway_auto_attach=True,
        gateway_host="127.0.0.1",
        gateway_port=18080,
        gateway_execution_mode_override="detached_process",
        gateway_plugins=plugins,
        mail_notifier_appendix_text="Check review queue first.",
    )

    assert prepared.lifecycle_state == "stopped"
    assert prepared.stop_reason == "created"
    assert prepared.has_started is False
    assert prepared.manifest_path.is_file()

    manifest = parse_session_manifest_payload(
        load_session_manifest(prepared.manifest_path).payload,
        source=str(prepared.manifest_path),
    )
    assert manifest.runtime.has_started is False
    assert manifest.native_surface is None
    assert manifest.backend_state["prepared"] is True
    assert manifest.gateway_mode == "managed"

    gw_paths = gateway_paths_from_manifest_path(prepared.manifest_path)
    assert gw_paths is not None
    assert gw_paths.gateway_manifest_path.is_file()
    assert gw_paths.desired_config_path.is_file()
    assert gw_paths.queue_path.is_file()
    assert not gw_paths.attach_path.exists()
    assert not gw_paths.current_instance_path.exists()
    assert not gw_paths.pid_path.exists()
    assert not (gw_paths.gateway_root / "relaunch-continuity.json").exists()

    desired = load_gateway_desired_config(gw_paths.desired_config_path)
    assert desired.desired_host == "127.0.0.1"
    assert desired.desired_port == 18080
    assert desired.desired_execution_mode == "detached_process"
    assert desired.desired_plugins == plugins

    gw_manifest = load_gateway_manifest(gw_paths.gateway_manifest_path)
    assert gw_manifest.gateway_pid is None
    assert gw_manifest.desired_port == 18080

    offline_binding = prepared.launch_plan.mailboxes.offline.binding
    assert offline_binding is not None
    scope_key = json.dumps(
        [offline_binding.agent_id, "offline", offline_binding.binding_id],
        separators=(",", ":"),
    )
    notifier_record = read_gateway_mail_notifier_record(gw_paths.queue_path, scope_key=scope_key)
    assert notifier_record.appendix_text == "Check review queue first."

    # Registry record is stopped (created), excluded from active-only lookup.
    assert resolve_live_agent_record("reviewer-created-1") is None
    stored = load_managed_agent_record_by_agent_id("reviewer-created-1")
    assert stored is not None
    assert stored.lifecycle.state == "stopped"
    assert stored.lifecycle.relaunchable is True
    assert stored.lifecycle.stop_reason == "created"
    assert stored.liveness is None
    assert stored.gateway is None
    assert stored.native_surface is None
    assert stored.terminal.current_session_name is None
    assert stored.terminal.last_session_name == prepared.tmux_session_name

    # Duplicate create with same agent_id fails cleanly without mutating the existing record.
    with pytest.raises(SessionManifestError, match="already exists in state `stopped`"):
        prepare_runtime_session(
            agent_def_dir=agent_def_dir,
            brain_manifest_path=built.manifest_path,
            role_name="reviewer",
            runtime_root=runtime_root,
            mode="tui",
            working_directory=tmp_path,
            agent_name="reviewer",
            agent_id="reviewer-created-1",
            gateway_auto_attach=True,
        )


def test_prepare_runtime_session_web_mode_persists_prepared_manifest_without_live_surface(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Web-mode create stores `mode=web`, `has_started=False`, `native_surface=None` without spawning."""

    agent_def_dir = tmp_path / "agent-defs"
    runtime_root = tmp_path / "runtime"
    registry_root = tmp_path / "registry"
    _write(agent_def_dir / "roles/reviewer/system-prompt.md", "Web reviewer\n")
    brain_manifest_path = _seed_web_brain_manifest(tmp_path, tool="dsh")
    monkeypatch.setenv("HOUMAO_GLOBAL_REGISTRY_DIR", str(registry_root))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    monkeypatch.setattr(runtime_module, "validate_dsh_launch_version", lambda **_: None)
    monkeypatch.setattr(
        runtime_module,
        "_create_backend_session",
        lambda **_: (_ for _ in ()).throw(AssertionError("Web server must not start on create")),
    )

    prepared = prepare_runtime_session(
        agent_def_dir=agent_def_dir,
        brain_manifest_path=brain_manifest_path,
        role_name="reviewer",
        runtime_root=runtime_root,
        mode="web",
        working_directory=tmp_path,
        agent_name="web-worker",
        agent_id="web-worker-1",
        gateway_auto_attach=True,
        gateway_port=18090,
    )

    assert prepared.mode == "web"
    assert prepared.backend == "dsh_web"
    assert prepared.has_started is False
    parsed = parse_session_manifest_payload(
        load_session_manifest(prepared.manifest_path).payload,
        source=str(prepared.manifest_path),
    )
    assert parsed.mode == "web"
    assert parsed.runtime.has_started is False
    assert parsed.native_surface is None
    assert parsed.backend_state["prepared"] is True
    assert parsed.backend_state["web_identity"] is None

    gw_paths = gateway_paths_from_manifest_path(prepared.manifest_path)
    assert gw_paths is not None
    gw_manifest = load_gateway_manifest(gw_paths.gateway_manifest_path)
    assert gw_manifest.backend == "dsh_web"
    assert gw_manifest.backend_metadata is None
    assert gw_manifest.native_surface is None
    assert gw_manifest.desired_port == 18090

    stored = load_managed_agent_record_by_agent_id("web-worker-1")
    assert stored is not None
    assert stored.lifecycle.state == "stopped"
    assert stored.lifecycle.stop_reason == "created"
    assert stored.mode == "web"
    assert stored.native_surface is None


def test_prepare_runtime_session_rolls_back_session_dir_and_skips_registry_on_failure(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Partial prepare failures clean up the session directory and publish no registry record."""

    agent_def_dir = tmp_path / "agent-defs"
    runtime_root = tmp_path / "runtime"
    registry_root = tmp_path / "registry"
    _seed_claude_agent_defs(agent_def_dir)
    monkeypatch.setenv("HOUMAO_GLOBAL_REGISTRY_DIR", str(registry_root))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))

    built = build_brain_home(
        BuildRequest(
            agent_def_dir=agent_def_dir,
            runtime_root=runtime_root,
            tool="claude",
            skills=["skill-a"],
            setup="default",
            auth="personal-a",
            agent_name="failing-agent",
            agent_id="failing-create-1",
        )
    )
    monkeypatch.setattr(
        runtime_module,
        "prepare_gateway_storage",
        lambda **_: (_ for _ in ()).throw(OSError("synthetic disk failure")),
    )

    with pytest.raises(OSError, match="synthetic disk failure"):
        prepare_runtime_session(
            agent_def_dir=agent_def_dir,
            brain_manifest_path=built.manifest_path,
            role_name="reviewer",
            runtime_root=runtime_root,
            mode="headless",
            working_directory=tmp_path,
            agent_name="failing-agent",
            agent_id="failing-create-1",
            gateway_auto_attach=True,
        )

    assert load_managed_agent_record_by_agent_id("failing-create-1") is None
    sessions_dir = runtime_root / "sessions" / "claude_headless"
    assert not sessions_dir.exists() or list(sessions_dir.iterdir()) == []


# ---------------------------------------------------------------------------
# Task 2.2: rebuild_stopped_session
# ---------------------------------------------------------------------------


def test_rebuild_stopped_session_updates_home_preserves_continuity_and_rejects_invalid_targets(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Verify rebuild updates home projections, preserves continuity, merges gateway overrides, and rejects invalid targets."""

    agent_def_dir = tmp_path / "agent-defs"
    runtime_root = tmp_path / "runtime"
    registry_root = tmp_path / "registry"
    overlay_root = tmp_path / ".houmao"
    _seed_claude_agent_defs(agent_def_dir)
    monkeypatch.setenv("HOUMAO_GLOBAL_REGISTRY_DIR", str(registry_root))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))

    memory = resolve_agent_memory(overlay_root=overlay_root, agent_id="rebuild-agent-1")
    ensure_agent_memory(memory)
    memory.memo_file.write_text("# Preserved memo\n", encoding="utf-8")
    (memory.pages_dir / "note.md").write_text("Preserved page\n", encoding="utf-8")

    initial_build = build_brain_home(
        BuildRequest(
            agent_def_dir=agent_def_dir,
            runtime_root=runtime_root,
            tool="claude",
            skills=["skill-a"],
            setup="default",
            auth="personal-a",
            agent_name="reviewer",
            agent_id="rebuild-agent-1",
            role_prompt_override="Initial prompt v1",
        )
    )
    # Seed provider-local history inside the home that rebuild must preserve.
    provider_history = initial_build.home_path / "projects" / "chat-history.jsonl"
    provider_history.parent.mkdir(parents=True, exist_ok=True)
    provider_history.write_text('{"turn": 1}\n', encoding="utf-8")

    plugins_v1 = GatewayPluginConfiguration(
        plugins={"alpha": PluginInstanceConfiguration(implementation="builtin.alpha", config={})}
    )
    created = prepare_runtime_session(
        agent_def_dir=agent_def_dir,
        brain_manifest_path=initial_build.manifest_path,
        role_name="reviewer",
        runtime_root=runtime_root,
        memory_paths=memory,
        mode="tui",
        working_directory=tmp_path,
        agent_name="reviewer",
        agent_id="rebuild-agent-1",
        gateway_auto_attach=True,
        gateway_host="127.0.0.1",
        gateway_port=18110,
        gateway_execution_mode_override="detached_process",
        gateway_plugins=plugins_v1,
    )
    gw_paths = gateway_paths_from_manifest_path(created.manifest_path)
    assert gw_paths is not None
    access_before = gateway_access_for_manifest(created.manifest_path).store.snapshot()
    queue_inode_before = gw_paths.queue_path.stat().st_ino

    # Rebuild onto the same stopped home with updated setup, skills, prompt, and mode switch (tui -> headless),
    # overriding only port while leaving saved host, execution_mode, and plugins untouched.
    rebuilt_request = BuildRequest(
        agent_def_dir=agent_def_dir,
        runtime_root=runtime_root,
        tool="claude",
        skills=["skill-a", "skill-b"],
        setup="updated",
        auth="personal-a",
        role_prompt_override="Updated prompt v2",
    )
    with (
        ThreadPoolExecutor(max_workers=1) as pool,
        managed_lifecycle_lock(created.agent_id, removal=True),
    ):
        with pytest.raises(SessionManifestError, match="busy"):
            pool.submit(
                rebuild_stopped_session,
                agent_id=created.agent_id,
                brain_build_request=rebuilt_request,
                agent_def_dir=agent_def_dir,
                role_name="reviewer",
                runtime_root=runtime_root,
                mode="headless",
            ).result(timeout=3)

    rebuilt = rebuild_stopped_session(
        agent_id="rebuild-agent-1",
        brain_build_request=rebuilt_request,
        agent_def_dir=agent_def_dir,
        role_name="reviewer",
        runtime_root=runtime_root,
        mode="headless",
        gateway_port=18111,
    )

    assert rebuilt.agent_id == created.agent_id
    assert rebuilt.home_path == created.home_path
    assert rebuilt.session_root == created.session_root
    assert rebuilt.manifest_path == created.manifest_path
    assert rebuilt.mode == "headless"
    assert rebuilt.backend == "claude_headless"
    assert rebuilt.lifecycle_state == "stopped"
    assert rebuilt.stop_reason == "rebuilt"
    assert rebuilt.has_started is False

    # Home projections updated while provider history, memory, queue.sqlite, and gateway access preserved.
    assert (
        json.loads((rebuilt.home_path / "settings.json").read_text(encoding="utf-8"))["theme"]
        == "v2"
    )
    assert (rebuilt.home_path / "skills" / "skill-b").exists()
    assert provider_history.read_text(encoding="utf-8") == '{"turn": 1}\n'
    assert memory.memo_file.read_text(encoding="utf-8") == "# Preserved memo\n"
    assert (memory.pages_dir / "note.md").read_text(encoding="utf-8") == "Preserved page\n"
    assert gw_paths.queue_path.stat().st_ino == queue_inode_before
    assert gateway_access_for_manifest(rebuilt.manifest_path).store.snapshot() == access_before

    # Desired config merged explicit port override while preserving host, execution_mode, and plugins.
    desired_after = load_gateway_desired_config(gw_paths.desired_config_path)
    assert desired_after.desired_host == "127.0.0.1"
    assert desired_after.desired_port == 18111
    assert desired_after.desired_execution_mode == "detached_process"
    assert desired_after.desired_plugins == plugins_v1

    # Manifest prompt and registry stop_reason updated.
    rebuilt_manifest = parse_session_manifest_payload(
        load_session_manifest(rebuilt.manifest_path).payload,
        source=str(rebuilt.manifest_path),
    )
    assert rebuilt_manifest.system_prompt is not None
    assert rebuilt_manifest.system_prompt.text == "Updated prompt v2"
    assert rebuilt_manifest.runtime.has_started is False
    assert rebuilt_manifest.native_surface is None

    rebuilt_record = load_managed_agent_record_by_agent_id("rebuild-agent-1")
    assert rebuilt_record is not None
    assert rebuilt_record.lifecycle.state == "stopped"
    assert rebuilt_record.lifecycle.stop_reason == "rebuilt"
    assert rebuilt_record.mode == "headless"
    assert rebuilt_record.native_surface is None

    # Rejection 1: gateway_mode change (managed -> bare) refused before mutating home.
    with pytest.raises(SessionManifestError, match="cannot change gateway_mode"):
        rebuild_stopped_session(
            agent_id="rebuild-agent-1",
            brain_build_request=replace(rebuilt_request, setup="default"),
            agent_def_dir=agent_def_dir,
            role_name="reviewer",
            runtime_root=runtime_root,
            gateway_mode="bare",
        )
    assert (
        json.loads((rebuilt.home_path / "settings.json").read_text(encoding="utf-8"))["theme"]
        == "v2"
    )

    # Rejection 2: tool family mismatch refused before mutating home.
    with pytest.raises(SessionManifestError, match="cannot change tool family"):
        rebuild_stopped_session(
            agent_id="rebuild-agent-1",
            brain_build_request=replace(rebuilt_request, tool="codex", setup="default"),
            agent_def_dir=agent_def_dir,
            role_name="reviewer",
            runtime_root=runtime_root,
        )

    # Rejection 3: different runtime root refused before mutating home.
    with pytest.raises(SessionManifestError, match="same runtime root"):
        rebuild_stopped_session(
            agent_id="rebuild-agent-1",
            brain_build_request=replace(rebuilt_request, setup="default"),
            agent_def_dir=agent_def_dir,
            role_name="reviewer",
            runtime_root=tmp_path / "other-runtime",
        )

    # Rejection 4: active target refused before mutating home.
    now = datetime.now(UTC)
    now_iso = now.isoformat(timespec="seconds")
    active_record = rebuilt_record.model_copy(
        update={
            "lifecycle": RegistryLifecycleV1(
                state="active", relaunchable=True, state_updated_at=now_iso
            ),
            "terminal": RegistryTerminalV2(
                current_session_name=rebuilt.tmux_session_name,
                last_session_name=rebuilt.tmux_session_name,
                socket_path=rebuilt_record.terminal.socket_path,
            ),
            "liveness": RegistryLivenessV1(
                published_at=now_iso,
                lease_expires_at=(now + timedelta(hours=1)).isoformat(timespec="seconds"),
            ),
        }
    )
    publish_live_agent_record(active_record)
    with pytest.raises(SessionManifestError, match="is active and cannot be rebuilt"):
        rebuild_stopped_session(
            agent_id="rebuild-agent-1",
            brain_build_request=replace(rebuilt_request, setup="default"),
            agent_def_dir=agent_def_dir,
            role_name="reviewer",
            runtime_root=runtime_root,
        )

    # Rejection 5: retired target refused.
    retired_record = rebuilt_record.model_copy(
        update={
            "lifecycle": RegistryLifecycleV1(
                state="retired",
                relaunchable=False,
                state_updated_at=now_iso,
                stopped_at=now_iso,
                stop_reason="removed",
            ),
            "terminal": RegistryTerminalV2(
                current_session_name=None,
                last_session_name=rebuilt.tmux_session_name,
                socket_path=rebuilt_record.terminal.socket_path,
            ),
            "liveness": None,
        }
    )
    publish_live_agent_record(retired_record, expected_generation_id=rebuilt_record.generation_id)
    with pytest.raises(SessionManifestError, match="state `retired` and cannot be rebuilt"):
        rebuild_stopped_session(
            agent_id="rebuild-agent-1",
            brain_build_request=replace(rebuilt_request, setup="default"),
            agent_def_dir=agent_def_dir,
            role_name="reviewer",
            runtime_root=runtime_root,
        )


# ---------------------------------------------------------------------------
# Task 2.4: First-start vs second-start chat policy, rollback, & restart
# ---------------------------------------------------------------------------


def test_first_start_ignores_stored_profile_chat_policy_and_second_start_applies_it(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """First `start` of a created agent uses `new`, flips `has_started=True`, and second `start` honors stored policy."""

    agent_def_dir = tmp_path / "agent-defs"
    runtime_root = tmp_path / "runtime"
    registry_root = tmp_path / "registry"
    _seed_claude_agent_defs(agent_def_dir)
    monkeypatch.setenv("HOUMAO_GLOBAL_REGISTRY_DIR", str(registry_root))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))

    built = build_brain_home(
        BuildRequest(
            agent_def_dir=agent_def_dir,
            runtime_root=runtime_root,
            tool="claude",
            skills=["skill-a"],
            setup="default",
            auth="personal-a",
            agent_name="reviewer",
            agent_id="first-start-agent",
            launch_profile_provenance={
                "name": "reviewer",
                "relaunch": {"chat_session": {"mode": "tool_last_or_new"}},
            },
        )
    )
    prepared = prepare_runtime_session(
        agent_def_dir=agent_def_dir,
        brain_manifest_path=built.manifest_path,
        role_name="reviewer",
        runtime_root=runtime_root,
        mode="headless",
        working_directory=tmp_path,
        agent_name="reviewer",
        agent_id="first-start-agent",
        gateway_auto_attach=False,
    )
    assert prepared.has_started is False

    fake_sessions: list[_FakeRevivalHeadlessSession] = []

    def _fake_create_backend(**kwargs: Any) -> _FakeRevivalHeadlessSession:
        session = _FakeRevivalHeadlessSession(
            tmux_session_name=str(kwargs.get("agent_identity") or "HOUMAO-reviewer"),
            launch_plan=kwargs["launch_plan"],
        )
        fake_sessions.append(session)
        return session

    monkeypatch.setattr(runtime_module, "HeadlessInteractiveSession", _FakeRevivalHeadlessSession)
    monkeypatch.setattr(runtime_module, "_create_backend_session", _fake_create_backend)
    monkeypatch.setattr(runtime_module, "list_tmux_sessions_shared", lambda: set())
    monkeypatch.setattr(runtime_module, "set_tmux_session_environment_shared", lambda **_: None)
    monkeypatch.setattr(runtime_module, "unset_tmux_session_environment_shared", lambda **_: None)
    monkeypatch.setattr(runtime_module, "tmux_session_exists_shared", lambda **_: True)

    # First start (has_started=False, no explicit chat_session): forces `new`.
    controller_1 = resume_stopped_runtime_session(
        agent_def_dir=agent_def_dir,
        session_manifest_path=prepared.manifest_path,
    )
    assert controller_1.has_started is False
    with (
        ThreadPoolExecutor(max_workers=1) as pool,
        managed_lifecycle_lock(prepared.agent_id, removal=True),
    ):
        with pytest.raises(SessionManifestError, match="busy"):
            pool.submit(controller_1.start_stopped_session).result(timeout=3)
    assert all(not session.m_relaunch_chat_sessions for session in fake_sessions)
    start_1 = controller_1.start_stopped_session()
    assert start_1.status == "ok", start_1.detail
    assert start_1.action == "start"
    assert controller_1.has_started is True
    assert fake_sessions[-1].m_relaunch_chat_sessions[-1] == RelaunchChatSessionSelection(
        mode="new"
    )
    persisted_1 = parse_session_manifest_payload(
        load_session_manifest(prepared.manifest_path).payload,
        source=str(prepared.manifest_path),
    )
    assert persisted_1.runtime.has_started is True
    active_1 = load_managed_agent_record_by_agent_id("first-start-agent")
    assert active_1 is not None and active_1.lifecycle.state == "active"

    # Stop and start again without --chat-session-mode: now applies stored `tool_last_or_new`!
    assert controller_1.stop(force_cleanup=True).status == "ok"
    controller_2 = resume_stopped_runtime_session(
        agent_def_dir=agent_def_dir,
        session_manifest_path=prepared.manifest_path,
    )
    assert controller_2.has_started is True
    start_2 = controller_2.start_stopped_session()
    assert start_2.status == "ok", start_2.detail
    assert start_2.action == "start"
    assert fake_sessions[-1].m_relaunch_chat_sessions[-1] == RelaunchChatSessionSelection(
        mode="tool_last_or_new"
    )


@pytest.mark.parametrize("failure", ["readiness", "changed_owner", "cleanup", "service_setup"])
def test_first_start_honors_explicit_chat_session_override_and_rolls_back_on_gateway_failure(
    failure: str,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Verify explicit chat-session override works on first start and gateway startup failure rolls back `has_started` and registry."""

    agent_def_dir = tmp_path / "agent-defs"
    runtime_root = tmp_path / "runtime"
    registry_root = tmp_path / "registry"
    _seed_claude_agent_defs(agent_def_dir)
    monkeypatch.setenv("HOUMAO_GLOBAL_REGISTRY_DIR", str(registry_root))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))

    built = build_brain_home(
        BuildRequest(
            agent_def_dir=agent_def_dir,
            runtime_root=runtime_root,
            tool="claude",
            skills=["skill-a"],
            setup="default",
            auth="personal-a",
            agent_name="rollback-agent",
            agent_id="rollback-start-1",
        )
    )
    prepared = prepare_runtime_session(
        agent_def_dir=agent_def_dir,
        brain_manifest_path=built.manifest_path,
        role_name="reviewer",
        runtime_root=runtime_root,
        mode="headless",
        working_directory=tmp_path,
        agent_name="rollback-agent",
        agent_id="rollback-start-1",
        gateway_auto_attach=True,
    )
    original_manifest_bytes = prepared.manifest_path.read_bytes()

    fake_sessions: list[_FakeRevivalHeadlessSession] = []

    def _fake_create_backend(**kwargs: Any) -> _FakeRevivalHeadlessSession:
        session = _FakeRevivalHeadlessSession(
            tmux_session_name=str(kwargs.get("agent_identity") or "HOUMAO-rollback"),
            launch_plan=kwargs["launch_plan"],
        )
        fake_sessions.append(session)
        return session

    monkeypatch.setattr(runtime_module, "HeadlessInteractiveSession", _FakeRevivalHeadlessSession)
    monkeypatch.setattr(runtime_module, "_create_backend_session", _fake_create_backend)
    monkeypatch.setattr(runtime_module, "list_tmux_sessions_shared", lambda: set())
    monkeypatch.setattr(runtime_module, "set_tmux_session_environment_shared", lambda **_: None)
    monkeypatch.setattr(runtime_module, "unset_tmux_session_environment_shared", lambda **_: None)
    monkeypatch.setattr(runtime_module, "tmux_session_exists_shared", lambda **_: True)
    monkeypatch.setattr(
        runtime_module,
        "_attach_gateway_for_controller",
        lambda *args, **kwargs: GatewayControlResult(
            status="error",
            action="gateway_attach",
            detail="synthetic gateway bind failure",
        ),
    )

    controller = resume_stopped_runtime_session(
        agent_def_dir=agent_def_dir,
        session_manifest_path=prepared.manifest_path,
    )
    if failure == "service_setup":
        # The service has a previous identity but no successor to stop yet.
        from types import SimpleNamespace
        from houmao.agents.realm_controller.backends.service_runtime import ManagedServiceSession

        service = ManagedServiceSession()
        service.m_plan = replace(
            controller.launch_plan,
            tool="kimi",
            backend="kimi_acp",
            metadata={
                **controller.launch_plan.metadata,
                "managed_service_identity": {
                    "agent_id": "rollback-start-1",
                    "runtime_session_id": "runtime",
                    "generation": controller.registry_generation_id,
                },
            },
        )
        service.m_state = SimpleNamespace(runtime_session_id="runtime")
        controller.launch_plan = service.m_plan
        controller.backend_session = service
        monkeypatch.setattr(
            runtime_module, "_build_provider_start_launch_plan_for_relaunch", lambda _: service.plan
        )
        monkeypatch.setattr(
            runtime_module,
            "_provision_relaunch_gateway_generation",
            lambda *_: (_ for _ in ()).throw(SessionManifestError("synthetic generation refusal")),
        )
        monkeypatch.setattr(service, "terminate", lambda: pytest.fail("no successor exists"))
        result = controller._revive_stopped_session_impl(
            chat_session=RelaunchChatSessionSelection(mode="new")
        )
        assert result.status == "error" and "synthetic generation refusal" in result.detail
        assert not controller.operation_warnings
        assert prepared.manifest_path.read_bytes() == original_manifest_bytes
        assert (
            service.plan.metadata["managed_service_identity"]["generation"]
            == controller.registry_generation_id
        )
        return
    if failure == "changed_owner":

        def replace_owner(*args: object, **kwargs: object) -> GatewayControlResult:
            """Simulate a different writer taking the session before rollback."""

            saved = json.loads(prepared.manifest_path.read_text())
            saved["registry_generation_id"] = saved["runtime"]["registry_generation_id"] = (
                "successor"
            )
            prepared.manifest_path.write_text(json.dumps(saved))
            return GatewayControlResult(
                status="error", action="gateway_attach", detail="synthetic gateway bind failure"
            )

        monkeypatch.setattr(runtime_module, "_attach_gateway_for_controller", replace_owner)
    if failure == "cleanup":
        monkeypatch.setattr(
            controller,
            "_stop_gateway",
            lambda: GatewayControlResult(
                status="error", action="gateway_detach", detail="cleanup refused"
            ),
        )
    failed = controller.start_stopped_session(
        chat_session=RelaunchChatSessionSelection(mode="exact", session_id="chat-explicit-9")
    )
    assert failed.status == "error"
    assert failed.action == "start"
    assert "synthetic gateway bind failure" in failed.detail
    assert fake_sessions[-1].m_relaunch_chat_sessions[-1] == RelaunchChatSessionSelection(
        mode="exact", session_id="chat-explicit-9"
    )
    if failure in {"changed_owner", "cleanup"}:
        assert any("rollback incomplete" in warning for warning in controller.operation_warnings)
        if failure == "changed_owner":
            assert (
                json.loads(prepared.manifest_path.read_text())["registry_generation_id"]
                == "successor"
            )
        return
    # Rollback terminated the started backend and restored manifest (has_started=False) + stopped record.
    assert fake_sessions[-1].m_terminated >= 1
    assert controller.has_started is False
    assert prepared.manifest_path.read_bytes() == original_manifest_bytes
    restored_record = load_managed_agent_record_by_agent_id("rollback-start-1")
    assert restored_record is not None
    assert restored_record.lifecycle.state == "stopped"
    assert restored_record.lifecycle.stop_reason == "created"
    monkeypatch.setattr(
        runtime_module,
        "_attach_gateway_for_controller",
        lambda *args, **kwargs: GatewayControlResult(
            status="ok", action="gateway_attach", detail="ready"
        ),
    )
    retried = resume_stopped_runtime_session(
        agent_def_dir=agent_def_dir, session_manifest_path=prepared.manifest_path
    )
    assert retried.start_stopped_session().status == "ok"


def test_restart_performs_gateway_only_recovery_when_original_body_is_live(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Verify `controller.restart()` recovers a dead gateway without restarting a verified live body."""

    agent_def_dir = tmp_path / "agent-defs"
    runtime_root = tmp_path / "runtime"
    registry_root = tmp_path / "registry"
    _seed_claude_agent_defs(agent_def_dir)
    monkeypatch.setenv("HOUMAO_GLOBAL_REGISTRY_DIR", str(registry_root))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))

    built = build_brain_home(
        BuildRequest(
            agent_def_dir=agent_def_dir,
            runtime_root=runtime_root,
            tool="claude",
            skills=["skill-a"],
            setup="default",
            auth="personal-a",
            agent_name="recovery-agent",
            agent_id="recovery-agent-1",
        )
    )
    prepared = prepare_runtime_session(
        agent_def_dir=agent_def_dir,
        brain_manifest_path=built.manifest_path,
        role_name="reviewer",
        runtime_root=runtime_root,
        mode="headless",
        working_directory=tmp_path,
        agent_name="recovery-agent",
        agent_id="recovery-agent-1",
        gateway_auto_attach=True,
    )

    fake_sessions: list[_FakeRevivalHeadlessSession] = []

    def _fake_create_backend(**kwargs: Any) -> _FakeRevivalHeadlessSession:
        session = _FakeRevivalHeadlessSession(
            tmux_session_name=str(kwargs.get("agent_identity") or "HOUMAO-recovery"),
            launch_plan=kwargs["launch_plan"],
        )
        fake_sessions.append(session)
        return session

    monkeypatch.setattr(runtime_module, "HeadlessInteractiveSession", _FakeRevivalHeadlessSession)
    monkeypatch.setattr(runtime_module, "_create_backend_session", _fake_create_backend)
    monkeypatch.setattr(runtime_module, "list_tmux_sessions_shared", lambda: set())
    monkeypatch.setattr(runtime_module, "set_tmux_session_environment_shared", lambda **_: None)
    monkeypatch.setattr(runtime_module, "unset_tmux_session_environment_shared", lambda **_: None)
    monkeypatch.setattr(runtime_module, "tmux_session_exists_shared", lambda **_: True)
    monkeypatch.setattr(
        runtime_module,
        "_attach_gateway_for_controller",
        lambda *args, **kwargs: GatewayControlResult(
            status="ok",
            action="gateway_attach",
            detail="attached",
            gateway_host="127.0.0.1",
            gateway_port=18123,
        ),
    )

    controller = resume_stopped_runtime_session(
        agent_def_dir=agent_def_dir,
        session_manifest_path=prepared.manifest_path,
    )
    assert controller.start_stopped_session().status == "ok"

    gw_paths = gateway_paths_from_manifest_path(prepared.manifest_path)
    assert gw_paths is not None
    (gw_paths.gateway_root / "relaunch-continuity.json").write_text("{}", encoding="utf-8")
    monkeypatch.setattr(runtime_module, "_live_gateway_for_plugin_attach", lambda **_: None)
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_relaunch.verify_gateway_recovery",
        lambda *_args, **_kwargs: True,
    )

    relaunch_calls_before = len(fake_sessions[-1].m_relaunch_chat_sessions)
    recovered = controller.restart()
    assert recovered.status == "ok"
    assert recovered.action == "restart"
    assert "Gateway recovered" in recovered.detail
    assert len(fake_sessions[-1].m_relaunch_chat_sessions) == relaunch_calls_before

    # With full=True, restart bypasses gateway-only recovery and restarts the backend surface.
    full_restart = controller.restart(full=True)
    assert full_restart.status == "ok"
    assert full_restart.action == "restart"
    assert len(fake_sessions[-1].m_relaunch_chat_sessions) == relaunch_calls_before + 1

    # Degraded/stale recovery: expire lease and fail body-continuity verification; restart()
    # falls through to full backend + gateway recovery and republishes a fresh active lease.
    stale_now = datetime.now(UTC) - timedelta(hours=3)
    stale_published = stale_now.isoformat(timespec="seconds")
    stale_expires = (stale_now + timedelta(hours=1)).isoformat(timespec="seconds")
    current_record = load_managed_agent_record_by_agent_id("recovery-agent-1")
    assert current_record is not None
    stale_record = current_record.model_copy(
        update={
            "liveness": RegistryLivenessV1(
                published_at=stale_published,
                lease_expires_at=stale_expires,
            ),
            "gateway": None,
        }
    )
    publish_live_agent_record(stale_record, now=stale_now)
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_relaunch.verify_gateway_recovery",
        lambda *_args, **_kwargs: False,
    )
    degraded_before = len(fake_sessions[-1].m_relaunch_chat_sessions)
    degraded_restart = controller.restart()
    assert degraded_restart.status == "ok", degraded_restart.detail
    assert degraded_restart.action == "restart"
    assert len(fake_sessions[-1].m_relaunch_chat_sessions) == degraded_before + 1
    recovered_record = load_managed_agent_record_by_agent_id("recovery-agent-1")
    assert recovered_record is not None
    assert recovered_record.lifecycle.state == "active"
    assert recovered_record.liveness is not None
    assert recovered_record.liveness.lease_expires_at > stale_expires


def test_backend_session_states_keep_live_strictness_when_not_prepared() -> None:
    """Reject missing live fields unless `prepared=True` is explicitly set."""

    from houmao.agents.realm_controller.errors import BackendExecutionError

    with pytest.raises((ValidationError, BackendExecutionError)):
        CodexAppServerTuiSessionState.from_payload(
            {"session_id": "s1", "tmux_session_name": "HOUMAO-c", "working_directory": "/tmp"}
        )

    with pytest.raises((ValidationError, BackendExecutionError)):
        HermesTuiSessionState.from_payload({"session_name": "HOUMAO-h"})

    with pytest.raises((ValidationError, BackendExecutionError)):
        ManagedServiceSessionState.from_payload(
            {"service_protocol": "codex_app_server", "tmux_session_name": "HOUMAO-s"}
        )

    with pytest.raises((ValidationError, BackendExecutionError)):
        DshWebSessionState.from_payload(
            {
                "origin": "",
                "web_identity": None,
                "bootstrap_path": "",
                "cookie_path": "",
                "control_path": "",
                "supervisor_pid": 0,
                "supervisor_birth_token": "",
                "tmux_session_name": "HOUMAO-d",
                "evidence_path": "",
                "working_directory": "/tmp",
            }
        )

    with pytest.raises((ValidationError, BackendExecutionError)):
        KimiWebSessionState.from_payload(
            {
                "origin": "",
                "web_identity": None,
                "bootstrap_path": "",
                "cookie_path": "",
                "control_path": "",
                "supervisor_pid": 0,
                "supervisor_birth_token": "",
                "tmux_session_name": "HOUMAO-k",
                "evidence_path": "",
                "working_directory": "/tmp",
                "native_pid": 0,
                "native_birth_token": "",
            }
        )


def test_rebuild_preserves_has_started_true_and_updates_mail_notifier_appendix(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Rebuilding a previously started stopped agent preserves `has_started=True` and updates appendix."""

    agent_def_dir = tmp_path / "agent-defs"
    runtime_root = tmp_path / "runtime"
    registry_root = tmp_path / "registry"
    mailbox_root = tmp_path / "mailboxes"
    _seed_claude_agent_defs(agent_def_dir)
    associate_registry_store(registry_root, mailbox_root)
    monkeypatch.setenv("HOUMAO_GLOBAL_REGISTRY_DIR", str(registry_root))
    monkeypatch.setenv("HOUMAO_GLOBAL_MAILBOX_DIR", str(mailbox_root))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))

    built = build_brain_home(
        BuildRequest(
            agent_def_dir=agent_def_dir,
            runtime_root=runtime_root,
            tool="claude",
            skills=["skill-a"],
            setup="default",
            auth="personal-a",
            agent_name="started-then-rebuilt",
            agent_id="started-rebuild-1",
            mailboxes=MailboxesDeclarativeConfig(
                offline=FilesystemMailboxDeclarativeConfig(
                    transport="filesystem",
                    filesystem_root=str(mailbox_root),
                )
            ),
        )
    )
    prepared = prepare_runtime_session(
        agent_def_dir=agent_def_dir,
        brain_manifest_path=built.manifest_path,
        role_name="reviewer",
        runtime_root=runtime_root,
        mode="headless",
        working_directory=tmp_path,
        agent_name="started-then-rebuilt",
        agent_id="started-rebuild-1",
        gateway_auto_attach=True,
        mail_notifier_appendix_text="Appendix v1",
    )

    monkeypatch.setattr(runtime_module, "HeadlessInteractiveSession", _FakeRevivalHeadlessSession)
    monkeypatch.setattr(
        runtime_module,
        "_create_backend_session",
        lambda **kwargs: _FakeRevivalHeadlessSession(
            tmux_session_name=str(kwargs.get("agent_identity") or "HOUMAO-started"),
            launch_plan=kwargs["launch_plan"],
        ),
    )
    monkeypatch.setattr(runtime_module, "list_tmux_sessions_shared", lambda: set())
    monkeypatch.setattr(runtime_module, "set_tmux_session_environment_shared", lambda **_: None)
    monkeypatch.setattr(runtime_module, "unset_tmux_session_environment_shared", lambda **_: None)
    monkeypatch.setattr(runtime_module, "tmux_session_exists_shared", lambda **_: True)
    monkeypatch.setattr(
        runtime_module,
        "_attach_gateway_for_controller",
        lambda *args, **kwargs: GatewayControlResult(
            status="ok",
            action="gateway_attach",
            detail="attached",
            gateway_host="127.0.0.1",
            gateway_port=18144,
        ),
    )

    controller = resume_stopped_runtime_session(
        agent_def_dir=agent_def_dir,
        session_manifest_path=prepared.manifest_path,
    )
    assert controller.start_stopped_session().status == "ok"
    assert controller.has_started is True
    assert controller.stop(force_cleanup=True).status == "ok"

    rebuilt = rebuild_stopped_session(
        agent_id="started-rebuild-1",
        brain_build_request=BuildRequest(
            agent_def_dir=agent_def_dir,
            runtime_root=runtime_root,
            tool="claude",
            skills=["skill-a", "skill-b"],
            setup="updated",
            auth="personal-a",
            mailboxes=MailboxesDeclarativeConfig(
                offline=FilesystemMailboxDeclarativeConfig(
                    transport="filesystem",
                    filesystem_root=str(mailbox_root),
                )
            ),
        ),
        agent_def_dir=agent_def_dir,
        role_name="reviewer",
        runtime_root=runtime_root,
        mail_notifier_appendix_text="Appendix v2",
    )
    assert rebuilt.has_started is True
    assert rebuilt.stop_reason == "rebuilt"

    gw_paths = gateway_paths_from_manifest_path(rebuilt.manifest_path)
    assert gw_paths is not None
    offline_binding = rebuilt.launch_plan.mailboxes.offline.binding
    assert offline_binding is not None
    scope_key = json.dumps(
        [offline_binding.agent_id, "offline", offline_binding.binding_id],
        separators=(",", ":"),
    )
    assert (
        read_gateway_mail_notifier_record(gw_paths.queue_path, scope_key=scope_key).appendix_text
        == "Appendix v2"
    )


def test_start_early_tmux_failure_skips_stop_gateway_and_returns_error_result(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Early prepare_stopped_revival failure on a dead tmux socket must not call _stop_gateway()."""

    from houmao.agents.realm_controller.backends.tmux_runtime import TmuxCommandError
    from houmao.agents.realm_controller.errors import BackendExecutionError

    agent_def_dir = tmp_path / "agent-defs"
    runtime_root = tmp_path / "runtime"
    registry_root = tmp_path / "registry"
    _seed_claude_agent_defs(agent_def_dir)
    monkeypatch.setenv("HOUMAO_GLOBAL_REGISTRY_DIR", str(registry_root))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))

    built = build_brain_home(
        BuildRequest(
            agent_def_dir=agent_def_dir,
            runtime_root=runtime_root,
            tool="claude",
            skills=["skill-a"],
            setup="default",
            auth="personal-a",
            agent_name="dead-socket-agent",
            agent_id="dead-socket-agent-1",
        )
    )
    prepared = prepare_runtime_session(
        agent_def_dir=agent_def_dir,
        brain_manifest_path=built.manifest_path,
        role_name="reviewer",
        runtime_root=runtime_root,
        mode="headless",
        working_directory=tmp_path,
        agent_name="dead-socket-agent",
        agent_id="dead-socket-agent-1",
        gateway_auto_attach=True,
    )

    class _DeadSocketHeadlessSession(_FakeRevivalHeadlessSession):
        def prepare_stopped_revival(self, *, tmux_session_name: str) -> None:
            raise BackendExecutionError(f"tmux startup at {tmux_session_name} exited with status 1")

    monkeypatch.setattr(runtime_module, "HeadlessInteractiveSession", _DeadSocketHeadlessSession)
    monkeypatch.setattr(
        runtime_module,
        "_create_backend_session",
        lambda **kwargs: _DeadSocketHeadlessSession(
            tmux_session_name=str(kwargs.get("agent_identity") or "HOUMAO-dead"),
            launch_plan=kwargs["launch_plan"],
        ),
    )
    monkeypatch.setattr(runtime_module, "list_tmux_sessions_shared", lambda: set())
    monkeypatch.setattr(
        runtime_module,
        "set_tmux_session_environment_shared",
        lambda **_: (_ for _ in ()).throw(
            TmuxCommandError("Failed to publish tmux launch variable HOUMAO_MANIFEST_PATH")
        ),
    )

    controller = resume_stopped_runtime_session(
        agent_def_dir=agent_def_dir,
        session_manifest_path=prepared.manifest_path,
    )
    stop_gateway_calls = 0

    def _forbid_stop_gateway() -> GatewayControlResult:
        nonlocal stop_gateway_calls
        stop_gateway_calls += 1
        raise TmuxCommandError("should not call _stop_gateway before gateway attach")

    monkeypatch.setattr(controller, "_stop_gateway", _forbid_stop_gateway)

    result = controller.start_stopped_session()
    assert result.status == "error"
    assert result.action == "start"
    assert "exited with status 1" in result.detail
    assert stop_gateway_calls == 0
    assert controller.has_started is False
    stored = load_managed_agent_record_by_agent_id("dead-socket-agent-1")
    assert stored is not None
    assert stored.lifecycle.state == "stopped"
    assert stored.lifecycle.stop_reason == "created"


def test_rebuild_stopped_session_merges_plugin_config_overrides_without_plugins_config(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """`rebuild_stopped_session` overlays `gateway_plugin_config_overrides` onto saved plugins."""

    from types import SimpleNamespace

    from pydantic import BaseModel

    from houmao.gateway.plugins import PluginConfigurationError

    class _AlphaSettings(BaseModel):
        channel: str
        keep: str

    monkeypatch.setattr(
        "houmao.gateway.plugins.discovery.load_plugin_definition",
        lambda _: SimpleNamespace(definition=SimpleNamespace(config_model=_AlphaSettings)),
    )

    agent_def_dir = tmp_path / "agent-defs"
    runtime_root = tmp_path / "runtime"
    registry_root = tmp_path / "registry"
    _seed_claude_agent_defs(agent_def_dir)
    monkeypatch.setenv("HOUMAO_GLOBAL_REGISTRY_DIR", str(registry_root))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))

    built = build_brain_home(
        BuildRequest(
            agent_def_dir=agent_def_dir,
            runtime_root=runtime_root,
            tool="claude",
            skills=["skill-a"],
            setup="default",
            auth="personal-a",
            agent_name="plugin-override-agent",
            agent_id="plugin-override-1",
        )
    )
    saved_plugins = GatewayPluginConfiguration(
        plugins={
            "alpha": PluginInstanceConfiguration(
                implementation="builtin.alpha",
                config={"channel": "old-room", "keep": "yes"},
            ),
            "beta": PluginInstanceConfiguration(
                implementation="builtin.beta",
                config={"mode": "stay"},
            ),
        }
    )
    prepare_runtime_session(
        agent_def_dir=agent_def_dir,
        brain_manifest_path=built.manifest_path,
        role_name="reviewer",
        runtime_root=runtime_root,
        mode="headless",
        working_directory=tmp_path,
        agent_name="plugin-override-agent",
        agent_id="plugin-override-1",
        gateway_auto_attach=True,
        gateway_plugins=saved_plugins,
    )

    rebuilt = rebuild_stopped_session(
        agent_id="plugin-override-1",
        brain_build_request=BuildRequest(
            agent_def_dir=agent_def_dir,
            runtime_root=runtime_root,
            tool="claude",
            skills=["skill-a"],
            setup="updated",
            auth="personal-a",
        ),
        agent_def_dir=agent_def_dir,
        role_name="reviewer",
        runtime_root=runtime_root,
        gateway_plugins=None,
        gateway_plugin_config_overrides={"alpha": {"channel": "new-room"}},
    )
    gw_paths = gateway_paths_from_manifest_path(rebuilt.manifest_path)
    assert gw_paths is not None
    desired = load_gateway_desired_config(gw_paths.desired_config_path)
    assert desired.desired_plugins is not None
    assert desired.desired_plugins.plugins["alpha"].config == {
        "channel": "new-room",
        "keep": "yes",
    }
    assert desired.desired_plugins.plugins["beta"].config == {"mode": "stay"}

    # Invalid plugin override fails before mutating the stopped home.
    with pytest.raises(PluginConfigurationError):
        rebuild_stopped_session(
            agent_id="plugin-override-1",
            brain_build_request=BuildRequest(
                agent_def_dir=agent_def_dir,
                runtime_root=runtime_root,
                tool="claude",
                skills=["skill-a"],
                setup="default",
                auth="personal-a",
            ),
            agent_def_dir=agent_def_dir,
            role_name="reviewer",
            runtime_root=runtime_root,
            gateway_plugin_config_overrides={"unknown-plugin": {"x": 1}},
        )
    assert (
        json.loads((rebuilt.home_path / "settings.json").read_text(encoding="utf-8"))["theme"]
        == "v2"
    )

    # Bare stopped agent rejects gateway_plugin_config_overrides before mutating home.
    bare_built = build_brain_home(
        BuildRequest(
            agent_def_dir=agent_def_dir,
            runtime_root=runtime_root,
            tool="claude",
            skills=["skill-a"],
            setup="default",
            auth="personal-a",
            agent_name="bare-override-agent",
            agent_id="bare-override-1",
        )
    )
    prepare_runtime_session(
        agent_def_dir=agent_def_dir,
        brain_manifest_path=bare_built.manifest_path,
        role_name="reviewer",
        runtime_root=runtime_root,
        mode="headless",
        working_directory=tmp_path,
        agent_name="bare-override-agent",
        agent_id="bare-override-1",
        gateway_auto_attach=False,
    )
    with pytest.raises(SessionManifestError, match="Gateway plugin selections require"):
        rebuild_stopped_session(
            agent_id="bare-override-1",
            brain_build_request=BuildRequest(
                agent_def_dir=agent_def_dir,
                runtime_root=runtime_root,
                tool="claude",
                skills=["skill-a"],
                setup="updated",
                auth="personal-a",
            ),
            agent_def_dir=agent_def_dir,
            role_name="reviewer",
            runtime_root=runtime_root,
            gateway_plugin_config_overrides={"alpha": {"channel": "x"}},
        )
