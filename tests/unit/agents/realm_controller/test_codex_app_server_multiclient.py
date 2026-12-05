"""Exercise multi-client CodexAppServerProvider over Unix-socket WebSocket."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
from typing import Any

import pytest
from websockets.sync.client import ClientConnection, unix_connect
from websockets.sync.server import ServerConnection, unix_serve

from houmao.agents.realm_controller.backends.codex_app_server import (
    CodexAppServerProvider,
    create_codex_service_provider,
)
from houmao.agents.realm_controller.backends.codex_unix_ws import (
    CodexUnixWebSocketConnection,
    codex_control_socket_path,
)
from houmao.agents.realm_controller.backends.jsonrpc_transport import JsonRpcTransport
from houmao.agents.realm_controller.backends.service_runtime import (
    ServiceOperationContext,
    ServiceOwnerConfig,
)
from houmao.agents.realm_controller.errors import BackendExecutionError
from houmao.agents.realm_controller.managed_control import ServiceTurnActivityV1


_THREAD = "00000000-0000-4000-8000-000000000010"
_HUMAN_TURN_1 = "00000000-0000-4000-8002-000000000001"
_HUMAN_TURN_2 = "00000000-0000-4000-8002-000000000002"
_FOREIGN_NOISE_TURN = "00000000-0000-4000-8002-000000000099"

_MULTICLIENT_PEER = r"""
import json
import os
from pathlib import Path
import signal
import sys
import tempfile
import threading
import time

from websockets.exceptions import ConnectionClosed
from websockets.sync.server import unix_serve

os.umask(0o077)
home = Path(os.environ["CODEX_HOME"]).resolve()
root = Path(os.environ["HOUMAO_PEER_ROOT"]).resolve()
thread_id = "00000000-0000-4000-8000-000000000010"
rollout = home / "sessions" / ("rollout-2026-12-04T00-00-00-" + thread_id + ".jsonl")

control_dir = home / "app-server-control"
control_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
alias_path = control_dir / "app-server-control.sock"
physical_dir = Path(tempfile.mkdtemp(prefix="codex-mc-test-", dir="/tmp"))
physical_path = physical_dir / "s.sock"

lock = threading.Lock()
clients = {}
state = {
    "bound": False,
    "thread_status": "notLoaded",
    "turn_index": 0,
    "steer_race": None,
    "held_turns": {},
    "server_replies": {},
    "thread_start_params": [],
}

def log_method(method):
    with (root / "methods.jsonl").open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(method) + "\n")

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

def thread_obj(status):
    return {
        "id": thread_id,
        "status": {"type": status},
        "path": str(rollout),
        "cwd": os.getcwd(),
        "ephemeral": False,
    }

def ensure_rollout():
    rollout.parent.mkdir(parents=True, exist_ok=True)
    if not rollout.exists():
        rollout.write_text(
            json.dumps({
                "type": "session_meta",
                "payload": {"id": thread_id, "cwd": os.getcwd(), "cli_version": "0.173.0"},
            }) + "\n",
            encoding="utf-8",
        )

