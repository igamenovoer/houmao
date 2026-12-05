"""End-to-end integration tests for structured Codex TUI (`codex_app_server_tui`)."""

from __future__ import annotations

from collections.abc import Iterator
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
import tomllib
from typing import Any

from packaging.version import Version
import pytest
from websockets.sync.client import ClientConnection, unix_connect

from houmao.agents.realm_controller.backends.codex_app_server_tui import (
    CodexAppServerTuiSession,
)
from houmao.agents.realm_controller.backends.codex_unix_ws import codex_control_socket_path
from houmao.agents.realm_controller.backends.dispatch_control import HeadlessDispatchControl
from houmao.agents.realm_controller.backends.service_activity import ServiceTurnActivityV1
from houmao.agents.realm_controller.backends.service_runtime import (
    ServiceDescriptor,
    read_service_record,
    service_turn_dir,
)
from houmao.agents.realm_controller.errors import BackendExecutionError
from houmao.agents.realm_controller.models import RelaunchChatSessionSelection
from houmao.agents.realm_controller.run_modes import CODEX_LEGACY_TUI_TRACKING_ENV_VAR
from houmao.agents.realm_controller.runtime import (
    resume_runtime_session,
    resume_stopped_runtime_session,
    start_runtime_session,
)
from houmao.execution.tmux import tmux_command, tmux_server_scope
from houmao.execution.tmux_selection import ResolvedTmuxServer
from houmao.owned_paths import HOUMAO_GLOBAL_REGISTRY_DIR_ENV_VAR


pytestmark = pytest.mark.skipif(shutil.which("tmux") is None, reason="tmux is required")

_HUMAN_TURN_ID = "00000000-0000-4000-8009-000000000042"
_CODEX_VERSION_RE = re.compile(r"(\d+\.\d+\.\d+)")


