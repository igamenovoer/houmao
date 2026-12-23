"""End-to-end integration tests for the simplified managed-agent lifecycle."""

from __future__ import annotations

from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
import json
import os
from pathlib import Path
import pwd
import shutil
from tempfile import TemporaryDirectory
from threading import Thread
from typing import Any

from click.testing import CliRunner
import pytest

from houmao.agents.realm_controller.gateway_access_runtime import gateway_access_for_manifest
from houmao.agents.realm_controller.registry_storage import (
    load_managed_agent_record_by_agent_id,
)
from houmao.execution import tmux_selection
from houmao.execution.models import (
    ControllerScopeV1,
    ExecutionProfileV1,
    ExecutionRequestV1,
    ExecutionResponseV1,
)
from houmao.execution.owner import OwnerPolicyV1, serve_stdio
from houmao.execution.protocol import decode_response, encode_request
from houmao.execution.tmux import TmuxObservationUnavailable, TmuxServer
from houmao.srv_ctrl.commands.main import cli


def _invoke(*args: str) -> dict[str, Any]:
    """Run one `houmao-mgr --print-json` command and decode its JSON payload."""

    result = CliRunner().invoke(cli, ["--print-json", *args])
    assert result.exit_code == 0, (result.output, result.exception)
    payload, _ = json.JSONDecoder().raw_decode(result.stdout.lstrip())
    assert isinstance(payload, dict)
    return payload


def _invoke_raw(*args: str) -> tuple[int, str]:
    """Run one `houmao-mgr` command and return its exit code and combined output."""

    result = CliRunner().invoke(cli, list(args))
    return result.exit_code, result.output


def _live_tmux_sockets(root: Path) -> list[Path]:
    """Return every live tmux socket under the isolated test namespace."""

    live: list[Path] = []
    for socket in root.rglob("*"):
        if socket.is_socket():
            try:
                sessions = TmuxServer(socket, allow_start=False).list_sessions()
            except TmuxObservationUnavailable:
                continue
            if sessions:
                live.append(socket)
    return live


@pytest.fixture
def socket_root(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[Path]:
    """Initialize a synthetic Codex project with an isolated tmux socket namespace."""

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
        "--relaunch-chat-session-mode",
        "tool_last_or_new",
        "--tmux-server",
        "new",
    )

    with TemporaryDirectory(prefix="hm-life-") as directory:
        base = Path(directory)
        monkeypatch.setattr(tmux_selection, "_managed_socket_directory", lambda _uid: base)
        monkeypatch.setenv("TMUX_TMPDIR", str(base))
        try:
            yield base
        finally:
            for socket in base.rglob("*"):
                if socket.is_socket():
                    TmuxServer(socket).command(["kill-server"], no_start=True)


