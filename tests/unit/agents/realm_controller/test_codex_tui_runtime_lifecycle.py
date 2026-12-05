"""Exercise runtime, owner admission, rollback, and gateway relaunch for Codex structured TUI."""

from __future__ import annotations

from collections.abc import Iterator
import json
import logging
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace
from typing import Any

import pytest

from houmao.agents.realm_controller.backends.codex_app_server_tui import (
    CodexAppServerTuiSession,
    CodexAppServerTuiSessionState,
)
from houmao.agents.realm_controller.backends.dispatch_control import HeadlessDispatchControl
from houmao.agents.realm_controller.backends.local_interactive import LocalInteractiveSession
from houmao.agents.realm_controller.backends.service_runtime import (
    ServiceRequestSnapshot,
    service_now,
    service_turn_dir,
    write_service_record,
)
from houmao.agents.realm_controller.boundary_models import SessionManifestTmuxSectionV1
from houmao.agents.realm_controller.errors import BackendExecutionError, SessionManifestError
from houmao.agents.realm_controller.gateway_relaunch import (
    _body_evidence,
    ensure_legacy_codex_relaunch_allowed,
    verify_gateway_recovery,
)
from houmao.agents.realm_controller.gateway_storage import (
    _ensure_queue_database,
    gateway_paths_from_manifest_path,
)
from houmao.agents.realm_controller.managed_control import ManagedControlObservationV1
from houmao.agents.realm_controller.manifest import (
    SessionManifestRequest,
    build_session_manifest_payload,
    default_manifest_path,
    load_session_manifest,
    parse_session_manifest_payload,
    write_session_manifest,
)
from houmao.agents.realm_controller.models import (
    LaunchPlan,
    RelaunchChatSessionSelection,
    RoleInjectionPlan,
)
from houmao.agents.realm_controller.owner_admission import (
    observe_owner_prompt,
    reserve_owner_prompt,
)
from houmao.agents.realm_controller.registry_models import (
    ManagedAgentRegistryRecordV3,
    RegistryIdentityV1,
    RegistryLifecycleV1,
    RegistryLivenessV1,
    RegistryMailboxesV1,
    RegistryMailboxSlotV1,
    RegistryRuntimeV1,
    RegistryTerminalV2,
)
from houmao.agents.realm_controller.registry_storage import (
    DEFAULT_REGISTRY_LEASE_TTL,
    load_managed_agent_record_by_agent_id,
    publish_live_agent_record,
)
from houmao.agents.realm_controller.run_modes import (
    CODEX_LEGACY_TUI_TRACKING_ENV_VAR,
    CODEX_LEGACY_TUI_TRACKING_WARNING,
    codex_legacy_tui_tracking_rejection_message,
)
from houmao.agents.realm_controller.runtime import (
    resume_runtime_session,
    resume_stopped_runtime_session,
    start_runtime_session,
)
from houmao.execution.context import observed_local_binding
from houmao.execution.tmux import tmux_command, tmux_server_scope
from houmao.execution.tmux_selection import ResolvedTmuxServer
from houmao.owned_paths import HOUMAO_GLOBAL_REGISTRY_DIR_ENV_VAR


pytestmark = pytest.mark.skipif(shutil.which("tmux") is None, reason="tmux is required")


