"""Exercise CodexUnixWebSocketConnection against fake Unix-socket WebSocket peers."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import threading
import time
from typing import Any

import pytest
from websockets.sync.server import ServerConnection, unix_serve

from houmao.agents.realm_controller.backends.codex_unix_ws import (
    CodexUnixWebSocketConnection,
    codex_control_socket_path,
)
from houmao.agents.realm_controller.backends.dsh_acp_connection import (
    DshAcpConnection,
    DshAcpProtocolError,
    DshAcpRequestError,
)
from houmao.agents.realm_controller.backends.jsonrpc_transport import (
    SERVER_REQUEST_PENDING,
    JsonRpcTransport,
    ServerRequestId,
    ServerRequestOutcome,
)


_WS_PEER_SCRIPT = r"""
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

home = Path(os.environ["CODEX_HOME"]).resolve()
log_path = Path(os.environ["HOUMAO_WS_LOG"])
mode = os.environ.get("HOUMAO_WS_MODE", "normal")
use_symlink = os.environ.get("HOUMAO_WS_SYMLINK", "1") == "1"
control_dir = home / "app-server-control"
control_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
alias_path = control_dir / "app-server-control.sock"

physical_dir = None
if use_symlink:
    physical_dir = Path(tempfile.mkdtemp(prefix="codex-ws-test-", dir="/tmp"))
    physical_path = physical_dir / "s.sock"
else:
    physical_path = alias_path

def record(entry):
    with log_path.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(entry) + "\n")

def handle(ws):
    headers = {k.lower(): v for k, v in ws.request.headers.items()}
    record({
        "event": "connected",
        "path": ws.request.path,
        "has_origin": "origin" in headers,
    })
    try:
        for raw in ws:
            if not isinstance(raw, str):
                continue
            frame = json.loads(raw)
            record({"event": "received", "frame": frame})
            if "method" not in frame:
                continue
            method = frame["method"]
            params = frame.get("params", {})
            req_id = frame.get("id")
            if method == "echo":
                ws.send(json.dumps({"id": req_id, "result": params}))
            elif method == "out_of_order":
                second_raw = ws.recv()
                second = json.loads(second_raw)
                record({"event": "received", "frame": second})
                ws.send(json.dumps({"method": "custom/notify", "params": {"seq": 1}}))
                ws.send(json.dumps({"id": second["id"], "result": {"which": "second"}}))
                ws.send(json.dumps({"id": req_id, "result": {"which": "first"}}))
            elif method == "trigger_server_request":
                srv_id = params["serverRequestId"]
                ws.send(json.dumps({
                    "id": srv_id,
                    "method": params["serverMethod"],
                    "params": params.get("serverParams", {}),
                }))
                if params.get("expectReply", True):
                    reply_raw = ws.recv(timeout=5)
                    reply = json.loads(reply_raw)
                    record({"event": "server_reply", "frame": reply})
                    ws.send(json.dumps({"id": req_id, "result": {"reply": reply}}))
                else:
                    time.sleep(0.15)
                    ws.send(json.dumps({"id": req_id, "result": {"left_pending": True}}))
            elif method == "remote_error":
                ws.send(json.dumps({
                    "id": req_id,
                    "error": {"code": -32602, "message": "secret-token-value bad param"},
                }))
            elif method == "send_binary":
                ws.send(b"raw-bytes")
            elif method == "send_bad_envelope":
                ws.send(json.dumps({"jsonrpc": "2.0", "id": req_id, "result": {}}))
            elif method == "drop_connection":
                ws.close()
                return
            elif method == "emit_stderr":
                sys.stderr.write("diagnostic-line\n")
                sys.stderr.flush()
                ws.send(json.dumps({"id": req_id, "result": {"ok": True}}))
            elif method == "ping_notify":
                pass
    except ConnectionClosed:
        pass

server = unix_serve(handle, str(physical_path))
os.chmod(physical_path, 0o600)
if use_symlink:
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
    if physical_dir is not None:
        try:
            physical_dir.rmdir()
        except OSError:
            pass
