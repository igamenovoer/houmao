"""Integration coverage for the runtime-owned agent gateway contract."""

from __future__ import annotations

import json
import os
import signal
import socket
import sqlite3
import subprocess
import time
from pathlib import Path
from collections.abc import Iterator
from typing import Any, Callable, cast
from urllib import request

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from houmao.agents.realm_controller import cli, runtime as runtime_module
from houmao.agents.realm_controller.backends.headless_runner import _libc_pidfd_call
from houmao.agents.realm_controller.backends.dispatch_control import HeadlessDispatchControl
from houmao.agents.realm_controller.backends.headless_base import (
    HeadlessInteractiveSession,
    HeadlessSessionState,
)
from houmao.agents.realm_controller.gateway_storage import (
    AGENT_GATEWAY_HOST_ENV_VAR,
    AGENT_GATEWAY_PORT_ENV_VAR,
    AGENT_GATEWAY_PROTOCOL_VERSION_ENV_VAR,
    AGENT_GATEWAY_STATE_PATH_ENV_VAR,
    gateway_paths_from_manifest_path,
    read_gateway_notifier_audit_records,
    read_pid_file,
)
from houmao.agents.realm_controller.gateway_client import GatewayClient, GatewayEndpoint
from houmao.agents.realm_controller.gateway_models import (
    GatewayMailMessageRequestV1,
    GatewayMailNotifierPutV1,
    GatewayReminderCreateBatchV1,
    GatewayReminderDefinitionV1,
)
from houmao.agents.realm_controller.gateway_service import GatewayServiceRuntime
from houmao.agents.realm_controller.models import SessionControlResult, SessionEvent
from houmao.mailbox import MailboxPrincipal, bootstrap_filesystem_mailbox
from houmao.mailbox.filesystem import resolve_active_mailbox_local_sqlite_path
from houmao.mailbox.managed import DeliveryRequest, deliver_message
from houmao.mailbox.protocol import MailboxMessage, serialize_message_document
from houmao.mailbox.registry_config import associate_registry_store
from houmao.mailbox.scope import MailScope
from houmao.owned_paths import HOUMAO_GLOBAL_REGISTRY_DIR_ENV_VAR
from houmao.gateway.plugins import GatewayPluginConfiguration, PluginInstanceConfiguration
from houmao.gateway.access import GatewayAdminKey, GatewayClientBinding, public_key_text
from houmao.agents.realm_controller.runtime import start_runtime_session
from houmao.agents.realm_controller.gateway_storage import load_gateway_desired_config