_FAKE_CODEX_SCRIPT = r"""
import json
import os
from pathlib import Path
import signal
import sys
import tempfile
import threading
import time
import uuid

args = sys.argv[1:]
if args == ["--version"]:
    sys.stdout.write("codex-cli 0.173.0\n")
    sys.stdout.flush()
    raise SystemExit(0)

if args[:1] == ["resume"] and "--remote" in args and os.environ.get("FAKE_CODEX_TUI_FAIL") == "1":
    sys.stderr.write("synthetic codex tui startup failure\n")
    sys.stderr.flush()
    raise SystemExit(1)

if args[:2] != ["app-server", "--listen"] and not (args[:1] == ["resume"] and "--remote" in args):
    # Interactive legacy local_interactive TUI simulator: stay alive until SIGTERM/SIGINT.
    stop_event = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stop_event.set())
    signal.signal(signal.SIGINT, lambda *_: stop_event.set())
    while not stop_event.is_set():
        time.sleep(0.05)
    raise SystemExit(0)

from websockets.exceptions import ConnectionClosed
from websockets.sync.client import unix_connect
from websockets.sync.server import unix_serve

os.umask(0o077)
home = Path(os.environ["CODEX_HOME"]).resolve()
control_dir = home / "app-server-control"
alias_path = control_dir / "app-server-control.sock"

if args[:1] == ["resume"] and "--remote" in args:
    resolved = alias_path.resolve(strict=True)
    ws = unix_connect(str(resolved), uri="ws://localhost/rpc", origin=None, compression=None)
    ws.send(json.dumps({"id": 1, "method": "sim/tui_attach", "params": {"threadId": args[1]}}))
    reply = json.loads(ws.recv(timeout=5))
    assert reply["result"]["ok"] is True
    stop_event = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stop_event.set())
    signal.signal(signal.SIGINT, lambda *_: stop_event.set())
    try:
        while not stop_event.is_set():
            time.sleep(0.05)
    finally:
        try:
            ws.close()
        except Exception:
            pass
    raise SystemExit(0)

assert args == ["app-server", "--listen", "unix://"], f"unexpected args: {args}"
control_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
physical_base = os.environ.get("HOUMAO_FAKE_SOCK_BASE", "/tmp")
physical_dir = Path(tempfile.mkdtemp(prefix="rt-", dir=physical_base))
physical_path = physical_dir / "s.sock"

lock = threading.Lock()
clients = {}
state = {"thread_id": None, "turn_index": 0}

def rollout_path_for(tid):
    return home / "sessions" / f"rollout-2026-12-04T00-00-00-{tid}.jsonl"

def ensure_rollout(tid):
    path = rollout_path_for(tid)
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        path.write_text(
            json.dumps({
                "type": "session_meta",
                "payload": {"id": tid, "cwd": os.getcwd(), "cli_version": "0.173.0"},
            }) + "\n",
            encoding="utf-8",
        )
    return path

def thread_obj(tid, status):
    return {
        "id": tid,
        "status": {"type": status},
        "path": str(rollout_path_for(tid)),
        "cwd": os.getcwd(),
        "ephemeral": False,
    }

def send_ws(ws, payload):
    with lock:
        ws_lock = clients.get(ws)
    if ws_lock is None:
        return
    with ws_lock:
        try:
            ws.send(json.dumps(payload))
        except Exception:
            pass

def broadcast(payload):
    with lock:
        snapshot = list(clients.items())
    encoded = json.dumps(payload)
    for ws, ws_lock in snapshot:
        with ws_lock:
            try:
                ws.send(encoded)
            except Exception:
                pass

def handle(ws):
    with lock:
        clients[ws] = threading.Lock()
    try:
        for raw in ws:
            if not isinstance(raw, str):
                continue
            frame = json.loads(raw)
            if "method" not in frame:
                continue
            method = frame["method"]
            params = frame.get("params", {})
            req_id = frame.get("id")
            if method == "initialize":
                send_ws(ws, {
                    "id": req_id,
                    "result": {
                        "userAgent": "houmao/0.173.0",
                        "codexHome": str(home),
                        "platformFamily": "unix",
                        "platformOs": "linux",
                    },
                })
            elif method == "initialized":
                pass
            elif method in {"thread/start", "thread/resume"}:
                tid = str(uuid.uuid4()) if method == "thread/start" else params["threadId"]
                ensure_rollout(tid)
                approval = params.get("approvalPolicy") or "on-request"
                sandbox = params.get("sandbox") or "workspace-write"
                sandbox_type = {
                    "read-only": "readOnly",
                    "workspace-write": "workspaceWrite",
                    "danger-full-access": "dangerFullAccess",
                }[sandbox]
                with lock:
                    state["thread_id"] = tid
                send_ws(ws, {
                    "id": req_id,
                    "result": {
                        "thread": thread_obj(tid, "idle"),
                        "cwd": os.getcwd(),
                        "model": "local-qwen",
                        "approvalPolicy": approval,
                        "sandbox": {"type": sandbox_type},
                    },
                })
            elif method == "thread/read":
                tid = params["threadId"]
                send_ws(ws, {"id": req_id, "result": {"thread": thread_obj(tid, "idle")}})
            elif method == "turn/start":
                tid = params["threadId"]
                [item] = params["input"]
                text = item["text"]
                client_id = params["clientUserMessageId"]
                ensure_rollout(tid)
                with lock:
                    state["turn_index"] += 1
                    turn_id = "00000000-0000-4000-8002-" + f"{state['turn_index']:012}"
                admitted = {"turn": {"id": turn_id, "status": "inProgress"}}
                send_ws(ws, {"id": req_id, "result": admitted})
                broadcast({
                    "method": "thread/status/changed",
                    "params": {"threadId": tid, "status": {"type": "active"}},
                })
                broadcast({
                    "method": "turn/started",
                    "params": {"threadId": tid, "turn": admitted["turn"]},
                })
                broadcast({
                    "method": "item/completed",
                    "params": {
                        "threadId": tid,
                        "turnId": turn_id,
                        "item": {"type": "userMessage", "id": f"u-{turn_id}", "clientId": client_id},
                    },
                })
                assistant = {"type": "agentMessage", "id": f"a-{turn_id}", "text": f"reply:{text}"}
                broadcast({
                    "method": "item/completed",
                    "params": {"threadId": tid, "turnId": turn_id, "item": assistant},
                })
                broadcast({
                    "method": "turn/completed",
                    "params": {
                        "threadId": tid,
                        "turn": {"id": turn_id, "status": "completed", "items": [assistant]},
                    },
                })
                broadcast({
                    "method": "thread/status/changed",
                    "params": {"threadId": tid, "status": {"type": "idle"}},
                })
            elif method == "sim/tui_attach":
                send_ws(ws, {"id": req_id, "result": {"ok": True}})
    except ConnectionClosed:
        pass
    finally:
        with lock:
            clients.pop(ws, None)

server = unix_serve(handle, str(physical_path))
os.chmod(physical_path, 0o600)
os.symlink(physical_path, alias_path)

def shutdown(_signum, _frame):
    threading.Thread(target=server.shutdown, daemon=True).start()

signal.signal(signal.SIGTERM, shutdown)
signal.signal(signal.SIGINT, shutdown)
try:
    server.serve_forever()
finally:
    server.server_close()
    for path in (alias_path, physical_path):
        try:
            os.unlink(path)
        except OSError:
            pass
    try:
        physical_dir.rmdir()
    except OSError:
        pass
"""


