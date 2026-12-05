"""WebSocket-over-Unix-domain-socket JSON-RPC transport for Codex app-server.

This transport owns one private ``codex app-server --listen unix://`` child
process under the agent's ``CODEX_HOME``, rejects pre-existing foreign
listeners, verifies peer process lineage via kernel credentials, and runs a
dedicated reader thread with pre-write fencing and deterministic reaping.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import suppress
import json
import os
from pathlib import Path
import queue
import signal
import socket
import stat
import struct
import subprocess
import threading
import time
from typing import Any

from websockets.exceptions import (
    ConnectionClosed,
    InvalidHandshake,
    InvalidStatus,
    WebSocketException,
)
from websockets.sync.client import ClientConnection, unix_connect

from houmao.agents.realm_controller.backends.dispatch_control import _dispatch_origin_birth_token
from houmao.agents.realm_controller.backends.dsh_acp_connection import (
    _MAX_RPC_LINE,
    DshAcpProtocolError,
    DshAcpRequestError,
    _AcpPrewriteRejected,
    _read_process_lineage,
    _reject_nonfinite,
)
from houmao.agents.realm_controller.backends.dsh_diagnostics import dsh_diagnostic_secrets
from houmao.agents.realm_controller.backends.jsonrpc_transport import (
    SERVER_REQUEST_PENDING,
    JsonRpcFraming,
    RequestHandler,
    ServerRequestHandler,
    ServerRequestId,
)


_CONTROL_SOCKET_DIR = "app-server-control"
_CONTROL_SOCKET_NAME = "app-server-control.sock"
_UDS_WEBSOCKET_URI = "ws://localhost/rpc"
_DEFAULT_STARTUP_TIMEOUT = 10.0
_STARTUP_POLL_INTERVAL = 0.02


def codex_control_socket_path(codex_home: Path) -> Path:
    """Return the canonical Codex app-server Unix control socket alias path."""

    return codex_home.resolve() / _CONTROL_SOCKET_DIR / _CONTROL_SOCKET_NAME


def _unix_peer_credentials(connection: socket.socket) -> tuple[int, int]:
    """Read the listening peer's kernel-verified process and user identity."""

    if not hasattr(socket, "SO_PEERCRED"):
        raise DshAcpProtocolError("Unix socket peer credential verification is unavailable")
    try:
        pid, uid, _ = struct.unpack(
            "3i",
            connection.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i")),
        )
    except OSError as exc:
        raise DshAcpProtocolError("Failed to read Unix socket peer credentials") from exc
    return pid, uid


def _apply_send_timeout(connection: socket.socket, timeout: float) -> None:
    """Configure a socket-level send timeout without altering blocking reads."""

    seconds = int(timeout)
    microseconds = max(0, int((timeout - seconds) * 1_000_000))
    if seconds == 0 and microseconds == 0:
        microseconds = 1
    connection.setsockopt(
        socket.SOL_SOCKET, socket.SO_SNDTIMEO, struct.pack("ll", seconds, microseconds)
    )