def _write(path: Path, text: str) -> None:
    """Write one UTF-8 test fixture file."""

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _seed_brain_manifest(agent_def_dir: Path, tmp_path: Path) -> Path:
    """Create a minimal codex brain manifest and role package."""

    home_path = tmp_path / "home"
    home_path.mkdir(parents=True, exist_ok=True)
    (home_path / "auth.json").write_text('{"session_id":"test-session"}\n', encoding="utf-8")
    env_file = tmp_path / "vars.env"
    env_file.write_text("OPENAI_API_KEY=secret\n", encoding="utf-8")
    manifest_path = tmp_path / "brain.yaml"
    manifest_path.write_text(
        "\n".join(
            [
                "schema_version: 3",
                "inputs:",
                "  tool: codex",
                "  skills: []",
                "  setup: default",
                "  auth: default",
                "  adapter_path: /tmp/tool-adapter.yaml",
                "  preset_path: null",
                "launch_policy:",
                "  operator_prompt_mode: as_is",
                "runtime:",
                f"  runtime_root: {tmp_path}",
                "  home_id: test-home",
                f"  home_path: {home_path}",
                f"  launch_helper: {home_path / 'launch.sh'}",
                "  launch_executable: codex",
                "  launch_home_selector:",
                "    env_var: CODEX_HOME",
                f"    value: {home_path}",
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
                "  cao_parsing_mode: shadow_only",
                "credentials:",
                f"  auth_path: {tmp_path / 'auth'}",
                "  projected_files: []",
                "  env_contract:",
                f"    source_file: {env_file}",
                "    allowlisted_env_vars:",
                "      - OPENAI_API_KEY",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    _write(agent_def_dir / "roles/r/system-prompt.md", "Role prompt\n")
    return manifest_path


def _seed_gateway_defaults_blueprint(
    agent_def_dir: Path,
    *,
    port: int,
) -> Path:
    """Create one blueprint that carries persisted gateway listener defaults."""

    blueprint_path = agent_def_dir / "gpu-blueprint.yaml"
    blueprint_path.write_text(
        "\n".join(
            [
                "schema_version: 1",
                "name: gpu",
                "role: r",
                "brain_recipe: recipes/gpu.yaml",
                "gateway:",
                "  host: 127.0.0.1",
                f"  port: {port}",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    return blueprint_path


def _pick_unused_loopback_port() -> int:
    """Return one currently free loopback port."""

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _wait_until(
    predicate: Callable[[], bool],
    *,
    timeout_seconds: float = 5.0,
    interval_seconds: float = 0.05,
) -> None:
    """Poll until a predicate succeeds or the timeout elapses."""

    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(interval_seconds)
    raise AssertionError("Timed out waiting for condition.")


def _run_cli_json(
    capsys: pytest.CaptureFixture[str],
    argv: list[str],
) -> tuple[int, dict[str, Any], str]:
    """Run the CLI and parse one JSON object from stdout."""

    exit_code = cli.main(argv)
    captured = capsys.readouterr()
    payload = json.loads(captured.out) if captured.out.strip() else {}
    return exit_code, cast(dict[str, Any], payload), captured.err


def _rewrite_manifest_terminal_id(manifest_path: Path, *, terminal_id: str) -> None:
    """Replace the persisted CAO terminal id in both manifest locations."""

    payload = json.loads(manifest_path.read_text(encoding="utf-8"))
    payload["backend_state"]["terminal_id"] = terminal_id
    payload["cao"]["terminal_id"] = terminal_id
    manifest_path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def _deliver_unread_mailbox_message(
    mailbox_root: Path,
    *,
    message_id: str,
    recipient_principal_id: str,
    recipient_address: str,
) -> str:
    """Deliver one unread filesystem mailbox message for gateway notifier tests."""

    sender = MailboxPrincipal(
        principal_id="HOUMAO-sender",
        address="HOUMAO-sender@agents.localhost",
    )
    recipient = MailboxPrincipal(
        principal_id=recipient_principal_id,
        address=recipient_address,
    )
    bootstrap_filesystem_mailbox(mailbox_root, principal=sender)
    bootstrap_filesystem_mailbox(mailbox_root, principal=recipient)

    staged_message = mailbox_root / "staging" / f"{message_id}.md"
    request = DeliveryRequest.from_payload(
        {
            "staged_message_path": str(staged_message),
            "message_id": message_id,
            "thread_id": message_id,
            "in_reply_to": None,
            "references": [],
            "created_at_utc": "2026-03-16T09:00:00Z",
            "sender": {
                "principal_id": sender.principal_id,
                "address": sender.address,
            },
            "to": [
                {
                    "principal_id": recipient_principal_id,
                    "address": recipient_address,
                }
            ],
            "cc": [],
            "reply_to": [],
            "subject": "Gateway notifier integration message",
            "attachments": [],
            "headers": {},
        }
    )
    message = MailboxMessage(
        message_id=request.message_id,
        thread_id=request.thread_id,
        in_reply_to=request.in_reply_to,
        references=list(request.references),
        created_at_utc=request.created_at_utc,
        sender=request.sender.to_mailbox_principal(),
        to=[principal.to_mailbox_principal() for principal in request.to],
        cc=[principal.to_mailbox_principal() for principal in request.cc],
        reply_to=[principal.to_mailbox_principal() for principal in request.reply_to],
        subject=request.subject,
        body_markdown="Gateway integration body\n",
        attachments=[attachment.to_mailbox_attachment() for attachment in request.attachments],
        headers=dict(request.headers),
    )
    staged_message.parent.mkdir(parents=True, exist_ok=True)
    staged_message.write_text(serialize_message_document(message), encoding="utf-8")
    deliver_message(mailbox_root, request)
    return message_id


class _FakeTmuxEnv:
    """In-memory tmux environment store for manifest-path control tests."""

    def __init__(self) -> None:
        self.m_values: dict[str, dict[str, str]] = {}

    def set_env(self, *, session_name: str, env_vars: dict[str, str]) -> None:
        """Store or update session environment bindings."""

        bindings = self.m_values.setdefault(session_name, {})
        bindings.update(env_vars)

    def unset_env(self, *, session_name: str, variable_names: list[str]) -> None:
        """Remove selected session environment bindings."""

        bindings = self.m_values.setdefault(session_name, {})
        for name in variable_names:
            bindings.pop(name, None)

    def show_env(
        self, *, session_name: str, variable_name: str
    ) -> subprocess.CompletedProcess[str]:
        """Return tmux-style environment output for one variable."""

        value = self.m_values.get(session_name, {}).get(variable_name)
        if value is None:
            return subprocess.CompletedProcess(
                args=[],
                returncode=1,
                stdout="",
                stderr="unknown variable",
            )
        return subprocess.CompletedProcess(
            args=[],
            returncode=0,
            stdout=f"{variable_name}={value}\n",
            stderr="",
        )

    def get(self, *, session_name: str, variable_name: str) -> str | None:
        """Return one stored variable when present."""

        return self.m_values.get(session_name, {}).get(variable_name)


class _FakeHeadlessSessionRegistry:
    """Shared fake state across repeated headless start and resume calls."""

    def __init__(self, *, session_name: str) -> None:
        self.m_session_name = session_name
        self.m_session_id = "headless-session-1"
        self.m_prompts: list[str] = []
        self.m_prompt_calls: list[tuple[str, str | None, object | None, object | None]] = []
        self.m_interrupt_count = 0
        self.m_terminated = False


class _FakeCodexHeadlessSession(HeadlessInteractiveSession):
    """Minimal fake headless session for runtime and CLI integration tests."""

    m_registry: _FakeHeadlessSessionRegistry | None = None

    def __init__(
        self,
        *,
        launch_plan: Any,
        role_name: str,
        session_manifest_path: Path,
        agent_def_dir: Path | None = None,
        state: HeadlessSessionState | None = None,
        tmux_session_name: str | None = None,
        output_format: str = "stream-json",
    ) -> None:
        del role_name, agent_def_dir, output_format
        registry = type(self).m_registry
        if registry is None:
            raise AssertionError("Fake headless registry is not configured.")
        self.backend = "codex_headless"
        self.m_registry = registry
        self.m_dispatch_control: HeadlessDispatchControl | None = None
        self._session_manifest_path = session_manifest_path
        self._plan = launch_plan
        session_name = tmux_session_name or registry.m_session_name
        self._state = state or HeadlessSessionState(
            session_id=registry.m_session_id,
            turn_index=0,
            role_bootstrap_applied=True,
            working_directory=str(launch_plan.working_directory),
            tmux_session_name=session_name,
        )
        if self._state.session_id is None:
            self._state.session_id = registry.m_session_id
        if not self._state.working_directory:
            self._state.working_directory = str(launch_plan.working_directory)
        if not self._state.tmux_session_name:
            self._state.tmux_session_name = session_name

    def plugin_execution_identity(self) -> tuple[str, ...]:
        """Bind simulated native handoff to the actual managed test generation."""

        manifest = json.loads(self._session_manifest_path.read_text())
        return (str(manifest["registry_generation_id"]), self.m_registry.m_session_name)

    def configure_request_dispatch(self, control: HeadlessDispatchControl | None) -> None:
        """Use the same request fence without launching an actual provider process."""

        self.m_dispatch_control = control

    def send_prompt(
        self,
        prompt: str,
        *,
        turn_artifact_dir_name: str | None = None,
        session_selection: object | None = None,
        execution_model: object | None = None,
    ) -> list[SessionEvent]:
        """Record a direct prompt submission for the fake headless backend."""

        control = self.m_dispatch_control
        if control is not None:
            control.require_allowed()
        self.m_registry.m_prompts.append(prompt)
        self.m_registry.m_prompt_calls.append(
            (prompt, turn_artifact_dir_name, session_selection, execution_model)
        )
        if control is not None:
            control.confirm_handoff()
        self._state.turn_index += 1
        self._state.session_id = self.m_registry.m_session_id
        return [
            SessionEvent(
                kind="assistant",
                message=f"headless:{prompt}",
                turn_index=self._state.turn_index,
            )
        ]

    def interrupt(self) -> SessionControlResult:
        """Record one fake interrupt."""

        self.m_registry.m_interrupt_count += 1
        return SessionControlResult(status="ok", action="interrupt", detail="interrupted")

    def terminate(self) -> SessionControlResult:
        """Record fake session termination."""

        self.m_registry.m_terminated = True
        return SessionControlResult(status="ok", action="terminate", detail="stopped")

    def close(self) -> None:
        """Close the fake session."""

        return None

    def update_launch_plan(self, launch_plan: Any) -> None:
        """Update the persisted fake launch plan."""

        self._plan = launch_plan


class _FakeLocalInteractiveSession(HeadlessInteractiveSession):
    """Minimal fake local-interactive session for runtime and CLI integration tests."""

    m_registry: _FakeHeadlessSessionRegistry | None = None

    def __init__(
        self,
        *,
        launch_plan: Any,
        role_name: str,
        session_manifest_path: Path,
        agent_def_dir: Path | None = None,
        state: HeadlessSessionState | None = None,
        tmux_session_name: str | None = None,
    ) -> None:
        del role_name, session_manifest_path, agent_def_dir
        registry = type(self).m_registry
        if registry is None:
            raise AssertionError("Fake local-interactive registry is not configured.")
        self.backend = "local_interactive"
        self.m_registry = registry
        self._plan = launch_plan
        session_name = tmux_session_name or registry.m_session_name
        self._state = state or HeadlessSessionState(
            turn_index=0,
            role_bootstrap_applied=True,
            working_directory=str(launch_plan.working_directory),
            tmux_session_name=session_name,
        )
        if not self._state.working_directory:
            self._state.working_directory = str(launch_plan.working_directory)
        if not self._state.tmux_session_name:
            self._state.tmux_session_name = session_name

    def send_prompt(
        self,
        prompt: str,
        *,
        turn_artifact_dir_name: str | None = None,
    ) -> list[SessionEvent]:
        """Record a direct prompt submission for the fake local-interactive backend."""

        self.m_registry.m_prompts.append(prompt)
        self.m_registry.m_prompt_calls.append((prompt, turn_artifact_dir_name))
        self._state.turn_index += 1
        return [
            SessionEvent(
                kind="assistant",
                message=f"local:{prompt}",
                turn_index=self._state.turn_index,
            )
        ]

    def interrupt(self) -> SessionControlResult:
        """Record one fake interrupt."""

        self.m_registry.m_interrupt_count += 1
        return SessionControlResult(status="ok", action="interrupt", detail="interrupted")

    def terminate(self) -> SessionControlResult:
        """Record fake session termination."""

        self.m_registry.m_terminated = True
        return SessionControlResult(status="ok", action="terminate", detail="stopped")

    def close(self) -> None:
        """Close the fake session."""

        return None

    def update_launch_plan(self, launch_plan: Any) -> None:
        """Update the persisted fake launch plan."""

        self._plan = launch_plan


def _install_gateway_runtime_fakes(
    *,
    monkeypatch: pytest.MonkeyPatch,
    tmux_env: _FakeTmuxEnv,
    registry_root: Path,
    headless_registry: _FakeHeadlessSessionRegistry | None = None,
    local_interactive_registry: _FakeHeadlessSessionRegistry | None = None,
) -> None:
    """Install fake runtime session and tmux environment hooks."""

    monkeypatch.setenv(HOUMAO_GLOBAL_REGISTRY_DIR_ENV_VAR, str(registry_root.resolve()))
    if headless_registry is not None:
        _FakeCodexHeadlessSession.m_registry = headless_registry
        monkeypatch.setattr(
            "houmao.agents.realm_controller.runtime.CodexHeadlessSession",
            _FakeCodexHeadlessSession,
        )
    if local_interactive_registry is not None:
        _FakeLocalInteractiveSession.m_registry = local_interactive_registry
        monkeypatch.setattr(
            "houmao.agents.realm_controller.runtime.LocalInteractiveSession",
            _FakeLocalInteractiveSession,
        )
    monkeypatch.setattr(
        "houmao.agents.realm_controller.runtime.set_tmux_session_environment_shared",
        tmux_env.set_env,
    )
    monkeypatch.setattr(
        "houmao.agents.realm_controller.runtime.unset_tmux_session_environment_shared",
        tmux_env.unset_env,
    )
    monkeypatch.setattr(
        "houmao.agents.realm_controller.runtime.show_tmux_environment_shared",
        tmux_env.show_env,
    )


def _signal_fixture_gateway(manifest_path: Path, sig: signal.Signals) -> bool:
    """Pin the detached child's PID and verify its executable arguments before signaling."""
    paths = gateway_paths_from_manifest_path(manifest_path)
    assert paths is not None
    pid = read_pid_file(paths.pid_path)
    if pid is None:
        return False
    try:
        descriptor = _libc_pidfd_call("pidfd_open", pid, 0)
    except ProcessLookupError:
        return False
    try:
        expected = [
            b"-m",
            b"houmao.agents.realm_controller.gateway_service",
            b"--gateway-root",
            os.fsencode(paths.gateway_root),
        ]
        try:
            args = Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0")
        except FileNotFoundError:
            return False
        if not any(args[index : index + len(expected)] == expected for index in range(len(args))):
            return False
        _libc_pidfd_call("pidfd_send_signal", descriptor, sig, None, 0)
        return True
    finally:
        os.close(descriptor)


@pytest.fixture(autouse=True)
def cleanup_spawned_listeners(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Retire every real detached gateway this test allocated, including partial setup."""
    manifests: list[Path] = []
    start = runtime_module._start_gateway_process

    def remember_child(*, controller: Any, **kwargs: Any) -> int:
        """Register session ownership before the child can enter its startup wait."""
        manifests.append(controller.manifest_path)
        return start(controller=controller, **kwargs)

    monkeypatch.setattr(runtime_module, "_start_gateway_process", remember_child)
    yield
    for manifest in manifests:
        _signal_fixture_gateway(manifest, signal.SIGTERM)


def _assert_raw_cao_start_session_is_retired(
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
    *,
    extra_args: list[str] | None = None,
) -> None:
    """Assert that public raw `cao_rest` startup is rejected with migration guidance."""

    agent_def_dir = tmp_path / "repo"
    runtime_root = tmp_path / "runtime"
    brain_manifest_path = _seed_brain_manifest(agent_def_dir, tmp_path)
    argv = [
        "start-session",
        "--gateway-background",
        "--agent-def-dir",
        str(agent_def_dir),
        "--runtime-root",
        str(runtime_root),
        "--brain-manifest",
        str(brain_manifest_path),
        "--role",
        "r",
        "--backend",
        "cao_rest",
        "--workdir",
        str(tmp_path),
    ]
    if extra_args is not None:
        argv.extend(extra_args)
    exit_code, payload, err = _run_cli_json(capsys, argv)
    assert exit_code == 2
    assert payload == {}
    assert "Standalone CAO/old-server runtime workflows are retired" in err


def _start_headless_gateway_cli_session(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
    *,
    mailbox_root: Path | None = None,
) -> tuple[Path, Path, _FakeHeadlessSessionRegistry, _FakeTmuxEnv, dict[str, Any]]:
    """Start one maintained headless runtime session for gateway integration tests."""

    agent_def_dir = tmp_path / "repo"
    runtime_root = tmp_path / "runtime"
    brain_manifest_path = _seed_brain_manifest(agent_def_dir, tmp_path)
    headless_registry = _FakeHeadlessSessionRegistry(session_name="HOUMAO-headless")
    tmux_env = _FakeTmuxEnv()
    _install_gateway_runtime_fakes(
        monkeypatch=monkeypatch,
        tmux_env=tmux_env,
        registry_root=tmp_path / "registry",
        headless_registry=headless_registry,
    )
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.tmux_session_exists",
        lambda *, session_name: bool(session_name),
    )

    argv = [
        "start-session",
        "--gateway-background",
        "--agent-def-dir",
        str(agent_def_dir),
        "--runtime-root",
        str(runtime_root),
        "--brain-manifest",
        str(brain_manifest_path),
        "--role",
        "r",
        "--backend",
        "codex_headless",
        "--workdir",
        str(tmp_path),
        "--agent-identity",
        headless_registry.m_session_name,
    ]
    if mailbox_root is not None:
        associate_registry_store(tmp_path / "registry", mailbox_root)
        argv.extend(
            [
                "--mailbox-transport",
                "filesystem",
                "--mailbox-root",
                str(mailbox_root),
                "--mailbox-address",
                "HOUMAO-gateway@agents.localhost",
            ]
        )

    start_exit, start_payload, start_err = _run_cli_json(capsys, argv)
    assert start_exit == 0, start_err
    assert start_err == ""
    manifest_path = Path(str(start_payload["session_manifest"]))
    return agent_def_dir, manifest_path, headless_registry, tmux_env, start_payload


def test_start_session_rejects_retired_raw_cao_backend_even_with_gateway_auto_attach_args(
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    """Raw `cao_rest` startup should stay retired even when gateway args are present."""

    conflict_socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    conflict_socket.bind(("127.0.0.1", 0))
    conflict_socket.listen(1)
    conflict_port = int(conflict_socket.getsockname()[1])
    try:
        _assert_raw_cao_start_session_is_retired(
            capsys,
            tmp_path,
            extra_args=[
                "--gateway-host",
                "127.0.0.1",
                "--gateway-port",
                str(conflict_port),
            ],
        )
    finally:
        conflict_socket.close()


def test_launch_python_api_threads_complete_plugin_selection(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The launch-time Python boundary persists selections before child startup."""

    agent_def_dir = tmp_path / "repo"
    brain_manifest = _seed_brain_manifest(agent_def_dir, tmp_path)
    headless = _FakeHeadlessSessionRegistry(session_name="HOUMAO-plugin-launch")
    _install_gateway_runtime_fakes(
        monkeypatch=monkeypatch,
        tmux_env=_FakeTmuxEnv(),
        registry_root=tmp_path / "registry",
        headless_registry=headless,
    )
    selection = GatewayPluginConfiguration(
        plugins={"events": PluginInstanceConfiguration(implementation="external-example")}
    )
    observed: list[GatewayPluginConfiguration | None] = []

    def launch(**kwargs: Any) -> int:
        """Read persisted input at the same boundary used by the gateway child."""

        observed.append(
            load_gateway_desired_config(kwargs["paths"].desired_config_path).desired_plugins
        )
        return 43123

    monkeypatch.setattr("houmao.agents.realm_controller.runtime._start_gateway_process", launch)
    controller = start_runtime_session(
        agent_def_dir=agent_def_dir,
        brain_manifest_path=brain_manifest,
        role_name="r",
        runtime_root=tmp_path / "runtime",
        backend="codex_headless",
        working_directory=tmp_path,
        agent_identity=headless.m_session_name,
        gateway_auto_attach=True,
        gateway_execution_mode_override="detached_process",
        gateway_plugins=selection,
    )
    assert controller.gateway_mode == "managed"
    assert observed == [selection]
    paths = gateway_paths_from_manifest_path(controller.manifest_path)
    assert paths is not None
    assert load_gateway_desired_config(paths.desired_config_path).desired_plugins == selection


def test_runtime_owned_headless_launch_uses_persisted_gateway_defaults(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    """Resolve the initial listener host and port from the launch defaults."""

    agent_def_dir = tmp_path / "repo"
    runtime_root = tmp_path / "runtime"
    brain_manifest_path = _seed_brain_manifest(agent_def_dir, tmp_path)
    blueprint_path = _seed_gateway_defaults_blueprint(agent_def_dir, port=43123)
    headless_registry = _FakeHeadlessSessionRegistry(session_name="HOUMAO-headless")
    tmux_env = _FakeTmuxEnv()
    _install_gateway_runtime_fakes(
        monkeypatch=monkeypatch,
        tmux_env=tmux_env,
        registry_root=tmp_path / "registry",
        headless_registry=headless_registry,
    )
    captured_attach: dict[str, object] = {}
    monkeypatch.setattr(
        "houmao.agents.realm_controller.runtime._start_gateway_process",
        lambda *, controller, paths, host, port, execution_mode, tui_tracking_timings: (
            captured_attach.update(
                {
                    "controller": controller,
                    "paths": paths,
                    "host": host,
                    "port": port,
                    "execution_mode": execution_mode,
                    "tui_tracking_timings": tui_tracking_timings,
                }
            )
            or port
        ),
    )

    start_exit, start_payload, start_err = _run_cli_json(
        capsys,
        [
            "start-session",
            "--gateway-background",
            "--agent-def-dir",
            str(agent_def_dir),
            "--runtime-root",
            str(runtime_root),
            "--brain-manifest",
            str(brain_manifest_path),
            "--blueprint",
            str(blueprint_path),
            "--backend",
            "codex_headless",
            "--workdir",
            str(tmp_path),
            "--agent-identity",
            headless_registry.m_session_name,
        ],
    )
    assert start_exit == 0, start_err
    assert start_err == ""

    assert start_payload["gateway_mode"] == "managed"
    assert start_payload["gateway_host"] == "127.0.0.1"
    assert start_payload["gateway_port"] == 43123
    assert captured_attach["host"] == "127.0.0.1"
    assert captured_attach["port"] == 43123
    assert captured_attach["execution_mode"] == "detached_process"


def test_runtime_owned_headless_launch_publishes_internal_attach_contract(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    """Restore the internal launch contract from the same running body and manifest."""

    agent_def_dir = tmp_path / "repo"
    runtime_root = tmp_path / "runtime"
    brain_manifest_path = _seed_brain_manifest(agent_def_dir, tmp_path)
    headless_registry = _FakeHeadlessSessionRegistry(session_name="HOUMAO-headless")
    tmux_env = _FakeTmuxEnv()
    _install_gateway_runtime_fakes(
        monkeypatch=monkeypatch,
        tmux_env=tmux_env,
        registry_root=tmp_path / "registry",
        headless_registry=headless_registry,
    )
    captured_attach: dict[str, object] = {}
    monkeypatch.setattr(
        "houmao.agents.realm_controller.runtime._start_gateway_process",
        lambda *, controller, paths, host, port, execution_mode, tui_tracking_timings: (
            captured_attach.update(
                {
                    "controller": controller,
                    "paths": paths,
                    "host": host,
                    "port": port,
                    "execution_mode": execution_mode,
                    "tui_tracking_timings": tui_tracking_timings,
                }
            )
            or 43123
        ),
    )

    start_exit, start_payload, start_err = _run_cli_json(
        capsys,
        [
            "start-session",
            "--gateway-background",
            "--agent-def-dir",
            str(agent_def_dir),
            "--runtime-root",
            str(runtime_root),
            "--brain-manifest",
            str(brain_manifest_path),
            "--role",
            "r",
            "--backend",
            "codex_headless",
            "--workdir",
            str(tmp_path),
            "--agent-identity",
            headless_registry.m_session_name,
        ],
    )
    assert start_exit == 0, start_err
    assert start_err == ""

    assert start_payload["gateway_mode"] == "managed"
    assert start_payload["gateway_host"] == "127.0.0.1"
    assert start_payload["gateway_port"] == 43123
    paths = gateway_paths_from_manifest_path(Path(str(start_payload["session_manifest"])))
    assert paths is not None and paths.attach_path.is_file()
    attach = json.loads(paths.attach_path.read_text())
    assert attach["manifest_path"] == start_payload["session_manifest"]
    assert attach["backend"] == "codex_headless"
    paths.attach_path.unlink()
    captured_attach["controller"].ensure_gateway_capability()
    assert json.loads(paths.attach_path.read_text()) == attach
    assert captured_attach["host"] == "127.0.0.1"
    assert captured_attach["port"] == 0


def test_runtime_owned_local_interactive_gateway_link_uses_persisted_defaults(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    """Start the managed local-interactive listener using the persisted defaults."""

    agent_def_dir = tmp_path / "repo"
    runtime_root = tmp_path / "runtime"
    brain_manifest_path = _seed_brain_manifest(agent_def_dir, tmp_path)
    blueprint_path = _seed_gateway_defaults_blueprint(agent_def_dir, port=43123)
    local_registry = _FakeHeadlessSessionRegistry(session_name="HOUMAO-local")
    tmux_env = _FakeTmuxEnv()
    _install_gateway_runtime_fakes(
        monkeypatch=monkeypatch,
        tmux_env=tmux_env,
        registry_root=tmp_path / "registry",
        local_interactive_registry=local_registry,
    )
    captured_attach: dict[str, object] = {}
    monkeypatch.setattr(
        "houmao.agents.realm_controller.runtime._start_gateway_process",
        lambda *, controller, paths, host, port, execution_mode, tui_tracking_timings: (
            captured_attach.update(
                {
                    "controller": controller,
                    "paths": paths,
                    "host": host,
                    "port": port,
                    "execution_mode": execution_mode,
                    "tui_tracking_timings": tui_tracking_timings,
                }
            )
            or port
        ),
    )

    start_exit, start_payload, start_err = _run_cli_json(
        capsys,
        [
            "start-session",
            "--gateway-background",
            "--agent-def-dir",
            str(agent_def_dir),
            "--runtime-root",
            str(runtime_root),
            "--brain-manifest",
            str(brain_manifest_path),
            "--blueprint",
            str(blueprint_path),
            "--role",
            "r",
            "--backend",
            "local_interactive",
            "--workdir",
            str(tmp_path),
            "--agent-identity",
            local_registry.m_session_name,
        ],
    )
    assert start_exit == 0, start_err
    assert start_err == ""

    assert start_payload["gateway_mode"] == "managed"
    assert start_payload["gateway_host"] == "127.0.0.1"
    assert start_payload["gateway_port"] == 43123
    assert captured_attach["host"] == "127.0.0.1"
    assert captured_attach["port"] == 43123
    assert captured_attach["execution_mode"] == "detached_process"
    assert getattr(captured_attach["controller"], "launch_plan").backend == "local_interactive"


def test_gateway_cli_contract_rejects_retired_raw_cao_backend_startup(
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    """Gateway CLI coverage should not rely on retired raw `cao_rest` startup."""

    _assert_raw_cao_start_session_is_retired(capsys, tmp_path)


def test_gateway_http_mail_notifier_routes_follow_manifest_mailbox_contract(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    """Live gateway notifier routes should use the manifest-backed mailbox contract."""

    mailbox_root = tmp_path / "mailbox"
    agent_def_dir, manifest_path, _headless_registry, _tmux_env, start_payload = (
        _start_headless_gateway_cli_session(
            monkeypatch,
            capsys,
            tmp_path,
            mailbox_root=mailbox_root,
        )
    )
    paths = gateway_paths_from_manifest_path(manifest_path)
    assert paths is not None

    try:
        assert start_payload["gateway_mode"] == "managed"

        client = GatewayClient(
            endpoint=GatewayEndpoint(
                host="127.0.0.1",
                port=int(start_payload["gateway_port"]),
            )
        )

        initial_status = client.get_mail_notifier(channel="offline")
        assert initial_status.supported is True
        assert initial_status.enabled is False

        enabled_status = client.put_mail_notifier(
            GatewayMailNotifierPutV1(interval_seconds=60), channel="offline"
        )
        assert enabled_status.supported is True
        assert enabled_status.enabled is True
        assert enabled_status.interval_seconds == 60

        disabled_status = client.delete_mail_notifier(channel="offline")
        assert disabled_status.supported is True
        assert disabled_status.enabled is False

        _wait_until(lambda: paths.log_path.is_file())
        log_text = paths.log_path.read_text(encoding="utf-8")
        assert "mail notifier enabled interval_seconds=60" in log_text
        assert "mail notifier disabled" in log_text
    finally:
        _signal_fixture_gateway(manifest_path, signal.SIGTERM)


def test_gateway_runtime_mail_notifier_repeats_when_prompt_ready_returns(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    """Manifest-backed notifier polling should repeat for unchanged unread mail."""

    # This case starts the actual service below in-process so it observes the fake native body.
    monkeypatch.setattr(
        "houmao.agents.realm_controller.runtime._start_gateway_process",
        lambda **_: 43123,
    )
    mailbox_root = tmp_path / "mailbox"
    agent_def_dir, manifest_path, headless_registry, _tmux_env, start_payload = (
        _start_headless_gateway_cli_session(
            monkeypatch,
            capsys,
            tmp_path,
            mailbox_root=mailbox_root,
        )
    )

    paths = gateway_paths_from_manifest_path(manifest_path)
    assert paths is not None
    message_id = _deliver_unread_mailbox_message(
        mailbox_root,
        message_id="msg-20260316T090000Z-33333333333333333333333333333333",
        recipient_principal_id=str(start_payload["mailboxes"]["offline"]["binding"]["agent_id"]),
        recipient_address=str(start_payload["mailboxes"]["offline"]["binding"]["address"]),
    )

    runtime = GatewayServiceRuntime.from_gateway_root(
        gateway_root=paths.gateway_root,
        host="127.0.0.1",
        port=_pick_unused_loopback_port(),
    )
    runtime.start()
    try:
        runtime.put_mail_notifier(GatewayMailNotifierPutV1(interval_seconds=1), channel="offline")

        _wait_until(lambda: len(headless_registry.m_prompts) >= 1, timeout_seconds=5.0)
        first_prompt = headless_registry.m_prompts[0]
        assert message_id not in first_prompt
        assert "Use the mailbox API below directly for this round." in first_prompt
        assert f"Gateway: `http://127.0.0.1:{runtime.m_port}`" in first_prompt
        assert "Mailbox API: `GET /v1/email/status`" in first_prompt

        prompt_count = len(headless_registry.m_prompts)
        _wait_until(
            lambda: len(headless_registry.m_prompts) >= prompt_count + 1,
            timeout_seconds=5.0,
        )
        repeated_prompt = headless_registry.m_prompts[-1]
        assert message_id not in repeated_prompt
        assert "Use the mailbox API below directly for this round." in repeated_prompt
    finally:
        runtime.shutdown()

    audit_rows = read_gateway_notifier_audit_records(paths.queue_path)
    enqueued_rows = [row for row in audit_rows if row.outcome == "enqueued"]
    assert len(enqueued_rows) >= 2
    assert not any(row.outcome == "dedup_skip" for row in audit_rows)
    assert enqueued_rows[-1].unread_summary[0].message_ref == MailScope(
        start_payload["agent_id"],
        "offline",
        start_payload["mailboxes"]["offline"]["binding"]["binding_id"],
    ).encode(f"filesystem:{message_id}")


def test_gateway_http_reminder_routes_are_ephemeral_and_do_not_expand_request_kinds(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    """Keep reminder definitions ephemeral and reject them at the control prompt boundary."""

    agent_def_dir, manifest_path, headless_registry, _tmux_env, start_payload = (
        _start_headless_gateway_cli_session(monkeypatch, capsys, tmp_path)
    )
    try:
        assert start_payload["gateway_mode"] == "managed"

        endpoint = GatewayEndpoint(
            host="127.0.0.1",
            port=int(start_payload["gateway_port"]),
        )
        client = GatewayClient(endpoint=endpoint)

        scheduled_result = client.create_reminders(
            GatewayReminderCreateBatchV1(
                reminders=[
                    GatewayReminderDefinitionV1(
                        mode="one_off",
                        title="integration scheduled reminder",
                        prompt="integration scheduled reminder",
                        ranking=0,
                        start_after_seconds=60,
                    )
                ]
            )
        )
        scheduled_reminder = scheduled_result.reminders[0]
        assert (
            client.get_reminder(reminder_id=scheduled_reminder.reminder_id).reminder_id
            == scheduled_reminder.reminder_id
        )
        assert [reminder.reminder_id for reminder in client.list_reminders().reminders] == [
            scheduled_reminder.reminder_id
        ]

        delete_result = client.delete_reminder(reminder_id=scheduled_reminder.reminder_id)
        assert delete_result.deleted is True
        assert client.list_reminders().reminders == []

        invalid_request = request.Request(
            url=f"http://{endpoint.host}:{endpoint.port}/v1/control/prompt",
            method="POST",
            headers={"Content-Type": "application/json"},
            data=json.dumps(
                {
                    "schema_version": 1,
                    "kind": "reminder_prompt",
                    "payload": {"prompt": "should fail"},
                }
            ).encode("utf-8"),
        )
        with pytest.raises(Exception) as exc_info:
            request.urlopen(invalid_request, timeout=5.0)
        error = exc_info.value
        assert getattr(error, "code", None) == 422
        assert client.list_reminders().reminders == []
    finally:
        _signal_fixture_gateway(manifest_path, signal.SIGTERM)


def test_gateway_http_mail_read_route_marks_message_read_through_live_gateway(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    """Live gateway `/v1/mail/offline/read` should mark one filesystem message read."""

    mailbox_root = tmp_path / "mailbox"
    agent_def_dir, manifest_path, _headless_registry, _tmux_env, start_payload = (
        _start_headless_gateway_cli_session(
            monkeypatch,
            capsys,
            tmp_path,
            mailbox_root=mailbox_root,
        )
    )
    try:
        assert start_payload["gateway_mode"] == "managed"

        message_id = _deliver_unread_mailbox_message(
            mailbox_root,
            message_id="msg-20260316T090000Z-44444444444444444444444444444444",
            recipient_principal_id=str(
                start_payload["mailboxes"]["offline"]["binding"]["agent_id"]
            ),
            recipient_address=str(start_payload["mailboxes"]["offline"]["binding"]["address"]),
        )
        endpoint = f"http://127.0.0.1:{int(start_payload['gateway_port'])}"
        descriptor = GatewayClient(base_url=endpoint).describe_endpoint()
        signer = Ed25519PrivateKey.generate()
        signer_path = tmp_path / "gateway-mail-admin"
        signer_path.touch(mode=0o600)
        signer_path.write_bytes(
            signer.private_bytes(
                serialization.Encoding.PEM,
                serialization.PrivateFormat.OpenSSH,
                serialization.NoEncryption(),
            )
        )
        key = GatewayAdminKey(
            principal="mail-fixture", public_key=public_key_text(signer.public_key())
        )
        binding = GatewayClientBinding(
            base_url=endpoint,
            owner=descriptor.target.owner,
            purpose="register",
            private_key_path=str(signer_path),
        )
        GatewayClient(binding=binding, registration_key=key).add_admin_key(key)
        client = GatewayClient(binding=binding.model_copy(update={"purpose": "caller"}))

        state_response = client.read_mail(
            GatewayMailMessageRequestV1(
                expected_binding_id=start_payload["mailboxes"]["offline"]["binding"]["binding_id"],
                message_ref=MailScope(
                    start_payload["agent_id"],
                    "offline",
                    start_payload["mailboxes"]["offline"]["binding"]["binding_id"],
                ).encode(f"filesystem:{message_id}"),
            ),
            channel="offline",
        )

        assert state_response.transport == "filesystem"
        assert state_response.operation == "read"
        assert state_response.message.message_ref == MailScope(
            start_payload["agent_id"],
            "offline",
            start_payload["mailboxes"]["offline"]["binding"]["binding_id"],
        ).encode(f"filesystem:{message_id}")
        assert state_response.message.read is True

        local_sqlite_path = resolve_active_mailbox_local_sqlite_path(
            mailbox_root,
            address=str(start_payload["mailboxes"]["offline"]["binding"]["address"]),
        )
        with sqlite3.connect(local_sqlite_path) as connection:
            row = connection.execute(
                "SELECT is_read FROM message_state WHERE message_id = ?",
                (message_id,),
            ).fetchone()
        assert row == (1,)
    finally:
        _signal_fixture_gateway(manifest_path, signal.SIGTERM)


def test_gateway_http_mail_notifier_persists_queryable_audit_rows(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    """Live gateway notifier polling should persist queryable audit history."""

    # This case starts the actual service below in-process so it observes the fake native body.
    monkeypatch.setattr(
        "houmao.agents.realm_controller.runtime._start_gateway_process",
        lambda **_: 43123,
    )
    mailbox_root = tmp_path / "mailbox"
    agent_def_dir, manifest_path, headless_registry, _tmux_env, start_payload = (
        _start_headless_gateway_cli_session(
            monkeypatch,
            capsys,
            tmp_path,
            mailbox_root=mailbox_root,
        )
    )

    paths = gateway_paths_from_manifest_path(manifest_path)
    assert paths is not None
    message_id = _deliver_unread_mailbox_message(
        mailbox_root,
        message_id="msg-20260316T090000Z-33333333333333333333333333333333",
        recipient_principal_id=str(start_payload["mailboxes"]["offline"]["binding"]["agent_id"]),
        recipient_address=str(start_payload["mailboxes"]["offline"]["binding"]["address"]),
    )
    monkeypatch.setattr(
        GatewayServiceRuntime,
        "_tui_prompt_not_ready_reasons_locked",
        lambda self: [],
    )

    runtime = GatewayServiceRuntime.from_gateway_root(
        gateway_root=paths.gateway_root,
        host="127.0.0.1",
        port=_pick_unused_loopback_port(),
    )
    runtime.start()
    try:
        enabled_status = runtime.put_mail_notifier(
            GatewayMailNotifierPutV1(interval_seconds=1), channel="offline"
        )
        assert enabled_status.enabled is True

        _wait_until(lambda: bool(headless_registry.m_prompts), timeout_seconds=5.0)
        _wait_until(
            lambda: any(
                row.outcome == "enqueued"
                for row in read_gateway_notifier_audit_records(paths.queue_path)
            ),
            timeout_seconds=5.0,
        )

        audit_rows = read_gateway_notifier_audit_records(paths.queue_path)
        enqueued_rows = [row for row in audit_rows if row.outcome == "enqueued"]
        assert enqueued_rows
        assert enqueued_rows[-1].unread_count == 1
        assert enqueued_rows[-1].unread_summary[0].message_ref == MailScope(
            start_payload["agent_id"],
            "offline",
            start_payload["mailboxes"]["offline"]["binding"]["binding_id"],
        ).encode(f"filesystem:{message_id}")
        assert enqueued_rows[-1].enqueued_request_id is not None
        assert headless_registry.m_prompts
        latest_prompt = headless_registry.m_prompts[-1]
        assert message_id not in latest_prompt
        assert "`GET /v1/email/offline/messages`" in latest_prompt
    finally:
        runtime.shutdown()


def test_gateway_status_cleans_up_stale_live_bindings_after_gateway_crash(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    """Gateway status should clear stale live bindings after an external crash."""

    agent_def_dir, manifest_path, headless_registry, tmux_env, start_payload = (
        _start_headless_gateway_cli_session(monkeypatch, capsys, tmp_path)
    )
    paths = gateway_paths_from_manifest_path(manifest_path)
    assert paths is not None

    try:
        assert start_payload["gateway_mode"] == "managed"

        gateway_pid = read_pid_file(paths.pid_path)
        assert gateway_pid is not None
        assert (
            GatewayClient(
                endpoint=GatewayEndpoint(host="127.0.0.1", port=start_payload["gateway_port"])
            )
            .status()
            .gateway_health
            == "healthy"
        )
        assert _signal_fixture_gateway(manifest_path, signal.SIGKILL)
        time.sleep(0.2)

        status_exit, status_payload, status_err = _run_cli_json(
            capsys,
            [
                "gateway-status",
                "--agent-def-dir",
                str(agent_def_dir),
                "--agent-identity",
                str(manifest_path),
            ],
        )
        assert status_exit == 0
        assert status_err == ""
        assert status_payload["gateway_health"] == "not_attached"
        assert (
            tmux_env.get(
                session_name=headless_registry.m_session_name,
                variable_name=AGENT_GATEWAY_HOST_ENV_VAR,
            )
            is None
        )
        assert (
            tmux_env.get(
                session_name=headless_registry.m_session_name,
                variable_name=AGENT_GATEWAY_STATE_PATH_ENV_VAR,
            )
            is None
        )
        assert (
            tmux_env.get(
                session_name=headless_registry.m_session_name,
                variable_name=AGENT_GATEWAY_PORT_ENV_VAR,
            )
            is None
        )
        assert (
            tmux_env.get(
                session_name=headless_registry.m_session_name,
                variable_name=AGENT_GATEWAY_PROTOCOL_VERSION_ENV_VAR,
            )
            is None
        )
    finally:
        _signal_fixture_gateway(manifest_path, signal.SIGTERM)