def handle(ws):
    with lock:
        clients[ws] = threading.Lock()
    try:
        for raw in ws:
            if not isinstance(raw, str):
                continue
            frame = json.loads(raw)
            assert "jsonrpc" not in frame
            if "method" not in frame:
                with lock:
                    state["server_replies"][str(frame["id"])] = frame
                continue
            method = frame["method"]
            params = frame.get("params", {})
            req_id = frame.get("id")
            if not method.startswith("sim/"):
                log_method(method)

            if method == "initialize":
                assert sys.argv[1:] == ["app-server", "--listen", "unix://"]
                version = os.environ.get("HOUMAO_PEER_VERSION", "0.173.0")
                send_ws(ws, {
                    "id": req_id,
                    "result": {
                        "userAgent": f"houmao/{version}",
                        "codexHome": os.environ.get("HOUMAO_PEER_HOME", str(home)),
                        "platformFamily": "unix",
                        "platformOs": "linux",
                    },
                })
            elif method == "initialized":
                pass
            elif method in ("thread/start", "thread/resume"):
                with lock:
                    state["thread_start_params"].append({"method": method, "params": params})
                    state["bound"] = True
                    state["thread_status"] = "idle"
                approval = params.get("approvalPolicy") or "on-request"
                sandbox = params.get("sandbox") or "workspace-write"
                sandbox_type = {
                    "read-only": "readOnly",
                    "workspace-write": "workspaceWrite",
                    "danger-full-access": "dangerFullAccess",
                }[sandbox]
                send_ws(ws, {
                    "id": req_id,
                    "result": {
                        "thread": thread_obj("idle"),
                        "cwd": os.getcwd(),
                        "model": "local-qwen",
                        "approvalPolicy": approval,
                        "sandbox": {"type": sandbox_type},
                    },
                })
            elif method == "thread/read":
                with lock:
                    status = state["thread_status"]
                send_ws(ws, {"id": req_id, "result": {"thread": thread_obj(status)}})
            elif method == "turn/start":
                ensure_rollout()
                [item] = params["input"]
                text = item["text"]
                client_id = params["clientUserMessageId"]
                with lock:
                    race = state["steer_race"]
                    state["steer_race"] = None
                if race is not None:
                    raced_id = race["turn_id"]
                    if race.get("emit_foreign_start"):
                        broadcast({
                            "method": "thread/status/changed",
                            "params": {"threadId": thread_id, "status": {"type": "active"}},
                        })
                        broadcast({
                            "method": "turn/started",
                            "params": {
                                "threadId": thread_id,
                                "turn": {"id": raced_id, "status": "inProgress"},
                            },
                        })
                        broadcast({
                            "method": "item/completed",
                            "params": {
                                "threadId": thread_id,
                                "turnId": raced_id,
                                "item": {
                                    "type": "userMessage",
                                    "id": "human-msg",
                                    "clientId": "tui-human-client",
                                },
                            },
                        })
                        time.sleep(0.05)
                    send_ws(ws, {
                        "id": req_id,
                        "result": {"turn": {"id": raced_id, "status": "inProgress"}},
                    })
                    continue

                with lock:
                    state["turn_index"] += 1
                    turn_id = "00000000-0000-4000-8001-" + f"{state['turn_index']:012}"
                    state["thread_status"] = "active"
                    release_event = threading.Event() if text.startswith("hold:") else None
                    if release_event is not None:
                        state["held_turns"][turn_id] = release_event
                admitted = {"turn": {"id": turn_id, "status": "inProgress"}}
                send_ws(ws, {"id": req_id, "result": admitted})
                broadcast({
                    "method": "thread/status/changed",
                    "params": {"threadId": thread_id, "status": {"type": "active"}},
                })
                broadcast({
                    "method": "turn/started",
                    "params": {"threadId": thread_id, "turn": admitted["turn"]},
                })
                broadcast({
                    "method": "item/completed",
                    "params": {
                        "threadId": thread_id,
                        "turnId": turn_id,
                        "item": {"type": "userMessage", "id": f"u-{turn_id}", "clientId": client_id},
                    },
                })
                if release_event is not None:
                    def finish_later(tid=turn_id, ev=release_event):
                        ev.wait(timeout=10)
                        assistant = {
                            "type": "agentMessage",
                            "id": f"a-{tid}",
                            "text": f"managed:{text}",
                        }
                        broadcast({
                            "method": "item/completed",
                            "params": {"threadId": thread_id, "turnId": tid, "item": assistant},
                        })
                        broadcast({
                            "method": "turn/completed",
                            "params": {
                                "threadId": thread_id,
                                "turn": {"id": tid, "status": "completed", "items": [assistant]},
                            },
                        })
                        broadcast({
                            "method": "thread/status/changed",
                            "params": {"threadId": thread_id, "status": {"type": "idle"}},
                        })
                        with lock:
                            state["thread_status"] = "idle"
                    threading.Thread(target=finish_later, daemon=True).start()
                else:
                    assistant = {"type": "agentMessage", "id": f"a-{turn_id}", "text": f"managed:{text}"}
                    broadcast({
                        "method": "item/completed",
                        "params": {"threadId": thread_id, "turnId": turn_id, "item": assistant},
                    })
                    broadcast({
                        "method": "turn/completed",
                        "params": {
                            "threadId": thread_id,
                            "turn": {"id": turn_id, "status": "completed", "items": [assistant]},
                        },
                    })
                    broadcast({
                        "method": "thread/status/changed",
                        "params": {"threadId": thread_id, "status": {"type": "idle"}},
                    })
                    with lock:
                        state["thread_status"] = "idle"
            elif method == "sim/human_start_turn":
                human_turn = params["turnId"]
                with lock:
                    state["thread_status"] = "active"
                broadcast({
                    "method": "thread/status/changed",
                    "params": {"threadId": thread_id, "status": {"type": "active"}},
                })
                broadcast({
                    "method": "turn/started",
                    "params": {
                        "threadId": thread_id,
                        "turn": {"id": human_turn, "status": "inProgress"},
                    },
                })
                broadcast({
                    "method": "item/agentMessage/delta",
                    "params": {
                        "threadId": thread_id,
                        "turnId": human_turn,
                        "itemId": "human-a1",
                        "delta": "HUMAN STREAM",
                    },
                })
                send_ws(ws, {"id": req_id, "result": {"ok": True}})
            elif method == "sim/human_complete_turn":
                human_turn = params["turnId"]
                broadcast({
                    "method": "turn/completed",
                    "params": {
                        "threadId": thread_id,
                        "turn": {"id": human_turn, "status": "completed", "items": []},
                    },
                })
                broadcast({
                    "method": "thread/status/changed",
                    "params": {"threadId": thread_id, "status": {"type": "idle"}},
                })
                with lock:
                    state["thread_status"] = "idle"
                send_ws(ws, {"id": req_id, "result": {"ok": True}})
            elif method == "sim/broadcast_notification":
                broadcast({"method": params["notifyMethod"], "params": params["notifyParams"]})
                send_ws(ws, {"id": req_id, "result": {"ok": True}})
            elif method == "sim/broadcast_server_request":
                broadcast({
                    "id": params["serverRequestId"],
                    "method": params["serverMethod"],
                    "params": params["serverParams"],
                })
                send_ws(ws, {"id": req_id, "result": {"ok": True}})
            elif method == "sim/resolve_server_request":
                broadcast({
                    "method": "serverRequest/resolved",
                    "params": {"threadId": thread_id, "requestId": params["serverRequestId"]},
                })
                send_ws(ws, {"id": req_id, "result": {"ok": True}})
            elif method == "sim/finish_held_turn":
                with lock:
                    ev = state["held_turns"].pop(params["turnId"], None)
                if ev is not None:
                    ev.set()
                send_ws(ws, {"id": req_id, "result": {"ok": ev is not None}})
            elif method == "sim/arm_steer_race":
                with lock:
                    state["steer_race"] = {
                        "turn_id": params["turnId"],
                        "emit_foreign_start": params.get("emitForeignStart", False),
                    }
                send_ws(ws, {"id": req_id, "result": {"ok": True}})
            elif method == "sim/get_state":
                with lock:
                    snapshot = {
                        "server_replies": dict(state["server_replies"]),
                        "thread_start_params": list(state["thread_start_params"]),
                    }
                send_ws(ws, {"id": req_id, "result": snapshot})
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