"""


def _write_peer_script(tmp_path: Path) -> Path:
    """Create a runnable fake Codex UDS WebSocket server script."""

    script = tmp_path / "fake_codex_ws.py"
    script.write_text(_WS_PEER_SCRIPT, encoding="utf-8")
    return script


def _read_events(log_path: Path) -> list[dict[str, Any]]:
    """Decode newline-delimited peer audit records."""

    if not log_path.exists():
        return []
    return [json.loads(line) for line in log_path.read_text(encoding="utf-8").splitlines() if line]


def test_codex_unix_ws_bidirectional_rpc_headers_and_clean_shutdown(tmp_path: Path) -> None:
    """Connect over symlinked UDS with no Origin header, demultiplex RPC, and reap cleanly."""

    # Deep CODEX_HOME (>120 bytes) verifies symlink resolution avoids AF_UNIX sun_path overflow.
    codex_home = tmp_path / ("nested_codex_home_" + "a" * 90) / "home"
    codex_home.mkdir(parents=True, mode=0o700)
    log_path = tmp_path / "ws.jsonl"
    script = _write_peer_script(tmp_path)
    raw_frames: list[str] = []

    connection = CodexUnixWebSocketConnection.from_command(
        [sys.executable, "-u", str(script)],
        cwd=tmp_path,
        env={
            **os.environ,
            "CODEX_HOME": str(codex_home),
            "HOUMAO_WS_LOG": str(log_path),
            "HOUMAO_WS_SYMLINK": "1",
        },
        frame_sink=raw_frames.append,
        write_timeout=2.0,
        startup_timeout=5.0,
        framing="codex",
        secret_values=("secret-token-value",),
    )
    # Static + runtime check that CodexUnixWebSocketConnection satisfies JsonRpcTransport.
    transport: JsonRpcTransport = connection
    pid = transport.process.pid
    try:
        assert transport.healthy
        assert transport.process_birth_token is not None
        assert connection.socket_path == codex_control_socket_path(codex_home)

        first = transport.request("out_of_order", {})
        second = transport.request("echo", {"step": 2})
        assert second.result(timeout=5) == {"which": "second"}
        assert first.result(timeout=5) == {"which": "first"}
        note = transport.next_notification(timeout=5)
        assert note == {"method": "custom/notify", "params": {"seq": 1}}

        with ThreadPoolExecutor(max_workers=4) as pool:
            futures = [
                pool.submit(transport.request, "echo", {"index": index, "blob": "x" * 4096})
                for index in range(12)
            ]
            results = [fut.result(timeout=5).result(timeout=5)["index"] for fut in futures]
        assert results == list(range(12))

        transport.notify("ping_notify", {"hello": "world"})
        assert transport.request("emit_stderr", {}).result(timeout=5) == {"ok": True}

        with pytest.raises(DshAcpRequestError) as exc_info:
            transport.request("remote_error", {}).result(timeout=5)
        assert exc_info.value.error["code"] == -32602
        assert "secret-token-value" not in str(exc_info.value)

        assert raw_frames
        deadline = time.monotonic() + 2.0
        while "diagnostic-line" not in transport.diagnostics and time.monotonic() < deadline:
            time.sleep(0.02)
        assert "diagnostic-line" in transport.diagnostics
    finally:
        transport.close(timeout=3.0)

    assert not transport.healthy
    assert not Path(f"/proc/{pid}").exists()
    assert not os.path.lexists(codex_control_socket_path(codex_home))
    events = _read_events(log_path)
    connected = next(event for event in events if event["event"] == "connected")
    assert connected["path"] == "/rpc"
    assert connected["has_origin"] is False
    received_frames = [event["frame"] for event in events if event["event"] == "received"]
    assert all("jsonrpc" not in frame for frame in received_frames)


def test_codex_unix_ws_accepts_verified_descendant_listener_and_reaps_tree(tmp_path: Path) -> None:
    """Verify SO_PEERCRED accepts a wrapper's child process and close() reaps the whole tree."""

    codex_home = tmp_path / "home"
    codex_home.mkdir(mode=0o700)
    log_path = tmp_path / "ws.jsonl"
    child_pid_file = tmp_path / "grandchild.pid"
    script = _write_peer_script(tmp_path)
    wrapper = tmp_path / "wrapper.py"
    wrapper.write_text(
        f"""
import os, signal, subprocess, sys
child = subprocess.Popen([sys.executable, "-u", {str(script)!r}])
with open({str(child_pid_file)!r}, "w", encoding="utf-8") as stream:
    stream.write(str(child.pid))
def forward(signum, _frame):
    child.send_signal(signum)
signal.signal(signal.SIGTERM, forward)
raise SystemExit(child.wait())
""",
        encoding="utf-8",
    )

    connection = CodexUnixWebSocketConnection.from_command(
        [sys.executable, "-u", str(wrapper)],
        cwd=tmp_path,
        env={
            **os.environ,
            "CODEX_HOME": str(codex_home),
            "HOUMAO_WS_LOG": str(log_path),
            "HOUMAO_WS_SYMLINK": "1",
        },
        startup_timeout=5.0,
    )
    wrapper_pid = connection.process.pid
    grandchild_pid = int(child_pid_file.read_text(encoding="utf-8").strip())
    assert grandchild_pid != wrapper_pid
    try:
        assert connection.request("echo", {"via": "wrapper"}).result(timeout=5) == {
            "via": "wrapper"
        }
    finally:
        connection.close(timeout=3.0)

    assert not Path(f"/proc/{wrapper_pid}").exists()
    assert not Path(f"/proc/{grandchild_pid}").exists()