@pytest.fixture
def isolated_runtime_env(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> Iterator[dict[str, Any]]:
    """Provide an isolated tmux server socket, registry root, and clean env."""

    # TMUX SAFETY: never target or kill the localhost tmux server.
    monkeypatch.delenv("TMUX", raising=False)
    monkeypatch.delenv("TMUX_PANE", raising=False)
    monkeypatch.delenv(CODEX_LEGACY_TUI_TRACKING_ENV_VAR, raising=False)
    tmpdir = Path(tempfile.mkdtemp(prefix="hm-rt-tmux-", dir="/tmp"))
    socket_path = str(tmpdir / "tmux.sock")
    registry_root = (tmp_path / "registry").resolve()
    registry_root.mkdir(parents=True, mode=0o700, exist_ok=True)
    monkeypatch.setenv(HOUMAO_GLOBAL_REGISTRY_DIR_ENV_VAR, str(registry_root))
    monkeypatch.setenv("HOUMAO_FAKE_SOCK_BASE", str(tmpdir))
    try:
        yield {
            "socket_path": socket_path,
            "resolved_tmux_server": ResolvedTmuxServer(socket_path=socket_path, allow_start=True),
            "registry_root": registry_root,
            "runtime_root": (tmp_path / "runtime").resolve(),
        }
    finally:
        clean_env = {k: v for k, v in os.environ.items() if k not in {"TMUX", "TMUX_PANE"}}
        subprocess.run(
            ["tmux", "-S", socket_path, "kill-server"],
            env=clean_env,
            check=False,
            capture_output=True,
        )
        shutil.rmtree(tmpdir, ignore_errors=True)


def _create_codex_brain_fixture(tmp_path: Path) -> dict[str, Path]:
    """Create a Codex brain manifest, fake 0.173.0 executable, role dir, and workspace."""

    agent_def_dir = tmp_path / "agent-defs"
    role_prompt = agent_def_dir / "roles" / "tester" / "system-prompt.md"
    role_prompt.parent.mkdir(parents=True, exist_ok=True)
    role_prompt.write_text("Runtime lifecycle test role.\n", encoding="utf-8")

    workspace = (tmp_path / "workspace").resolve()
    workspace.mkdir(mode=0o700, exist_ok=True)
    home = (tmp_path / "codex-home").resolve()
    home.mkdir(mode=0o700, exist_ok=True)
    (home / "auth.json").write_text('{"session_id":"test-session"}\n', encoding="utf-8")

    env_file = tmp_path / "vars.env"
    env_file.write_text("PUBLIC_VAR=ok\n", encoding="utf-8")

    executable = tmp_path / "codex"
    executable.write_text(f"#!{sys.executable}\n{_FAKE_CODEX_SCRIPT}", encoding="utf-8")
    executable.chmod(0o700)

    brain_manifest = {
        "schema_version": 3,
        "inputs": {
            "tool": "codex",
            "skills": [],
            "setup": "default",
            "auth": "default",
            "adapter_path": "/tmp/tool-adapter.yaml",
            "preset_path": None,
        },
        "runtime": {
            "runtime_root": str(home.parent),
            "home_id": "test-home",
            "home_path": str(home),
            "launch_helper": str(home / "launch.sh"),
            "launch_executable": str(executable),
            "launch_home_selector": {"env_var": "CODEX_HOME", "value": str(home)},
            "launch_contract": {
                "adapter_defaults": {"args": []},
                "requested_overrides": {"preset": None, "direct": None},
                "construction_provenance": {
                    "adapter_path": "/tmp/tool-adapter.yaml",
                    "preset_path": None,
                    "preset_overrides_present": False,
                    "direct_overrides_present": False,
                },
            },
        },
        "credentials": {
            "auth_path": str(tmp_path / "auth"),
            "projected_files": [],
            "env_contract": {"source_file": str(env_file), "allowlisted_env_vars": []},
        },
        "launch_policy": {"operator_prompt_mode": "unattended"},
    }
    brain_manifest_path = tmp_path / "brain-manifest.json"
    brain_manifest_path.write_text(json.dumps(brain_manifest), encoding="utf-8")
    return {
        "agent_def_dir": agent_def_dir,
        "brain_manifest_path": brain_manifest_path,
        "workspace": workspace,
        "home": home,
        "executable": executable,
    }


def test_runtime_codex_tui_launch_hydrate_observe_prompt_stop_and_revive(
    tmp_path: Path, isolated_runtime_env: dict[str, Any]
) -> None:
    """Exercise full start -> hydrate -> observe -> prompt -> stop -> exact revive -> fresh relaunch."""

    fixture = _create_codex_brain_fixture(tmp_path)
    controller = start_runtime_session(
        agent_def_dir=fixture["agent_def_dir"],
        brain_manifest_path=fixture["brain_manifest_path"],
        role_name="tester",
        runtime_root=isolated_runtime_env["runtime_root"],
        mode="tui",
        working_directory=fixture["workspace"],
        agent_name="codex-tui-runtime",
        gateway_auto_attach=False,
        resolved_tmux_server=isolated_runtime_env["resolved_tmux_server"],
    )
    revived = None
    try:
        assert controller.launch_plan.backend == "codex_app_server_tui"
        assert controller.launch_plan.mode == "tui"
        assert isinstance(controller.backend_session, CodexAppServerTuiSession)
        original_thread = controller.backend_session.native_session_id
        original_generation = controller.registry_generation_id
        assert controller.agent_id is not None

        # Persisted v6 manifest and v5 shared registry record agree on tui + TerminalNativeSurfaceV1.
        parsed = parse_session_manifest_payload(
            load_session_manifest(controller.manifest_path).payload,
            source=str(controller.manifest_path),
        )
        assert parsed.backend == "codex_app_server_tui"
        assert parsed.mode == "tui"
        assert parsed.native_surface is not None and parsed.native_surface.kind == "terminal"
        assert parsed.tmux is not None
        assert parsed.tmux.primary_window_role == "managed_agent_surface"
        assert parsed.backend_state["native_session_id"] == original_thread

        registry_record = load_managed_agent_record_by_agent_id(controller.agent_id)
        assert registry_record is not None
        assert registry_record.lifecycle.state == "active"
        assert registry_record.mode == "tui"
        assert registry_record.identity.backend == "codex_app_server_tui"
        assert registry_record.native_surface == parsed.native_surface

        # Native observation exposes tui_native readiness + independent terminal attachment.
        obs = controller.observe_managed_tui()
        assert obs.source == "tui_native"
        assert obs.connection_ready is True
        assert obs.can_accept_prompt_now is True
        assert obs.terminal_attachment == "attached"
        assert obs.native_session_id == original_thread

        # Raw send_keys and session_selection overrides are rejected on structured Codex TUI.
        with pytest.raises(BackendExecutionError, match="send_keys"):
            controller.send_input_ex("echo hi<[Enter]>")
        with pytest.raises(SessionManifestError, match="currently bound native session"):
            controller.send_prompt(
                "bad-override",
                session_selection=SimpleNamespace(mode="new", session_id=None),  # type: ignore[arg-type]
            )

        # Managed RPC prompt executes through detached ServiceOwner and supports timeout args.
        bare_control = HeadlessDispatchControl.from_callbacks(
            allowed=lambda: controller.require_managed_control_owner().gateway_mode == "bare",
            confirmed=lambda: None,
            deadline=time.monotonic() + 30.0,
            manifest_path=controller.manifest_path,
            generation_id=original_generation,
        )
        controller.backend_session.configure_request_dispatch(bare_control)
        try:
            events = controller.send_prompt(
                "hello-runtime",
                turn_artifact_dir_name="rt-turn-1",
                turn_timeout_seconds=30.0,
            )
        finally:
            controller.backend_session.configure_request_dispatch(None)
        assert any(ev.kind == "assistant" and ev.message == "reply:hello-runtime" for ev in events)

        # Read-only hydration reconstructs CodexAppServerTuiSession without spawning a new owner.
        hydrated = resume_runtime_session(
            session_manifest_path=controller.manifest_path,
            read_only=True,
        )
        assert isinstance(hydrated.backend_session, CodexAppServerTuiSession)
        hydrated_obs = hydrated.observe_managed_tui()
        assert hydrated_obs.source == "tui_native"
        assert hydrated_obs.connection_ready is True
        assert hydrated_obs.terminal_attachment == "attached"
        assert hydrated_obs.native_session_id == original_thread

        # Detaching the tmux viewport leaves ServiceOwner ready and ensure_gateway_capability safe.
        with tmux_server_scope(isolated_runtime_env["socket_path"], allow_start=False):
            assert (
                tmux_command(
                    ["kill-session", "-t", controller.backend_session.state.tmux_session_name]
                ).returncode
                == 0
            )
        detached_obs = controller.observe_managed_tui()
        assert detached_obs.terminal_attachment == "detached"
        assert detached_obs.connection_ready is True
        controller.ensure_gateway_capability()

        # Explicit stop tears down detached owner and marks registry stopped + relaunchable.
        stopped = controller.stop()
        assert stopped.status == "ok", stopped.detail
        stopped_record = load_managed_agent_record_by_agent_id(controller.agent_id)
        assert stopped_record is not None
        assert stopped_record.lifecycle.state == "stopped"
        assert stopped_record.lifecycle.relaunchable is True

        # Stopped-session revival resumes the exact saved thread in a new owner + fresh tmux pane.
        revived = resume_stopped_runtime_session(
            agent_def_dir=fixture["agent_def_dir"],
            session_manifest_path=controller.manifest_path,
        )
        assert isinstance(revived.backend_session, CodexAppServerTuiSession)
        revive_result = revived.revive_stopped_session(
            chat_session=RelaunchChatSessionSelection(mode="exact", session_id=original_thread)
        )
        assert revive_result.status == "ok", revive_result.detail
        assert revived.registry_generation_id != original_generation
        assert revived.backend_session.native_session_id == original_thread
        revived_obs = revived.observe_managed_tui()
        assert revived_obs.connection_ready is True
        assert revived_obs.terminal_attachment == "attached"

        # Live fresh relaunch rotates generation and binds a brand new Codex thread.
        fresh_result = revived.relaunch(chat_session=RelaunchChatSessionSelection(mode="new"))
        assert fresh_result.status == "ok", fresh_result.detail
        assert revived.backend_session.native_session_id != original_thread
        assert revived.observe_managed_tui().terminal_attachment == "attached"
    finally:
        if revived is not None:
            revived.stop()
        else:
            controller.stop()


def test_runtime_codex_tui_startup_rollback_cleans_owner_tmux_and_artifacts(
    tmp_path: Path, isolated_runtime_env: dict[str, Any]
) -> None:
    """Startup crash during tmux TUI launch rolls back detached owner, tmux, and runtime dir."""

    fixture = _create_codex_brain_fixture(tmp_path)
    with pytest.raises(BackendExecutionError, match="exited during terminal startup"):
        start_runtime_session(
            agent_def_dir=fixture["agent_def_dir"],
            brain_manifest_path=fixture["brain_manifest_path"],
            role_name="tester",
            runtime_root=isolated_runtime_env["runtime_root"],
            mode="tui",
            working_directory=fixture["workspace"],
            agent_name="codex-tui-rollback",
            gateway_auto_attach=False,
            launch_env_overrides={"FAKE_CODEX_TUI_FAIL": "1"},
            resolved_tmux_server=isolated_runtime_env["resolved_tmux_server"],
        )

    # Runtime session directory was rolled back and no live registry entry was published.
    sessions_dir = isolated_runtime_env["runtime_root"] / "sessions" / "codex_app_server_tui"
    assert not sessions_dir.exists() or list(sessions_dir.iterdir()) == []
    registry_dir = isolated_runtime_env["registry_root"] / "live"
    assert not registry_dir.exists() or list(registry_dir.glob("*.json")) == []
    with tmux_server_scope(isolated_runtime_env["socket_path"], allow_start=False):
        listed = tmux_command(["list-sessions", "-F", "#{session_name}"])
        assert all("codex-tui-rollback" not in name for name in listed.stdout.splitlines())


def test_owner_admission_reconciles_codex_app_server_tui_from_service_request_not_terminal_tracker(
    tmp_path: Path, isolated_runtime_env: dict[str, Any]
) -> None:
    """Structured Codex TUI claims reconcile only from verified service-request.json (tui_native)."""

    runtime_root = isolated_runtime_env["runtime_root"]
    registry_root = isolated_runtime_env["registry_root"]
    socket_path = isolated_runtime_env["socket_path"]
    work = (tmp_path / "work").resolve()
    home = (tmp_path / "home").resolve()
    work.mkdir(mode=0o700, exist_ok=True)
    home.mkdir(mode=0o700, exist_ok=True)

    generation_id = "gen-admission-1"
    runtime_session_id = "rt-admission-1"
    incarnation = "inc-admission-1"
    native_thread = "00000000-0000-4000-8000-000000000123"
    manifest_path = default_manifest_path(runtime_root, "codex_app_server_tui", runtime_session_id)
    manifest_path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)

    binding = observed_local_binding(
        working_directory=work,
        runtime_root=runtime_root,
        registry_root=registry_root,
        tmux_socket=socket_path,
    )
    state = CodexAppServerTuiSessionState(
        runtime_session_id=runtime_session_id,
        generation_id=generation_id,
        service_incarnation=incarnation,
        native_session_id=native_thread,
        tmux_session_name="HOUMAO-codex-adm",
        tmux_window_id="@1",
        tmux_pane_id="%1",
        tmux_session_id="$1",
        tmux_socket_path=socket_path,
        pane_pid=12345,
        pane_birth_token="proc:1",
        home=str(home),
        working_directory=str(work),
    )
    plan = LaunchPlan(
        backend="codex_app_server_tui",
        tool="codex",
        executable="/usr/bin/codex",
        args=["app-server", "--listen", "unix://"],
        working_directory=work,
        home_path=home,
        home_env_var="CODEX_HOME",
        env={"CODEX_HOME": str(home)},
        env_var_names=["CODEX_HOME"],
        role_injection=RoleInjectionPlan(
            method="native_developer_instructions", role_name="tester", prompt="role"
        ),
        metadata={"tmux_socket_path": socket_path},
        execution_binding=binding,
    )
    raw_manifest = build_session_manifest_payload(
        SessionManifestRequest(
            launch_plan=plan,
            role_name="tester",
            brain_manifest_path=tmp_path / "brain.json",
            backend_state=state.to_payload(),
            agent_name="HOUMAO-codex-adm",
            agent_id="codex-adm-agent",
            tmux_session_name=state.tmux_session_name,
            tmux_binding=SessionManifestTmuxSectionV1(
                session_name=state.tmux_session_name,
                socket_path=socket_path,
                primary_window_index="0",
                primary_window_role="managed_agent_surface",
                primary_window_name="agent",
                primary_window_id=state.tmux_window_id,
                primary_pane_id=state.tmux_pane_id,
            ),
            session_id=runtime_session_id,
            gateway_mode="managed",
            registry_generation_id=generation_id,
        )
    )
    write_session_manifest(manifest_path, raw_manifest)
    manifest = parse_session_manifest_payload(raw_manifest, source=str(manifest_path))
    now_iso = service_now()
    from datetime import UTC, datetime

    expires_iso = (datetime.now(UTC) + DEFAULT_REGISTRY_LEASE_TTL).isoformat(timespec="seconds")
    publish_live_agent_record(
        ManagedAgentRegistryRecordV3(
            agent_name=manifest.agent_name,
            agent_id=manifest.agent_id,
            generation_id=generation_id,
            lifecycle=RegistryLifecycleV1(
                state="active", relaunchable=True, state_updated_at=now_iso
            ),
            mode="tui",
            identity=RegistryIdentityV1(backend="codex_app_server_tui", tool="codex"),
            native_surface=manifest.native_surface,
            execution_binding=binding,
            runtime=RegistryRuntimeV1(
                manifest_path=str(manifest_path), session_root=str(manifest_path.parent)
            ),
            terminal=RegistryTerminalV2(
                current_session_name=state.tmux_session_name,
                last_session_name=state.tmux_session_name,
                socket_path=socket_path,
            ),
            liveness=RegistryLivenessV1(published_at=now_iso, lease_expires_at=expires_iso),
            gateway=None,
            mailboxes=RegistryMailboxesV1(
                offline=RegistryMailboxSlotV1(revision="offline-empty", binding=None),
                online=RegistryMailboxSlotV1(revision="online-empty", binding=None),
            ),
            canonical_mail_identity=None,
        ),
        env={HOUMAO_GLOBAL_REGISTRY_DIR_ENV_VAR: str(registry_root)},
    )
    gateway_paths = gateway_paths_from_manifest_path(manifest_path)
    assert gateway_paths is not None
    gateway_paths.gateway_root.mkdir(parents=True, exist_ok=True)
    _ensure_queue_database(gateway_paths.queue_path)

    claim = reserve_owner_prompt(
        manifest_path, generation_id, request_id="req-adm-1", origin="gateway"
    )
    assert claim.mode == "tui"
    claim.handoff()

    # Simulate submitting caller crash: without service-request.json terminal evidence,
    # codex_app_server_tui MUST NOT settle via terminal_tracker even if reconcile_tui returns True.
    with sqlite3.connect(gateway_paths.queue_path) as conn:
        conn.execute(
            "UPDATE managed_prompt_attempts SET caller_pid=?, caller_birth_token=? "
            "WHERE request_id=?",
            (999999, "retired:0", "req-adm-1"),
        )
        conn.commit()
    unresolved = observe_owner_prompt(manifest_path, generation_id, reconcile_tui=lambda _: True)
    assert unresolved is not None
    assert unresolved.state == "uncertain"
    assert unresolved.evidence == "caller_disconnected"

    # Once detached ServiceOwner writes terminal service-request.json, admission settles tui_native.
    turn_dir = service_turn_dir(manifest_path, "req-adm-1")
    turn_dir.mkdir(parents=True, mode=0o700, exist_ok=True)
    write_service_record(
        turn_dir / "service-request.json",
        ServiceRequestSnapshot(
            request_id="req-adm-1",
            generation_id=generation_id,
            service_incarnation=incarnation,
            native_session_id=native_thread,
            native_turn_id="turn-1",
            state="completed",
            accepted_at_utc=now_iso,
            handoff_at_utc=now_iso,
            completed_at_utc=now_iso,
        ),
    )
    assert observe_owner_prompt(manifest_path, generation_id) is None
    with sqlite3.connect(gateway_paths.queue_path) as conn:
        row = conn.execute(
            "SELECT mode, state, evidence FROM managed_prompt_attempts WHERE request_id=?",
            ("req-adm-1",),
        ).fetchone()
    assert row == ("tui", "completed", "tui_native")