def test_full_managed_agent_lifecycle_with_gateway_plugin_continuity(socket_root: Path) -> None:
    """Exercise create -> start -> stop -> rebuild -> start -> restart -> remove with plugins."""

    pytest.importorskip("houmao_cccc")
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from houmao_cccc.service_auth import (
        API_PATH,
        PROOF_PURPOSE,
        SERVER_PURPOSE,
        Challenges,
        encode,
        public_key,
        sign,
    )

    agent_id = "lifecycle-e2e"
    scope = ["agents", "single", "--agent-id", agent_id]
    service_id = "svc-lifecycle-e2e"
    binding_id = "bind-lifecycle-e2e"
    enrollment_id = "enroll-lifecycle-e2e"
    server_priv = encode(Ed25519PrivateKey.generate().private_bytes_raw())
    server_pub = public_key(server_priv)
    client_priv = encode(Ed25519PrivateKey.generate().private_bytes_raw())
    client_pub = public_key(client_priv)
    identity = {
        "group_id": "group-e2e",
        "group_generation": "group-gen-1",
        "actor_id": "reviewer",
        "actor_generation": "gen-1",
    }
    binding_doc = {"binding_id": binding_id, "agent_id": agent_id, **identity}
    challenges = Challenges()
    plugin_calls: list[str] = []

    class Receiver(BaseHTTPRequestHandler):
        """Speak the signed CCCC v1 challenge/RPC protocol for gateway plugin continuity."""

        def _send_json(self, status: int, payload: dict[str, Any]) -> None:
            """Write one JSON response."""

            raw = json.dumps(payload).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:
            """Serve public CCCC service identity metadata."""

            if self.path == f"{API_PATH}/identity":
                self._send_json(
                    200,
                    {
                        "service_id": service_id,
                        "protocol_version": 1,
                        "incarnation": challenges.incarnation,
                    },
                )
                return
            self._send_json(404, {"error": "not_found"})

        def do_POST(self) -> None:
            """Issue signed challenges and answer authenticated binding RPC calls."""

            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length).decode("utf-8"))
            if self.path == f"{API_PATH}/challenge":
                challenge = challenges.issue(
                    service_id,
                    PROOF_PURPOSE,
                    body["target"],
                    client_pub,
                    enrollment_id=enrollment_id,
                    binding=binding_doc,
                    enrollment_revision=1,
                )
                signature = sign(server_priv, {"purpose": SERVER_PURPOSE, "challenge": challenge})
                self._send_json(200, {"challenge": challenge, "signature": signature})
                return
            if self.path == f"{API_PATH}/rpc":
                operation = str(body.get("operation", ""))
                plugin_calls.append(operation)
                if operation == "binding":
                    self._send_json(
                        200,
                        {"ok": True, "result": {"protocol_version": 2, **identity}},
                    )
                    return
                if operation == "capabilities":
                    self._send_json(
                        200,
                        {
                            "ok": True,
                            "result": {
                                "protocol_version": 2,
                                "operations": ["binding", "capabilities", "events"],
                            },
                        },
                    )
                    return
                self._send_json(200, {"ok": True, "result": {"events": [], "cursor": "0"}})
                return
            self._send_json(404, {"ok": False, "error": {"code": "not_found"}})

        def log_message(self, format: str, *args: object) -> None:
            """Suppress HTTP server logging during pytest runs."""

    with ThreadingHTTPServer(("127.0.0.1", 0), Receiver) as receiver:
        thread = Thread(target=receiver.serve_forever, daemon=True)
        thread.start()
        try:
            endpoint = f"http://127.0.0.1:{receiver.server_port}"
            credential = socket_root / "actor.json"
            credential.write_text(
                json.dumps(
                    {
                        "agent_id": agent_id,
                        "endpoint": endpoint,
                        "service_id": service_id,
                        "binding_id": binding_id,
                        "enrollment_id": enrollment_id,
                        "private_key": client_priv,
                        "server_public_key": server_pub,
                        **identity,
                    }
                ),
                encoding="utf-8",
            )
            credential.chmod(0o600)
            plugins_config = socket_root / "plugins.json"
            plugins_config.write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "gateway": {
                            "plugins": {
                                "team": {
                                    "implementation": "cccc",
                                    "config": {
                                        "endpoint": endpoint,
                                        "service_id": service_id,
                                        "binding_id": binding_id,
                                        **identity,
                                        "delivery": {"transport": "pull", "pull_interval": 0.25},
                                    },
                                    "credential_ref": {"file": str(credential)},
                                }
                            }
                        },
                    }
                ),
                encoding="utf-8",
            )

            # 1. Retired flags & non-live --env-set guardrails.
            code, out = _invoke_raw(
                "project", "agents", "launch", "--profile", "review", "--reuse-home"
            )
            assert code != 0 and "project agents rebuild --agent-id" in out
            code, out = _invoke_raw(
                "project", "agents", "launch", "--profile", "review", "--force", "clean"
            )
            assert code != 0 and "remove --force --purge" in out
            code, out = _invoke_raw(
                "project", "agents", "create", "--profile", "review", "--env-set", "FOO=bar"
            )
            assert code != 0 and "--env-set" in out

            # 2. Create stopped agent with gateway plugin config (zero live processes).
            created = _invoke(
                "project",
                "agents",
                "create",
                "--profile",
                "review",
                "--agent-id",
                agent_id,
                "--plugins-config",
                str(plugins_config),
            )
            assert created["status"] == "Managed agent created"
            assert created["lifecycle_state"] == "stopped"
            assert created["stop_reason"] == "created"
            assert created["has_started"] is False
            assert created["native_surface"] is None
            assert created["next_step"] == f"houmao-mgr agents single --agent-id {agent_id} start"
            assert "attach_command" not in created
            assert "terminal_handoff" not in created
            assert _live_tmux_sockets(socket_root) == []

            manifest_path = Path(created["manifest_path"])
            home_path = Path(created["home_path"])
            saved_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            assert saved_manifest["runtime"]["has_started"] is False
            assert saved_manifest["gateway_mode"] == "managed"
            desired_config_path = manifest_path.parent / "gateway" / "desired-config.json"
            assert desired_config_path.is_file()
            desired_payload = json.loads(desired_config_path.read_text(encoding="utf-8"))
            assert "team" in desired_payload["desired_plugins"]["plugins"]

            created_record = load_managed_agent_record_by_agent_id(agent_id)
            assert created_record is not None
            assert created_record.lifecycle.state == "stopped"
            assert created_record.lifecycle.stop_reason == "created"
            assert created_record.lifecycle.relaunchable is True
            assert created_record.liveness is None
            assert created_record.gateway is None

            # Stopped guards: restart refuses stopped, duplicate launch/create refuses collision,
            # retired leaves fail with clear guidance.
            code, out = _invoke_raw(*scope, "restart")
            assert code != 0 and "start" in out
            code, out = _invoke_raw(
                "project", "agents", "launch", "--profile", "review", "--agent-id", agent_id
            )
            assert code != 0 and "rebuild" in out
            code, out = _invoke_raw(*scope, "relaunch")
            assert code != 0 and "start" in out and "restart" in out
            code, out = _invoke_raw(*scope, "cleanup", "session")
            assert code != 0 and "remove" in out

            # Seed provider-local state in the preserved home to verify rebuild continuity.
            provider_marker = home_path / "provider-history.marker"
            provider_marker.write_text("provider-history-v1\n", encoding="utf-8")

            # 3. First start: transitions stopped -> active, attaches gateway + plugin.
            started = _invoke(*scope, "start")
            assert started["success"] is True, started
            active_record = load_managed_agent_record_by_agent_id(agent_id)
            assert active_record is not None and active_record.lifecycle.state == "active"
            started_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            assert started_manifest["runtime"]["has_started"] is True
            assert Path(started_manifest["tmux"]["socket_path"]).is_relative_to(socket_root)
            gw_status = _invoke(*scope, "gateway", "status")
            assert gw_status["gateway_health"] == "healthy"
            assert "binding" in plugin_calls
            original_registration = gateway_access_for_manifest(
                manifest_path
            ).require_self_registration()

            # Write managed memory and verify active guards (start/rebuild/plain remove refused).
            _invoke(*scope, "memory", "memo", "set", "--content", "durable lifecycle memo")
            memo_path = Path(started_manifest["runtime"]["memo_file"])
            assert "durable lifecycle memo" in memo_path.read_text(encoding="utf-8")

            code, out = _invoke_raw(*scope, "start")
            assert code != 0 and "restart" in out
            code, out = _invoke_raw(
                "project", "agents", "rebuild", "--agent-id", agent_id, "--profile", "review"
            )
            assert code != 0 and "stop" in out
            code, out = _invoke_raw(*scope, "remove")
            assert code != 0 and "--force" in out

            # 4. Stop -> verify stopped continuity and preserved artifacts.
            stopped = _invoke(*scope, "stop")
            assert stopped["success"] is True, stopped
            stopped_record = load_managed_agent_record_by_agent_id(agent_id)
            assert stopped_record is not None and stopped_record.lifecycle.state == "stopped"
            assert _live_tmux_sockets(socket_root) == []

            # 5. Rebuild stopped agent in place after profile edit (including memo-seed and plugin override).
            _invoke(
                "project",
                "profile",
                "set",
                "--name",
                "review",
                "--env-set",
                "REBUILT_ENV=v2",
                "--memo-seed-text",
                "profile seed must not overwrite runtime memo",
            )
            code, out = _invoke_raw(
                "project",
                "agents",
                "rebuild",
                "--agent-id",
                agent_id,
                "--profile",
                "review",
                "--env-set",
                "EPHEMERAL=1",
            )
            assert code != 0 and "--env-set" in out

            rebuilt = _invoke(
                "project",
                "agents",
                "rebuild",
                "--agent-id",
                agent_id,
                "--profile",
                "review",
                "--plugin-config-override",
                'team={"poll_timeout_seconds": 5}',
            )
            assert rebuilt["status"] == "Managed agent rebuilt"
            assert rebuilt["lifecycle_state"] == "stopped"
            assert rebuilt["stop_reason"] == "rebuilt"
            assert rebuilt["has_started"] is True
            assert rebuilt["native_surface"] is None
            assert Path(rebuilt["home_path"]) == home_path
            assert _live_tmux_sockets(socket_root) == []
            assert provider_marker.read_text(encoding="utf-8") == "provider-history-v1\n"
            assert "durable lifecycle memo" in memo_path.read_text(encoding="utf-8")
            assert "profile seed must not overwrite" not in memo_path.read_text(encoding="utf-8")
            rebuilt_desired = json.loads(desired_config_path.read_text(encoding="utf-8"))
            assert "team" in rebuilt_desired["desired_plugins"]["plugins"]
            assert (
                rebuilt_desired["desired_plugins"]["plugins"]["team"]["config"][
                    "poll_timeout_seconds"
                ]
                == 5
            )
            rebuilt_record = load_managed_agent_record_by_agent_id(agent_id)
            assert rebuilt_record is not None
            assert rebuilt_record.lifecycle.state == "stopped"
            assert rebuilt_record.lifecycle.stop_reason == "rebuilt"

            # 6. Second start after rebuild -> active again with plugin & memo continuity.
            plugin_calls.clear()
            started_again = _invoke(*scope, "start")
            assert started_again["success"] is True, started_again
            gw_status = _invoke(*scope, "gateway", "status")
            assert gw_status["gateway_health"] == "healthy"
            assert "binding" in plugin_calls
            memo_shown = _invoke(*scope, "memory", "memo", "show")
            assert "durable lifecycle memo" in json.dumps(memo_shown)

            # 7. Restart: gateway-only recovery after gateway death, then --full rotation.
            live_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            server = TmuxServer(live_manifest["tmux"]["socket_path"], allow_start=False)
            assert Path(server.socket_path).is_relative_to(socket_root)
            pre_recovery_reg = gateway_access_for_manifest(
                manifest_path
            ).require_self_registration()
            server.command(
                [
                    "kill-window",
                    "-t",
                    f"{live_manifest['tmux']['session_name']}:{gw_status['gateway_tmux_window_index']}",
                ]
            ).require_success()
            recovered = _invoke(*scope, "restart")
            assert recovered["success"] is True, recovered
            assert (
                gateway_access_for_manifest(manifest_path).require_self_registration()
                == pre_recovery_reg
            )
            assert _invoke(*scope, "gateway", "status")["gateway_health"] == "healthy"

            full_restarted = _invoke(*scope, "restart", "--full")
            assert full_restarted["success"] is True, full_restarted
            rotated_reg = gateway_access_for_manifest(manifest_path).require_self_registration()
            assert rotated_reg.generation_id != pre_recovery_reg.generation_id
            assert rotated_reg.generation_id != original_registration.generation_id
            assert _invoke(*scope, "gateway", "status")["gateway_health"] == "healthy"

            # 8. Remove: --force --dry-run preserves live agent, --force retires, --purge deletes.
            preview = _invoke(*scope, "remove", "--force", "--dry-run")
            assert preview["dry_run"] is True
            assert preview["applied_actions"] == []
            assert preview["planned_actions"]
            still_active = load_managed_agent_record_by_agent_id(agent_id)
            assert still_active is not None and still_active.lifecycle.state == "active"

            retired_result = _invoke(*scope, "remove", "--force")
            assert retired_result["blocked_actions"] == []
            assert _live_tmux_sockets(socket_root) == []
            assert not manifest_path.parent.exists()
            retired_record = load_managed_agent_record_by_agent_id(agent_id)
            assert retired_record is not None
            assert retired_record.lifecycle.state == "retired"
            assert "durable lifecycle memo" in memo_path.read_text(encoding="utf-8")

            purged_result = _invoke(*scope, "remove", "--purge")
            assert purged_result["blocked_actions"] == []
            assert load_managed_agent_record_by_agent_id(agent_id) is None
            assert "durable lifecycle memo" in memo_path.read_text(encoding="utf-8")
        finally:
            _invoke_raw(*scope, "remove", "--force", "--purge")
            receiver.shutdown()
            thread.join()