_FAKE_CODEX_INTEGRATION_SCRIPT = r"""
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

args = sys.argv[1:]
if args == ["--version"]:
    sys.stdout.write("codex-cli 0.173.0\n")
    sys.stdout.flush()
    raise SystemExit(0)

from websockets.exceptions import ConnectionClosed
from websockets.sync.client import unix_connect
from websockets.sync.server import unix_serve

os.umask(0o077)
home = Path(os.environ["CODEX_HOME"]).resolve()
audit_root = Path(os.environ["FAKE_CODEX_AUDIT_ROOT"]).resolve()
audit_root.mkdir(parents=True, exist_ok=True)
control_dir = home / "app-server-control"
alias_path = control_dir / "app-server-control.sock"

def append_audit(name, entry):
    with (audit_root / name).open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(entry) + "\n")

if args[:1] == ["resume"] and "--remote" in args:
    # Simulate stock Codex TUI: connect to shared unix:// app-server and call thread/resume
    # WITHOUT re-specifying developerInstructions/approvalPolicy/sandbox/model so we prove
    # the server preserves ServiceOwner's bound thread settings across TUI attachment.
    thread_id = args[1]
    resolved = alias_path.resolve(strict=True)
    ws = unix_connect(str(resolved), uri="ws://localhost/rpc", origin=None, compression=None)
    ws.send(json.dumps({
        "id": 1,
        "method": "initialize",
        "params": {
            "clientInfo": {"name": "codex-tui-sim", "version": "0.173.0"},
            "capabilities": {"experimentalApi": True},
        },
    }))
    _ = json.loads(ws.recv(timeout=5))
    ws.send(json.dumps({"method": "initialized", "params": {}}))
    ws.send(json.dumps({
        "id": 2,
        "method": "thread/resume",
        "params": {"threadId": thread_id},
    }))
    resumed = json.loads(ws.recv(timeout=5))["result"]
    append_audit("tui_attach.jsonl", {
        "argv": args,
        "threadId": thread_id,
        "approvalPolicy": resumed["approvalPolicy"],
        "sandbox": resumed["sandbox"],
        "model": resumed["model"],
        "developerInstructions": resumed["developerInstructions"],
        "ownerAlreadySubscribed": resumed["ownerAlreadySubscribed"],
    })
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

assert args == ["app-server", "--listen", "unix://"], f"unexpected app-server args: {args}"
append_audit("server_spawns.jsonl", {"pid": os.getpid(), "argv": args, "codexHome": str(home)})
control_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
physical_base = os.environ.get("FAKE_CODEX_SOCK_BASE", "/tmp")
physical_dir = Path(tempfile.mkdtemp(prefix="it-", dir=physical_base))
physical_path = physical_dir / "s.sock"

descendant_file = os.environ.get("FAKE_CODEX_DESCENDANT_FILE")
if descendant_file:
    child = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(60)"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    Path(descendant_file).write_text(str(child.pid), encoding="utf-8")

lock = threading.Lock()
clients = {}
state = {
    "threads": {},
    "active_thread_id": None,
    "thread_status": "notLoaded",
    "turn_index": 0,
    "server_replies": {},
    "subscribers": 0,
}

def rollout_path_for(tid):
    return home / "sessions" / f"rollout-2026-12-04T00-00-00-{tid}.jsonl"

def ensure_rollout(tid, meta_extra=None):
    path = rollout_path_for(tid)
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        payload = {"id": tid, "cwd": os.getcwd(), "cli_version": "0.173.0"}
        if meta_extra:
            payload.update(meta_extra)
        path.write_text(
            json.dumps({"type": "session_meta", "payload": payload}) + "\n",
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
                append_audit("methods.jsonl", {
                    "pid": os.getpid(),
                    "method": method,
                    "paramsKeys": sorted(params) if isinstance(params, dict) else [],
                })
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
            elif method == "thread/start":
                tid = str(uuid.uuid4())
                approval = params.get("approvalPolicy") or "on-request"
                sandbox = params.get("sandbox") or "workspace-write"
                model = params.get("model") or "gpt-5.4"
                dev_instr = params.get("developerInstructions") or ""
                sandbox_type = {
                    "read-only": "readOnly",
                    "workspace-write": "workspaceWrite",
                    "danger-full-access": "dangerFullAccess",
                }[sandbox]
                ensure_rollout(tid)
                meta = {
                    "approvalPolicy": approval,
                    "sandbox": {"type": sandbox_type},
                    "model": model,
                    "modelProvider": params.get("modelProvider") or "openai",
                    "developerInstructions": dev_instr,
                }
                with lock:
                    state["threads"][tid] = meta
                    state["active_thread_id"] = tid
                    state["thread_status"] = "idle"
                    state["subscribers"] += 1
                send_ws(ws, {
                    "id": req_id,
                    "result": {
                        "thread": thread_obj(tid, "idle"),
                        "cwd": os.getcwd(),
                        **meta,
                    },
                })
            elif method == "thread/resume":
                tid = params["threadId"]
                with lock:
                    existing = state["threads"].get(tid)
                    owner_already_subscribed = (
                        state["subscribers"] >= 1 and state["active_thread_id"] == tid
                    )
                    if existing is None:
                        approval = params.get("approvalPolicy") or "on-request"
                        sandbox = params.get("sandbox") or "workspace-write"
                        sandbox_type = {
                            "read-only": "readOnly",
                            "workspace-write": "workspaceWrite",
                            "danger-full-access": "dangerFullAccess",
                        }[sandbox]
                        meta = {
                            "approvalPolicy": approval,
                            "sandbox": {"type": sandbox_type},
                            "model": params.get("model") or "gpt-5.4",
                            "modelProvider": params.get("modelProvider") or "openai",
                            "developerInstructions": params.get("developerInstructions") or "",
                        }
                        state["threads"][tid] = meta
                    else:
                        meta = dict(existing)
                        if "approvalPolicy" in params:
                            meta["approvalPolicy"] = params["approvalPolicy"]
                        if "sandbox" in params:
                            meta["sandbox"] = {
                                "type": {
                                    "read-only": "readOnly",
                                    "workspace-write": "workspaceWrite",
                                    "danger-full-access": "dangerFullAccess",
                                }[params["sandbox"]]
                            }
                        if "model" in params and params["model"]:
                            meta["model"] = params["model"]
                        if "developerInstructions" in params:
                            meta["developerInstructions"] = params["developerInstructions"]
                        state["threads"][tid] = meta
                    state["active_thread_id"] = tid
                    state["thread_status"] = "idle"
                    state["subscribers"] += 1
                send_ws(ws, {
                    "id": req_id,
                    "result": {
                        "thread": thread_obj(tid, "idle"),
                        "cwd": os.getcwd(),
                        "ownerAlreadySubscribed": owner_already_subscribed,
                        **meta,
                    },
                })
            elif method == "thread/read":
                tid = params["threadId"]
                with lock:
                    status = (
                        state["thread_status"]
                        if state["active_thread_id"] == tid
                        else "notLoaded"
                    )
                send_ws(ws, {"id": req_id, "result": {"thread": thread_obj(tid, status)}})
            elif method == "turn/start":
                tid = params["threadId"]
                [item] = params["input"]
                text = item["text"]
                client_id = params["clientUserMessageId"]
                append_audit("turn_starts.jsonl", {
                    "threadId": tid,
                    "clientUserMessageId": client_id,
                    "text": text,
                })
                ensure_rollout(tid)
                with lock:
                    state["turn_index"] += 1
                    turn_id = "00000000-0000-4000-8003-" + f"{state['turn_index']:012}"
                    state["thread_status"] = "active"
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
                        "item": {
                            "type": "userMessage",
                            "id": f"u-{turn_id}",
                            "clientId": client_id,
                        },
                    },
                })
                # Stream realistic tool + assistant delta notifications for activity projection.
                broadcast({
                    "method": "item/started",
                    "params": {
                        "threadId": tid,
                        "turnId": turn_id,
                        "item": {"type": "commandExecution", "id": f"cmd-{turn_id}"},
                    },
                })
                broadcast({
                    "method": "item/completed",
                    "params": {
                        "threadId": tid,
                        "turnId": turn_id,
                        "item": {"type": "commandExecution", "id": f"cmd-{turn_id}"},
                    },
                })
                broadcast({
                    "method": "item/agentMessage/delta",
                    "params": {
                        "threadId": tid,
                        "turnId": turn_id,
                        "itemId": f"a-{turn_id}",
                        "delta": f"reply:{text}",
                    },
                })
                assistant = {
                    "type": "agentMessage",
                    "id": f"a-{turn_id}",
                    "text": f"reply:{text}",
                }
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
            elif method == "sim/human_start_turn":
                with lock:
                    tid = state["active_thread_id"]
                    state["thread_status"] = "active"
                broadcast({
                    "method": "thread/status/changed",
                    "params": {"threadId": tid, "status": {"type": "active"}},
                })
                broadcast({
                    "method": "turn/started",
                    "params": {
                        "threadId": tid,
                        "turn": {"id": params["turnId"], "status": "inProgress"},
                    },
                })
                send_ws(ws, {"id": req_id, "result": {"ok": True}})
            elif method == "sim/human_complete_turn":
                with lock:
                    tid = state["active_thread_id"]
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
                    tid = state["active_thread_id"]
                broadcast({
                    "id": params["serverRequestId"],
                    "method": params["serverMethod"],
                    "params": {"threadId": tid, **params["serverParams"]},
                })
                send_ws(ws, {"id": req_id, "result": {"ok": True}})
            elif method == "sim/resolve_server_request":
                with lock:
                    tid = state["active_thread_id"]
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
def isolated_integration_env(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> Iterator[dict[str, Any]]:
    """Create an isolated tmux server socket and private runtime/registry roots."""

    # TMUX SAFETY: clear BOTH TMUX and TMUX_PANE and target ONLY our unique -S socket.
    monkeypatch.delenv("TMUX", raising=False)
    monkeypatch.delenv("TMUX_PANE", raising=False)
    monkeypatch.delenv(CODEX_LEGACY_TUI_TRACKING_ENV_VAR, raising=False)
    tmpdir = Path(tempfile.mkdtemp(prefix="hm-it-codex-tmux-", dir="/tmp"))
    socket_path = str(tmpdir / "tmux.sock")
    registry_root = (tmp_path / "registry").resolve()
    registry_root.mkdir(parents=True, mode=0o700, exist_ok=True)
    monkeypatch.setenv(HOUMAO_GLOBAL_REGISTRY_DIR_ENV_VAR, str(registry_root))
    monkeypatch.setenv("FAKE_CODEX_SOCK_BASE", str(tmpdir))
    try:
        yield {
            "tmpdir": tmpdir,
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


def _wait_until(predicate: Any, *, timeout: float = 5.0) -> None:
    """Poll predicate until truthy or fail after timeout."""

    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.03)
    assert predicate()


def _sim_rpc(socket_path: Path, method: str, params: dict[str, Any]) -> dict[str, Any]:
    """Invoke one simulator RPC on the fake app-server control socket."""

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


def _init_untrusted_git_workspace(workspace: Path) -> Path:
    """Create a fresh git repository workspace that is not pre-trusted in Codex config."""

    workspace.mkdir(mode=0o700, parents=True, exist_ok=True)
    if shutil.which("git") is not None:
        subprocess.run(
            ["git", "init", "-q", str(workspace)],
            check=True,
            capture_output=True,
        )
    (workspace / "README.md").write_text("# Integration Workspace\n", encoding="utf-8")
    return workspace.resolve()


def _build_codex_brain_fixture(
    tmp_path: Path,
    *,
    executable: Path,
    operator_prompt_mode: str = "unattended",
    tool_params: dict[str, Any] | None = None,
    env_records: dict[str, str] | None = None,
) -> dict[str, Path]:
    """Create brain manifest, role package, private CODEX_HOME, and untrusted git workspace."""

    agent_def_dir = (tmp_path / "agent-defs").resolve()
    role_prompt = agent_def_dir / "roles" / "integrator" / "system-prompt.md"
    role_prompt.parent.mkdir(parents=True, exist_ok=True)
    role_prompt.write_text("Integration role instructions for Codex TUI.\n", encoding="utf-8")

    workspace = _init_untrusted_git_workspace(tmp_path / "workspace")
    home = (tmp_path / "codex-home").resolve()
    home.mkdir(mode=0o700, parents=True, exist_ok=True)
    (home / "config.toml").write_text(
        'model = "gpt-5.4"\nmodel_provider = "openai"\n', encoding="utf-8"
    )
    (home / "auth.json").write_text(
        '{"OPENAI_API_KEY":"sk-synthetic-offline-test"}\n', encoding="utf-8"
    )

    env_file = tmp_path / "vars.env"
    env_file.write_text("INTEGRATION_PUBLIC=yes\n", encoding="utf-8")

    launch_contract: dict[str, Any] = {
        "adapter_defaults": {"args": []},
        "requested_overrides": {"preset": None, "direct": None},
        "construction_provenance": {
            "adapter_path": "/tmp/tool-adapter.yaml",
            "preset_path": None,
            "preset_overrides_present": False,
            "direct_overrides_present": False,
        },
    }
    if tool_params is not None:
        launch_contract["tool_params"] = {"effective": tool_params}
    if env_records is not None:
        launch_contract["env_records"] = dict(env_records)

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
            "home_id": "it-home",
            "home_path": str(home),
            "launch_helper": str(home / "launch.sh"),
            "launch_executable": str(executable),
            "launch_home_selector": {"env_var": "CODEX_HOME", "value": str(home)},
            "launch_contract": launch_contract,
        },
        "credentials": {
            "auth_path": str(tmp_path / "auth"),
            "projected_files": [],
            "env_contract": {"source_file": str(env_file), "allowlisted_env_vars": []},
        },
        "launch_policy": {"operator_prompt_mode": operator_prompt_mode},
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


def _write_fake_codex(tmp_path: Path) -> Path:
    """Install the dual-mode fake Codex executable (0.173.0) in ``tmp_path``."""

    executable = (tmp_path / "codex").resolve()
    executable.write_text(f"#!{sys.executable}\n{_FAKE_CODEX_INTEGRATION_SCRIPT}", encoding="utf-8")
    executable.chmod(0o700)
    return executable


def _detect_real_codex_0_170_plus() -> tuple[Path, Version] | None:
    """Locate an installed real Codex executable at or above 0.170.0 when available."""

    configured = os.environ.get("HOUMAO_TEST_CODEX_EXECUTABLE")
    candidate = configured or shutil.which("codex")
    if not candidate:
        return None
    path = Path(candidate).resolve()
    if not path.is_file():
        return None
    completed = subprocess.run(
        [str(path), "--version"],
        check=False,
        capture_output=True,
        text=True,
        timeout=10.0,
    )
    if completed.returncode != 0:
        return None
    match = _CODEX_VERSION_RE.search(completed.stdout or completed.stderr or "")
    if match is None:
        return None
    version = Version(match.group(1))
    if version < Version("0.170.0"):
        return None
    return path, version


def test_codex_app_server_tui_e2e_startup_trust_seeding_rpc_streaming_and_usage(
    tmp_path: Path, isolated_integration_env: dict[str, Any]
) -> None:
    """Verify trust seeding, clean app-server args, TUI thread preservation, RPC streaming, and stop."""

    audit_root = (tmp_path / "audit").resolve()
    descendant_file = (tmp_path / "descendant.pid").resolve()
    executable = _write_fake_codex(tmp_path)
    fixture = _build_codex_brain_fixture(
        tmp_path,
        executable=executable,
        operator_prompt_mode="unattended",
        env_records={
            "FAKE_CODEX_AUDIT_ROOT": str(audit_root),
            "FAKE_CODEX_DESCENDANT_FILE": str(descendant_file),
            "FAKE_CODEX_SOCK_BASE": str(isolated_integration_env["tmpdir"]),
        },
    )
    controller = start_runtime_session(
        agent_def_dir=fixture["agent_def_dir"],
        brain_manifest_path=fixture["brain_manifest_path"],
        role_name="integrator",
        runtime_root=isolated_integration_env["runtime_root"],
        mode="tui",
        working_directory=fixture["workspace"],
        agent_name="codex-it-streaming",
        gateway_auto_attach=False,
        resolved_tmux_server=isolated_integration_env["resolved_tmux_server"],
    )
    try:
        assert controller.launch_plan.backend == "codex_app_server_tui"
        assert controller.launch_plan.args == ["app-server", "--listen", "unix://"]
        assert isinstance(controller.backend_session, CodexAppServerTuiSession)
        session = controller.backend_session
        state = session.state

        # 1. Verify private CODEX_HOME/config.toml pre-seeded workspace trust + notice suppression.
        config = tomllib.loads((fixture["home"] / "config.toml").read_text(encoding="utf-8"))
        assert config["projects"][str(fixture["workspace"])]["trust_level"] == "trusted"
        assert config["notice"]["hide_full_access_warning"] is True

        # 2. Verify app-server spawned cleanly without legacy TUI CLI flags.
        spawn_records = [
            json.loads(line)
            for line in (audit_root / "server_spawns.jsonl")
            .read_text(encoding="utf-8")
            .splitlines()
        ]
        assert spawn_records[0]["argv"] == ["app-server", "--listen", "unix://"]

        # 3. Verify TUI attached AFTER ServiceOwner subscribed and preserved bound thread policy.
        tui_attach_log = audit_root / "tui_attach.jsonl"
        _wait_until(tui_attach_log.is_file)
        attach = json.loads(tui_attach_log.read_text(encoding="utf-8").splitlines()[0])
        assert attach["ownerAlreadySubscribed"] is True
        assert attach["argv"] == ["resume", state.native_session_id, "--remote", "unix://"]
        assert attach["approvalPolicy"] == "never"
        assert attach["sandbox"] == {"type": "dangerFullAccess"}
        assert attach["model"] == "gpt-5.4"
        assert "Integration role instructions for Codex TUI." in attach["developerInstructions"]

        # 4. Submit live RPC prompt, capture streamed ServiceTurnActivityV1 phases + usage artifact.
        observed_phases: list[str] = []
        bare_control = HeadlessDispatchControl.from_callbacks(
            allowed=lambda: controller.require_managed_control_owner().gateway_mode == "bare",
            confirmed=lambda: None,
            deadline=time.monotonic() + 30.0,
            manifest_path=controller.manifest_path,
            generation_id=controller.registry_generation_id,
        )
        session.configure_request_dispatch(bare_control)
        try:
            events = session.send_prompt(
                "verify-streaming",
                turn_artifact_dir_name="it-turn-1",
                on_progress=lambda activity: (
                    observed_phases.append(activity.phase)
                    if isinstance(activity, ServiceTurnActivityV1)
                    else None
                ),
            )
        finally:
            session.configure_request_dispatch(None)

        assert any(
            ev.kind == "assistant" and ev.message == "reply:verify-streaming" for ev in events
        )
        assert events[-1].kind == "done" and events[-1].payload["outcome"] == "completed"
        assert "tool_running" in observed_phases
        assert "responding" in observed_phases

        turn_starts = [
            json.loads(line)
            for line in (audit_root / "turn_starts.jsonl").read_text(encoding="utf-8").splitlines()
        ]
        assert len(turn_starts) == 1
        assert turn_starts[0]["threadId"] == state.native_session_id
        assert turn_starts[0]["clientUserMessageId"]

        turn_dir = service_turn_dir(controller.manifest_path, "it-turn-1")
        native_turn = json.loads((turn_dir / "codex-native-turn.json").read_text(encoding="utf-8"))
        assert native_turn["native_session_id"] == state.native_session_id
        assert native_turn["terminal"] == "completed"
        assert native_turn["native_client_message_id"] == turn_starts[0]["clientUserMessageId"]

        # 5. Dual stop reaps ServiceOwner, app-server, adopted descendant, and tmux session.
        incarnation_root = controller.manifest_path.parent / "service" / state.service_incarnation
        descriptor = ServiceDescriptor.model_validate_json(
            read_service_record(incarnation_root / "descriptor.json")
        )
        _wait_until(descendant_file.is_file)
        descendant_pid = int(descendant_file.read_text(encoding="utf-8").strip())
        assert Path(f"/proc/{descendant_pid}").exists()

        stopped = controller.stop()
        assert stopped.status == "ok", stopped.detail
        assert not Path(f"/proc/{descriptor.owner_pid}").exists()
        assert not Path(f"/proc/{descriptor.native_pid}").exists()
        assert not Path(f"/proc/{descendant_pid}").exists()
        assert not descriptor.socket_path.exists()
        assert session.terminal_attachment() == "detached"
    finally:
        controller.stop()


def test_codex_app_server_tui_e2e_human_coexistence_as_is_approvals_and_detached_pane(
    tmp_path: Path, isolated_integration_env: dict[str, Any]
) -> None:
    """Verify external human turn busy refusal, as_is approval pending/resolved, and detached TUI."""

    audit_root = (tmp_path / "audit").resolve()
    executable = _write_fake_codex(tmp_path)
    fixture = _build_codex_brain_fixture(
        tmp_path,
        executable=executable,
        operator_prompt_mode="as_is",
        tool_params={"approval_policy": "on-request", "sandbox_mode": "workspace-write"},
        env_records={
            "FAKE_CODEX_AUDIT_ROOT": str(audit_root),
            "FAKE_CODEX_SOCK_BASE": str(isolated_integration_env["tmpdir"]),
        },
    )
    controller = start_runtime_session(
        agent_def_dir=fixture["agent_def_dir"],
        brain_manifest_path=fixture["brain_manifest_path"],
        role_name="integrator",
        runtime_root=isolated_integration_env["runtime_root"],
        mode="tui",
        working_directory=fixture["workspace"],
        agent_name="codex-it-coexist",
        gateway_auto_attach=False,
        resolved_tmux_server=isolated_integration_env["resolved_tmux_server"],
    )
    try:
        assert isinstance(controller.backend_session, CodexAppServerTuiSession)
        session = controller.backend_session
        control_sock = codex_control_socket_path(fixture["home"])

        # 1. Human starts an external turn in tmux -> can_accept_prompt_now=False, managed prompt refuses.
        _sim_rpc(control_sock, "sim/human_start_turn", {"turnId": _HUMAN_TURN_ID})
        _wait_until(lambda: controller.observe_managed_tui().active_turn_id == _HUMAN_TURN_ID)
        busy = controller.observe_managed_tui()
        assert busy.source == "tui_native"
        assert busy.connection_ready is True
        assert busy.can_accept_prompt_now is False
        assert busy.terminal_attachment == "attached"

        bare_control = HeadlessDispatchControl.from_callbacks(
            allowed=lambda: controller.require_managed_control_owner().gateway_mode == "bare",
            confirmed=lambda: None,
            deadline=time.monotonic() + 30.0,
            manifest_path=controller.manifest_path,
            generation_id=controller.registry_generation_id,
        )
        session.configure_request_dispatch(bare_control)
        try:
            with pytest.raises(BackendExecutionError, match="cannot admit another operation"):
                controller.send_prompt("blocked-by-human", turn_artifact_dir_name="it-blocked")
        finally:
            session.configure_request_dispatch(None)
        assert not (audit_root / "turn_starts.jsonl").exists()

        # 2. as_is approval request stays pending (no auto-reply) and clears on serverRequest/resolved.
        _sim_rpc(
            control_sock,
            "sim/broadcast_server_request",
            {
                "serverRequestId": 707,
                "serverMethod": "item/commandExecution/requestApproval",
                "serverParams": {"turnId": _HUMAN_TURN_ID, "itemId": "cmd-approval-1"},
            },
        )
        _wait_until(lambda: controller.observe_managed_tui().approval_pending is True)
        pending = controller.observe_managed_tui()
        assert pending.approval_pending is True
        assert pending.activity_phase == "awaiting_permission"
        assert pending.can_accept_prompt_now is False
        assert "707" not in _sim_rpc(control_sock, "sim/get_replies", {})["replies"]

        _sim_rpc(control_sock, "sim/resolve_server_request", {"serverRequestId": 707})
        _wait_until(lambda: controller.observe_managed_tui().approval_pending is False)
        assert controller.observe_managed_tui().activity_phase is None

        _sim_rpc(control_sock, "sim/human_complete_turn", {"turnId": _HUMAN_TURN_ID})
        _wait_until(lambda: controller.observe_managed_tui().can_accept_prompt_now is True)

        # 3. Exiting the tmux TUI pane reports terminal_attachment="detached" while owner stays ready.
        assert session.state.pane_pid is not None
        os.kill(session.state.pane_pid, 15)
        _wait_until(lambda: controller.observe_managed_tui().terminal_attachment == "detached")
        detached = controller.observe_managed_tui()
        assert detached.connection_ready is True
        assert detached.can_accept_prompt_now is True

        # Managed RPC prompt still succeeds while tmux pane is detached.
        session.configure_request_dispatch(bare_control)
        try:
            events = controller.send_prompt("after-detach", turn_artifact_dir_name="it-detached")
        finally:
            session.configure_request_dispatch(None)
        assert any(ev.kind == "assistant" and ev.message == "reply:after-detach" for ev in events)
    finally:
        controller.stop()


def test_codex_app_server_tui_e2e_exact_continue_corrupt_rollout_refusal_and_dual_stop(
    tmp_path: Path, isolated_integration_env: dict[str, Any]
) -> None:
    """Verify exact continue relaunch, corrupt rollout refusal without new thread, and fresh relaunch."""

    audit_root = (tmp_path / "audit").resolve()
    executable = _write_fake_codex(tmp_path)
    fixture = _build_codex_brain_fixture(
        tmp_path,
        executable=executable,
        operator_prompt_mode="unattended",
        env_records={
            "FAKE_CODEX_AUDIT_ROOT": str(audit_root),
            "FAKE_CODEX_SOCK_BASE": str(isolated_integration_env["tmpdir"]),
        },
    )
    controller = start_runtime_session(
        agent_def_dir=fixture["agent_def_dir"],
        brain_manifest_path=fixture["brain_manifest_path"],
        role_name="integrator",
        runtime_root=isolated_integration_env["runtime_root"],
        mode="tui",
        working_directory=fixture["workspace"],
        agent_name="codex-it-relaunch",
        gateway_auto_attach=False,
        resolved_tmux_server=isolated_integration_env["resolved_tmux_server"],
    )
    revived = None
    try:
        assert isinstance(controller.backend_session, CodexAppServerTuiSession)
        original_thread = controller.backend_session.native_session_id
        original_incarnation = controller.backend_session.state.service_incarnation
        assert controller.stop().status == "ok"

        # 1. Exact continuation resumes the exact saved thread on a fresh owner and tmux pane.
        revived = resume_stopped_runtime_session(
            agent_def_dir=fixture["agent_def_dir"],
            session_manifest_path=controller.manifest_path,
        )
        continued = revived.revive_stopped_session(
            chat_session=RelaunchChatSessionSelection(mode="exact", session_id=original_thread)
        )
        assert continued.status == "ok", continued.detail
        assert isinstance(revived.backend_session, CodexAppServerTuiSession)
        assert revived.backend_session.native_session_id == original_thread
        assert revived.backend_session.state.service_incarnation != original_incarnation
        assert revived.observe_managed_tui().terminal_attachment == "attached"

        methods = [
            json.loads(line)["method"]
            for line in (audit_root / "methods.jsonl").read_text(encoding="utf-8").splitlines()
        ]
        assert methods.count("thread/start") == 1
        assert methods.count("thread/resume") >= 1

        # 2. Corrupt rollout workspace metadata -> exact continue refuses without creating new thread.
        assert revived.stop().status == "ok"
        rollout = next((fixture["home"] / "sessions").glob(f"rollout-*-{original_thread}.jsonl"))
        row = json.loads(rollout.read_text(encoding="utf-8"))
        row["payload"]["cwd"] = str(fixture["home"])
        rollout.write_text(json.dumps(row) + "\n", encoding="utf-8")

        corrupt_revive = resume_stopped_runtime_session(
            agent_def_dir=fixture["agent_def_dir"],
            session_manifest_path=controller.manifest_path,
        )
        failed_exact = corrupt_revive.revive_stopped_session(
            chat_session=RelaunchChatSessionSelection(mode="exact", session_id=original_thread)
        )
        assert failed_exact.status == "error"
        methods_after = [
            json.loads(line)["method"]
            for line in (audit_root / "methods.jsonl").read_text(encoding="utf-8").splitlines()
        ]
        assert methods_after.count("thread/start") == 1

        # 3. Fresh relaunch starts a brand new thread cleanly.
        fresh_revive = resume_stopped_runtime_session(
            agent_def_dir=fixture["agent_def_dir"],
            session_manifest_path=controller.manifest_path,
        )
        fresh = fresh_revive.revive_stopped_session(
            chat_session=RelaunchChatSessionSelection(mode="new")
        )
        assert fresh.status == "ok", fresh.detail
        revived = fresh_revive
        assert isinstance(revived.backend_session, CodexAppServerTuiSession)
        assert revived.backend_session.native_session_id != original_thread
        assert revived.observe_managed_tui().terminal_attachment == "attached"
    finally:
        if revived is not None:
            revived.stop()
        else:
            controller.stop()


def test_codex_app_server_tui_real_codex_cli_smoke(
    tmp_path: Path, isolated_integration_env: dict[str, Any]
) -> None:
    """Fixture-gated smoke test against an installed real codex-cli >=0.170.0 binary."""

    detected = _detect_real_codex_0_170_plus()
    if detected is None:
        pytest.skip("Installed real codex-cli >=0.170.0 is unavailable")
    codex_path, codex_version = detected
    fixture = _build_codex_brain_fixture(
        tmp_path,
        executable=codex_path,
        operator_prompt_mode="unattended",
    )
    controller = start_runtime_session(
        agent_def_dir=fixture["agent_def_dir"],
        brain_manifest_path=fixture["brain_manifest_path"],
        role_name="integrator",
        runtime_root=isolated_integration_env["runtime_root"],
        mode="tui",
        working_directory=fixture["workspace"],
        agent_name="codex-it-real-smoke",
        gateway_auto_attach=False,
        resolved_tmux_server=isolated_integration_env["resolved_tmux_server"],
    )
    revived = None
    try:
        assert controller.launch_plan.backend == "codex_app_server_tui"
        assert controller.launch_plan.launch_policy_provenance is not None
        assert Version(controller.launch_plan.launch_policy_provenance.detected_tool_version) == (
            codex_version
        )
        assert isinstance(controller.backend_session, CodexAppServerTuiSession)
        session = controller.backend_session
        state = session.state

        # Verify workspace trust & notice suppression were pre-seeded in private CODEX_HOME.
        config = tomllib.loads((fixture["home"] / "config.toml").read_text(encoding="utf-8"))
        assert config["projects"][str(fixture["workspace"])]["trust_level"] == "trusted"
        assert config["notice"]["hide_full_access_warning"] is True

        # Verify detached ServiceOwner + real stock Codex TUI are both live and attached.
        obs = controller.observe_managed_tui()
        assert obs.source == "tui_native"
        assert obs.connection_ready is True
        assert obs.can_accept_prompt_now is True
        assert obs.terminal_attachment == "attached"
        assert obs.native_session_id == state.native_session_id

        # Give the real Codex TUI a brief render slice and confirm zero trust/warning modals.
        time.sleep(0.6)
        with tmux_server_scope(isolated_integration_env["socket_path"], allow_start=False):
            captured = tmux_command(["capture-pane", "-p", "-t", state.tmux_pane_id]).stdout
        lowered = captured.lower()
        assert "do you trust the contents of this directory" not in lowered
        assert "full access" not in lowered or "approve" not in lowered
        assert session.terminal_attachment() == "attached"

        # Read-only hydration observes the live real owner cleanly.
        hydrated = resume_runtime_session(
            session_manifest_path=controller.manifest_path,
            read_only=True,
        )
        hydrated_obs = hydrated.observe_managed_tui()
        assert hydrated_obs.connection_ready is True
        assert hydrated_obs.terminal_attachment == "attached"
        assert hydrated_obs.native_session_id == state.native_session_id

        # Explicit stop cleanly terminates real ServiceOwner, real codex app-server, and tmux.
        incarnation_root = controller.manifest_path.parent / "service" / state.service_incarnation
        descriptor = ServiceDescriptor.model_validate_json(
            read_service_record(incarnation_root / "descriptor.json")
        )
        stopped = controller.stop()
        assert stopped.status == "ok", stopped.detail
        assert not Path(f"/proc/{descriptor.owner_pid}").exists()
        assert not Path(f"/proc/{descriptor.native_pid}").exists()
        assert session.terminal_attachment() == "detached"

        # Fresh stopped-session revival starts a new real Codex app-server + real tmux TUI pane.
        # (A zero-turn offline Codex thread does not materialize a rollout file on disk yet.)
        revived = resume_stopped_runtime_session(
            agent_def_dir=fixture["agent_def_dir"],
            session_manifest_path=controller.manifest_path,
        )
        fresh = revived.revive_stopped_session(
            chat_session=RelaunchChatSessionSelection(mode="new")
        )
        assert fresh.status == "ok", fresh.detail
        assert isinstance(revived.backend_session, CodexAppServerTuiSession)
        assert revived.backend_session.native_session_id != state.native_session_id
        revived_obs = revived.observe_managed_tui()
        assert revived_obs.connection_ready is True
        assert revived_obs.terminal_attachment == "attached"
    finally:
        if revived is not None:
            revived.stop()
        else:
            controller.stop()