def test_codex_unix_ws_rejects_preexisting_foreign_listener_and_file(tmp_path: Path) -> None:
    """Pre-existing listeners or files at app-server-control.sock must fail before spawn."""

    codex_home = tmp_path / "home-live"
    control_dir = codex_home / "app-server-control"
    control_dir.mkdir(parents=True, mode=0o700)
    alias_path = control_dir / "app-server-control.sock"
    spawn_marker = tmp_path / "must-not-run"

    with tempfile.TemporaryDirectory(prefix="codex-foreign-", dir="/tmp") as foreign_dir:
        foreign_sock = Path(foreign_dir) / "foreign.sock"

        def noop_handler(ws: ServerConnection) -> None:
            """Accept a foreign WebSocket client without replying."""

            ws.close()

        server = unix_serve(noop_handler, str(foreign_sock))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        os.symlink(foreign_sock, alias_path)
        try:
            with pytest.raises(DshAcpProtocolError, match="already active"):
                CodexUnixWebSocketConnection.from_command(
                    [
                        sys.executable,
                        "-c",
                        f"from pathlib import Path; Path({str(spawn_marker)!r}).write_text('ran')",
                    ],
                    cwd=tmp_path,
                    env={**os.environ, "CODEX_HOME": str(codex_home)},
                    startup_timeout=2.0,
                )
            assert not spawn_marker.exists()
        finally:
            server.shutdown()
            thread.join(timeout=2.0)

    stale_home = tmp_path / "home-stale"
    stale_dir = stale_home / "app-server-control"
    stale_dir.mkdir(parents=True, mode=0o700)
    (stale_dir / "app-server-control.sock").write_text("stale", encoding="utf-8")
    with pytest.raises(DshAcpProtocolError, match="Pre-existing file or socket"):
        CodexUnixWebSocketConnection.from_command(
            [sys.executable, "-c", "import time; time.sleep(10)"],
            cwd=tmp_path,
            env={**os.environ, "CODEX_HOME": str(stale_home)},
            startup_timeout=2.0,
        )

    stale_sock_home = tmp_path / "home-stale-sock"
    stale_sock_dir = stale_sock_home / "app-server-control"
    stale_sock_dir.mkdir(parents=True, mode=0o700)
    with tempfile.TemporaryDirectory(prefix="codex-stale-", dir="/tmp") as stale_tmp:
        stale_sock_path = Path(stale_tmp) / "dead.sock"
        bound = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        bound.bind(str(stale_sock_path))
        bound.close()
        os.symlink(stale_sock_path, stale_sock_dir / "app-server-control.sock")
        with pytest.raises(DshAcpProtocolError, match="Pre-existing file or socket"):
            CodexUnixWebSocketConnection.from_command(
                [sys.executable, "-c", "import time; time.sleep(10)"],
                cwd=tmp_path,
                env={**os.environ, "CODEX_HOME": str(stale_sock_home)},
                startup_timeout=2.0,
            )