def test_stdio_owner_create_start_stop_rebuild_restart_remove_lifecycle(
    socket_root: Path,
) -> None:
    """Exercise delegated owner v1 create/start/stop/rebuild/restart/remove on isolated tmux."""

    socket = socket_root / "owner-lifecycle.sock"
    server = TmuxServer(socket)
    server.start(
        ["-f", "/dev/null", "new-session", "-d", "-s", "keeper"], environment=os.environ
    ).require_success()

    project = Path.cwd()
    policy_path = project / "owner-lifecycle-policy.json"
    profile = ExecutionProfileV1(
        name="fixture-owner",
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
            operations=(
                "create",
                "rebuild",
                "describe",
                "state",
                "start",
                "stop",
                "restart",
                "remove",
            ),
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

    def send(request: ExecutionRequestV1) -> ExecutionResponseV1:
        """Send one v1 stdio owner request and decode its response."""

        output = BytesIO()
        serve_stdio(
            policy_path,
            input_stream=BytesIO(encode_request(request)),
            output_stream=output,
        )
        response = decode_response(output.getvalue())
        assert response.request_id == request.request_id
        return response

    def require_ok(request: ExecutionRequestV1) -> ExecutionResponseV1:
        """Require an admitted, completed v1 owner response."""

        response = send(request)
        assert response.outcome == "completed" and response.admitted, response.model_dump()
        return response

    # 1. Create (no live tmux session spawned beyond keeper).
    created = require_ok(
        ExecutionRequestV1(
            operation="create",
            arguments={
                "profile": "review",
                "tmux_server": "socket",
                "tmux_socket_path": str(socket),
                "session_name": "owner-agent",
            },
        )
    )
    assert created.binding is not None and created.binding.tmux_socket == str(socket)
    assert created.result["lifecycle_state"] == "stopped"
    assert created.result["stop_reason"] == "created"
    assert created.result["native_surface"] is None
    assert server.list_sessions() == {"keeper"}
    agent_id = str(created.result["agent_id"])

    # 2. Describe -> Start -> State.
    described = require_ok(
        ExecutionRequestV1(
            operation="describe",
            agent_id=agent_id,
            expected_binding=created.binding,
        )
    )
    gen_created = str(described.result["generation_id"])
    assert described.result["lifecycle"]["state"] == "stopped"

    started = require_ok(
        ExecutionRequestV1(
            operation="start",
            agent_id=agent_id,
            expected_binding=created.binding,
            generation_id=gen_created,
            arguments={},
        )
    )
    assert started.result["success"] is True

    described_live = require_ok(
        ExecutionRequestV1(
            operation="describe",
            agent_id=agent_id,
            expected_binding=created.binding,
        )
    )
    gen_live = str(described_live.result["generation_id"])
    live_session_name = str(described_live.result["identity"]["tmux_session_name"])
    assert described_live.result["lifecycle"]["state"] == "active"
    assert server.list_sessions() == {"keeper", live_session_name}

    # Active remove without force must be refused with remove_blocked.
    blocked_remove = send(
        ExecutionRequestV1(
            operation="remove",
            agent_id=agent_id,
            expected_binding=created.binding,
            generation_id=gen_live,
            arguments={"force": False, "purge": False, "dry_run": False},
        )
    )
    assert blocked_remove.outcome == "rejected"
    assert blocked_remove.error_code == "remove_blocked"
    assert server.list_sessions() == {"keeper", live_session_name}

    # 3. Stop -> Rebuild -> Start -> Restart.
    stopped = require_ok(
        ExecutionRequestV1(
            operation="stop",
            agent_id=agent_id,
            expected_binding=created.binding,
            generation_id=gen_live,
        )
    )
    assert stopped.result["success"] is True
    assert server.list_sessions() == {"keeper"}

    rebuilt = require_ok(
        ExecutionRequestV1(
            operation="rebuild",
            agent_id=agent_id,
            expected_binding=created.binding,
            generation_id=gen_live,
            arguments={"profile": "review"},
        )
    )
    assert rebuilt.result["lifecycle_state"] == "stopped"
    assert rebuilt.result["stop_reason"] == "rebuilt"
    assert server.list_sessions() == {"keeper"}

    described_rebuilt = require_ok(
        ExecutionRequestV1(
            operation="describe",
            agent_id=agent_id,
            expected_binding=created.binding,
        )
    )
    gen_rebuilt = str(described_rebuilt.result["generation_id"])

    started_two = require_ok(
        ExecutionRequestV1(
            operation="start",
            agent_id=agent_id,
            expected_binding=created.binding,
            generation_id=gen_rebuilt,
            arguments={},
        )
    )
    assert started_two.result["success"] is True

    described_two = require_ok(
        ExecutionRequestV1(
            operation="describe",
            agent_id=agent_id,
            expected_binding=created.binding,
        )
    )
    gen_two = str(described_two.result["generation_id"])
    live_session_two = str(described_two.result["identity"]["tmux_session_name"])
    assert server.list_sessions() == {"keeper", live_session_two}

    restarted = require_ok(
        ExecutionRequestV1(
            operation="restart",
            agent_id=agent_id,
            expected_binding=created.binding,
            generation_id=gen_two,
            arguments={"full": True},
        )
    )
    assert restarted.result["success"] is True

    described_three = require_ok(
        ExecutionRequestV1(
            operation="describe",
            agent_id=agent_id,
            expected_binding=created.binding,
        )
    )
    gen_three = str(described_three.result["generation_id"])
    live_session_three = str(described_three.result["identity"]["tmux_session_name"])
    assert gen_three != gen_two
    assert server.list_sessions() == {"keeper", live_session_three}

    # 4. Forced purge remove tears down live agent and deletes registry record.
    removed = require_ok(
        ExecutionRequestV1(
            operation="remove",
            agent_id=agent_id,
            expected_binding=created.binding,
            generation_id=gen_three,
            arguments={"force": True, "purge": True, "dry_run": False},
        )
    )
    assert removed.result["blocked_actions"] == []
    assert server.list_sessions() == {"keeper"}
    assert (
        load_managed_agent_record_by_agent_id(
            agent_id,
            env={"HOUMAO_GLOBAL_REGISTRY_DIR": str(project / "delegated-registry")},
        )
        is None
    )