class _SimTuiClient:
    """Simulated second WebSocket client representing the attached stock Codex TUI."""

    def __init__(self, socket_path: Path) -> None:
        """Connect to the same owned app-server control socket."""

        self.m_ws: ClientConnection = unix_connect(
            str(socket_path.resolve(strict=True)),
            uri="ws://localhost/rpc",
            origin=None,
            compression=None,
            open_timeout=5.0,
            close_timeout=1.0,
        )
        self.m_next_id: int = 1

    def call(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        """Issue one simulator control RPC and wait for its correlated reply."""

        req_id = self.m_next_id
        self.m_next_id += 1
        self.m_ws.send(json.dumps({"id": req_id, "method": method, "params": params}), text=True)
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            raw = self.m_ws.recv(timeout=max(0.1, deadline - time.monotonic()))
            assert isinstance(raw, str)
            frame = json.loads(raw)
            if frame.get("id") == req_id and "result" in frame:
                result: dict[str, Any] = frame["result"]
                return result
        raise TimeoutError(f"Simulator call {method!r} timed out")

    def close(self) -> None:
        """Close the simulated second client cleanly."""

        self.m_ws.close()


def _make_tui_config(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    operator_prompt_mode: str = "unattended",
    permissions: dict[str, str] | None = None,
    detected_version: str = "0.173.0",
    extra_env: dict[str, str] | None = None,
) -> ServiceOwnerConfig:
    """Create a ``codex_app_server_tui`` config backed by the multi-client Unix WS peer."""

    tmp_path.mkdir(parents=True, exist_ok=True)
    executable = tmp_path / "codex"
    executable.write_text(f"#!{sys.executable}\n{_MULTICLIENT_PEER}", encoding="utf-8")
    executable.chmod(0o700)
    home, workspace, owner = (tmp_path / name for name in ("home", "workspace", "owner"))
    for directory in (home, workspace, owner):
        directory.mkdir(mode=0o700, exist_ok=True)
    monkeypatch.setattr(CodexAppServerProvider, "_begin_usage", lambda *_: None)
    metadata_entry: dict[str, Any] = {
        "detected_version": detected_version,
        "operator_prompt_mode": operator_prompt_mode,
        "thread_config": {"model": "local-qwen"},
    }
    if permissions is not None:
        metadata_entry["permissions"] = permissions
    return ServiceOwnerConfig(
        backend="codex_app_server_tui",
        executable=str(executable),
        arguments=["app-server", "--listen", "unix://"],
        working_directory=workspace,
        home_path=home,
        environment={
            "CODEX_HOME": str(home),
            "HOUMAO_PEER_ROOT": str(owner),
            **(extra_env or {}),
        },
        metadata={"codex_app_server": metadata_entry},
        role_prompt="Private managed role",
        root=owner,
        manifest_path=tmp_path / "manifest.json",
        agent_id="managed-tui-agent",
        runtime_session_id="runtime-session",
        generation_id="generation",
        service_incarnation="incarnation",
    )


def _make_operation(
    config: ServiceOwnerConfig,
    name: str,
    *,
    inactivity_timeout_seconds: float | None = None,
) -> tuple[
    ServiceOperationContext,
    list[str | None],
    threading.Event,
    list[ServiceTurnActivityV1],
]:
    """Create a turn operation context recording handoffs and live activity snapshots."""

    directory = config.root / name
    directory.mkdir()
    callbacks: list[str | None] = []
    handed_off = threading.Event()
    activities: list[ServiceTurnActivityV1] = []

    def handoff(turn_id: str | None) -> None:
        """Record confirmed native turn handoff."""

        callbacks.append(turn_id)
        handed_off.set()

    operation = ServiceOperationContext(
        request_id=name,
        turn_dir=directory,
        authorize_native_write=lambda: callbacks.append("authorized"),
        record_handoff=handoff,
        publish_event=lambda _: None,
        report_activity=activities.append,
        inactivity_timeout_seconds=inactivity_timeout_seconds,
    )
    return operation, callbacks, handed_off, activities


def _wait_until(predicate: Any, *, timeout: float = 3.0) -> None:
    """Poll a state predicate with bounded timeout."""

    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.02)
    assert predicate()


