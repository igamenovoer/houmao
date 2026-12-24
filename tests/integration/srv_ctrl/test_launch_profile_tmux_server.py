"""Exercise project birth and revival on explicitly isolated tmux servers."""

from __future__ import annotations

from collections.abc import Iterator
from io import BytesIO
import json
import os
from pathlib import Path
import pwd
import shutil
import subprocess
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from typing import Any

from click.testing import CliRunner, Result
import pytest

from houmao.agents.realm_controller.models import GatewayControlResult
from houmao.agents.realm_controller.runtime import RuntimeSessionController
from houmao.execution import tmux_selection
from houmao.execution.models import (
    ControllerScopeV1,
    ExecutionProfileV1,
    ExecutionRequestV1,
    ExecutionResponseV1,
)
from houmao.execution.owner import OwnerPolicyV1, serve_stdio
from houmao.execution.protocol import decode_response, encode_request
from houmao.execution.tmux import TmuxServer, tmux_server_scope
from houmao.passive_server.config import PassiveServerConfig
from houmao.passive_server.service import PassiveServerService
from houmao.srv_ctrl.commands.main import cli
from tests.fixtures.cccc_registration import signed_registration


def _invoke(*args: str) -> dict[str, Any]:
    """Run a manager command and decode its JSON object."""

    result = CliRunner().invoke(cli, ["--print-json", *args])
    assert result.exit_code == 0, result.output
    payload, _ = json.JSONDecoder().raw_decode(result.stdout.lstrip())
    assert isinstance(payload, dict)
    return payload


def _launch(*args: str) -> Result:
    """Invoke the selected profile for error-path assertions."""

    return CliRunner().invoke(cli, ["project", "agents", "launch", "--profile", "review", *args])


def _wait_for_server_exit(socket: Path) -> None:
    """Allow the explicitly addressed tmux process to exit after its final session."""

    server = TmuxServer(socket, allow_start=False)
    deadline = monotonic() + 4
    while monotonic() < deadline:
        result = server.command(["list-sessions"])
        if result.returncode and (
            "no server running" in result.stderr or "No such file or directory" in result.stderr
        ):
            return
        sleep(0.05)
    raise AssertionError(f"Expected the isolated server at {socket} to exit: {result}")