class CodexUnixWebSocketConnection:
    """Own one ``codex app-server --listen unix://`` process over UDS WebSocket."""

    def __init__(self) -> None:
        """Create an inactive transport; use ``from_command`` to start it."""

        self.m_process: subprocess.Popen[str] | None = None
        self.m_process_birth_token: str | None = None
        self.m_owned_processes: dict[int, str] = {}
        self.m_websocket: ClientConnection | None = None
        self.m_socket_path: Path | None = None
        self.m_resolved_socket_path: Path | None = None
        self.m_verified_socket_owner: bool = False
        self.m_closed: bool = False
        self.m_pending: dict[int, Future[dict[str, Any]]] = {}
        self.m_next_id: int = 1
        self.m_lock: threading.Lock = threading.Lock()
        self.m_write_lock: threading.Lock = threading.Lock()
        self.m_notifications: queue.Queue[dict[str, Any]] = queue.Queue()
        self.m_retain_notifications: bool = True
        self.m_notification_sink: Callable[[dict[str, Any], int], None] | None = None
        self.m_framing: JsonRpcFraming = "codex"
        self.m_write_timeout: float | None = None
        self.m_diagnostics: deque[str] = deque(maxlen=128)
        self.m_failure: DshAcpProtocolError | None = None
        self.m_request_handler: RequestHandler | None = None
        self.m_server_request_handler: ServerRequestHandler | None = None
        self.m_frame_sink: Callable[[str], None] | None = None
        self.m_stderr_sink: Callable[[str], None] | None = None
        self.m_secret_values: tuple[str, ...] = ()
        self.m_reader: threading.Thread | None = None
        self.m_stderr_reader: threading.Thread | None = None
        self.m_requests: ThreadPoolExecutor | None = None
        self.m_request_slots: threading.BoundedSemaphore = threading.BoundedSemaphore(16)

    @classmethod
    def from_command(
        cls,
        command: Sequence[str],
        *,
        cwd: Path,
        env: Mapping[str, str],
        socket_path: Path | None = None,
        request_handler: RequestHandler | None = None,
        server_request_handler: ServerRequestHandler | None = None,
        frame_sink: Callable[[str], None] | None = None,
        stderr_sink: Callable[[str], None] | None = None,
        secret_values: Sequence[str] = (),
        retain_notifications: bool = True,
        write_timeout: float | None = None,
        startup_timeout: float = _DEFAULT_STARTUP_TIMEOUT,
        framing: JsonRpcFraming = "codex",
        notification_sink: Callable[[dict[str, Any], int], None] | None = None,
    ) -> CodexUnixWebSocketConnection:
        """Spawn an owned Codex app-server on ``unix://`` and connect via WebSocket.

        Parameters
        ----------
        command:
            Codex executable and ``app-server --listen unix://`` arguments.
        cwd, env:
            Resolved workspace and isolated process environment containing ``CODEX_HOME``.
        socket_path:
            Optional explicit control socket path; defaults to
            ``<CODEX_HOME>/app-server-control/app-server-control.sock``.
        request_handler:
            Optional 2-argument handler for server-initiated requests.
        server_request_handler:
            Optional 3-argument handler receiving ``(request_id, method, params)``
            that may return ``SERVER_REQUEST_PENDING`` to defer replies.
        frame_sink:
            Optional private callback receiving raw inbound text frames.
        stderr_sink:
            Optional private callback receiving child stderr lines.
        secret_values:
            Additional credentials scrubbed from remote error messages.
        retain_notifications:
            Keep notifications in ``next_notification()`` when no sink is set.
        write_timeout:
            Optional socket send timeout in seconds.
        startup_timeout:
            Maximum seconds to wait for control socket readiness and handshake.
        framing:
            ``"codex"`` omits ``jsonrpc`` (matching Codex app-server wire format);
            ``"acp"`` requires ``jsonrpc: "2.0"``.
        notification_sink:
            Optional nonblocking notification callback receiving ``(frame, byte_len)``.
        """

        if request_handler is not None and server_request_handler is not None:
            raise ValueError("Specify at most one of request_handler or server_request_handler")
        if startup_timeout <= 0:
            raise ValueError("startup_timeout must be positive")
        if write_timeout is not None and write_timeout <= 0:
            raise ValueError("write_timeout must be positive")

        environment = dict(env)
        target_socket = _resolve_target_socket(environment, socket_path)

        from houmao.agents.realm_controller.backends.native_identity import prepare_native_identity

        homes = [
            Path(environment[name]) for name in ("CODEX_HOME", "DSH_HOME") if environment.get(name)
        ]
        identity = prepare_native_identity(environment, homes)
        expected_uid = identity.uid if identity is not None else os.geteuid()
        if native_home := environment.get("NATIVE_PROCESS_HOME"):
            environment.update(
                {
                    "HOME": native_home,
                    "XDG_CONFIG_HOME": f"{native_home}/.config",
                    "XDG_CACHE_HOME": f"{native_home}/.cache",
                    "XDG_DATA_HOME": f"{native_home}/.data",
                    "XDG_STATE_HOME": f"{native_home}/.state",
                }
            )

        _validate_clean_socket_target(target_socket, expected_uid=expected_uid)

        instance = cls()
        instance.m_socket_path = target_socket
        instance.m_request_handler = request_handler
        instance.m_server_request_handler = server_request_handler
        instance.m_frame_sink = frame_sink
        instance.m_stderr_sink = stderr_sink
        instance.m_secret_values = (*dsh_diagnostic_secrets(env), *secret_values)
        instance.m_retain_notifications = retain_notifications
        instance.m_notification_sink = notification_sink
        instance.m_framing = framing
        instance.m_write_timeout = write_timeout

        try:
            instance.m_process = subprocess.Popen(
                list(command),
                cwd=cwd,
                env=environment,
                user=identity.uid if identity else None,
                group=identity.gid if identity else None,
                extra_groups=[] if identity else None,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                start_new_session=True,
            )
            birth = _dispatch_origin_birth_token(instance.m_process.pid)
            if birth is None:
                raise DshAcpProtocolError("Codex app-server process birth identity is unavailable")
            instance.m_process_birth_token = birth
            instance.m_owned_processes[instance.m_process.pid] = birth
            instance.m_stderr_reader = threading.Thread(
                target=instance._read_stderr, name="codex-ws-stderr", daemon=True
            )
            instance.m_stderr_reader.start()

            ws, resolved_socket = instance._connect_when_ready(
                target_socket=target_socket,
                expected_uid=expected_uid,
                startup_timeout=startup_timeout,
            )
            if write_timeout is not None:
                _apply_send_timeout(ws.socket, write_timeout)
            instance.m_websocket = ws
            instance.m_resolved_socket_path = resolved_socket
            instance.m_verified_socket_owner = True
            instance.m_requests = ThreadPoolExecutor(
                max_workers=2, thread_name_prefix="codex-ws-request"
            )
            instance.m_reader = threading.Thread(
                target=instance._read_messages, name="codex-ws-reader", daemon=True
            )
            instance.m_reader.start()
            return instance
        except BaseException:
            with suppress(Exception):
                instance.close(timeout=1.0)
            raise

    @property
    def process(self) -> subprocess.Popen[str]:
        """Return the owned child process; never resolve by executable name."""

        if self.m_process is None:
            raise DshAcpProtocolError("Codex app-server process has not started")
        return self.m_process

    @property
    def socket_path(self) -> Path | None:
        """Return the advertised control socket path bound for this process."""

        return self.m_socket_path

    @property
    def diagnostics(self) -> str:
        """Return bounded private stderr diagnostics."""

        return "".join(self.m_diagnostics)

    @property
    def process_birth_token(self) -> str | None:
        """Return the immutable birth identity captured when this child started."""

        return self.m_process_birth_token

    @property
    def healthy(self) -> bool:
        """Report a live owned child process and an open WebSocket reader."""

        with self.m_lock:
            return (
                not self.m_closed
                and self.m_failure is None
                and self.m_websocket is not None
                and self.m_process is not None
                and self.m_process.poll() is None
            )

    def request(
        self,
        method: str,
        params: dict[str, Any],
        *,
        before_write: Callable[[], None] | None = None,
    ) -> Future[dict[str, Any]]:
        """Send one JSON-RPC request once and return its correlated future."""

        with self.m_lock:
            if self.m_failure is not None:
                raise self.m_failure
            request_id = self.m_next_id
            self.m_next_id += 1
            future: Future[dict[str, Any]] = Future()
            self.m_pending[request_id] = future
        try:
            self._write(
                {"jsonrpc": "2.0", "id": request_id, "method": method, "params": params},
                before_write=before_write,
            )
        except _AcpPrewriteRejected as exc:
            with self.m_lock:
                self.m_pending.pop(request_id, None)
            raise exc.m_error from None
        except (OSError, ValueError, WebSocketException, DshAcpProtocolError) as exc:
            self._fail(DshAcpProtocolError(f"Codex WebSocket write failed: {type(exc).__name__}"))
            if before_write is not None:
                raise DshAcpProtocolError("Codex WebSocket request write did not finish") from None
        return future

    def notify(self, method: str, params: dict[str, Any]) -> None:
        """Send one JSON-RPC notification without claiming admission or settlement."""

        try:
            self._write({"jsonrpc": "2.0", "method": method, "params": params})
        except (OSError, ValueError, WebSocketException, DshAcpProtocolError) as exc:
            failure = DshAcpProtocolError(
                f"Codex WebSocket notification write failed: {type(exc).__name__}"
            )
            self._fail(failure)
            raise failure from None

    def next_notification(self, *, timeout: float = 0.0) -> dict[str, Any] | None:
        """Read one queued notification independently of outstanding requests."""

        try:
            return self.m_notifications.get(timeout=timeout)
        except queue.Empty:
            return None

    def close(self, *, timeout: float = 2.0) -> None:
        """Close the WebSocket connection and reap the exact owned process tree."""

        with self.m_lock:
            self.m_closed = True
        process = self.m_process
        ws = self.m_websocket
        self.m_websocket = None
        if process is not None:
            self._capture_owned_processes()
        try:
            if ws is not None:
                with suppress(OSError, WebSocketException):
                    ws.close_timeout = (
                        min(ws.close_timeout, timeout) if ws.close_timeout is not None else timeout
                    )
                    ws.close()
            if process is not None:
                if process.poll() is None:
                    self._signal_owned_group(signal.SIGTERM)
                    try:
                        process.wait(timeout=timeout)
                    except subprocess.TimeoutExpired:
                        self._signal_owned_group(signal.SIGKILL)
                        process.wait(timeout=timeout)
                self._signal_owned_group(signal.SIGKILL)
            readers = (self.m_reader, self.m_stderr_reader)
            for reader in readers:
                if reader is not None and reader is not threading.current_thread():
                    reader.join(timeout=timeout)
            if any(
                reader is not None
                and reader is not threading.current_thread()
                and reader.is_alive()
                for reader in readers
            ):
                raise DshAcpProtocolError("Codex WebSocket stream cleanup did not settle")
            if process is not None and process.stderr is not None:
                with suppress(OSError, ValueError):
                    process.stderr.close()
            if (
                self.m_verified_socket_owner
                and self.m_socket_path is not None
                and os.path.lexists(self.m_socket_path)
            ):
                with suppress(OSError):
                    self.m_socket_path.unlink()
        except subprocess.TimeoutExpired as exc:
            raise DshAcpProtocolError("Codex app-server process cleanup did not settle") from exc
        finally:
            if self.m_requests is not None:
                self.m_requests.shutdown(wait=False, cancel_futures=True)
            self._fail(DshAcpProtocolError("Codex WebSocket connection closed"))

    def _connect_when_ready(
        self,
        *,
        target_socket: Path,
        expected_uid: int,
        startup_timeout: float,
    ) -> tuple[ClientConnection, Path]:
        """Await control socket publication, connect via WebSocket, and verify peer identity."""

        assert self.m_process is not None
        assert self.m_process_birth_token is not None
        deadline = time.monotonic() + startup_timeout
        while True:
            self._verify_child_alive()
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise DshAcpProtocolError(
                    "Timed out waiting for Codex app-server control socket readiness"
                )
            if not os.path.lexists(target_socket):
                time.sleep(min(_STARTUP_POLL_INTERVAL, remaining))
                continue
            try:
                resolved = target_socket.resolve(strict=True)
                entry = os.lstat(resolved)
            except OSError:
                time.sleep(min(_STARTUP_POLL_INTERVAL, remaining))
                continue
            if not stat.S_ISSOCK(entry.st_mode):
                raise DshAcpProtocolError("Codex app-server control path is not a Unix socket")
            if entry.st_uid != expected_uid:
                raise DshAcpProtocolError(
                    "Codex app-server control socket is owned by an unexpected user"
                )
            ws: ClientConnection | None = None
            try:
                ws = unix_connect(
                    str(resolved),
                    uri=_UDS_WEBSOCKET_URI,
                    origin=None,
                    compression=None,
                    open_timeout=remaining,
                    close_timeout=1.0,
                    max_size=_MAX_RPC_LINE,
                )
            except (FileNotFoundError, ConnectionRefusedError):
                time.sleep(min(_STARTUP_POLL_INTERVAL, max(0.0, deadline - time.monotonic())))
                continue
            except (InvalidHandshake, InvalidStatus) as exc:
                raise DshAcpProtocolError(
                    f"Codex app-server WebSocket handshake failed: {type(exc).__name__}"
                ) from exc
            except (OSError, TimeoutError, WebSocketException) as exc:
                if time.monotonic() >= deadline:
                    raise DshAcpProtocolError(
                        f"Codex app-server WebSocket connect failed: {type(exc).__name__}"
                    ) from exc
                time.sleep(min(_STARTUP_POLL_INTERVAL, max(0.0, deadline - time.monotonic())))
                continue

            try:
                self._verify_child_alive()
                self._verify_peer_process(ws.socket, expected_uid=expected_uid)
            except BaseException:
                with suppress(OSError, WebSocketException):
                    ws.close()
                raise
            return ws, resolved

    def _verify_child_alive(self) -> None:
        """Confirm the spawned child is still running with its original birth identity."""

        process = self.process
        if process.poll() is not None:
            raise DshAcpProtocolError(
                "Codex app-server exited before its control socket became ready"
            )
        if _dispatch_origin_birth_token(process.pid) != self.m_process_birth_token:
            raise DshAcpProtocolError("Codex app-server process identity changed during startup")

    def _verify_peer_process(self, connection: socket.socket, *, expected_uid: int) -> None:
        """Confirm the socket listener belongs to our owned child process tree."""

        self._capture_owned_processes()
        peer_pid, peer_uid = _unix_peer_credentials(connection)
        expected_birth = self.m_owned_processes.get(peer_pid)
        if (
            peer_uid != expected_uid
            or expected_birth is None
            or _dispatch_origin_birth_token(peer_pid) != expected_birth
        ):
            raise DshAcpProtocolError(
                "Codex app-server control socket belongs to an unverified peer process"
            )

    def _capture_owned_processes(self) -> None:
        """Snapshot native descendants while their original ancestry is verifiable."""

        if self.m_process is None or self.m_process_birth_token is None:
            return
        leader = self.m_process.pid
        expected = self.m_process_birth_token
        original = _read_process_lineage(leader)
        if original is not None and original[3] != expected:
            return
        roots = {
            pid
            for pid, birth in self.m_owned_processes.items()
            if _dispatch_origin_birth_token(pid) == birth
        }
        if original is not None:
            roots.add(leader)
        if not roots:
            return
        try:
            entries = list(Path("/proc").iterdir())
        except OSError:
            return
        observed = {
            int(path.name): identity
            for path in entries
            if path.name.isdigit()
            if (identity := _read_process_lineage(int(path.name))) is not None
        }
        owned = set(roots)
        while True:
            descendants = {pid for pid, identity in observed.items() if identity[0] in owned}
            if descendants.issubset(owned):
                break
            owned.update(descendants)
        if original is not None and original[1:3] == (leader, leader):
            owned.update(
                pid for pid, identity in observed.items() if identity[1:3] == (leader, leader)
            )
        for pid in owned:
            if pid in observed:
                self.m_owned_processes[pid] = observed[pid][3]

    def _signal_owned_group(self, signum: int) -> bool:
        """Signal the original process group or captured descendants, never a reused PID."""

        if self.m_process is None:
            return False
        self._capture_owned_processes()
        leader = self.m_process.pid
        original = _read_process_lineage(leader)
        group_signalled = False
        if (
            self.m_process_birth_token is not None
            and original is not None
            and original[3] == self.m_process_birth_token
            and original[1:3] == (leader, leader)
        ):
            try:
                os.killpg(leader, signum)
                group_signalled = True
            except ProcessLookupError:
                pass
        signalled = group_signalled
        for pid, birth in tuple(self.m_owned_processes.items()):
            if _dispatch_origin_birth_token(pid) != birth:
                continue
            identity = _read_process_lineage(pid)
            if group_signalled and identity is not None and identity[1] == leader:
                continue
            try:
                os.kill(pid, signum)
                signalled = True
            except ProcessLookupError:
                pass
        return signalled

    def _write(
        self, frame: dict[str, Any], *, before_write: Callable[[], None] | None = None
    ) -> None:
        """Serialize outbound WebSocket text frames with optional pre-write fencing."""

        if self.m_framing == "codex":
            frame = {key: value for key, value in frame.items() if key != "jsonrpc"}
        encoded = json.dumps(frame, ensure_ascii=False, allow_nan=False)
        with self.m_write_lock:
            ws = self.m_websocket
            if ws is None or self.m_closed:
                raise DshAcpProtocolError("Codex WebSocket transport is closed")
            if before_write is not None:
                if not self.healthy:
                    raise DshAcpProtocolError("Codex WebSocket connection is not available")
                try:
                    before_write()
                except Exception as exc:
                    raise _AcpPrewriteRejected(exc) from exc
            ws.send(encoded, text=True)

    def _read_messages(self) -> None:
        """Route inbound WebSocket text frames until closure or protocol error."""

        ws = self.m_websocket
        assert ws is not None
        try:
            while True:
                raw = ws.recv()
                if not isinstance(raw, str):
                    raise DshAcpProtocolError("Codex WebSocket peer sent a non-text frame")
                encoded_size = len(raw.encode("utf-8"))
                if encoded_size > _MAX_RPC_LINE:
                    raise DshAcpProtocolError("Native RPC frame exceeds its bound")
                if self.m_frame_sink is not None:
                    self.m_frame_sink(raw)
                frame = json.loads(raw, parse_constant=_reject_nonfinite)
                if not isinstance(frame, dict) or (
                    (self.m_framing == "acp" and frame.get("jsonrpc") != "2.0")
                    or (self.m_framing == "codex" and "jsonrpc" in frame)
                ):
                    raise DshAcpProtocolError("Invalid native JSON-RPC envelope")
                self._route(frame, encoded_size)
        except ConnectionClosed:
            self._fail(DshAcpProtocolError("Codex WebSocket closed before connection shutdown"))
        except (OSError, ValueError, WebSocketException, DshAcpProtocolError) as exc:
            self._fail(
                DshAcpProtocolError(f"Codex WebSocket protocol failure: {type(exc).__name__}")
            )

    def _route(self, frame: dict[str, Any], size: int) -> None:
        """Route notifications, server-initiated requests, and correlated responses."""

        if "method" in frame:
            if not isinstance(frame["method"], str) or not isinstance(
                frame.get("params", {}), dict
            ):
                raise DshAcpProtocolError("Invalid JSON-RPC method or parameters")
            if "id" in frame:
                if type(frame["id"]) not in (str, int):
                    raise DshAcpProtocolError("Invalid JSON-RPC server request ID")
                assert self.m_requests is not None
                if not self.m_request_slots.acquire(blocking=False):
                    raise DshAcpProtocolError("JSON-RPC reverse request capacity exceeded")
                try:
                    pending_response = self.m_requests.submit(self._answer_request, frame)
                except RuntimeError:
                    self.m_request_slots.release()
                    raise DshAcpProtocolError("JSON-RPC reverse request worker is closed") from None
                pending_response.add_done_callback(lambda _: self.m_request_slots.release())
            elif self.m_notification_sink is not None:
                self.m_notification_sink(frame, size)
            elif self.m_retain_notifications:
                self.m_notifications.put(frame)
            return
        request_id = frame.get("id")
        if type(request_id) is not int or (("result" in frame) == ("error" in frame)):
            raise DshAcpProtocolError("Invalid JSON-RPC response")
        with self.m_lock:
            future = self.m_pending.pop(request_id, None)
        if future is None:
            raise DshAcpProtocolError("Uncorrelated JSON-RPC response")
        if future.cancelled():
            return
        if "error" in frame:
            error = frame["error"]
            if not isinstance(error, dict):
                future.set_exception(DshAcpProtocolError("Invalid JSON-RPC error"))
            else:
                future.set_exception(DshAcpRequestError(error, secret_values=self.m_secret_values))
        elif frame["result"] is None:
            future.set_result({})
        elif not isinstance(frame["result"], dict):
            future.set_exception(DshAcpProtocolError("Invalid JSON-RPC result"))
        else:
            future.set_result(frame["result"])

    def _answer_request(self, frame: dict[str, Any]) -> None:
        """Handle server-initiated requests on a worker thread, allowing deferred replies."""

        request_id: ServerRequestId = frame["id"]
        response: dict[str, Any] = {"jsonrpc": "2.0", "id": request_id}
        if self.m_server_request_handler is None and self.m_request_handler is None:
            response["error"] = {"code": -32601, "message": "Unsupported ACP client request"}
        else:
            try:
                if self.m_server_request_handler is not None:
                    outcome = self.m_server_request_handler(
                        request_id, frame["method"], frame.get("params", {})
                    )
                else:
                    assert self.m_request_handler is not None
                    outcome = self.m_request_handler(frame["method"], frame.get("params", {}))
            except NotImplementedError:
                response["error"] = {"code": -32601, "message": "Unsupported ACP client request"}
            except Exception:
                response["error"] = {"code": -32603, "message": "ACP client request refused"}
            else:
                if outcome is SERVER_REQUEST_PENDING:
                    return
                response["result"] = outcome
        try:
            self._write(response)
        except (OSError, ValueError, WebSocketException, DshAcpProtocolError):
            self._fail(DshAcpProtocolError("Codex WebSocket client response could not be written"))

    def _read_stderr(self) -> None:
        """Continuously drain child stderr so pipe backpressure cannot stall the server."""

        stream = self.process.stderr
        assert stream is not None
        try:
            for line in stream:
                self.m_diagnostics.append(line[-4096:])
                if self.m_stderr_sink is not None:
                    self.m_stderr_sink(line)
        except (OSError, ValueError):
            self._fail(DshAcpProtocolError("Codex app-server diagnostic stream failed"))

    def _fail(self, error: DshAcpProtocolError) -> None:
        """Permanently fail the transport and wake every unresolved caller."""

        with self.m_lock:
            if self.m_failure is None:
                self.m_failure = error
            pending = list(self.m_pending.values())
            self.m_pending.clear()
        for future in pending:
            if not future.done():
                future.set_exception(error)