@pytest.mark.parametrize("detected_version", ["0.168.0", "0.169.0", "0.170.0rc1"])
def test_tui_provider_rejects_below_0_170_0_before_opening_transport(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, detected_version: str
) -> None:
    """Multi-client codex_app_server_tui enforces the >=0.170.0 floor pre-spawn."""

    config = _make_tui_config(tmp_path, monkeypatch, detected_version=detected_version)
    with pytest.raises(BackendExecutionError, match="invalid executable version"):
        create_codex_service_provider(config)
    assert not (config.root / "methods.jsonl").exists()


def test_tui_provider_rejects_preexisting_foreign_listener(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A pre-existing foreign listener in CODEX_HOME blocks codex_app_server_tui startup."""

    config = _make_tui_config(tmp_path, monkeypatch)
    control_dir = config.home_path / "app-server-control"
    control_dir.mkdir(parents=True, mode=0o700)
    alias_path = control_dir / "app-server-control.sock"
    with tempfile.TemporaryDirectory(prefix="codex-tui-foreign-", dir="/tmp") as foreign_dir:
        foreign_sock = Path(foreign_dir) / "foreign.sock"

        def noop(ws: ServerConnection) -> None:
            """Close immediately for pre-existing listener test."""

            ws.close()

        server = unix_serve(noop, str(foreign_sock))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        os.symlink(foreign_sock, alias_path)
        try:
            with pytest.raises(BackendExecutionError, match="already active"):
                create_codex_service_provider(config)
        finally:
            server.shutdown()
            thread.join(timeout=2.0)


def test_tui_provider_accepts_injectable_transport_factory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """CodexAppServerProvider accepts an injectable JsonRpcTransportFactory."""

    config = _make_tui_config(tmp_path, monkeypatch)
    invoked: list[tuple[str, ...]] = []

    def custom_factory(command: Any, **kwargs: Any) -> JsonRpcTransport:
        """Delegate to CodexUnixWebSocketConnection while recording invocation."""

        invoked.append(tuple(command))
        return CodexUnixWebSocketConnection.from_command(command, **kwargs)

    provider = create_codex_service_provider(
        config, multi_client=True, transport_factory=custom_factory
    )
    try:
        assert invoked == [(config.executable, "app-server", "--listen", "unix://")]
        assert provider.multi_client is True
        assert provider.connection_ready is True
        obs = provider.observe()
        assert obs.source == "tui_native"
        assert obs.can_accept_prompt_now is True
        assert obs.approval_pending is False
    finally:
        provider.close()


def test_external_human_turn_fences_managed_prompts_and_ignores_foreign_notifications(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """External TUI turns mark busy, block turn/start, and never pollute managed turns."""

    config = _make_tui_config(tmp_path, monkeypatch, operator_prompt_mode="unattended")
    provider = create_codex_service_provider(config)
    tui = _SimTuiClient(codex_control_socket_path(config.home_path))
    try:
        # 1. Human starts a turn via the second WebSocket client.
        tui.call("sim/human_start_turn", {"turnId": _HUMAN_TURN_1})
        _wait_until(lambda: provider.external_turn_id == _HUMAN_TURN_1)

        busy_obs = provider.observe()
        assert busy_obs.source == "tui_native"
        assert busy_obs.connection_ready is True
        assert busy_obs.can_accept_prompt_now is False
        assert busy_obs.active_turn_id == _HUMAN_TURN_1
        assert busy_obs.active_request_id is None

        # Ordinary managed prompt refuses BEFORE sending turn/start.
        blocked_op, blocked_callbacks, _, _ = _make_operation(config, "blocked-by-human")
        with pytest.raises(BackendExecutionError, match="unavailable or busy"):
            provider.prompt("must not dispatch", execution_model=None, operation=blocked_op)
        assert blocked_callbacks == []
        assert "turn/start" not in (config.root / "methods.jsonl").read_text(encoding="utf-8")

        # 2. Human turn finishes -> provider returns to idle and accepts managed work.
        tui.call("sim/human_complete_turn", {"turnId": _HUMAN_TURN_1})
        _wait_until(lambda: provider.can_accept_prompt_now)
        idle_obs = provider.observe()
        assert idle_obs.can_accept_prompt_now is True
        assert idle_obs.active_turn_id is None

        # 3. During a held managed turn, foreign notifications cannot settle or corrupt it.
        managed_op, managed_callbacks, handed_off, _ = _make_operation(config, "managed-held")
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(
                provider.prompt, "hold:clean-turn", execution_model=None, operation=managed_op
            )
            assert handed_off.wait(timeout=3.0)
            managed_turn_id = managed_callbacks[1]
            assert managed_turn_id is not None

            # Interleave foreign deltas and foreign turn/completed while managed turn is active.
            tui.call(
                "sim/broadcast_notification",
                {
                    "notifyMethod": "item/agentMessage/delta",
                    "notifyParams": {
                        "threadId": _THREAD,
                        "turnId": _FOREIGN_NOISE_TURN,
                        "itemId": "foreign-item",
                        "delta": "FOREIGN NOISE",
                    },
                },
            )
            tui.call(
                "sim/broadcast_notification",
                {
                    "notifyMethod": "turn/completed",
                    "notifyParams": {
                        "threadId": _THREAD,
                        "turn": {"id": _FOREIGN_NOISE_TURN, "status": "completed", "items": []},
                    },
                },
            )
            time.sleep(0.1)
            assert not future.done()

            tui.call("sim/finish_held_turn", {"turnId": managed_turn_id})
            result = future.result(timeout=5.0)

        assert result.outcome == "completed"
        assert result.native_turn_id == managed_turn_id
        assistant_texts = [ev.message for ev in result.events if ev.kind == "assistant"]
        assert assistant_texts == ["managed:hold:clean-turn"]
        assert all("FOREIGN NOISE" not in ev.message for ev in result.events)
    finally:
        tui.close()
        provider.close()


def test_steer_race_detects_foreign_and_retired_turn_returns_without_replay(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A raced turn/start returning a foreign or retired turn never binds or replays."""

    config = _make_tui_config(tmp_path, monkeypatch, operator_prompt_mode="unattended")
    provider = create_codex_service_provider(config)
    tui = _SimTuiClient(codex_control_socket_path(config.home_path))
    try:
        # Complete one normal managed turn first so we also have a known retired turn ID.
        first_op, _, _, _ = _make_operation(config, "first-clean")
        first_res = provider.prompt("baseline", execution_model=None, operation=first_op)
        assert first_res.outcome == "completed"
        retired_turn_id = first_res.native_turn_id
        assert retired_turn_id is not None

        # Case 1: Human turn races right after _authorize() and turn/start steers that human turn.
        tui.call("sim/arm_steer_race", {"turnId": _HUMAN_TURN_2, "emitForeignStart": True})
        race_op, race_callbacks, _, _ = _make_operation(config, "raced-human")
        race_res = provider.prompt("prompt that raced", execution_model=None, operation=race_op)

        assert race_res.outcome == "uncertain"
        assert race_res.native_turn_id is None
        assert race_callbacks == ["authorized"]  # confirm_native_handoff was NOT called.
        assert any(
            ev.kind == "error"
            and ev.payload
            and ev.payload.get("steer_race") is True
            and ev.payload.get("raced_turn_id") == _HUMAN_TURN_2
            for ev in race_res.events
        )
        # Exactly 2 turn/start calls total (baseline + raced-human); zero replay!
        methods = [
            json.loads(line)
            for line in (config.root / "methods.jsonl").read_text(encoding="utf-8").splitlines()
        ]
        assert methods.count("turn/start") == 2

        # External turn remains tracked until human turn completes.
        obs_during = provider.observe()
        assert obs_during.connection_ready is True
        assert obs_during.can_accept_prompt_now is False
        assert obs_during.active_turn_id == _HUMAN_TURN_2

        tui.call("sim/human_complete_turn", {"turnId": _HUMAN_TURN_2})
        _wait_until(lambda: provider.can_accept_prompt_now)

        # Case 2: turn/start returning a retired turn ID is also caught without binding or replay.
        tui.call("sim/arm_steer_race", {"turnId": retired_turn_id, "emitForeignStart": False})
        retired_op, retired_callbacks, _, _ = _make_operation(config, "raced-retired")
        retired_res = provider.prompt("retired race", execution_model=None, operation=retired_op)

        assert retired_res.outcome == "uncertain"
        assert retired_res.native_turn_id is None
        assert retired_callbacks == ["authorized"]
        assert provider.connection_ready is False
        methods_after = [
            json.loads(line)
            for line in (config.root / "methods.jsonl").read_text(encoding="utf-8").splitlines()
        ]
        assert methods_after.count("turn/start") == 3
    finally:
        tui.close()
        provider.close()


def test_tui_unattended_enforces_no_prompt_policy_and_bounds_residual_requests(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Unattended TUI binds approvalPolicy='never' & sandbox='danger-full-access' + bounds residuals."""

    # Conflicting explicit permissions must be refused in unattended TUI mode.
    bad_config = _make_tui_config(
        tmp_path / "bad",
        monkeypatch,
        operator_prompt_mode="unattended",
        permissions={"approval_policy": "on-request", "sandbox_mode": "danger-full-access"},
    )
    with pytest.raises(BackendExecutionError, match="did not bind"):
        create_codex_service_provider(bad_config)

    # Omitted permissions default to approvalPolicy="never" and sandbox="danger-full-access".
    config = _make_tui_config(
        tmp_path / "good",
        monkeypatch,
        operator_prompt_mode="unattended",
        permissions={},
    )
    provider = create_codex_service_provider(config)
    tui = _SimTuiClient(codex_control_socket_path(config.home_path))
    try:
        state = tui.call("sim/get_state", {})
        [start_entry] = state["thread_start_params"]
        assert start_entry["method"] == "thread/start"
        assert start_entry["params"]["approvalPolicy"] == "never"
        assert start_entry["params"]["sandbox"] == "danger-full-access"

        # Unexpected residual interactive requests receive bounded declines; unsupported gets -32601.
        op, callbacks, handed_off, _ = _make_operation(config, "unattended-residual")
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(
                provider.prompt, "hold:unattended", execution_model=None, operation=op
            )
            assert handed_off.wait(timeout=3.0)
            turn_id = callbacks[1]
            assert turn_id is not None

            for req_id, method in (
                (11, "item/commandExecution/requestApproval"),
                (12, "item/fileChange/requestApproval"),
                (13, "item/permissions/requestApproval"),
                (14, "item/tool/requestUserInput"),
                (15, "account/chatgptAuthTokens/refresh"),
            ):
                tui.call(
                    "sim/broadcast_server_request",
                    {
                        "serverRequestId": req_id,
                        "serverMethod": method,
                        "serverParams": {"threadId": _THREAD, "turnId": turn_id, "itemId": "it"},
                    },
                )

            _wait_until(lambda: len(tui.call("sim/get_state", {})["server_replies"]) == 5)
            replies = tui.call("sim/get_state", {})["server_replies"]
            assert replies["11"] == {"id": 11, "result": {"decision": "decline"}}
            assert replies["12"] == {"id": 12, "result": {"decision": "decline"}}
            assert replies["13"] == {"id": 13, "result": {"permissions": {}, "scope": "turn"}}
            assert replies["14"] == {"id": 14, "result": {"answers": {}}}
            assert replies["15"]["error"]["code"] == -32601

            tui.call("sim/finish_held_turn", {"turnId": turn_id})
            assert future.result(timeout=5.0).outcome == "completed"
    finally:
        tui.close()
        provider.close()


def test_tui_as_is_leaves_supported_approvals_pending_until_server_request_resolved(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """In as_is TUI mode, supported interactive requests stay pending and clear on resolved."""

    config = _make_tui_config(
        tmp_path,
        monkeypatch,
        operator_prompt_mode="as_is",
        permissions={"approval_policy": "on-request", "sandbox_mode": "workspace-write"},
    )
    provider = create_codex_service_provider(config)
    tui = _SimTuiClient(codex_control_socket_path(config.home_path))
    try:
        # 1. Managed turn with all 4 supported interactive methods + 1 unsupported method.
        op, callbacks, handed_off, activities = _make_operation(
            config, "as-is-managed", inactivity_timeout_seconds=0.15
        )
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(provider.prompt, "hold:as-is", execution_model=None, operation=op)
            assert handed_off.wait(timeout=3.0)
            turn_id = callbacks[1]
            assert turn_id is not None

            supported_requests: list[tuple[int | str, str]] = [
                (101, "item/commandExecution/requestApproval"),
                ("fc-2", "item/fileChange/requestApproval"),
                (103, "item/permissions/requestApproval"),
                ("ui-4", "item/tool/requestUserInput"),
            ]
            for req_id, method in supported_requests:
                tui.call(
                    "sim/broadcast_server_request",
                    {
                        "serverRequestId": req_id,
                        "serverMethod": method,
                        "serverParams": {"threadId": _THREAD, "turnId": turn_id, "itemId": "it"},
                    },
                )
            # Unsupported method MUST still get a bounded -32601 error response.
            tui.call(
                "sim/broadcast_server_request",
                {
                    "serverRequestId": 999,
                    "serverMethod": "account/chatgptAuthTokens/refresh",
                    "serverParams": {"threadId": _THREAD, "turnId": turn_id, "itemId": "it"},
                },
            )

            _wait_until(lambda: len(provider.pending_approval_request_ids) == 4)
            _wait_until(lambda: "999" in tui.call("sim/get_state", {})["server_replies"])

            obs_pending = provider.observe()
            assert provider.approval_pending is True
            assert obs_pending.approval_pending is True
            assert obs_pending.activity_phase == "awaiting_permission"
            assert obs_pending.can_accept_prompt_now is False
            assert any(snap.phase == "awaiting_permission" for snap in activities)

            # Pending approval pauses inactivity timeout (>0.15s wait must not cancel the turn).
            time.sleep(0.22)
            assert not future.done()
            # Zero automatic replies were sent for the 4 supported requests!
            replies = tui.call("sim/get_state", {})["server_replies"]
            assert set(replies) == {"999"}
            assert replies["999"]["error"]["code"] == -32601

            # Resolving the first three leaves approval_pending=True until the fourth resolves.
            for req_id, _ in supported_requests[:3]:
                tui.call("sim/resolve_server_request", {"serverRequestId": req_id})
            _wait_until(lambda: provider.pending_approval_request_ids == ("ui-4",))
            assert provider.approval_pending is True
            assert provider.observe().activity_phase == "awaiting_permission"

            # Resolving the final request clears approval_pending and exits awaiting_permission.
            tui.call("sim/resolve_server_request", {"serverRequestId": "ui-4"})
            _wait_until(lambda: not provider.approval_pending)
            obs_cleared = provider.observe()
            assert obs_cleared.approval_pending is False
            assert obs_cleared.activity_phase != "awaiting_permission"

            tui.call("sim/finish_held_turn", {"turnId": turn_id})
            result = future.result(timeout=5.0)
            assert result.outcome == "completed"

        # 2. Approval arriving during an external human turn in as_is mode stays pending too.
        tui.call("sim/human_start_turn", {"turnId": _HUMAN_TURN_1})
        _wait_until(lambda: provider.external_turn_id == _HUMAN_TURN_1)
        tui.call(
            "sim/broadcast_server_request",
            {
                "serverRequestId": "human-req-1",
                "serverMethod": "item/commandExecution/requestApproval",
                "serverParams": {"threadId": _THREAD, "turnId": _HUMAN_TURN_1, "itemId": "cmd"},
            },
        )
        _wait_until(lambda: provider.approval_pending)
        human_obs = provider.observe()
        assert human_obs.approval_pending is True
        assert human_obs.activity_phase == "awaiting_permission"
        assert human_obs.active_turn_id == _HUMAN_TURN_1
        assert human_obs.can_accept_prompt_now is False
        assert "human-req-1" not in tui.call("sim/get_state", {})["server_replies"]

        tui.call("sim/resolve_server_request", {"serverRequestId": "human-req-1"})
        _wait_until(lambda: not provider.approval_pending)
        assert provider.observe().activity_phase is None

        tui.call("sim/human_complete_turn", {"turnId": _HUMAN_TURN_1})
        _wait_until(lambda: provider.can_accept_prompt_now)
    finally:
        tui.close()
        provider.close()


def test_tui_as_is_defer_and_early_sync_race_keeps_permission_counter_balanced(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Racing _defer_interactive_request and _sync_early_pending_approvals cannot leak pending count."""

    from houmao.agents.realm_controller.backends.codex_app_server import _ActiveTurn
    from houmao.agents.realm_controller.backends.jsonrpc_transport import SERVER_REQUEST_PENDING

    config = _make_tui_config(
        tmp_path,
        monkeypatch,
        operator_prompt_mode="as_is",
        permissions={"approval_policy": "on-request", "sandbox_mode": "workspace-write"},
    )
    provider = CodexAppServerProvider(config, multi_client=True, operator_prompt_mode="as_is")
    turn_id = "00000000-0000-4000-8001-000000000777"
    op, _, _, _ = _make_operation(config, "race-sync")
    active = _ActiveTurn(op, 1, authorized=True, native_turn_id=turn_id)
    provider.m_thread_id = _THREAD
    provider.m_active = active
    provider.m_activity.bind(request_id=op.request_id, session_id=_THREAD, turn_id=turn_id)

    original_started = provider.m_activity.record_permission_started
    sync_triggered = False

    def racing_started(
        *, session_id: str | None = None, turn_id: str | None = None
    ) -> ServiceTurnActivityV1 | None:
        """Simulate _sync_early_pending_approvals winning before _defer marks tracked=True."""

        nonlocal sync_triggered
        result = original_started(session_id=session_id, turn_id=turn_id)
        if not sync_triggered:
            sync_triggered = True
            provider._sync_early_pending_approvals(active.native_turn_id or "")
        return result

    monkeypatch.setattr(provider.m_activity, "record_permission_started", racing_started)
    outcome = provider._defer_interactive_request(
        505,
        "item/commandExecution/requestApproval",
        {"threadId": _THREAD, "turnId": turn_id, "itemId": "cmd-race"},
    )
    assert outcome is SERVER_REQUEST_PENDING
    assert sync_triggered is True
    assert provider.approval_pending is True
    assert provider.m_activity.m_pending_permissions == 1
    assert provider.m_activity.phase == "awaiting_permission"

    provider._receive(
        {"method": "serverRequest/resolved", "params": {"threadId": _THREAD, "requestId": 505}},
        64,
    )
    assert provider.approval_pending is False
    assert provider.m_activity.m_pending_permissions == 0
    assert provider.m_activity.phase != "awaiting_permission"