@pytest.fixture
def socket_root(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[Path]:
    """Initialize a synthetic Codex project and a short, private tmux namespace."""

    if shutil.which("tmux") is None:
        pytest.skip("tmux is required")
    for name in ("TMUX", "TMUX_PANE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("HOUMAO_GLOBAL_REGISTRY_DIR", str(tmp_path / "registry"))
    monkeypatch.setenv("HOUMAO_GLOBAL_RUNTIME_DIR", str(tmp_path / "runtime"))
    monkeypatch.chdir(tmp_path)
    executable = tmp_path / "codex"
    executable.write_text("#!/bin/sh\nprintf '%s\\n' 'codex-cli 0.173.0'\n", encoding="utf-8")
    executable.chmod(0o700)
    auth = tmp_path / "auth.json"
    auth.write_text('{"logged_in": true}\n', encoding="utf-8")
    monkeypatch.setenv("PATH", f"{tmp_path}:{os.environ['PATH']}")
    _invoke("project", "init")
    _invoke(
        "project",
        "specialist",
        "create",
        "--name",
        "researcher",
        "--tool",
        "codex",
        "--api-key",
        "synthetic-key",
        "--codex-auth-json",
        str(auth),
        "--system-prompt",
        "Review the supplied inputs.",
    )
    _invoke(
        "project",
        "profile",
        "create",
        "--name",
        "review",
        "--specialist",
        "researcher",
        "--agent-name",
        "reviewer",
        "--mode",
        "headless",
        "--prompt-mode",
        "unattended",
        "--no-gateway",
        "--tmux-server",
        "new",
    )
    with TemporaryDirectory(prefix="hm-prof-") as directory:
        base = Path(directory)
        monkeypatch.setattr(tmux_selection, "_managed_socket_directory", lambda _uid: base)
        monkeypatch.setenv("TMUX_TMPDIR", str(base))
        try:
            yield base
        finally:
            for socket in base.rglob("*"):
                if socket.is_socket():
                    TmuxServer(socket).command(["kill-server"], no_start=True)


def _start_sibling(socket: Path, name: str) -> TmuxServer:
    """Create a test-owned session on an explicitly addressed socket."""

    server = TmuxServer(socket)
    server.start(
        ["-f", "/dev/null", "new-session", "-d", "-s", name], environment=os.environ
    ).require_success()
    return server


@pytest.mark.parametrize("mode", ("tui", "headless"))
def test_native_birth_is_discoverable_until_stop(
    socket_root: Path, monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    """Discover a real isolated tmux launch and drop it after manager stop."""

    if mode == "tui":
        monkeypatch.setenv("HOUMAO_CODEX_LEGACY_TUI_TRACKING", "1")
    project = Path.cwd()
    (project / "codex").write_text(
        "#!/bin/bash\n"
        'case "$1" in\n'
        "  --version|-V) printf '%s\\n' 'codex-cli 0.173.0';;\n"
        "  *) exec -a codex sleep 30;;\n"
        "esac\n",
        encoding="utf-8",
    )
    service = PassiveServerService(
        PassiveServerConfig(runtime_root=project / "runtime", registry_root=project / "registry")
    )

    start = _invoke("project", "agents", "launch", "--profile", "review", "--mode", mode)
    manifest = json.loads(Path(start["manifest_path"]).read_text())
    assert manifest["gateway_mode"] == start["gateway_mode"] == "managed"
    assert start["gateway_port"] > 0 and int(start["gateway_tmux_window_index"]) >= 1
    binding = manifest["tmux"]
    assert Path(binding["socket_path"]).is_relative_to(socket_root)
    assert binding["session_name"] in TmuxServer(binding["socket_path"]).list_sessions()
    from houmao.agents.realm_controller.gateway_client import GatewayClient

    gateway = GatewayClient(base_url=f"http://127.0.0.1:{start['gateway_port']}")
    page = gateway.capabilities(limit=1)
    assert page.target.incarnation == manifest["registry_generation_id"]
    assert len(page.operations) == 1 and page.next_cursor
    rest = gateway.capabilities(limit=1, cursor=page.next_cursor)
    assert rest.operations[0].operation_id != page.operations[0].operation_id
    assert not gateway.capabilities(operation_id="chat.send").operations
    agent_id = start["agent_id"]
    assert [agent["agent_id"] for agent in _invoke("agents", "global", "list")["agents"]] == [
        agent_id
    ]
    service.m_discovery.scan_once()
    assert [(agent.agent_id, agent.mode) for agent in service.list_agents().agents] == [
        (agent_id, mode)
    ]

    assert _invoke("agents", "single", "--agent-id", agent_id, "stop")["success"]
    assert _invoke("agents", "global", "list")["agents"] == []
    service.m_discovery.scan_once()
    assert service.list_agents().agents == []


def test_manager_reports_required_startup_failure_and_can_retry(
    socket_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Pass a required startup error through the CLI after undoing the exact birth."""

    socket = socket_root / "manager-required.sock"
    server = _start_sibling(socket, "keeper")
    args = (
        "--session-name",
        "manager-failure",
        "--tmux-server",
        "socket",
        "--tmux-socket-path",
        str(socket),
    )

    def fail_publication(self: RuntimeSessionController, **kwargs: object) -> None:
        """Fail after the new runtime began using the shared test socket."""

        assert "manager-failure" in server.list_sessions()
        raise OSError("required gateway publication failed")

    with monkeypatch.context() as patch:
        patch.setattr(RuntimeSessionController, "ensure_gateway_capability", fail_publication)
        result = _launch(*args)
    assert result.exit_code == 1
    assert "required gateway publication failed" in result.output
    assert server.list_sessions() == {"keeper"}
    assert _invoke("agents", "global", "list")["agents"] == []

    start = _invoke("project", "agents", "launch", "--profile", "review", *args)
    assert _invoke("agents", "single", "--agent-id", start["agent_id"], "stop")["success"]
    assert server.list_sessions() == {"keeper"}


def test_managed_launch_rolls_back_on_gateway_failure(
    socket_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A failed listener withdraws only its own body, registry record and manifest."""

    socket = socket_root / "gateway-required.sock"
    server = _start_sibling(socket, "keeper")
    manifests: list[Path] = []

    def fail_start(controller: RuntimeSessionController, **kwargs: object) -> None:
        manifests.append(controller.manifest_path)
        assert json.loads(controller.manifest_path.read_text())["gateway_mode"] == "managed"
        raise OSError("required gateway listener unavailable")

    monkeypatch.setattr(RuntimeSessionController, "_start_gateway", fail_start)
    result = _launch("--tmux-server", "socket", "--tmux-socket-path", str(socket))
    assert result.exit_code != 0
    assert "required gateway listener unavailable" in result.output
    assert manifests and not manifests[0].exists()
    assert server.list_sessions() == {"keeper"}
    assert _invoke("agents", "global", "list")["agents"] == []


def _assert_installed_availability_error(scope: list[str], arguments: list[str], code: str) -> None:
    """Require the installed JSON entrypoint to return the safe error on stderr."""

    result = subprocess.run(
        ["houmao-mgr", "--print-json", *scope, *arguments],
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert result.returncode != 0 and result.stdout == ""
    error = json.loads(result.stderr)["error"]
    assert error["code"] == code and error["dispatch_outcome"] == "not_sent"
    assert "--help" in error["help_command"]


def _assert_unavailable_passive_operations(agent_id: str, code: str) -> None:
    """Reach the actual ingress for a selected bare target or dead gateway."""

    from fastapi.testclient import TestClient
    from houmao.passive_server.app import create_app

    root = Path.cwd()
    service = PassiveServerService(
        PassiveServerConfig(runtime_root=root / "runtime", registry_root=root / "registry")
    )
    service.m_discovery.scan_once()
    client = TestClient(create_app(service=service))
    base = f"/houmao/agents/{agent_id}"
    for method, path, body in (
        ("GET", "/gateway/memory", None),
        ("GET", "/gateway/reminders", None),
        ("GET", "/gateway/mail-notifier/offline", None),
        ("POST", "/gateway/control/send-keys", {"sequence": "private Canary"}),
        ("GET", "/email/status", None),
        ("GET", "/email/offline/messages?expected_binding_id=sample", None),
        ("POST", "/gateway/work-requests", {"text": "private Canary"}),
        ("POST", "/gateway/control/prompt", {"prompt": "private Canary"}),
        ("POST", "/gateway/control/interrupt", {"dispatch": "queued"}),
    ):
        response = client.request(method, base + path, json=body)
        assert response.status_code == 502, (path, response.text)
        assert response.json().get("code") == code, (path, response.text)
        assert "error" in response.json(), (path, response.text)
        error = response.json()["error"]
        assert error["code"] == code and error["operation"]
        assert error["dispatch_outcome"] == "not_sent" and error["recovery"]["command"]
        assert "private Canary" not in response.text


def test_bare_launch_is_permanent(socket_root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A bare session has no listener and cannot acquire one through a live command."""

    from houmao.agents.realm_controller.errors import SessionManifestError
    from houmao.agents.realm_controller.manifest import update_session_manifest

    report = _invoke("project", "agents", "launch", "--profile", "review", "--no-gateway")
    manifest = Path(report["manifest_path"])
    assert report["gateway_mode"] == json.loads(manifest.read_text())["gateway_mode"] == "bare"
    from types import SimpleNamespace
    from houmao.srv_ctrl.commands.agents import core

    monkeypatch.setattr(
        core,
        "resolve_self_manifest",
        lambda: SimpleNamespace(payload=SimpleNamespace(gateway_mode="bare")),
    )
    capabilities = _invoke("agents", "self", "capabilities")
    assert capabilities["gateway_mode"] == "bare" and "chat" in capabilities["unavailable"]
    assert {row["placement"] for row in capabilities["operations"]} == {
        "host_control_plane",
        "barebone_one_off",
    }
    assert "gateway_port" not in report
    with pytest.raises(SessionManifestError, match="immutable"):
        update_session_manifest(manifest, {"gateway_mode": "managed"})
    scope = ["agents", "single", "--agent-id", report["agent_id"]]
    for command in (
        ["files", "mounts"],
        ["gateway", "reminders", "list"],
        ["gateway", "mail-notifier", "status", "--channel", "offline"],
        ["gateway", "send-keys", "--sequence", "private Canary"],
        ["memory", "memo", "show"],
        ["control", "interrupt", "--dispatch", "queued"],
        ["work", "submit", "--unsigned", "--text", "testing"],
    ):
        refused = CliRunner().invoke(cli, [*scope, *command])
        assert refused.exit_code != 0 and "gateway_required" in refused.output, refused.output
    _assert_installed_availability_error(scope, ["files", "mounts"], "gateway_required")
    _assert_unavailable_passive_operations(report["agent_id"], "gateway_required")
    for operation in ("attach", "detach"):
        result = CliRunner().invoke(
            cli, ["agents", "single", "--agent-id", report["agent_id"], "gateway", operation]
        )
        assert result.exit_code != 0 and "relaunch" in result.output
    assert _invoke("agents", "single", "--agent-id", report["agent_id"], "stop")["success"]


def test_bare_headless_interrupt_and_saved_artifacts(socket_root: Path) -> None:
    """Interrupt one attributable native process and read its saved turn after stop."""

    from houmao.agents.realm_controller.usage_support import headless_artifact_process_alive

    (Path.cwd() / "codex").write_text(
        "#!/bin/sh\n"
        'if [ "$1" = "--version" ] || [ "$1" = "-V" ]; then echo "codex-cli 0.173.0"; exit 0; fi\n'
        """echo '{"type":"thread.started","thread_id":"synthetic-thread"}'\n"""
        'case "$*" in *finish_token*) exit 0;; esac\n'
        "exec sleep 40\n",
        encoding="utf-8",
    )
    start = _invoke("project", "agents", "launch", "--profile", "review", "--no-gateway")
    scope = ["agents", "single", "--agent-id", start["agent_id"]]
    manifest = Path(start["manifest_path"])
    root = manifest.parent / "manifest.turn-artifacts"
    manager = shutil.which("houmao-mgr")
    assert manager is not None
    completed = _invoke(*scope, "control", "prompt", "--text", "finish_token")
    assert completed["delivery_state"] == "completed"
    assert _invoke(*scope, "turn", "status", completed["headless_turn_id"])["returncode"] == 0
    with subprocess.Popen(
        [manager, "--print-json", *scope, "control", "prompt", "--text", "Wait for an interrupt."],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    ) as command:
        try:
            deadline = monotonic() + 12
            while monotonic() < deadline and command.poll() is None:
                turns = [p for p in root.glob("bare-*") if headless_artifact_process_alive(p)]
                if turns:
                    break
                sleep(0.05)
            else:
                problem = (
                    command.communicate() if command.poll() is not None else "No live artifact"
                )
                pytest.fail(str(problem))
            turn_id = turns[0].name
            assert _invoke(*scope, "turn", "status", turn_id)["status"] == "active"
            assert _invoke(*scope, "control", "interrupt")["success"]
            stdout, stderr = command.communicate(timeout=10)
            assert command.returncode != 0 and turn_id in stderr, (stdout, stderr)
        finally:
            if command.poll() is None:
                command.terminate()
            _invoke(*scope, "stop")
    assert _invoke(*scope, "turn", "status", turn_id)["returncode"] != 0
    assert _invoke(*scope, "turn", "events", turn_id)["turn_id"] == turn_id
    for artifact in ("stdout", "stderr"):
        result = CliRunner().invoke(cli, [*scope, "turn", artifact, turn_id])
        assert result.exit_code == 0, result.output
    assert not (manifest.parent / "gateway" / "queue.sqlite").exists()


def test_bare_email_poll_and_send_with_offline_adapter(socket_root: Path) -> None:
    """Exercise one-off email through the explicit bare launch and filesystem store."""

    _invoke(
        "mailbox",
        "init",
        "--mailbox-root",
        str(Path.cwd() / "mailbox"),
        "--registry-root",
        str(Path.cwd() / "registry"),
    )
    _invoke(
        "project",
        "profile",
        "set",
        "--name",
        "review",
        "--mail-transport",
        "filesystem",
        "--mail-address",
        "reviewer@houmao.localhost",
        "--mail-root",
        str(Path.cwd() / "mailbox"),
    )
    start = _invoke("project", "agents", "launch", "--profile", "review", "--no-gateway")
    scope = ["agents", "single", "--agent-id", start["agent_id"]]
    try:
        status = _invoke(*scope, "email", "status")
        slot = status["offline"]
        arguments = ["--channel", "offline", "--expected-binding-id", slot["binding_id"]]
        empty = _invoke(*scope, "email", "list", *arguments)
        assert empty["messages"] == []
        receipt = _invoke(
            *scope,
            "email",
            "send",
            *arguments,
            "--to",
            slot["address"],
            "--subject",
            "One-off poll",
            "--body-content",
            "Saved body",
        )
        assert receipt["authoritative"] is True and receipt["execution_path"] == "manager_direct"
        page = _invoke(
            *scope, "email", "list", *arguments, "--read-state", "unread", "--limit", "1"
        )
        assert page["messages"][0]["subject"] == "One-off poll"
    finally:
        _invoke(*scope, "stop")


def test_bare_sender_submits_attributed_work_to_managed_peer(socket_root: Path) -> None:
    """Use the bare owner's configured peer key on a separate managed listener."""

    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    sender = _invoke(
        "project",
        "agents",
        "launch",
        "--profile",
        "review",
        "--no-gateway",
        "--name",
        "bare-sender",
    )
    source = ["agents", "single", "--agent-id", sender["agent_id"]]
    try:
        receiver = _invoke(
            "project", "agents", "launch", "--profile", "review", "--name", "work-target"
        )
        target = ["agents", "single", "--agent-id", receiver["agent_id"]]
        try:
            private = socket_root / "sender-key"
            public = socket_root / "sender-key.pub"
            key = Ed25519PrivateKey.generate()
            private.touch(mode=0o600)
            private.write_bytes(
                key.private_bytes(
                    serialization.Encoding.PEM,
                    serialization.PrivateFormat.OpenSSH,
                    serialization.NoEncryption(),
                )
            )
            public.write_bytes(
                key.public_key().public_bytes(
                    serialization.Encoding.OpenSSH, serialization.PublicFormat.OpenSSH
                )
            )
            _invoke(*source, "access", "peer-signer", "--key", str(private))
            _invoke(
                *target,
                "access",
                "principal-add",
                "requesting-peer",
                "--kind",
                "agent",
                "--label",
                "Fixture sender",
                "--logical-agent-id",
                sender["agent_id"],
            )
            _invoke(
                *target,
                "access",
                "credential-enroll",
                "requesting-peer",
                "--public-key",
                str(public),
            )
            result = _invoke(
                *target,
                "work",
                "submit",
                "--source-agent-id",
                sender["agent_id"],
                "--text",
                "/compact\nverbatim task",
            )
            assert result["request_kind"] == "submit_work_request" and result["state"] == "accepted"
            assert sender["gateway_mode"] == "bare"
        finally:
            _invoke(*target, "stop")
    finally:
        _invoke(*source, "stop")


def test_gateway_death_leaves_only_persisted_evidence(socket_root: Path) -> None:
    """Kill this isolated gateway pane, inspect state, and recover through relaunch."""

    start = _invoke("project", "agents", "launch", "--profile", "review")
    manifest = Path(start["manifest_path"])
    saved = json.loads(manifest.read_text())
    server = TmuxServer(saved["tmux"]["socket_path"], allow_start=False)
    session = saved["tmux"]["session_name"]
    index = int(start["gateway_tmux_window_index"])
    assert index > 0 and Path(server.socket_path).is_relative_to(socket_root)
    scope = ["agents", "single", "--agent-id", start["agent_id"]]
    _invoke(*scope, "memory", "memo", "set", "--content", "stored while the gateway was live")
    memo = Path(saved["runtime"]["memo_file"])
    original = memo.read_bytes()
    assert b"stored while the gateway was live" in original
    server.command(["kill-window", "-t", f"{session}:{index}"]).require_success()
    assert session in server.list_sessions()
    for command in (
        ["files", "mounts"],
        ["gateway", "reminders", "list"],
        ["gateway", "mail-notifier", "status", "--channel", "offline"],
        ["gateway", "send-keys", "--sequence", "private Canary"],
        ["email", "list", "--channel", "offline"],
        ["memory", "memo", "show"],
        ["memory", "memo", "append", "--content", "must be rejected"],
        ["email", "status"],
        ["control", "prompt", "--text", "must not enter the terminal"],
        ["control", "interrupt"],
        ["work", "submit", "--unsigned", "--text", "testing"],
    ):
        result = CliRunner().invoke(cli, [*scope, *command])
        assert result.exit_code != 0 and "gateway_dead" in result.output, result.output
    _assert_installed_availability_error(
        scope, ["email", "list", "--channel", "offline"], "gateway_dead"
    )
    _assert_unavailable_passive_operations(start["agent_id"], "gateway_dead")
    assert memo.read_bytes() == original
    state = _invoke(*scope, "state")
    assert state["identity"]["agent_id"] == saved["agent_id"]
    assert manifest.is_file()
    relaunched = _invoke(*scope, "restart")
    assert relaunched["success"], relaunched["detail"]
    assert _invoke(*scope, "gateway", "status")["gateway_health"] == "healthy"
    assert _invoke(*scope, "stop")["success"]


def test_full_relaunch_retires_listener_when_successor_start_fails(
    socket_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Retire the predecessor even when the replacement listener cannot start."""
    start = _invoke("project", "agents", "launch", "--profile", "review")
    manifest = Path(start["manifest_path"])
    original = json.loads(manifest.read_text())
    server = TmuxServer(original["tmux"]["socket_path"], allow_start=False)
    assert Path(server.socket_path).is_relative_to(socket_root)
    session = original["tmux"]["session_name"]
    window = f"{session}:{start['gateway_tmux_window_index']}"
    scope = ["agents", "single", "--agent-id", start["agent_id"]]

    def refuse_successor(_controller: RuntimeSessionController) -> GatewayControlResult:
        """Verify the predecessor already exited before refusing the new listener."""
        assert server.command(["list-panes", "-t", window]).returncode != 0
        return GatewayControlResult(
            status="error", action="gateway_attach", detail="Successor listener could not start."
        )

    try:
        with monkeypatch.context() as patch:
            patch.setattr(RuntimeSessionController, "_start_gateway", refuse_successor)
            invocation = CliRunner().invoke(cli, ["--print-json", *scope, "restart", "--full"])
            assert invocation.exit_code == 1
            result = json.loads(invocation.stdout)
        assert not result["success"] and "Successor listener" in result["detail"]
        successor = json.loads(manifest.read_text())
        assert successor["registry_generation_id"] != original["registry_generation_id"]
        assert successor["gateway_mode"] == "managed"
        blocked = CliRunner().invoke(cli, [*scope, "memory", "memo", "show"])
        assert blocked.exit_code != 0 and "gateway_dead" in blocked.output
        assert _invoke(*scope, "restart")["success"]
        assert _invoke(*scope, "gateway", "status")["gateway_health"] == "healthy"
    finally:
        _invoke(*scope, "stop")


@pytest.mark.parametrize(
    "replace_registration", [False, True], ids=["full-relaunch", "replaced-actor"]
)
def test_relaunch_recovers_only_the_original_registration(
    socket_root: Path, replace_registration: bool
) -> None:
    """Recover a real listener under its original signer and rotate on full relaunch."""

    from houmao.agents.realm_controller.gateway_access_runtime import gateway_access_for_manifest

    with signed_registration(socket_root, "test-recovery") as (config, identity, calls):
        try:
            first = _invoke(
                "project",
                "agents",
                "launch",
                "--profile",
                "review",
                "--agent-id",
                "test-recovery",
                "--plugins-config",
                str(config),
            )
            manifest = Path(first["manifest_path"])
            access = gateway_access_for_manifest(manifest)
            original = access.require_self_registration()
            saved = json.loads(manifest.read_text())
            server = TmuxServer(saved["tmux"]["socket_path"], allow_start=False)
            assert Path(server.socket_path).is_relative_to(socket_root)
            scope = ["agents", "single", "--agent-id", first["agent_id"]]
            assert (manifest.parent / "gateway" / "relaunch-continuity.json").is_file()
            server.command(
                [
                    "kill-window",
                    "-t",
                    f"{saved['tmux']['session_name']}:{first['gateway_tmux_window_index']}",
                ]
            ).require_success()
            assert _invoke(*scope, "restart")["success"]
            assert gateway_access_for_manifest(manifest).require_self_registration() == original
            assert _invoke(*scope, "gateway", "status")["gateway_health"] == "healthy"
            assert "binding" in calls
            if replace_registration:
                identity["actor_generation"] = "replacement-actor"
                status = _invoke(*scope, "gateway", "status")
                server.command(
                    [
                        "kill-window",
                        "-t",
                        f"{saved['tmux']['session_name']}:{status['gateway_tmux_window_index']}",
                    ]
                ).require_success()
                assert _invoke(*scope, "restart")["success"]
            else:
                assert _invoke(*scope, "restart", "--full")["success"]
            replacement = gateway_access_for_manifest(manifest).require_self_registration()
            assert (
                replacement.generation_id != original.generation_id
                and replacement.key_id != original.key_id
            )
            assert _invoke(*scope, "stop")["success"]
        finally:
            CliRunner().invoke(
                cli,
                ["agents", "single", "--agent-id", "test-recovery", "remove", "--force", "--purge"],
            )


def test_stdio_owner_launches_and_controls_on_its_recorded_socket(socket_root: Path) -> None:
    """Run one real managed lifecycle through the private owner v1 entrypoint."""

    socket = socket_root / "stdio.sock"
    server = _start_sibling(socket, "keeper")
    project = Path.cwd()
    policy_path = project / "owner-policy.json"
    profile = ExecutionProfileV1(
        name="fixture",
        transport="local",
        account=pwd.getpwuid(os.geteuid()).pw_name,
        entrypoint="/usr/bin/houmao-mgr",
        policy_path=str(policy_path),
        project_root=str(project),
        environment={"PATH": os.environ["PATH"]},
    )
    policy = OwnerPolicyV1(
        profile=profile,
        controller=ControllerScopeV1(
            controller_id="isolated-operator",
            authority="local_uid",
            operations=("launch", "describe", "state", "stop"),
            project_roots=(str(project),),
        ),
        uid=os.geteuid(),
        gid=os.getegid(),
        registry_root=str(project / "delegated-registry"),
        runtime_root=str(project / "delegated-runtime"),
        tmux_socket=str(socket),
    )
    policy_path.write_text(policy.model_dump_json(), encoding="utf-8")
    policy_path.chmod(0o600)

    def request_owner(request: ExecutionRequestV1) -> ExecutionResponseV1:
        """Send and verify one bounded, correlated v1 message."""

        output = BytesIO()
        status = serve_stdio(
            policy_path, input_stream=BytesIO(encode_request(request)), output_stream=output
        )
        response = decode_response(output.getvalue())
        assert status == 0 and response.outcome == "completed", response.model_dump()
        assert response.request_id == request.request_id and response.admitted
        return response

    born = request_owner(
        ExecutionRequestV1(
            operation="launch",
            arguments={
                "profile": "review",
                "tmux_server": "socket",
                "tmux_socket_path": str(socket),
                "session_name": "owner-birth",
            },
        )
    )
    assert born.binding is not None and born.binding.tmux_socket == str(socket)
    assert born.result["mode"] == "headless"
    assert born.result["backend"] == "codex_headless"
    assert server.list_sessions() == {"keeper", "owner-birth"}
    agent_id = born.result["agent_id"]
    assert isinstance(agent_id, str)
    selected = request_owner(
        ExecutionRequestV1(
            operation="describe",
            agent_id=agent_id,
            expected_binding=born.binding,
        )
    )
    generation = selected.result["generation_id"]
    assert isinstance(generation, str)
    state = request_owner(
        ExecutionRequestV1(
            operation="state",
            agent_id=agent_id,
            expected_binding=born.binding,
            generation_id=generation,
        )
    )
    assert state.result["identity"]["agent_id"] == agent_id
    assert state.result["identity"]["transport"] == "headless"
    assert state.result["availability"] == "available"
    assert state.result["control"]["freshness"] == "current"
    assert not state.result["diagnostics"]
    # Only loss of the live gateway leaves admission unverified.
    index = born.result["gateway_tmux_window_index"]
    assert int(index) > 0
    server.checked_command(["kill-window", "-t", f"=owner-birth:{index}"])
    offline = request_owner(
        ExecutionRequestV1(
            operation="state",
            agent_id=agent_id,
            expected_binding=born.binding,
            generation_id=generation,
        )
    )
    assert [diagnostic["kind"] for diagnostic in offline.result["diagnostics"]] == [
        "headless_admission_unverified"
    ]
    stopped = request_owner(
        ExecutionRequestV1(
            operation="stop",
            agent_id=agent_id,
            expected_binding=born.binding,
            generation_id=generation,
        )
    )
    assert stopped.result["success"] is True
    assert server.list_sessions() == {"keeper"}


def test_stopped_relaunch_reuses_new_socket_after_profile_edit(socket_root: Path) -> None:
    """Saved socket routing survives a change in profile and the enclosing scope."""

    session_name = "overlapping-session"
    sibling = _start_sibling(socket_root / "sibling.sock", session_name)
    with tmux_server_scope(sibling.socket_path):
        launch = _invoke(
            "project", "agents", "launch", "--profile", "review", "--session-name", session_name
        )
        manifest = Path(launch["manifest_path"])
        binding = json.loads(manifest.read_text())["tmux"]
        socket_path = Path(binding["socket_path"])
        assert socket_path.is_relative_to(socket_root)
        assert str(socket_path) != sibling.socket_path
        assert binding["server_allow_start"] is True
        selector = ("agents", "single", "--agent-id", launch["agent_id"])
        result = _launch(
            "--name",
            "missing-socket-check",
            "--tmux-server",
            "socket",
            "--tmux-socket-path",
            str(socket_root / "missing.sock"),
        )
        assert result.exit_code != 0
        assert "missing.sock" in result.output
        assert TmuxServer(socket_path).list_sessions() == {session_name}
        TmuxServer(socket_path).checked_command(["set-option", "-s", "exit-empty", "on"])
        assert _invoke(*selector, "stop")["success"]
        _wait_for_server_exit(socket_path)
        assert sibling.list_sessions() == {session_name}
        _invoke(
            "project",
            "profile",
            "set",
            "--name",
            "review",
            "--tmux-server",
            "socket",
            "--tmux-socket-path",
            sibling.socket_path,
        )
        assert _invoke(*selector, "start")["success"]
        relaunched_binding = json.loads(manifest.read_text())["tmux"]
        assert relaunched_binding["socket_path"] == str(socket_path)
        assert TmuxServer(socket_path).list_sessions() == {relaunched_binding["session_name"]}
        assert sibling.list_sessions() == {session_name}


def test_existing_only_wins_one_birth_and_cannot_restart_server(socket_root: Path) -> None:
    """Precedence and force safety hold on an existing-only server."""

    socket = socket_root / "existing.sock"
    server = _start_sibling(socket, "keeper")
    launch = _invoke(
        "project",
        "agents",
        "launch",
        "--profile",
        "review",
        "--session-name",
        "owned",
        "--tmux-server",
        "socket",
        "--tmux-socket-path",
        str(socket),
    )
    manifest = Path(launch["manifest_path"])
    binding = json.loads(manifest.read_text())["tmux"]
    assert binding["socket_path"] == str(socket)
    assert binding["server_allow_start"] is False
    profile = _invoke("project", "profile", "get", "--name", "review")
    assert profile["defaults"]["posture"]["tmux"]["server"] == "new"
    server.checked_command(["kill-session", "-t", "=keeper"])
    result = _launch(
        "--agent-id",
        launch["agent_id"],
        "--tmux-server",
        "socket",
        "--tmux-socket-path",
        str(socket),
    )
    assert result.exit_code != 0
    assert "already exists" in result.output or "remove --force --purge" in result.output
    assert server.list_sessions() == {"owned"}

    selector = ("agents", "single", "--agent-id", launch["agent_id"])
    assert _invoke(*selector, "stop")["success"]
    _wait_for_server_exit(socket)
    revived = CliRunner().invoke(cli, ["--print-json", *selector, "start"])
    assert "startup" in revived.output or "unavailable" in revived.output
    _wait_for_server_exit(socket)
    persisted = json.loads(manifest.read_text())["tmux"]
    assert persisted["socket_path"] == str(socket)
    assert persisted["server_allow_start"] is False


@pytest.mark.parametrize("scenario", ["sibling", "last", "gateway_exited", "bare"])
def test_loss_recovery_uses_verified_server_and_predecessor(
    socket_root: Path, scenario: str
) -> None:
    """Use real registry writes, manager dispatch and only fixture-owned tmux sockets."""

    from houmao.agents.realm_controller.gateway_storage import load_gateway_current_instance
    from houmao.agents.realm_controller.owner_admission import owner_process_has_exited
    from houmao.agents.realm_controller.registry_storage import (
        load_managed_agent_record_by_agent_id,
    )
    from houmao.agents.realm_controller.runtime import _stop_pinned_gateway

    bare = scenario == "bare"
    launch = _invoke(
        "project",
        "agents",
        "launch",
        "--profile",
        "review",
        "--no-gateway" if bare else "--gateway-background",
    )
    path = Path(launch["manifest_path"])
    saved = json.loads(path.read_text())
    binding = saved["tmux"]
    address = Path(binding["socket_path"])
    assert address.is_relative_to(socket_root)
    server = TmuxServer(address, allow_start=False)
    scope = ("agents", "single", "--agent-id", launch["agent_id"])
    metadata = path.parent / "gateway/run/current-instance.json"
    before = load_gateway_current_instance(metadata) if not bare else None
    assert binding["server_pid"] and binding["server_birth_token"]
    if before is not None:
        assert before.execution_mode == "detached_process" and before.process_birth_token
    try:
        if scenario == "sibling":
            _start_sibling(address, "keeper")
        server.checked_command(["kill-session", "-t", f"={binding['session_name']}"])
        if scenario != "sibling":
            _wait_for_server_exit(address)
            deadline = monotonic() + 5
            while not owner_process_has_exited(
                binding["server_pid"], binding["server_birth_token"]
            ):
                assert monotonic() < deadline
                sleep(0.02)
        if scenario == "gateway_exited":
            assert before is not None
            _stop_pinned_gateway(before)
        elif before is not None:
            assert not owner_process_has_exited(before.pid, before.process_birth_token)
        result = _invoke(*scope, "restart", "--chat-session-mode", "new")
        assert result["success"], result
        after = json.loads(path.read_text())
        record = load_managed_agent_record_by_agent_id(launch["agent_id"])
        assert record and record.lifecycle.state == "active"
        assert (
            record.generation_id
            == after["registry_generation_id"]
            != saved["registry_generation_id"]
        )
        assert after["agent_id"] == saved["agent_id"]
        assert after["launch_plan"]["home_selector"] == saved["launch_plan"]["home_selector"]
        assert after["tmux"]["socket_path"] == str(address)
        assert after["headless"]["session_id"] is None
        expected = {after["tmux"]["session_name"]}
        if scenario == "sibling":
            expected.add("keeper")
        assert server.list_sessions() == expected
        if before is not None:
            assert owner_process_has_exited(before.pid, before.process_birth_token)
            current = load_gateway_current_instance(metadata)
            assert current.endpoint_descriptor.target.incarnation == record.generation_id
            assert current.port == before.port and current.execution_mode == "detached_process"
            assert _invoke(*scope, "gateway", "status")["gateway_health"] == "healthy"
        else:
            assert record.gateway is None and not metadata.exists()
        assert _invoke(*scope, "stop")["success"]
        if scenario == "sibling":
            assert server.list_sessions() == {"keeper"}
    finally:
        if metadata.exists():
            _stop_pinned_gateway(load_gateway_current_instance(metadata))