def _resolve_target_socket(env: Mapping[str, str], socket_path: Path | None) -> Path:
    """Resolve the owner-private control socket path from explicit arg or CODEX_HOME."""

    if socket_path is not None:
        if not socket_path.is_absolute():
            raise DshAcpProtocolError("Codex app-server control socket path must be absolute")
        return socket_path
    raw_home = env.get("CODEX_HOME")
    if not raw_home or not Path(raw_home).is_absolute():
        raise DshAcpProtocolError("Codex Unix WebSocket transport requires an absolute CODEX_HOME")
    return codex_control_socket_path(Path(raw_home))


def _validate_clean_socket_target(target_socket: Path, *, expected_uid: int) -> None:
    """Reject any pre-existing foreign listener, socket, symlink, or unsafe socket directory."""

    socket_dir = target_socket.parent
    if os.path.lexists(socket_dir):
        try:
            dir_stat = os.lstat(socket_dir)
        except OSError as exc:
            raise DshAcpProtocolError("Codex control socket directory is inaccessible") from exc
        if (
            not stat.S_ISDIR(dir_stat.st_mode)
            or dir_stat.st_uid != expected_uid
            or (dir_stat.st_mode & 0o022) != 0
        ):
            raise DshAcpProtocolError(
                "Codex app-server control socket directory is not owner-private"
            )
    if os.path.lexists(target_socket):
        if _probe_active_listener(target_socket):
            raise DshAcpProtocolError(
                "Another Codex app-server listener is already active in this CODEX_HOME"
            )
        raise DshAcpProtocolError(
            "Pre-existing file or socket already occupies the Codex app-server control socket path"
        )


def _probe_active_listener(target_socket: Path) -> bool:
    """Check whether a live Unix-domain listener currently accepts connections at target_socket."""

    try:
        resolved = target_socket.resolve(strict=True)
        entry = os.lstat(resolved)
        if not stat.S_ISSOCK(entry.st_mode):
            return False
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as probe:
            probe.settimeout(0.2)
            probe.connect(str(resolved))
        return True
    except OSError:
        return False