def test_gateway_relaunch_body_evidence_and_legacy_codex_gate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """Verify structured Codex TUI body evidence fallback and legacy Codex relaunch gating."""

    monkeypatch.delenv(CODEX_LEGACY_TUI_TRACKING_ENV_VAR, raising=False)
    with pytest.raises(SessionManifestError) as exc_info:
        ensure_legacy_codex_relaunch_allowed("codex", "local_interactive")
    assert str(exc_info.value) == codex_legacy_tui_tracking_rejection_message(action="relaunch")
    assert ensure_legacy_codex_relaunch_allowed("codex", "codex_app_server_tui") is None

    monkeypatch.setenv(CODEX_LEGACY_TUI_TRACKING_ENV_VAR, "1")
    with caplog.at_level(logging.WARNING):
        warning = ensure_legacy_codex_relaunch_allowed("codex", "local_interactive")
    assert warning is not None and CODEX_LEGACY_TUI_TRACKING_WARNING in warning
    assert any(CODEX_LEGACY_TUI_TRACKING_WARNING in rec.message for rec in caplog.records)

    # verify_gateway_recovery immediately refuses persisted legacy Codex when env var is unset.
    monkeypatch.delenv(CODEX_LEGACY_TUI_TRACKING_ENV_VAR, raising=False)
    legacy_controller = SimpleNamespace(
        launch_plan=SimpleNamespace(
            tool="codex", backend="local_interactive", working_directory=tmp_path
        ),
        agent_id="legacy-codex",
    )
    dummy_paths = SimpleNamespace(gateway_root=tmp_path)
    assert verify_gateway_recovery(legacy_controller, dummy_paths) is False  # type: ignore[arg-type]

    # _body_evidence accepts codex_app_server_tui via observe_managed_tui fallback too.
    fake_pane = SimpleNamespace(session_id="$1", window_id="@1", pane_id="%1", pane_pid=os.getpid())
    fake_manifest = SimpleNamespace(
        agent_id="codex-tui-1",
        backend="codex_app_server_tui",
        registry_generation_id="gen-1",
        runtime=SimpleNamespace(session_id="rt-1"),
        tmux=SimpleNamespace(socket_path="/tmp/test.sock"),
    )
    fake_key = SimpleNamespace(key_id="k-1", registration_revision=1)
    fake_access = SimpleNamespace(
        target=SimpleNamespace(incarnation="inc-1"),
        require_self_registration=lambda: fake_key,
        store=SimpleNamespace(load_self_signer=lambda *_, **__: None),
    )
    fake_controller = SimpleNamespace(
        manifest_path=tmp_path / "manifest.json",
        backend_session=SimpleNamespace(),
        require_managed_control_owner=lambda: fake_manifest,
        observe_managed_tui=lambda: ManagedControlObservationV1(
            source="tui_native",
            freshness="current",
            connection_ready=True,
            native_session_id="thread-1",
            service_incarnation="inc-1",
        ),
    )
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_relaunch.observe_primary_tmux",
        lambda _: SimpleNamespace(state="valid", pane=fake_pane),
    )
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_relaunch.gateway_access_for_manifest",
        lambda _: fake_access,
    )
    evidence = _body_evidence(
        fake_controller,  # type: ignore[arg-type]
        SimpleNamespace(configuration_digest="cfg-digest"),  # type: ignore[arg-type]
    )
    assert evidence.generation == "gen-1"
    assert evidence.pane_pid == os.getpid()