def test_codex_unix_ws_rejects_racing_foreign_peer_via_peercred(tmp_path: Path) -> None:
    """A foreign process racing to bind the control socket after spawn fails SO_PEERCRED."""

    codex_home = tmp_path / "home-race"
    control_dir = codex_home / "app-server-control"
    control_dir.mkdir(parents=True, mode=0o700)
    alias_path = control_dir / "app-server-control.sock"
    ready_file = tmp_path / "spawned.pid"

    # Separate unrelated process creates and listens on alias_path right after our child starts.
    with tempfile.TemporaryDirectory(prefix="codex-race-", dir="/tmp") as foreign_dir:
        foreign_sock = Path(foreign_dir) / "race.sock"
        foreign_proc = subprocess.Popen(
            [
                sys.executable,
                "-u",
                "-c",
                f"""
import os, signal, threading, time
from pathlib import Path
from websockets.sync.server import unix_serve

while not Path({str(ready_file)!r}).exists():
    time.sleep(0.01)
server = unix_serve(lambda ws: ws.recv(), {str(foreign_sock)!r})
os.chmod({str(foreign_sock)!r}, 0o600)
os.symlink({str(foreign_sock)!r}, {str(alias_path)!r})
signal.signal(signal.SIGTERM, lambda *_: threading.Thread(target=server.shutdown, daemon=True).start())
server.serve_forever()
""",
            ],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            with pytest.raises(DshAcpProtocolError, match="unverified peer process"):
                CodexUnixWebSocketConnection.from_command(
                    [
                        sys.executable,
                        "-u",
                        "-c",
                        f"import os, time; open({str(ready_file)!r}, 'w').write(str(os.getpid())); time.sleep(10)",
                    ],
                    cwd=tmp_path,
                    env={**os.environ, "CODEX_HOME": str(codex_home)},
                    startup_timeout=5.0,
                )
            spawned_pid = int(ready_file.read_text(encoding="utf-8").strip())
            assert not Path(f"/proc/{spawned_pid}").exists()
            # Unverified foreign socket alias must not be deleted by failed startup.
            assert os.path.lexists(alias_path)
        finally:
            foreign_proc.terminate()
            foreign_proc.wait(timeout=3.0)


def test_codex_unix_ws_startup_timeout_and_early_exit_reap_child(tmp_path: Path) -> None:
    """Startup timeout and early child exit both fail fast and reap the child process."""

    home_timeout = tmp_path / "home-timeout"
    home_timeout.mkdir(mode=0o700)
    pid_file = tmp_path / "slow.pid"
    with pytest.raises(DshAcpProtocolError, match="Timed out waiting"):
        CodexUnixWebSocketConnection.from_command(
            [
                sys.executable,
                "-u",
                "-c",
                f"import os, time; open({str(pid_file)!r}, 'w').write(str(os.getpid())); time.sleep(10)",
            ],
            cwd=tmp_path,
            env={**os.environ, "CODEX_HOME": str(home_timeout)},
            startup_timeout=0.25,
        )
    if pid_file.exists():
        assert not Path(f"/proc/{int(pid_file.read_text(encoding='utf-8'))}").exists()

    home_exit = tmp_path / "home-exit"
    home_exit.mkdir(mode=0o700)
    with pytest.raises(DshAcpProtocolError, match="exited before"):
        CodexUnixWebSocketConnection.from_command(
            [sys.executable, "-c", "raise SystemExit(2)"],
            cwd=tmp_path,
            env={**os.environ, "CODEX_HOME": str(home_exit)},
            startup_timeout=5.0,
        )


def test_codex_unix_ws_before_write_fencing_and_pending_server_requests(tmp_path: Path) -> None:
    """Pre-write rejection leaves transport clean; SERVER_REQUEST_PENDING suppresses replies."""

    codex_home = tmp_path / "home-fence"
    codex_home.mkdir(mode=0o700)
    log_path = tmp_path / "ws.jsonl"
    script = _write_peer_script(tmp_path)
    seen_server_requests: list[tuple[ServerRequestId, str, dict[str, Any]]] = []

    def server_handler(
        request_id: ServerRequestId, method: str, params: dict[str, Any]
    ) -> ServerRequestOutcome:
        """Leave interactive requests pending, answer echo requests, reject unknown methods."""

        seen_server_requests.append((request_id, method, params))
        if method == "item/commandExecution/requestApproval":
            return SERVER_REQUEST_PENDING
        if method == "custom/approve":
            return {"decision": "accept"}
        raise NotImplementedError

    connection = CodexUnixWebSocketConnection.from_command(
        [sys.executable, "-u", str(script)],
        cwd=tmp_path,
        env={
            **os.environ,
            "CODEX_HOME": str(codex_home),
            "HOUMAO_WS_LOG": str(log_path),
            "HOUMAO_WS_SYMLINK": "1",
        },
        server_request_handler=server_handler,
        startup_timeout=5.0,
    )
    try:

        def veto() -> None:
            """Refuse transmission before writing the WebSocket frame."""

            raise RuntimeError("fenced-out")

        with pytest.raises(RuntimeError, match="fenced-out"):
            connection.request("echo", {"must_not_send": True}, before_write=veto)
        assert connection.healthy

        # Supported server request sends reply.
        replied = connection.request(
            "trigger_server_request",
            {
                "serverRequestId": 101,
                "serverMethod": "custom/approve",
                "serverParams": {"itemId": "x"},
                "expectReply": True,
            },
        ).result(timeout=5)
        assert replied == {"reply": {"id": 101, "result": {"decision": "accept"}}}

        # Unsupported server request gets -32601 error reply.
        unsupported = connection.request(
            "trigger_server_request",
            {
                "serverRequestId": "u-1",
                "serverMethod": "unknown/method",
                "expectReply": True,
            },
        ).result(timeout=5)
        assert unsupported["reply"]["id"] == "u-1"
        assert unsupported["reply"]["error"]["code"] == -32601

        # Pending server request sends NO reply frame and leaves transport healthy.
        pending = connection.request(
            "trigger_server_request",
            {
                "serverRequestId": 202,
                "serverMethod": "item/commandExecution/requestApproval",
                "serverParams": {"itemId": "cmd-1"},
                "expectReply": False,
            },
        ).result(timeout=5)
        assert pending == {"left_pending": True}
        assert connection.request("echo", {"still": "alive"}).result(timeout=5) == {
            "still": "alive"
        }
    finally:
        connection.close(timeout=3.0)

    events = _read_events(log_path)
    received = [event["frame"] for event in events if event["event"] == "received"]
    assert all(frame.get("params", {}).get("must_not_send") is not True for frame in received)
    assert all(frame.get("id") != 202 for frame in received)
    assert [entry[:2] for entry in seen_server_requests] == [
        (101, "custom/approve"),
        ("u-1", "unknown/method"),
        (202, "item/commandExecution/requestApproval"),
    ]


@pytest.mark.parametrize("method", ["send_binary", "send_bad_envelope", "drop_connection"])
def test_codex_unix_ws_protocol_errors_fail_pending_requests(tmp_path: Path, method: str) -> None:
    """Binary frames, invalid envelopes, and disconnects fail pending callers cleanly."""

    codex_home = tmp_path / f"home-{method}"
    codex_home.mkdir(mode=0o700)
    log_path = tmp_path / f"ws-{method}.jsonl"
    script = _write_peer_script(tmp_path)

    connection = CodexUnixWebSocketConnection.from_command(
        [sys.executable, "-u", str(script)],
        cwd=tmp_path,
        env={
            **os.environ,
            "CODEX_HOME": str(codex_home),
            "HOUMAO_WS_LOG": str(log_path),
            "HOUMAO_WS_SYMLINK": "1",
        },
        startup_timeout=5.0,
    )
    try:
        future = connection.request(method, {})
        with pytest.raises(DshAcpProtocolError):
            future.result(timeout=5)
        assert not connection.healthy
        with pytest.raises(DshAcpProtocolError):
            connection.request("echo", {})
    finally:
        connection.close(timeout=3.0)


def test_dsh_acp_connection_conforms_to_protocol_and_supports_pending_server_request(
    tmp_path: Path,
) -> None:
    """DshAcpConnection shares JsonRpcTransport and honors SERVER_REQUEST_PENDING."""

    seen: list[tuple[ServerRequestId, str]] = []

    def handler(
        request_id: ServerRequestId, method: str, params: dict[str, Any]
    ) -> ServerRequestOutcome:
        """Defer approval without writing a stdio reply."""

        del params
        seen.append((request_id, method))
        return SERVER_REQUEST_PENDING

    connection: JsonRpcTransport = DshAcpConnection.from_command(
        [
            sys.executable,
            "-u",
            "-c",
            """
import json, sys, time
req = json.loads(sys.stdin.readline())
print(json.dumps({"id": 77, "method": "item/commandExecution/requestApproval", "params": {}}), flush=True)
time.sleep(0.1)
print(json.dumps({"id": req["id"], "result": {"ok": True}}), flush=True)
extra = sys.stdin.readline()
assert extra == ""
""",
        ],
        cwd=tmp_path,
        env=os.environ.copy(),
        server_request_handler=handler,
        framing="codex",
    )
    try:
        assert connection.request("ping", {}).result(timeout=5) == {"ok": True}
    finally:
        connection.close(timeout=3.0)
    assert seen == [(77, "item/commandExecution/requestApproval")]
    assert connection.process.returncode == 0
