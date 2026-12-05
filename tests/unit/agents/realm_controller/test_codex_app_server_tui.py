"""Exercise CodexAppServerTuiSession with an isolated tmux server and fake Codex peer."""

from __future__ import annotations

from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from datetime import UTC, datetime, timedelta
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace
from typing import Any, Literal

import pytest
from websockets.sync.client import ClientConnection, unix_connect

from houmao.agents.realm_controller.backends.codex_app_server_tui import (
    CodexAppServerTuiSession,
    CodexAppServerTuiSessionState,
)
from houmao.agents.realm_controller.backends.codex_unix_ws import codex_control_socket_path
from houmao.agents.realm_controller.backends.dispatch_control import HeadlessDispatchControl
from houmao.agents.realm_controller.backends.service_runtime import (
    ServiceDescriptor,
    read_service_record,
    service_turn_dir,
)
from houmao.agents.realm_controller.boundary_models import SessionManifestTmuxSectionV1
from houmao.agents.realm_controller.errors import BackendExecutionError
from houmao.agents.realm_controller.gateway_storage import (
    _ensure_queue_database,
    gateway_paths_from_manifest_path,
)
from houmao.agents.realm_controller.manifest import (
    SessionManifestRequest,
    build_session_manifest_payload,
    default_manifest_path,
    parse_session_manifest_payload,
    write_session_manifest,
)
from houmao.agents.realm_controller.models import (
    LaunchPlan,
    RelaunchChatSessionSelection,
    RoleInjectionPlan,
)
from houmao.agents.realm_controller.owner_admission import (
    OwnerPromptClaim,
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
    publish_live_agent_record,
)
from houmao.agents.realm_controller.startup_rollback import runtime_startup_scope
from houmao.execution.context import observed_local_binding
from houmao.execution.tmux import tmux_command, tmux_server_scope
from houmao.owned_paths import HOUMAO_GLOBAL_REGISTRY_DIR_ENV_VAR


pytestmark = pytest.mark.skipif(shutil.which("tmux") is None, reason="tmux is required")

_HUMAN_TURN = "00000000-0000-4000-8009-000000000001"