def test_persisted_legacy_codex_local_interactive_inspect_and_stop_allowed_but_relaunch_gated(
    tmp_path: Path,
    isolated_runtime_env: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Legacy Codex local_interactive allows inspect+stop without env, gates relaunch on env."""

    fixture = _create_codex_brain_fixture(tmp_path)
    monkeypatch.setenv(CODEX_LEGACY_TUI_TRACKING_ENV_VAR, "1")
    controller = start_runtime_session(
        agent_def_dir=fixture["agent_def_dir"],
        brain_manifest_path=fixture["brain_manifest_path"],
        role_name="tester",
        runtime_root=isolated_runtime_env["runtime_root"],
        mode="tui",
        working_directory=fixture["workspace"],
        agent_name="codex-legacy-life",
        gateway_auto_attach=False,
        resolved_tmux_server=isolated_runtime_env["resolved_tmux_server"],
    )
    revived = None
    try:
        assert controller.launch_plan.backend == "local_interactive"
        assert isinstance(controller.backend_session, LocalInteractiveSession)
        assert any(CODEX_LEGACY_TUI_TRACKING_WARNING in msg for msg in controller.startup_warnings)
        original_generation = controller.registry_generation_id
        assert controller.agent_id is not None

        # Clear env override to simulate an existing persisted legacy agent on upgraded Houmao.
        monkeypatch.delenv(CODEX_LEGACY_TUI_TRACKING_ENV_VAR, raising=False)

        # 1. Read-only inspection succeeds cleanly and emits retirement warning.
        caplog.clear()
        with caplog.at_level(logging.WARNING):
            inspected = resume_runtime_session(
                session_manifest_path=controller.manifest_path,
                read_only=True,
            )
        assert inspected.launch_plan.backend == "local_interactive"
        assert any(CODEX_LEGACY_TUI_TRACKING_WARNING in msg for msg in inspected.startup_warnings)
        assert any(CODEX_LEGACY_TUI_TRACKING_WARNING in rec.message for rec in caplog.records)

        # 2. Relaunch fails explicitly BEFORE mutating generation, manifest, or registry.
        refused = controller.relaunch()
        assert refused.status == "error"
        assert refused.detail == codex_legacy_tui_tracking_rejection_message(action="relaunch")
        assert controller.registry_generation_id == original_generation
        live_record = load_managed_agent_record_by_agent_id(controller.agent_id)
        assert live_record is not None and live_record.generation_id == original_generation

        # 3. Stop succeeds cleanly without env override and emits retirement warning.
        caplog.clear()
        with caplog.at_level(logging.WARNING):
            stopped = controller.stop()
        assert stopped.status == "ok", stopped.detail
        stop_warnings = controller.consume_operation_warnings()
        assert any(CODEX_LEGACY_TUI_TRACKING_WARNING in msg for msg in stop_warnings)
        assert any(CODEX_LEGACY_TUI_TRACKING_WARNING in rec.message for rec in caplog.records)
        stopped_record = load_managed_agent_record_by_agent_id(controller.agent_id)
        assert stopped_record is not None and stopped_record.lifecycle.state == "stopped"

        # 4. Stopped-session revival is rejected without env override.
        with pytest.raises(SessionManifestError) as exc_info:
            resume_stopped_runtime_session(
                agent_def_dir=fixture["agent_def_dir"],
                session_manifest_path=controller.manifest_path,
            )
        assert str(exc_info.value) == codex_legacy_tui_tracking_rejection_message(action="relaunch")

        # 5. With HOUMAO_CODEX_LEGACY_TUI_TRACKING=1, stopped revival succeeds and emits warning.
        monkeypatch.setenv(CODEX_LEGACY_TUI_TRACKING_ENV_VAR, "1")
        caplog.clear()
        with caplog.at_level(logging.WARNING):
            revived = resume_stopped_runtime_session(
                agent_def_dir=fixture["agent_def_dir"],
                session_manifest_path=controller.manifest_path,
            )
            revive_result = revived.revive_stopped_session()
        assert revive_result.status == "ok", revive_result.detail
        revive_warnings = revived.consume_operation_warnings()
        assert any(CODEX_LEGACY_TUI_TRACKING_WARNING in msg for msg in revive_warnings)
        assert any(CODEX_LEGACY_TUI_TRACKING_WARNING in rec.message for rec in caplog.records)
    finally:
        if revived is not None:
            revived.stop()
        else:
            controller.stop()