_FAKE_CODEX_SCRIPT = r"""
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import threading
import time
import uuid

if sys.argv[1:2] == ["resume"] and os.environ.get("HOUMAO_FAKE_TUI_FAIL") == "1":
    sys.stderr.write("synthetic tui crash\n")
    sys.stderr.flush()
    raise SystemExit(1)

from websockets.exceptions import ConnectionClosed
from websockets.sync.client import unix_connect
from websockets.sync.server import unix_serve

os.umask(0o077)
home = Path(os.environ["CODEX_HOME"]).resolve()
audit_root = Path(os.environ["HOUMAO_TEST_AUDIT_ROOT"]).resolve()
audit_root.mkdir(parents=True, exist_ok=True)
control_dir = home / "app-server-control"
alias_path = control_dir / "app-server-control.sock"

def append_log(name, entry):
    with (audit_root / name).open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(entry) + "\n")

if sys.argv[1:2] == ["resume"]:
    # Stock Codex TUI simulator: codex resume <thread_id> --remote unix://
    thread_id = sys.argv[2]
    assert sys.argv[3:] == ["--remote", "unix://"]
    resolved = alias_path.resolve(strict=True)
    ws = unix_connect(str(resolved), uri="ws://localhost/rpc", origin=None, compression=None)
    ws.send(json.dumps({
        "id": 1,
        "method": "sim/tui_attach",
        "params": {
            "threadId": thread_id,
            "pid": os.getpid(),
            "argv": sys.argv[1:],
            "codexHome": str(home),
            "hasSecret": os.environ.get("FAKE_PRIVATE_TOKEN") == "secret-value",
        },
    }))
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

assert sys.argv[1:] == ["app-server", "--listen", "unix://"], f"unexpected argv: {sys.argv[1:]}"
control_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
physical_base = os.environ.get("HOUMAO_FAKE_SOCK_BASE", "/tmp")
physical_dir = Path(tempfile.mkdtemp(prefix="s-", dir=physical_base))
physical_path = physical_dir / "s.sock"

# Optionally spawn a detached sleeping descendant adopted by ServiceOwner subreaper.
descendant_pid_file = os.environ.get("HOUMAO_SPAWN_DESCENDANT_PID_FILE")
if descendant_pid_file:
    child = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(60)"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    Path(descendant_pid_file).write_text(str(child.pid), encoding="utf-8")

lock = threading.Lock()
clients = {}
state = {
    "thread_id": None,
    "thread_status": "notLoaded",
    "turn_index": 0,
    "held_turns": {},
    "server_replies": {},
    "subscribers": 0,
}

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
                with lock:
                    state["server_replies"][str(frame["id"])] = frame
                continue
            method = frame["method"]
            params = frame.get("params", {})
            req_id = frame.get("id")
            if not method.startswith("sim/"):
                append_log("methods.jsonl", {"pid": os.getpid(), "method": method})
            if method == "initialize":
                sys.stderr.write("codex-app-server-started\n")
                sys.stderr.flush()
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
            elif method == "thread/start":
                tid = str(uuid.uuid4())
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
                    state["thread_status"] = "idle"
                    state["subscribers"] += 1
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
                with lock:
                    status = state["thread_status"] if state["thread_id"] == tid else "notLoaded"
                send_ws(ws, {"id": req_id, "result": {"thread": thread_obj(tid, status)}})
            elif method == "thread/resume":
                tid = params["threadId"]
                approval = params.get("approvalPolicy") or "on-request"
                sandbox = params.get("sandbox") or "workspace-write"
                sandbox_type = {
                    "read-only": "readOnly",
                    "workspace-write": "workspaceWrite",
                    "danger-full-access": "dangerFullAccess",
                }[sandbox]
                with lock:
                    state["thread_id"] = tid
                    state["thread_status"] = "idle"
                    state["subscribers"] += 1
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
            elif method == "turn/start":
                tid = params["threadId"]
                [item] = params["input"]
                text = item["text"]
                client_id = params["clientUserMessageId"]
                ensure_rollout(tid)
                with lock:
                    state["turn_index"] += 1
                    turn_id = "00000000-0000-4000-8001-" + f"{state['turn_index']:012}"
                    state["thread_status"] = "active"
                    hold = threading.Event() if text == "hold" else None
                    if hold is not None:
                        state["held_turns"][turn_id] = hold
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
                if hold is not None:
                    continue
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
                with lock:
                    state["thread_status"] = "idle"
            elif method == "turn/interrupt":
                tid = params["threadId"]
                turn_id = params["turnId"]
                send_ws(ws, {"id": req_id, "result": {}})
                with lock:
                    state["held_turns"].pop(turn_id, None)
                    state["thread_status"] = "idle"
                broadcast({
                    "method": "turn/completed",
                    "params": {
                        "threadId": tid,
                        "turn": {"id": turn_id, "status": "interrupted", "items": []},
                    },
                })
                broadcast({
                    "method": "thread/status/changed",
                    "params": {"threadId": tid, "status": {"type": "idle"}},
                })
            elif method == "sim/tui_attach":
                with lock:
                    owner_subscribed = (
                        state["subscribers"] >= 1 and state["thread_id"] == params["threadId"]
                    )
                append_log("tui_attach.jsonl", {**params, "owner_already_subscribed": owner_subscribed})
                send_ws(ws, {"id": req_id, "result": {"ok": True}})
            elif method == "sim/human_start_turn":
                with lock:
                    tid = state["thread_id"]
                    state["thread_status"] = "active"
                human_turn = params["turnId"]
                broadcast({
                    "method": "thread/status/changed",
                    "params": {"threadId": tid, "status": {"type": "active"}},
                })
                broadcast({
                    "method": "turn/started",
                    "params": {
                        "threadId": tid,
                        "turn": {"id": human_turn, "status": "inProgress"},
                    },
                })
                send_ws(ws, {"id": req_id, "result": {"ok": True}})
            elif method == "sim/human_complete_turn":
                with lock:
                    tid = state["thread_id"]
                    state["thread_status"] = "idle"
                broadcast({
                    "method": "turn/completed",
                    "params": {
                        "threadId": tid,
                        "turn": {"id": params["turnId"], "status": "completed", "items": []},
                    },
                })
                broadcast({
                    "method": "thread/status/changed",
                    "params": {"threadId": tid, "status": {"type": "idle"}},
                })
                send_ws(ws, {"id": req_id, "result": {"ok": True}})
            elif method == "sim/broadcast_server_request":
                with lock:
                    tid = state["thread_id"]
                broadcast({
                    "id": params["serverRequestId"],
                    "method": params["serverMethod"],
                    "params": {"threadId": tid, **params["serverParams"]},
                })
                send_ws(ws, {"id": req_id, "result": {"ok": True}})
            elif method == "sim/resolve_server_request":
                with lock:
                    tid = state["thread_id"]
                broadcast({
                    "method": "serverRequest/resolved",
                    "params": {"threadId": tid, "requestId": params["serverRequestId"]},
                })
                send_ws(ws, {"id": req_id, "result": {"ok": True}})
            elif method == "sim/get_replies":
                with lock:
                    replies = dict(state["server_replies"])
                send_ws(ws, {"id": req_id, "result": {"replies": replies}})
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
def isolated_tmux_socket(monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    """Create an isolated tmux server socket with TMUX and TMUX_PANE cleared."""

    # TMUX SAFETY: never target or kill the localhost tmux server.
    monkeypatch.delenv("TMUX", raising=False)
    monkeypatch.delenv("TMUX_PANE", raising=False)
    tmpdir = Path(tempfile.mkdtemp(prefix="hm-codex-tmux-", dir="/tmp"))
    socket_path = str(tmpdir / "tmux.sock")
    try:
        yield socket_path
    finally:
        clean_env = {k: v for k, v in os.environ.items() if k not in {"TMUX", "TMUX_PANE"}}
        subprocess.run(
            ["tmux", "-S", socket_path, "kill-server"],
            env=clean_env,
            check=False,
            capture_output=True,
        )
        shutil.rmtree(tmpdir, ignore_errors=True)


def _sim_rpc(socket_path: Path, method: str, params: dict[str, Any]) -> dict[str, Any]:
    """Call one simulator RPC on the fake app-server control socket."""

    ws: ClientConnection = unix_connect(
        str(socket_path.resolve(strict=True)),
        uri="ws://localhost/rpc",
        origin=None,
        compression=None,
        open_timeout=5.0,
        close_timeout=1.0,
    )
    try:
        ws.send(json.dumps({"id": 1, "method": method, "params": params}), text=True)
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            raw = ws.recv(timeout=max(0.1, deadline - time.monotonic()))
            assert isinstance(raw, str)
            frame = json.loads(raw)
            if frame.get("id") == 1 and "result" in frame:
                result: dict[str, Any] = frame["result"]
                return result
        raise TimeoutError(f"Simulator RPC {method!r} timed out")
    finally:
        ws.close()


def _make_codex_tui_plan(
    tmp_path: Path,
    *,
    tmux_socket_path: str,
    operator_prompt_mode: str = "unattended",
    extra_env: dict[str, str] | None = None,
) -> tuple[LaunchPlan, Path, Path]:
    """Build a LaunchPlan, manifest path, and audit dir backed by the fake Codex executable."""

    home = tmp_path / "codex-home"
    work = tmp_path / "workspace"
    audit = tmp_path / "audit"
    runtime_root = tmp_path / "runtime"
    registry_root = tmp_path / "registry"
    home.mkdir(mode=0o700, exist_ok=True)
    work.mkdir(mode=0o700, exist_ok=True)
    audit.mkdir(mode=0o700, exist_ok=True)
    runtime_root.mkdir(mode=0o700, exist_ok=True)
    registry_root.mkdir(mode=0o700, exist_ok=True)
    executable = tmp_path / "codex"
    executable.write_text(f"#!{sys.executable}\n{_FAKE_CODEX_SCRIPT}", encoding="utf-8")
    executable.chmod(0o700)
    manifest_path = default_manifest_path(runtime_root, "codex_app_server_tui", "runtime-session-1")
    manifest_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    permissions = (
        {"approval_policy": "never", "sandbox_mode": "danger-full-access"}
        if operator_prompt_mode == "unattended"
        else {"approval_policy": "on-request", "sandbox_mode": "workspace-write"}
    )
    env = {
        "CODEX_HOME": str(home),
        "HOUMAO_TEST_AUDIT_ROOT": str(audit),
        "HOUMAO_FAKE_SOCK_BASE": str(Path(tmux_socket_path).parent),
        "PUBLIC_FLAG": "visible",
        "FAKE_PRIVATE_TOKEN": "secret-value",
        **(extra_env or {}),
    }
    plan = LaunchPlan(
        backend="codex_app_server_tui",
        tool="codex",
        executable=str(executable),
        args=["app-server", "--listen", "unix://"],
        working_directory=work,
        home_path=home,
        home_env_var="CODEX_HOME",
        env=env,
        env_var_names=sorted(env),
        public_env={"PUBLIC_FLAG": "visible"},
        private_env_var_names=frozenset({"FAKE_PRIVATE_TOKEN"}),
        role_injection=RoleInjectionPlan(
            method="native_developer_instructions",
            role_name="tester",
            prompt="Managed TUI role instructions",
        ),
        metadata={
            "managed_service_identity": {
                "agent_id": "codex-tui-agent",
                "runtime_session_id": "runtime-session-1",
                "generation": "gen-1",
            },
            "tmux_socket_path": tmux_socket_path,
            "codex_app_server": {
                "detected_version": "0.173.0",
                "operator_prompt_mode": operator_prompt_mode,
                "permissions": permissions,
                "thread_config": {"model": "local-qwen"},
                "multi_client": True,
                "listen_url": "unix://",
            },
            "codex_app_server_tui": {
                "detected_version": "0.173.0",
                "operator_prompt_mode": operator_prompt_mode,
                "listen_url": "unix://",
                "remote_url": "unix://",
                "control_socket_path": str(codex_control_socket_path(home)),
                "tui_attach_command_template": [
                    str(executable),
                    "resume",
                    "{thread_id}",
                    "--remote",
                    "unix://",
                ],
            },
        },
        execution_binding=observed_local_binding(
            working_directory=work,
            runtime_root=runtime_root,
            registry_root=registry_root,
            tmux_socket=tmux_socket_path,
        ),
    )
    return plan, manifest_path, audit


def _publish_live_authority_for_subprocess(
    session: CodexAppServerTuiSession,
    *,
    gateway_mode: Literal["bare", "managed"] = "bare",
) -> None:
    """Write a real v6 manifest and active registry record verified by detached ServiceOwner."""

    state = session.state
    plan = session.plan
    binding = plan.execution_binding
    assert binding is not None
    raw_manifest = build_session_manifest_payload(
        SessionManifestRequest(
            launch_plan=plan,
            role_name="tester",
            brain_manifest_path=session.manifest_path.parent / "brain.yaml",
            backend_state=state.to_payload(),
            agent_name="codex-tui-agent",
            agent_id="codex-tui-agent",
            tmux_session_name=state.tmux_session_name,
            tmux_binding=SessionManifestTmuxSectionV1(
                session_name=state.tmux_session_name,
                socket_path=state.tmux_socket_path,
                primary_window_index="0",
                primary_window_role="managed_agent_surface",
                primary_window_name="agent",
                primary_window_id=state.tmux_window_id,
                primary_pane_id=state.tmux_pane_id,
            ),
            session_id=state.runtime_session_id,
            gateway_mode=gateway_mode,
            registry_generation_id=state.generation_id,
        )
    )
    write_session_manifest(session.manifest_path, raw_manifest)
    manifest = parse_session_manifest_payload(raw_manifest, source=str(session.manifest_path))
    now = datetime.now(UTC)
    record = ManagedAgentRegistryRecordV3(
        agent_name=manifest.agent_name,
        agent_id=manifest.agent_id,
        generation_id=state.generation_id,
        lifecycle=RegistryLifecycleV1(
            state="active",
            relaunchable=True,
            state_updated_at=now.isoformat(timespec="seconds"),
        ),
        mode="tui",
        identity=RegistryIdentityV1(backend="codex_app_server_tui", tool="codex"),
        native_surface=manifest.native_surface,
        execution_binding=binding,
        runtime=RegistryRuntimeV1(
            manifest_path=str(session.manifest_path),
            session_root=str(session.manifest_path.parent),
        ),
        terminal=RegistryTerminalV2(
            current_session_name=state.tmux_session_name,
            last_session_name=state.tmux_session_name,
            socket_path=state.tmux_socket_path,
        ),
        liveness=RegistryLivenessV1(
            published_at=now.isoformat(timespec="seconds"),
            lease_expires_at=(
                now + timedelta(seconds=DEFAULT_REGISTRY_LEASE_TTL.total_seconds())
            ).isoformat(timespec="seconds"),
        ),
        gateway=None,
        mailboxes=RegistryMailboxesV1(
            offline=RegistryMailboxSlotV1(revision="offline-empty", binding=None),
            online=RegistryMailboxSlotV1(revision="online-empty", binding=None),
        ),
        canonical_mail_identity=None,
    )
    publish_live_agent_record(
        record, env={HOUMAO_GLOBAL_REGISTRY_DIR_ENV_VAR: binding.registry_root}
    )


def _wait_until(predicate: Any, *, timeout: float = 4.0) -> None:
    """Poll predicate until truthy or fail after timeout."""

    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.03)
    assert predicate()


def test_codex_tui_launch_binds_owner_before_tui_runs_rpc_and_reaps_descendants(
    tmp_path: Path, isolated_tmux_socket: str
) -> None:
    """Start detached ServiceOwner -> tmux Codex TUI -> RPC prompt/interrupt -> dual stop."""

    descendant_pid_file = tmp_path / "descendant.pid"
    plan, manifest_path, audit = _make_codex_tui_plan(
        tmp_path,
        tmux_socket_path=isolated_tmux_socket,
        extra_env={"HOUMAO_SPAWN_DESCENDANT_PID_FILE": str(descendant_pid_file)},
    )
    session = CodexAppServerTuiSession.from_launch_plan(
        launch_plan=plan,
        session_manifest_path=manifest_path,
        tmux_session_name="hm-codex-tui-live",
        provider_start=True,
    )
    try:
        state = session.state
        assert state.tmux_session_name == "hm-codex-tui-live"
        assert state.pane_pid is not None
        assert state.pane_birth_token is not None

        # Verify detached ServiceOwner artifacts exist under private service incarnation root.
        incarnation_root = manifest_path.parent / "service" / state.service_incarnation
        assert (incarnation_root / "startup-owner.json").is_file()
        assert (incarnation_root / "descriptor.json").is_file()
        assert (incarnation_root / "provider-stderr.log").is_file()
        assert (incarnation_root / "codex-app-server-binding.json").is_file()
        descriptor = ServiceDescriptor.model_validate_json(
            read_service_record(incarnation_root / "descriptor.json")
        )
        assert descriptor.native_session_id == state.native_session_id

        # Wait for fake Codex TUI to complete its attach handshake and verify ordering.
        tui_attach_log = audit / "tui_attach.jsonl"
        _wait_until(tui_attach_log.is_file)
        attach_record = json.loads(tui_attach_log.read_text(encoding="utf-8").splitlines()[0])
        assert attach_record["owner_already_subscribed"] is True
        assert attach_record["argv"] == ["resume", state.native_session_id, "--remote", "unix://"]
        assert attach_record["codexHome"] == str(plan.home_path.resolve())
        assert attach_record["hasSecret"] is True

        # Verify remain-on-exit is enabled and private secrets never appear in tmux show-environment.
        with tmux_server_scope(isolated_tmux_socket, allow_start=False):
            opt = tmux_command(
                ["show-window-option", "-v", "-t", state.tmux_window_id, "remain-on-exit"]
            )
            assert opt.returncode == 0 and opt.stdout.strip() == "on"
            env_out = tmux_command(["show-environment", "-t", state.tmux_session_name]).stdout
            assert "PUBLIC_FLAG=visible" in env_out
            assert "secret-value" not in env_out

        assert session.terminal_attachment() == "attached"
        obs = session.observe_managed_tui()
        assert obs.source == "tui_native"
        assert obs.connection_ready is True
        assert obs.can_accept_prompt_now is True
        assert obs.terminal_attachment == "attached"
        assert obs.native_session_id == state.native_session_id

        # Reconstruct from persisted CodexAppServerTuiSessionState payload.
        reloaded_state = CodexAppServerTuiSessionState.from_payload(session.runtime_state_payload())
        reloaded = CodexAppServerTuiSession.from_launch_plan(
            launch_plan=plan,
            session_manifest_path=manifest_path,
            state=reloaded_state,
            provider_start=False,
        )
        assert reloaded.terminal_attachment() == "attached"
        assert reloaded.observe_managed_tui().connection_ready is True
        assert reloaded.plugin_execution_identity() == (
            state.generation_id,
            state.service_incarnation,
            state.native_session_id,
        )

        # Publish real v6 bare manifest + active registry record for detached ServiceOwner checks.
        _publish_live_authority_for_subprocess(session, gateway_mode="bare")
        control = HeadlessDispatchControl.from_callbacks(
            allowed=lambda: True,
            confirmed=lambda: None,
            deadline=time.monotonic() + 30.0,
            manifest_path=manifest_path,
            generation_id=state.generation_id,
        )
        session.configure_request_dispatch(control)
        try:
            events = session.send_prompt("hello-rpc", turn_artifact_dir_name="req-rpc-1")
        finally:
            session.configure_request_dispatch(None)
        assert any(ev.kind == "assistant" and ev.message == "reply:hello-rpc" for ev in events)
        assert events[-1].kind == "done" and events[-1].payload["outcome"] == "completed"

        # Verify codex-native-turn.json and service-request.json persistence.
        turn_dir = service_turn_dir(manifest_path, "req-rpc-1")
        native_turn = json.loads((turn_dir / "codex-native-turn.json").read_text(encoding="utf-8"))
        assert native_turn["native_session_id"] == state.native_session_id
        assert native_turn["terminal"] == "completed"
        snapshot = session.read_request("req-rpc-1")
        assert snapshot is not None and snapshot.state == "completed"
        assert session.reconcile_owner_attempt(
            SimpleNamespace(request_id="req-rpc-1")  # type: ignore[arg-type]
        )

        # Interrupt an in-progress managed turn over RPC.
        control_hold = HeadlessDispatchControl.from_callbacks(
            allowed=lambda: True,
            confirmed=lambda: None,
            deadline=time.monotonic() + 30.0,
            manifest_path=manifest_path,
            generation_id=state.generation_id,
        )
        session.configure_request_dispatch(control_hold)
        try:
            with ThreadPoolExecutor(max_workers=1) as pool:
                future = pool.submit(
                    session.send_prompt, "hold", turn_artifact_dir_name="req-rpc-hold"
                )
                _wait_until(
                    lambda: (
                        session.observe_managed_tui().active_request_id == "req-rpc-hold"
                        and session.observe_managed_tui().active_turn_id is not None
                    )
                )
                interrupted = session.interrupt(operation_id="req-rpc-hold")
                assert interrupted.status == "ok"
                hold_events = future.result(timeout=5.0)
            assert hold_events[-1].payload["outcome"] == "interrupted"
        finally:
            session.configure_request_dispatch(None)

        # Verify detached descendant exists before stop, and is reaped on explicit stop.
        _wait_until(descendant_pid_file.is_file)
        descendant_pid = int(descendant_pid_file.read_text(encoding="utf-8").strip())
        assert Path(f"/proc/{descendant_pid}").exists()

        stopped = session.stop()
        assert stopped.status == "ok"
        assert not Path(f"/proc/{descriptor.owner_pid}").exists()
        assert not Path(f"/proc/{descriptor.native_pid}").exists()
        assert not Path(f"/proc/{descendant_pid}").exists()
        assert not descriptor.socket_path.exists()
        assert session.terminal_attachment() == "detached"
        # Saved thread identity remains preserved for explicit continuation.
        assert session.state.native_session_id == descriptor.native_session_id
    finally:
        session.stop()


def test_codex_tui_terminal_attachment_is_independent_of_connection_ready(
    tmp_path: Path, isolated_tmux_socket: str
) -> None:
    """Pane exit -> detached, replaced PID -> unverified, while ServiceOwner stays ready."""

    plan, manifest_path, _ = _make_codex_tui_plan(tmp_path, tmux_socket_path=isolated_tmux_socket)
    session = CodexAppServerTuiSession.from_launch_plan(
        launch_plan=plan,
        session_manifest_path=manifest_path,
        tmux_session_name="hm-codex-attach",
        provider_start=True,
    )
    try:
        state = session.state
        assert session.terminal_attachment() == "attached"

        # Kill the TUI process in pane 0 (remain-on-exit keeps the dead pane).
        assert state.pane_pid is not None
        os.kill(state.pane_pid, 15)
        _wait_until(lambda: session.terminal_attachment() == "detached")
        obs_dead = session.observe_managed_tui()
        assert obs_dead.terminal_attachment == "detached"
        assert obs_dead.connection_ready is True
        assert obs_dead.can_accept_prompt_now is True

        # Managed prompt STILL executes cleanly over RPC even with TUI detached!
        _publish_live_authority_for_subprocess(session, gateway_mode="bare")
        control = HeadlessDispatchControl.from_callbacks(
            allowed=lambda: True,
            confirmed=lambda: None,
            deadline=time.monotonic() + 30.0,
            manifest_path=manifest_path,
            generation_id=state.generation_id,
        )
        session.configure_request_dispatch(control)
        try:
            events = session.send_prompt("while-detached", turn_artifact_dir_name="req-detached")
        finally:
            session.configure_request_dispatch(None)
        assert any(ev.message == "reply:while-detached" for ev in events)

        # Respawn pane 0 with an unrelated process -> PID/birth mismatch -> "unverified".
        with tmux_server_scope(isolated_tmux_socket, allow_start=False):
            assert (
                tmux_command(
                    ["respawn-pane", "-k", "-t", state.tmux_pane_id, "sleep 30"]
                ).returncode
                == 0
            )
        _wait_until(lambda: session.terminal_attachment() == "unverified")
        assert session.observe_managed_tui().connection_ready is True

        # Killing the entire tmux session reports "detached" while owner remains ready.
        with tmux_server_scope(isolated_tmux_socket, allow_start=False):
            assert tmux_command(["kill-session", "-t", state.tmux_session_name]).returncode == 0
        assert session.terminal_attachment() == "detached"
        assert session.observe_managed_tui().connection_ready is True
    finally:
        session.stop()


@pytest.mark.parametrize("use_startup_scope", [False, True])
def test_codex_tui_startup_rollback_tears_down_owner_and_tmux_on_tui_failure(
    tmp_path: Path, isolated_tmux_socket: str, use_startup_scope: bool
) -> None:
    """When TUI startup crashes immediately, both ServiceOwner and tmux session roll back."""

    plan, manifest_path, _ = _make_codex_tui_plan(
        tmp_path,
        tmux_socket_path=isolated_tmux_socket,
        extra_env={"HOUMAO_FAKE_TUI_FAIL": "1"},
    )
    scope = runtime_startup_scope() if use_startup_scope else nullcontext()
    with pytest.raises(BackendExecutionError, match="exited during terminal startup"):
        with scope:
            CodexAppServerTuiSession.from_launch_plan(
                launch_plan=plan,
                session_manifest_path=manifest_path,
                tmux_session_name="hm-codex-rollback",
                provider_start=True,
            )

    # Detached ServiceOwner and Codex app-server child were rolled back and stopped.
    descriptors = list((manifest_path.parent / "service").glob("*/descriptor.json"))
    assert len(descriptors) == 1
    descriptor = ServiceDescriptor.model_validate_json(read_service_record(descriptors[0]))
    _wait_until(lambda: not Path(f"/proc/{descriptor.owner_pid}").exists())
    _wait_until(lambda: not Path(f"/proc/{descriptor.native_pid}").exists())
    assert not descriptor.socket_path.exists()

    # Tmux session was cleaned up cleanly.
    with tmux_server_scope(isolated_tmux_socket, allow_start=False):
        listed = tmux_command(["list-sessions", "-F", "#{session_name}"])
        assert "hm-codex-rollback" not in listed.stdout.splitlines()


def test_codex_tui_relaunch_supports_exact_continue_fresh_and_refuses_corrupt_rollout(
    tmp_path: Path, isolated_tmux_socket: str
) -> None:
    """Exact continue resumes saved thread; corrupt rollout fails without creating a new thread."""

    plan, manifest_path, audit = _make_codex_tui_plan(
        tmp_path, tmux_socket_path=isolated_tmux_socket
    )
    binding_changes: list[str] = []
    session = CodexAppServerTuiSession.from_launch_plan(
        launch_plan=plan,
        session_manifest_path=manifest_path,
        tmux_session_name="hm-codex-relaunch",
        provider_start=True,
    )
    session.set_binding_changed_callback(
        lambda: binding_changes.append(session.state.service_incarnation)
    )
    try:
        original_state = session.state
        original_thread = original_state.native_session_id
        original_incarnation = original_state.service_incarnation

        # Wrong exact session_id is rejected before touching the running session.
        bad = session.relaunch(
            chat_session=RelaunchChatSessionSelection(
                mode="exact", session_id="00000000-0000-4000-8000-000000000099"
            )
        )
        assert bad.status == "error"
        assert session.state.service_incarnation == original_incarnation

        # Exact continue starts fresh owner + fresh tmux pane resuming the exact same thread.
        continued = session.relaunch(
            chat_session=RelaunchChatSessionSelection(mode="exact", session_id=original_thread)
        )
        assert continued.status == "ok", continued.detail
        assert session.state.native_session_id == original_thread
        assert session.state.service_incarnation != original_incarnation
        assert session.terminal_attachment() == "attached"
        assert len(binding_changes) == 1

        methods = [
            json.loads(line)["method"]
            for line in (audit / "methods.jsonl").read_text(encoding="utf-8").splitlines()
        ]
        assert methods.count("thread/start") == 1
        assert methods.count("thread/resume") == 1

        # Corrupt the rollout workspace metadata -> exact continue MUST fail without thread/start!
        rollout = next((plan.home_path / "sessions").glob(f"rollout-*-{original_thread}.jsonl"))
        row = json.loads(rollout.read_text(encoding="utf-8"))
        row["payload"]["cwd"] = str(plan.home_path)
        rollout.write_text(json.dumps(row) + "\n", encoding="utf-8")

        failed_continue = session.relaunch(
            chat_session=RelaunchChatSessionSelection(mode="exact", session_id=original_thread)
        )
        assert failed_continue.status == "error"
        assert session.state.native_session_id == original_thread
        methods_after_corrupt = [
            json.loads(line)["method"]
            for line in (audit / "methods.jsonl").read_text(encoding="utf-8").splitlines()
        ]
        assert methods_after_corrupt.count("thread/start") == 1
        assert methods_after_corrupt.count("thread/resume") == 1

        # Fresh relaunch creates a brand new thread and fresh tmux pane.
        fresh = session.relaunch(chat_session=RelaunchChatSessionSelection(mode="new"))
        assert fresh.status == "ok", fresh.detail
        assert session.state.native_session_id != original_thread
        assert session.terminal_attachment() == "attached"
        assert len(binding_changes) == 2
    finally:
        session.stop()


def test_codex_tui_as_is_observes_human_turn_and_pending_approvals_through_owner(
    tmp_path: Path, isolated_tmux_socket: str
) -> None:
    """External human turns and as_is approvals project cleanly through ServiceOwner observe()."""

    plan, manifest_path, _ = _make_codex_tui_plan(
        tmp_path,
        tmux_socket_path=isolated_tmux_socket,
        operator_prompt_mode="as_is",
    )
    session = CodexAppServerTuiSession.from_launch_plan(
        launch_plan=plan,
        session_manifest_path=manifest_path,
        tmux_session_name="hm-codex-asis",
        provider_start=True,
    )
    try:
        control_sock = codex_control_socket_path(plan.home_path)
        _sim_rpc(control_sock, "sim/human_start_turn", {"turnId": _HUMAN_TURN})
        _wait_until(lambda: session.observe_managed_tui().active_turn_id == _HUMAN_TURN)
        busy = session.observe_managed_tui()
        assert busy.source == "tui_native"
        assert busy.connection_ready is True
        assert busy.can_accept_prompt_now is False
        assert busy.terminal_attachment == "attached"

        _sim_rpc(
            control_sock,
            "sim/broadcast_server_request",
            {
                "serverRequestId": 404,
                "serverMethod": "item/commandExecution/requestApproval",
                "serverParams": {"turnId": _HUMAN_TURN, "itemId": "cmd-1"},
            },
        )
        _wait_until(lambda: session.observe_managed_tui().approval_pending is True)
        pending = session.observe_managed_tui()
        assert pending.approval_pending is True
        assert pending.activity_phase == "awaiting_permission"
        assert pending.can_accept_prompt_now is False
        assert "404" not in _sim_rpc(control_sock, "sim/get_replies", {})["replies"]

        _sim_rpc(control_sock, "sim/resolve_server_request", {"serverRequestId": 404})
        _wait_until(lambda: session.observe_managed_tui().approval_pending is False)
        assert session.observe_managed_tui().activity_phase is None

        _sim_rpc(control_sock, "sim/human_complete_turn", {"turnId": _HUMAN_TURN})
        _wait_until(lambda: session.observe_managed_tui().can_accept_prompt_now is True)
    finally:
        session.stop()


def test_codex_tui_state_and_constructor_validation(tmp_path: Path) -> None:
    """Validate state aliases, payload round-trip, and strict backend/workspace guards."""

    home = tmp_path / "h"
    work = tmp_path / "w"
    home.mkdir()
    work.mkdir()
    state = CodexAppServerTuiSessionState(
        runtime_session_id="rt-1",
        generation_id="gen-1",
        service_incarnation="inc-1",
        native_session_id="00000000-0000-4000-8000-000000000010",
        tmux_session_name="sess-1",
        tmux_window_id="@1",
        tmux_pane_id="%1",
        tmux_session_id="$1",
        tmux_socket_path="/tmp/isolated.sock",
        pane_pid=12345,
        pane_birth_token="proc:1",
        home=str(home.resolve()),
        working_directory=str(work.resolve()),
    )
    assert CodexAppServerTuiSessionState.from_payload(state.to_payload()) == state
    assert state.session_name == "sess-1"
    assert state.window_id == "@1"
    assert state.pane_id == "%1"
    svc = state.to_service_state()
    assert svc.service_incarnation == "inc-1"
    assert svc.native_session_id == state.native_session_id

    wrong_plan = LaunchPlan(
        backend="codex_app_server",
        tool="codex",
        executable="/bin/codex",
        args=["app-server", "--listen", "stdio://"],
        working_directory=work,
        home_path=home,
        home_env_var="CODEX_HOME",
        env={"CODEX_HOME": str(home)},
        env_var_names=["CODEX_HOME"],
        role_injection=RoleInjectionPlan(method="none", role_name="r", prompt=""),
    )
    with pytest.raises(BackendExecutionError, match="requires backend='codex_app_server_tui'"):
        CodexAppServerTuiSession.from_launch_plan(
            launch_plan=wrong_plan,
            session_manifest_path=tmp_path / "m.json",
            state=state,
        )

    assert OwnerPromptClaim(tmp_path / "m.json", "gen-1", "req-1", "tui").mode == "tui"


def test_codex_tui_managed_gateway_enforces_tui_owner_claim_in_subprocess(
    tmp_path: Path, isolated_tmux_socket: str
) -> None:
    """Managed gateway mode requires an active mode='tui' OwnerPromptClaim in ServiceOwner."""

    plan, manifest_path, _ = _make_codex_tui_plan(tmp_path, tmux_socket_path=isolated_tmux_socket)
    session = CodexAppServerTuiSession.from_launch_plan(
        launch_plan=plan,
        session_manifest_path=manifest_path,
        tmux_session_name="hm-codex-managed-claim",
        provider_start=True,
    )
    try:
        state = session.state
        _publish_live_authority_for_subprocess(session, gateway_mode="managed")
        gateway_paths = gateway_paths_from_manifest_path(manifest_path)
        assert gateway_paths is not None
        gateway_paths.gateway_root.mkdir(parents=True, exist_ok=True)
        _ensure_queue_database(gateway_paths.queue_path)

        # Without a reserved mode="tui" claim, ServiceOwner refuses the prompt.
        unclaimed_control = HeadlessDispatchControl.from_callbacks(
            allowed=lambda: True,
            confirmed=lambda: None,
            deadline=time.monotonic() + 30.0,
            manifest_path=manifest_path,
            generation_id=state.generation_id,
        )
        session.configure_request_dispatch(unclaimed_control)
        try:
            with pytest.raises(BackendExecutionError, match="unavailable or revoked"):
                session.send_prompt("without-claim", turn_artifact_dir_name="req-no-claim")
        finally:
            session.configure_request_dispatch(None)

        # With an active mode="tui" claim, ServiceOwner admits, hands off, and settles tui_native.
        claim = reserve_owner_prompt(
            manifest_path,
            state.generation_id,
            request_id="req-with-claim",
            origin="gateway",
        )
        assert claim.mode == "tui"
        assert claim.active() is True
        claimed_control = HeadlessDispatchControl.from_callbacks(
            allowed=lambda: True,
            confirmed=lambda: None,
            deadline=time.monotonic() + 30.0,
            manifest_path=manifest_path,
            generation_id=state.generation_id,
        )
        session.configure_request_dispatch(claimed_control)
        try:
            events = session.send_prompt("with-claim", turn_artifact_dir_name="req-with-claim")
        finally:
            session.configure_request_dispatch(None)
        assert any(ev.kind == "assistant" and ev.message == "reply:with-claim" for ev in events)
        assert claim.active() is False
        assert observe_owner_prompt(manifest_path, state.generation_id) is None
        with sqlite3.connect(gateway_paths.queue_path) as conn:
            row = conn.execute(
                "SELECT mode, state, evidence FROM managed_prompt_attempts WHERE request_id = ?",
                ("req-with-claim",),
            ).fetchone()
        assert row == ("tui", "completed", "tui_native")
        snapshot = session.read_request("req-with-claim")
        assert snapshot is not None and snapshot.state == "completed"
    finally:
        session.stop()
