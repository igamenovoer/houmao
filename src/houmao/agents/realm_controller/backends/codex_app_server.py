"""Persistent owner-private Codex app-server with exact thread and turn control."""

from __future__ import annotations

from collections import deque
from concurrent.futures import Future
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import UTC, datetime
import fcntl
import json
import os
from pathlib import Path
import stat
import threading
import time
from typing import Any, Literal, TextIO
from uuid import UUID

from packaging.version import InvalidVersion, Version

from houmao.agents.launch_policy import LaunchPolicyError, validate_packaged_tool_version
from houmao.agents.launch_policy.models import OperatorPromptMode
from houmao.agents.model_selection import ModelConfig
from houmao.agents.realm_controller.backends.codex_model_input import codex_trace_root
from houmao.agents.realm_controller.backends.codex_unix_ws import CodexUnixWebSocketConnection
from houmao.agents.realm_controller.backends.dsh_acp_connection import (
    DshAcpConnection,
    DshAcpProtocolError,
    DshAcpRequestError,
)
from houmao.agents.realm_controller.backends.jsonrpc_transport import (
    SERVER_REQUEST_PENDING,
    JsonRpcTransport,
    JsonRpcTransportFactory,
    ServerRequestId,
    ServerRequestOutcome,
)
from houmao.agents.realm_controller.backends.service_activity import (
    DEFAULT_CANCEL_SETTLEMENT_TIMEOUT_SECONDS,
    ServiceActivityPhase,
    ServiceActivityTracker,
    ServiceTimeoutReason,
    service_timeout_event,
)
from houmao.agents.realm_controller.backends.service_runtime import (
    ServiceOperationContext,
    ServiceOutcome,
    ServiceOwnerConfig,
    ServicePromptResult,
    write_service_record,
)
from houmao.agents.realm_controller.errors import (
    BackendExecutionError,
    ServiceStartupCheck,
    ServiceStartupCompatibilityError,
)
from houmao.agents.realm_controller.managed_control import ManagedControlObservationV1
from houmao.agents.realm_controller.models import SessionEvent
from houmao.agents.realm_controller.usage_collection import complete_file_position
from houmao.agents.realm_controller.usage_store import UsageStoreError
from houmao.agents.realm_controller.usage_support import UsageService, persist_terminal_evidence
from houmao.cao.no_proxy import inject_loopback_no_proxy_env


MIN_CODEX_APP_SERVER_VERSION = Version("0.170.0")
_ARGUMENTS = ("app-server", "--listen", "stdio://")
_UNIX_ARGUMENTS = ("app-server", "--listen", "unix://")
_SETUP_TIMEOUT = 10.0
_WRITE_TIMEOUT = 5.0
_HANDLE_TIMEOUT = 20.0
_INTERRUPT_TIMEOUT = DEFAULT_CANCEL_SETTLEMENT_TIMEOUT_SECONDS
_MAX_QUEUED_EVENTS = 256
_MAX_EVENT_BUFFER = 4 * 1024 * 1024
_MAX_ITEMS = 256
_MAX_ITEM_CHARS = 128 * 1024
_MAX_ROLLOUT_META = 4 * 1024 * 1024
_SANDBOX_POLICY_TYPES = {
    "read-only": "readOnly",
    "workspace-write": "workspaceWrite",
    "danger-full-access": "dangerFullAccess",
}
_TERMINAL_OUTCOMES: dict[str, ServiceOutcome] = {
    "completed": "completed",
    "failed": "failed",
    "interrupted": "interrupted",
}
_TURN_NOTIFICATIONS = frozenset(
    {
        "turn/started",
        "turn/completed",
        "item/started",
        "item/completed",
        "item/agentMessage/delta",
        "item/reasoning/summaryTextDelta",
        "item/reasoning/textDelta",
    }
)
_TOOL_ITEMS = frozenset(
    {"commandExecution", "fileChange", "mcpToolCall", "dynamicToolCall", "collabAgentToolCall"}
)
_INTERACTIVE_SERVER_REQUESTS = frozenset(
    {
        "item/commandExecution/requestApproval",
        "item/fileChange/requestApproval",
        "item/permissions/requestApproval",
        "item/tool/requestUserInput",
    }
)


class _CodexSteerRaceError(DshAcpProtocolError):
    """Signal that ``turn/start`` steered a known foreign or retired turn."""

    def __init__(self, raced_turn_id: str) -> None:
        """Capture the foreign or retired turn identity returned by Codex."""

        super().__init__("Codex app-server turn/start returned a known foreign or retired turn")
        self.m_raced_turn_id: str = raced_turn_id

    @property
    def raced_turn_id(self) -> str:
        """Return the foreign or retired turn identifier returned by ``turn/start``."""

        return self.m_raced_turn_id


@dataclass
class _PendingApproval:
    """One interactive Codex server request awaiting external human resolution."""

    request_id: ServerRequestId
    method: str
    turn_id: str
    tracked_in_activity: bool = False


@dataclass
class _ActiveTurn:
    """One reserved request and its response-correlated event buffer."""

    operation: ServiceOperationContext
    turn_index: int
    authorized: bool = False
    native_turn_id: str | None = None
    hinted_turn_id: str | None = None
    has_client_message: bool = False
    cancelling: bool = False
    cancel_deadline: float | None = None
    timeout_reason: ServiceTimeoutReason | None = None
    timeout_seconds: float | None = None
    terminal: ServiceOutcome | None = None
    rollout_baseline_offset: int = 0
    notifications: deque[tuple[dict[str, Any], int]] = field(default_factory=deque)
    buffered: int = 0
    completed_items: set[str] = field(default_factory=set)
    started_tools: set[str] = field(default_factory=set)
    assistant_deltas: dict[str, str] = field(default_factory=dict)
    events: list[SessionEvent] = field(default_factory=list)


class CodexAppServerProvider:
    """Own one persistent Codex child, one native thread and its managed turn."""

    def __init__(
        self,
        config: ServiceOwnerConfig,
        *,
        multi_client: bool | None = None,
        operator_prompt_mode: OperatorPromptMode | None = None,
        transport_factory: JsonRpcTransportFactory | None = None,
    ) -> None:
        """Bind expected owner identity before starting its child."""

        metadata = config.metadata.get("codex_app_server")
        resolved_multi_client = (
            bool(multi_client)
            if multi_client is not None
            else (
                str(config.backend) == "codex_app_server_tui"
                or (isinstance(metadata, dict) and metadata.get("multi_client") is True)
                or tuple(config.arguments) == _UNIX_ARGUMENTS
            )
        )
        resolved_prompt_mode: OperatorPromptMode = "unattended"
        if operator_prompt_mode is not None:
            if operator_prompt_mode not in ("as_is", "unattended"):
                raise BackendExecutionError("Codex app-server operator prompt mode is invalid")
            resolved_prompt_mode = operator_prompt_mode
        elif isinstance(metadata, dict):
            raw_mode = metadata.get("operator_prompt_mode")
            if raw_mode in ("as_is", "unattended"):
                resolved_prompt_mode = raw_mode

        self.m_config: ServiceOwnerConfig = config
        self.m_multi_client: bool = resolved_multi_client
        self.m_explicit_operator_prompt_mode: OperatorPromptMode | None = operator_prompt_mode
        self.m_operator_prompt_mode: OperatorPromptMode = resolved_prompt_mode
        self.m_transport_factory: JsonRpcTransportFactory | None = transport_factory
        self.m_home: Path = config.home_path.resolve()
        self.m_workspace: Path = config.working_directory.resolve()
        self.m_thread_id: str = ""
        self.m_thread_status: str = "unknown"
        self.m_rollout: Path | None = None
        self.m_connection: JsonRpcTransport | None = None
        self.m_stderr: TextIO | None = None
        self.m_home_lock: int | None = None
        self.m_condition: threading.Condition = threading.Condition()
        self.m_active: _ActiveTurn | None = None
        self.m_external_turn_id: str | None = None
        self.m_external_turns: deque[str] = deque(maxlen=256)
        self.m_completed_external_turns: deque[str] = deque(maxlen=256)
        self.m_pending_approvals: dict[ServerRequestId, _PendingApproval] = {}
        self.m_resolved_server_requests: deque[ServerRequestId] = deque(maxlen=256)
        self.m_retired_turns: deque[str] = deque(maxlen=256)
        self.m_turn_index: int = 0
        self.m_available: bool = False
        self.m_activity: ServiceActivityTracker = ServiceActivityTracker()

    def start(self) -> None:
        """Verify the selected executable and establish its exact native thread."""

        config = self.m_config
        if config.environment.get("CODEX_HOME") != str(self.m_home):
            raise BackendExecutionError("Codex service requires the owned private CODEX_HOME")
        arguments = tuple(config.arguments)
        if self.m_transport_factory is not None:
            if arguments not in (_ARGUMENTS, _UNIX_ARGUMENTS):
                raise BackendExecutionError(
                    "Codex service requires a supported private app-server launch"
                )
        elif self.m_multi_client:
            if arguments != _UNIX_ARGUMENTS:
                raise BackendExecutionError(
                    "Codex structured TUI requires the owned private unix:// launch"
                )
        elif arguments != _ARGUMENTS:
            raise BackendExecutionError("Codex service requires the owned private stdio launch")

        metadata = config.metadata.get("codex_app_server")
        if not isinstance(metadata, dict):
            raise ServiceStartupCompatibilityError(ServiceStartupCheck.CODEX_EXECUTABLE_VERSION)
        if self.m_explicit_operator_prompt_mode is None:
            raw_mode = metadata.get("operator_prompt_mode")
            if raw_mode is None:
                self.m_operator_prompt_mode = "unattended"
            elif raw_mode in ("as_is", "unattended"):
                self.m_operator_prompt_mode = raw_mode
            else:
                raise BackendExecutionError("Codex app-server operator prompt mode is invalid")

        detected_version = metadata.get("detected_version")
        policy_backend: Literal["codex_app_server", "codex_app_server_tui"] = (
            "codex_app_server_tui" if self.m_multi_client else "codex_app_server"
        )
        try:
            expected_version = validate_packaged_tool_version(
                tool="codex",
                backend=policy_backend,
                version=detected_version if isinstance(detected_version, str) else None,
            )
            parsed_expected = Version(expected_version.raw)
        except (LaunchPolicyError, InvalidVersion) as exc:
            raise ServiceStartupCompatibilityError(
                ServiceStartupCheck.CODEX_EXECUTABLE_VERSION
            ) from exc
        if parsed_expected < MIN_CODEX_APP_SERVER_VERSION:
            raise ServiceStartupCompatibilityError(ServiceStartupCheck.CODEX_EXECUTABLE_VERSION)

        self.m_home_lock = os.open(
            self.m_home / ".houmao-codex-service.lock",
            os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW,
            0o600,
        )
        try:
            fcntl.flock(self.m_home_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise BackendExecutionError("Codex home already has a service owner") from None
        stderr_fd = os.open(
            config.root / "provider-stderr.log", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600
        )
        self.m_stderr = os.fdopen(stderr_fd, "w", buffering=1, encoding="utf-8")
        environment = dict(config.environment)
        trace_root = codex_trace_root(environment)
        trace_started_at_ms = time.time_ns() // 1_000_000
        inject_loopback_no_proxy_env(environment)
        transport_factory: JsonRpcTransportFactory = (
            self.m_transport_factory
            if self.m_transport_factory is not None
            else (
                CodexUnixWebSocketConnection.from_command
                if self.m_multi_client
                else DshAcpConnection.from_command
            )
        )
        try:
            self.m_connection = transport_factory(
                [config.executable, *config.arguments],
                cwd=self.m_workspace,
                env=environment,
                server_request_handler=self._answer_native_request,
                notification_sink=self._receive,
                stderr_sink=self._diagnostic_line,
                retain_notifications=False,
                write_timeout=_WRITE_TIMEOUT,
                framing="codex",
            )
        except DshAcpProtocolError as exc:
            raise BackendExecutionError(str(exc)) from exc
        try:
            initialized = self._call(
                "initialize",
                {
                    "clientInfo": {"name": "houmao", "version": "1"},
                    "capabilities": {"experimentalApi": False},
                },
            )
            version = _check_handshake(initialized, self.m_home, parsed_expected)
            self._connection().notify("initialized", {})
        except (DshAcpProtocolError, DshAcpRequestError, TimeoutError) as exc:
            raise ServiceStartupCompatibilityError(ServiceStartupCheck.CODEX_INITIALIZE) from exc
        try:
            self._bind_thread(config, metadata)
        except ServiceStartupCompatibilityError:
            raise
        except (
            BackendExecutionError,
            DshAcpProtocolError,
            DshAcpRequestError,
            TimeoutError,
        ) as exc:
            raise ServiceStartupCompatibilityError(ServiceStartupCheck.CODEX_THREAD) from exc
        birth = self.process_birth_token
        if birth is None:
            raise BackendExecutionError("Codex app-server process birth identity is unavailable")
        write_service_record(
            config.root / "codex-app-server-binding.json",
            {
                "version": 1,
                "agent_id": config.agent_id,
                "runtime_session_id": config.runtime_session_id,
                "generation_id": config.generation_id,
                "service_incarnation": config.service_incarnation,
                "native_session_id": self.m_thread_id,
                "process_id": self.process_id,
                "process_birth_token": birth,
                "tool_version": version,
                "working_directory": str(self.m_workspace),
                "rollout_path": str(self.m_rollout) if self.m_rollout else None,
                "rollout_trace_root": str(trace_root) if trace_root is not None else None,
                "rollout_trace_started_at_ms": trace_started_at_ms,
            },
        )
        self.m_available = True

    def _bind_thread(self, config: ServiceOwnerConfig, metadata: dict[str, Any]) -> None:
        """Create or resume a durable thread within the exact home and workspace."""

        parameters: dict[str, Any] = {}
        native_config = metadata.get("thread_config")
        if isinstance(native_config, dict) and native_config:
            parameters["config"] = native_config
        if config.role_prompt:
            parameters["developerInstructions"] = config.role_prompt
        permissions = metadata.get("permissions", {})
        if not isinstance(permissions, dict):
            raise BackendExecutionError("Codex app-server launch permissions are invalid")
        approval_policy = permissions.get("approval_policy")
        sandbox_mode = permissions.get("sandbox_mode")
        if self.m_multi_client and self.m_operator_prompt_mode == "unattended":
            if approval_policy is None:
                approval_policy = "never"
            elif approval_policy != "never":
                raise BackendExecutionError(
                    "Codex app-server TUI unattended mode requires approvalPolicy='never'"
                )
            if sandbox_mode is None:
                sandbox_mode = "danger-full-access"
            elif sandbox_mode != "danger-full-access":
                raise BackendExecutionError(
                    "Codex app-server TUI unattended mode requires sandbox='danger-full-access'"
                )
        if approval_policy is not None:
            if approval_policy not in ("never", "on-request", "untrusted"):
                raise BackendExecutionError("Codex app-server approval policy is invalid")
            parameters["approvalPolicy"] = approval_policy
        if sandbox_mode is not None:
            if not isinstance(sandbox_mode, str) or sandbox_mode not in _SANDBOX_POLICY_TYPES:
                raise BackendExecutionError("Codex app-server sandbox mode is invalid")
            parameters["sandbox"] = sandbox_mode
        expected = config.session_id
        prior_rollout: Path | None = None
        if expected is None:
            parameters.update(cwd=str(self.m_workspace), ephemeral=False)
            response = self._call("thread/start", parameters)
        else:
            exact = _uuid(expected)
            if exact is None:
                raise BackendExecutionError("Codex app-server exact thread identity is invalid")
            historical = self._call("thread/read", {"threadId": exact, "includeTurns": False})
            _, prior_rollout, state = self._thread(historical, expected=exact)
            if state == "active" or not _rollout_matches(prior_rollout, exact, self.m_workspace):
                raise ServiceStartupCompatibilityError(ServiceStartupCheck.CODEX_ROLLOUT)
            parameters.update(threadId=exact, excludeTurns=True)
            response = self._call("thread/resume", parameters)
        thread_id, rollout, state = self._thread(response, expected=expected)
        if not _is_workspace(response.get("cwd"), self.m_workspace) or state != "idle":
            raise ServiceStartupCompatibilityError(ServiceStartupCheck.CODEX_THREAD)
        if prior_rollout is not None and rollout != prior_rollout:
            raise ServiceStartupCompatibilityError(ServiceStartupCheck.CODEX_ROLLOUT)
        if approval_policy is not None and response.get("approvalPolicy") != approval_policy:
            raise ServiceStartupCompatibilityError(ServiceStartupCheck.CODEX_APPROVAL)
        if sandbox_mode is not None:
            sandbox = response.get("sandbox")
            if (
                not isinstance(sandbox, dict)
                or sandbox.get("type") != _SANDBOX_POLICY_TYPES[sandbox_mode]
            ):
                raise ServiceStartupCompatibilityError(ServiceStartupCheck.CODEX_SANDBOX)
        if isinstance(native_config, dict):
            for key, native_key in (("model", "model"), ("model_provider", "modelProvider")):
                value = native_config.get(key)
                if isinstance(value, str) and response.get(native_key) != value:
                    raise ServiceStartupCompatibilityError(ServiceStartupCheck.CODEX_MODEL)
        self.m_thread_id = thread_id
        self.m_thread_status = state
        self.m_rollout = rollout

    def _thread(self, response: dict[str, Any], *, expected: str | None) -> tuple[str, Path, str]:
        """Check native thread identity, cwd, persistence, and its bounded status."""

        thread = response.get("thread")
        if not isinstance(thread, dict):
            raise DshAcpProtocolError("Codex app-server did not return a native thread")
        actual = _uuid(thread.get("id"))
        status = thread.get("status")
        state = status.get("type") if isinstance(status, dict) else None
        if (
            actual is None
            or (expected is not None and actual != expected)
            or not _is_workspace(thread.get("cwd"), self.m_workspace)
            or thread.get("ephemeral") is not False
            or state not in ("idle", "active", "notLoaded", "systemError")
        ):
            raise BackendExecutionError("Codex app-server thread binding does not match the owner")
        path = _rollout_path(thread.get("path"), home=self.m_home, thread_id=actual)
        if path is None:
            raise BackendExecutionError("Codex app-server thread rollout is outside its owned home")
        return actual, path, state

    @property
    def native_session_id(self) -> str:
        """Return the verified Codex thread used as the native session identity."""

        return self.m_thread_id

    @property
    def process_id(self) -> int:
        """Return the exact worker captured by the private transport."""

        return self._connection().process.pid

    @property
    def process_birth_token(self) -> str | None:
        """Return the worker birth identity for managed cleanup."""

        return self._connection().process_birth_token

    @property
    def multi_client(self) -> bool:
        """Return whether this provider operates in multi-client structured TUI mode."""

        return self.m_multi_client

    @property
    def operator_prompt_mode(self) -> OperatorPromptMode:
        """Return the active operator prompt posture (``unattended`` or ``as_is``)."""

        return self.m_operator_prompt_mode

    @property
    def thread_status(self) -> str:
        """Return the latest observed native thread status."""

        with self.m_condition:
            return self.m_thread_status

    @property
    def external_turn_id(self) -> str | None:
        """Return the active foreign turn identifier started outside Houmao, if any."""

        with self.m_condition:
            return self.m_external_turn_id

    @property
    def approval_pending(self) -> bool:
        """Return whether interactive approvals are waiting for human resolution."""

        with self.m_condition:
            return bool(self.m_pending_approvals)

    @property
    def pending_approval_request_ids(self) -> tuple[ServerRequestId, ...]:
        """Return currently unresolved interactive approval request identifiers."""

        with self.m_condition:
            return tuple(self.m_pending_approvals)

    @property
    def activity_phase(self) -> ServiceActivityPhase | None:
        """Return the current activity phase including pending human approval waits."""

        with self.m_condition:
            if self.m_pending_approvals:
                return "awaiting_permission"
            snapshot = self.m_activity.snapshot if self.m_active is not None else None
            return snapshot.phase if snapshot is not None else None

    def _connection_ready_locked(self) -> bool:
        """Evaluate connection readiness under ``m_condition`` without deadlocking."""

        if not self.m_available or self.m_connection is None or not self.m_connection.healthy:
            return False
        if self.m_active is not None:
            return True
        if self.m_multi_client:
            return self.m_thread_status in ("idle", "active")
        return self.m_thread_status == "idle"

    def _can_accept_prompt_locked(self) -> bool:
        """Evaluate whether a fresh managed prompt may enter preflight under ``m_condition``."""

        return (
            self._connection_ready_locked()
            and self.m_active is None
            and self.m_external_turn_id is None
            and self.m_thread_status == "idle"
            and not self.m_pending_approvals
        )

    @property
    def connection_ready(self) -> bool:
        """Report a live connection and a usable native thread."""

        with self.m_condition:
            return self._connection_ready_locked()

    @property
    def can_accept_prompt_now(self) -> bool:
        """Report whether the bound thread is connected, idle, and free of pending approvals."""

        with self.m_condition:
            return self._can_accept_prompt_locked()

    def observe(self) -> ManagedControlObservationV1:
        """Project current native connection, turn, approval, and activity state."""

        with self.m_condition:
            ready = self._connection_ready_locked()
            active = self.m_active
            external_turn_id = self.m_external_turn_id
            approval_pending = bool(self.m_pending_approvals)
            snapshot = self.m_activity.snapshot if active is not None else None
            active_request_id = active.operation.request_id if active is not None else None
            active_turn_id = active.native_turn_id if active is not None else external_turn_id
            phase: ServiceActivityPhase | None = (
                "awaiting_permission"
                if approval_pending
                else (snapshot.phase if snapshot is not None else None)
            )
            can_accept = self._can_accept_prompt_locked()
            return ManagedControlObservationV1(
                source="tui_native" if self.m_multi_client else "service_native",
                freshness="current" if ready else "unknown",
                observed_at_utc=datetime.now(UTC).isoformat(timespec="microseconds"),
                owner_available=True,
                connection_ready=ready,
                can_accept_prompt_now=can_accept,
                service_incarnation=self.m_config.service_incarnation,
                native_session_id=self.m_thread_id or None,
                active_request_id=active_request_id,
                active_turn_id=active_turn_id,
                approval_pending=approval_pending if self.m_multi_client else None,
                activity_phase=phase,
                last_activity_at_utc=(
                    snapshot.last_activity_at_utc if snapshot is not None else None
                ),
                activity_sequence=(snapshot.activity_sequence if snapshot is not None else None),
                active_tool_count=(snapshot.active_tool_count if snapshot is not None else None),
            )

    def prompt(
        self,
        prompt: str,
        *,
        execution_model: ModelConfig | None,
        operation: ServiceOperationContext,
    ) -> ServicePromptResult:
        """Submit exactly one input and wait for its verified terminal notification."""

        if execution_model is not None and not execution_model.is_empty():
            raise BackendExecutionError(
                "Codex service per-prompt execution overrides are unsupported"
            )
        if not prompt.strip():
            raise BackendExecutionError("Codex service requires non-empty prompt text")
        with self.m_condition:
            if not self._can_accept_prompt_locked():
                raise BackendExecutionError("Codex app-server is unavailable or busy")
            self.m_turn_index += 1
            active = _ActiveTurn(operation, self.m_turn_index)
            self.m_active = active
        began = time.monotonic()
        try:
            self._verify_idle()
            birth = self.process_birth_token
            if birth is None:
                raise BackendExecutionError("Codex app-server process authority is unavailable")
            write_service_record(
                operation.turn_dir / "process.json",
                {"child_pid": self.process_id, "child_birth_token": birth},
            )
            usage = self._begin_usage(active)
            start = (
                self._connection()
                .request(
                    "turn/start",
                    {
                        "threadId": self.m_thread_id,
                        "clientUserMessageId": operation.request_id,
                        "input": [{"type": "text", "text": prompt, "textElements": []}],
                    },
                    before_write=lambda: self._authorize(active),
                )
                .result(timeout=_HANDLE_TIMEOUT)
            )
            native_turn = self._bind_turn(active, start)
            operation.confirm_native_handoff(native_turn)
            self.m_activity.bind(
                request_id=operation.request_id,
                session_id=self.m_thread_id,
                turn_id=native_turn,
                on_flush=operation.report_activity,
            )
            self._sync_early_pending_approvals(native_turn)
            outcome = self._await_terminal(active, began=began)
            self._persist_turn(active, outcome, birth, usage, began)
            return ServicePromptResult(
                events=active.events, outcome=outcome, native_turn_id=native_turn
            )
        except _CodexSteerRaceError as exc:
            if not active.authorized:
                raise
            raced_turn_id = exc.raced_turn_id
            with self.m_condition:
                if raced_turn_id in self.m_retired_turns or not self.m_multi_client:
                    self.m_available = False
                else:
                    if raced_turn_id not in self.m_external_turns:
                        self.m_external_turns.append(raced_turn_id)
                    if raced_turn_id not in self.m_completed_external_turns:
                        self.m_external_turn_id = raced_turn_id
                        self.m_thread_status = "active"
                self.m_condition.notify_all()
            event = SessionEvent(
                "error",
                "Codex app-server turn/start raced with a foreign or retired turn",
                active.turn_index,
                {
                    "native_session_id": self.m_thread_id,
                    "raced_turn_id": raced_turn_id,
                    "steer_race": True,
                },
            )
            active.events.append(event)
            active.operation.publish_event(event)
            return ServicePromptResult(
                events=active.events, outcome="uncertain", native_turn_id=None
            )
        except (
            DshAcpProtocolError,
            DshAcpRequestError,
            BackendExecutionError,
            OSError,
            TimeoutError,
            ValueError,
        ):
            if not active.authorized:
                raise
            self.m_available = False
            self._preserve_partial(active)
            active.events.append(
                SessionEvent(
                    "error",
                    "Codex app-server could not verify the native outcome",
                    active.turn_index,
                )
            )
            return ServicePromptResult(
                events=active.events, outcome="uncertain", native_turn_id=active.native_turn_id
            )
        finally:
            self.m_activity.unbind(request_id=operation.request_id)
            with self.m_condition:
                if active.native_turn_id is not None:
                    self.m_retired_turns.append(active.native_turn_id)
                    self._clear_pending_approvals_for_turn_locked(active.native_turn_id)
                if active.hinted_turn_id is not None:
                    self._clear_pending_approvals_for_turn_locked(active.hinted_turn_id)
                if self.m_active is active:
                    self.m_active = None
                self.m_condition.notify_all()

    def _verify_idle(self) -> None:
        """Refuse to let turn/start steer existing native work."""

        response = self._call("thread/read", {"threadId": self.m_thread_id, "includeTurns": False})
        _, rollout, state = self._thread(response, expected=self.m_thread_id)
        with self.m_condition:
            self.m_thread_status = state
            busy = (
                state != "idle"
                or rollout != self.m_rollout
                or self.m_external_turn_id is not None
                or bool(self.m_pending_approvals)
            )
        if busy:
            raise BackendExecutionError("Codex native thread cannot accept a new turn")

    def _authorize(self, active: _ActiveTurn) -> None:
        """Recheck native and owner admission immediately before the transport write."""

        with self.m_condition:
            if (
                self.m_active is not active
                or self.m_thread_status != "idle"
                or self.m_external_turn_id is not None
                or self.m_pending_approvals
            ):
                raise BackendExecutionError(
                    "Codex app-server active thread changed before dispatch"
                )
            rollout = self.m_rollout
            if rollout is not None and _rollout_matches(
                rollout, self.m_thread_id, self.m_workspace
            ):
                with suppress(OSError):
                    active.rollout_baseline_offset = complete_file_position(rollout)
            active.operation.authorize_native_write()
            active.authorized = True

    def _bind_turn(self, active: _ActiveTurn, response: dict[str, Any]) -> str:
        """Establish the native turn handle from the correlated RPC response."""

        native = response.get("turn")
        if not isinstance(native, dict):
            raise DshAcpProtocolError("Codex app-server omitted the native turn handle")
        turn_id = _uuid(native.get("id"))
        with self.m_condition:
            if (
                turn_id is None
                or native.get("status") != "inProgress"
                or self.m_active is not active
            ):
                raise DshAcpProtocolError(
                    "Codex app-server returned an invalid or mismatched turn handle"
                )
            if (
                turn_id in self.m_retired_turns
                or turn_id == self.m_external_turn_id
                or turn_id in self.m_external_turns
            ):
                raise _CodexSteerRaceError(turn_id)
            active.native_turn_id = turn_id
            return turn_id

    def _sync_early_pending_approvals(self, turn_id: str) -> None:
        """Reflect approvals that arrived before activity binding into ``m_activity``."""

        with self.m_condition:
            candidates = [
                req_id
                for req_id, pending in self.m_pending_approvals.items()
                if pending.turn_id == turn_id and not pending.tracked_in_activity
            ]
        for req_id in candidates:
            self.m_activity.record_permission_started(session_id=self.m_thread_id, turn_id=turn_id)
            already_resolved = False
            with self.m_condition:
                pending = self.m_pending_approvals.get(req_id)
                if pending is not None and not pending.tracked_in_activity:
                    pending.tracked_in_activity = True
                else:
                    already_resolved = True
            if already_resolved:
                self.m_activity.record_permission_finished(
                    session_id=self.m_thread_id, turn_id=turn_id
                )

    def _clear_pending_approvals_for_turn_locked(self, turn_id: str) -> None:
        """Drop any remaining pending approval records tied to a completed turn."""

        stale = [
            req_id
            for req_id, pending in self.m_pending_approvals.items()
            if pending.turn_id == turn_id
        ]
        for req_id in stale:
            self.m_pending_approvals.pop(req_id, None)

    def _drop_buffered_turn_locked(self, active: _ActiveTurn, turn_id: str) -> None:
        """Remove buffered pre-response frames once a turn is proven foreign."""

        retained: deque[tuple[dict[str, Any], int]] = deque()
        buffered = 0
        for item_frame, item_size in active.notifications:
            if _notification_turn(item_frame) == turn_id:
                continue
            retained.append((item_frame, item_size))
            buffered += item_size
        active.notifications = retained
        active.buffered = buffered
        if active.hinted_turn_id == turn_id:
            active.hinted_turn_id = None

    def _record_external_turn_event_locked(self, method: str, turn_id: str) -> None:
        """Update external human turn state from foreign ``turn/started`` or ``turn/completed``."""

        if not self.m_multi_client or turn_id in self.m_retired_turns:
            return
        if turn_id not in self.m_external_turns:
            self.m_external_turns.append(turn_id)
        if method == "turn/started":
            self.m_external_turn_id = turn_id
            self.m_thread_status = "active"
            self.m_condition.notify_all()
        elif method == "turn/completed":
            if turn_id not in self.m_completed_external_turns:
                self.m_completed_external_turns.append(turn_id)
            if self.m_external_turn_id == turn_id:
                self.m_external_turn_id = None
                if self.m_active is None:
                    self.m_thread_status = "idle"
            self._clear_pending_approvals_for_turn_locked(turn_id)
            self.m_condition.notify_all()

    def _receive(self, frame: dict[str, Any], size: int) -> None:
        """Buffer only bounded notifications from the exact native thread."""

        method = frame["method"]
        params = frame.get("params", {})
        if params.get("threadId") != self.m_thread_id:
            return
        resolved_activity_turn_id: str | None = None
        with self.m_condition:
            if method == "thread/status/changed":
                status = params.get("status")
                if isinstance(status, dict) and status.get("type") in (
                    "idle",
                    "active",
                    "notLoaded",
                    "systemError",
                ):
                    new_status = status["type"]
                    self.m_thread_status = new_status
                    if (new_status == "idle" and self.m_active is None) or new_status in (
                        "notLoaded",
                        "systemError",
                    ):
                        self.m_external_turn_id = None
                    self.m_condition.notify_all()
                return
            if method == "serverRequest/resolved":
                raw_request_id = params.get("requestId")
                if type(raw_request_id) in (str, int):
                    pending = self.m_pending_approvals.pop(raw_request_id, None)
                    if pending is None:
                        if raw_request_id not in self.m_resolved_server_requests:
                            self.m_resolved_server_requests.append(raw_request_id)
                    elif pending.tracked_in_activity:
                        resolved_activity_turn_id = pending.turn_id
                    self.m_condition.notify_all()
            elif method in _TURN_NOTIFICATIONS:
                turn_id = _notification_turn(frame)
                if turn_id is None:
                    return
                if (
                    turn_id in self.m_retired_turns
                    or turn_id == self.m_external_turn_id
                    or turn_id in self.m_external_turns
                ):
                    self._record_external_turn_event_locked(method, turn_id)
                    return
                active = self.m_active
                if active is None or not active.authorized or active.terminal:
                    self._record_external_turn_event_locked(method, turn_id)
                    return
                if active.native_turn_id not in (None, turn_id):
                    self._record_external_turn_event_locked(method, turn_id)
                    return
                if (
                    self.m_multi_client
                    and active.native_turn_id is None
                    and method in ("item/started", "item/completed")
                ):
                    item = params.get("item")
                    if isinstance(item, dict) and item.get("type") == "userMessage":
                        client = item.get("clientId")
                        if client is not None and client != active.operation.request_id:
                            self._drop_buffered_turn_locked(active, turn_id)
                            self._record_external_turn_event_locked("turn/started", turn_id)
                            return
                if method == "turn/started" and active.native_turn_id is None:
                    if active.hinted_turn_id not in (None, turn_id):
                        raise DshAcpProtocolError("Codex app-server reported two candidate turns")
                    active.hinted_turn_id = turn_id
                if (
                    len(active.notifications) >= _MAX_QUEUED_EVENTS
                    or active.buffered + size > _MAX_EVENT_BUFFER
                ):
                    raise DshAcpProtocolError(
                        "Codex app-server notification buffer exceeded its bound"
                    )
                active.notifications.append((frame, size))
                active.buffered += size
                self.m_condition.notify_all()
        if resolved_activity_turn_id is not None:
            self.m_activity.record_permission_finished(
                session_id=self.m_thread_id, turn_id=resolved_activity_turn_id
            )

    def _await_terminal(self, active: _ActiveTurn, *, began: float) -> ServiceOutcome:
        """Keep reading the owned turn through a typed terminal or cancel-first timeout."""

        turn_timeout = active.operation.turn_timeout_seconds
        inactivity_timeout = active.operation.inactivity_timeout_seconds
        interrupt_future: Future[dict[str, Any]] | None = None
        while True:
            self.m_activity.flush_if_dirty()
            if interrupt_future is not None and interrupt_future.done():
                exc = interrupt_future.exception()
                interrupt_future = None
                if exc is not None and active.terminal is None:
                    raise DshAcpProtocolError(
                        "Codex app-server timeout interruption failed"
                    ) from None
            frame: dict[str, Any] | None = None
            trigger_interrupt_turn_id: str | None = None
            with self.m_condition:
                if active.notifications:
                    frame, size = active.notifications.popleft()
                    active.buffered -= size
                else:
                    if not self._connection().healthy:
                        raise DshAcpProtocolError("Codex app-server turn settlement unavailable")
                    now = time.monotonic()
                    if active.cancel_deadline is not None:
                        if now >= active.cancel_deadline:
                            raise DshAcpProtocolError(
                                "Codex app-server turn cancellation timed out"
                            )
                        self.m_condition.wait(
                            timeout=min(0.05, max(0.0, active.cancel_deadline - now))
                        )
                        continue
                    if not active.cancelling:
                        expired_reason: ServiceTimeoutReason | None = None
                        expired_seconds: float | None = None
                        if turn_timeout is not None and (now - began) >= turn_timeout:
                            expired_reason = "turn_timeout"
                            expired_seconds = turn_timeout
                        elif (
                            inactivity_timeout is not None
                            and self.m_activity.inactivity_elapsed(now) >= inactivity_timeout
                        ):
                            expired_reason = "inactivity_timeout"
                            expired_seconds = inactivity_timeout
                        if expired_reason is not None and expired_seconds is not None:
                            active.cancelling = True
                            active.cancel_deadline = now + _INTERRUPT_TIMEOUT
                            active.timeout_reason = expired_reason
                            active.timeout_seconds = expired_seconds
                            trigger_interrupt_turn_id = active.native_turn_id
                        else:
                            wait_timeout = 0.05
                            if turn_timeout is not None:
                                wait_timeout = min(
                                    wait_timeout, max(0.0, (began + turn_timeout) - now)
                                )
                            self.m_condition.wait(timeout=wait_timeout)
                            continue
                    else:
                        self.m_condition.wait(timeout=0.05)
                        continue
            if trigger_interrupt_turn_id is not None:
                self.m_activity.record_cancelling(
                    session_id=self.m_thread_id, turn_id=trigger_interrupt_turn_id
                )
                interrupt_future = self._connection().request(
                    "turn/interrupt",
                    {"threadId": self.m_thread_id, "turnId": trigger_interrupt_turn_id},
                    before_write=lambda: self._verify_cancel(active),
                )
                continue
            assert frame is not None
            if _notification_turn(frame) != active.native_turn_id:
                continue
            outcome = self._turn_event(active, frame)
            if outcome is not None:
                return outcome

    def _turn_event(self, active: _ActiveTurn, frame: dict[str, Any]) -> ServiceOutcome | None:
        """Map stable item and terminal events without double-counting text."""

        method, params = frame["method"], frame["params"]
        if method == "item/agentMessage/delta":
            item_id, delta = params.get("itemId"), params.get("delta")
            if (
                isinstance(item_id, str)
                and isinstance(delta, str)
                and item_id not in active.completed_items
            ):
                if item_id in active.assistant_deltas or len(active.assistant_deltas) < _MAX_ITEMS:
                    previous = active.assistant_deltas.get(item_id, "")
                    active.assistant_deltas[item_id] = (previous + delta)[:_MAX_ITEM_CHARS]
            self.m_activity.record_message_chunk(
                session_id=self.m_thread_id, turn_id=active.native_turn_id
            )
        elif method in ("item/reasoning/summaryTextDelta", "item/reasoning/textDelta"):
            self.m_activity.record_thought_chunk(
                session_id=self.m_thread_id, turn_id=active.native_turn_id
            )
        elif method == "item/started":
            item = params.get("item")
            if isinstance(item, dict) and item.get("type") == "reasoning":
                self.m_activity.record_thought_chunk(
                    session_id=self.m_thread_id, turn_id=active.native_turn_id
                )
            self._tool_progress(active, item, finished=False)
        elif method == "item/completed":
            self._item(active, params.get("item"))
        elif method == "turn/completed":
            turn = params["turn"]
            status = turn.get("status")
            if not isinstance(status, str) or status not in _TERMINAL_OUTCOMES:
                raise DshAcpProtocolError("Codex app-server did not report a terminal turn status")
            outcome = _TERMINAL_OUTCOMES[status]
            if status == "completed" and turn.get("error") is not None:
                raise DshAcpProtocolError("Codex app-server terminal status contradicts its error")
            with self.m_condition:
                active.terminal = outcome
                self.m_thread_status = "idle"
                self.m_condition.notify_all()
            items = turn.get("items")
            if isinstance(items, list):
                for item in items:
                    self._item(active, item)
            self._preserve_partial(active)
            if outcome == "failed":
                self._publish(active, "error", "Codex native turn failed")
            if (
                outcome == "interrupted"
                and active.timeout_reason is not None
                and active.timeout_seconds is not None
            ):
                event = service_timeout_event(
                    reason=active.timeout_reason,
                    timeout_seconds=active.timeout_seconds,
                    turn_index=active.turn_index,
                    extra_payload={
                        "native_session_id": self.m_thread_id,
                        "native_turn_id": active.native_turn_id,
                    },
                )
                active.events.append(event)
                active.operation.publish_event(event)
            self._publish(
                active, "completion", f"Codex native turn {outcome}", {"native_status": status}
            )
            return outcome
        return None

    def _item(self, active: _ActiveTurn, item: object) -> None:
        """Use completed item identity once and verify available managed user provenance."""

        if not isinstance(item, dict):
            return
        item_id, kind = item.get("id"), item.get("type")
        if not isinstance(item_id, str) or not item_id or item_id in active.completed_items:
            return
        if kind == "userMessage":
            client = item.get("clientId")
            if client is not None and client != active.operation.request_id:
                raise DshAcpProtocolError(
                    "Codex app-server user item belongs to a different caller"
                )
            active.has_client_message |= client == active.operation.request_id
        if len(active.completed_items) >= _MAX_ITEMS:
            raise DshAcpProtocolError("Codex app-server item capacity exceeded")
        active.completed_items.add(item_id)
        if kind == "agentMessage" and isinstance(item.get("text"), str):
            active.assistant_deltas.pop(item_id, None)
            self._publish(active, "assistant", item["text"][:_MAX_ITEM_CHARS], {"item_id": item_id})
            self.m_activity.record_message_chunk(
                session_id=self.m_thread_id, turn_id=active.native_turn_id
            )
        elif kind == "reasoning":
            self.m_activity.record_thought_chunk(
                session_id=self.m_thread_id, turn_id=active.native_turn_id
            )
        else:
            self._tool_progress(active, item, finished=True)

    def _tool_progress(self, active: _ActiveTurn, item: object, *, finished: bool) -> None:
        """Project tool lifecycle without exposing native arguments or raw output."""

        if not isinstance(item, dict):
            return
        item_id, kind = item.get("id"), item.get("type")
        if not isinstance(item_id, str) or not isinstance(kind, str) or kind not in _TOOL_ITEMS:
            return
        if not finished:
            if item_id in active.started_tools or item_id in active.completed_items:
                return
            if len(active.started_tools) >= _MAX_ITEMS:
                raise DshAcpProtocolError("Codex app-server active tool capacity exceeded")
            active.started_tools.add(item_id)
            self.m_activity.record_tool_started(
                item_id, session_id=self.m_thread_id, turn_id=active.native_turn_id
            )
        else:
            self.m_activity.record_tool_finished(
                item_id, session_id=self.m_thread_id, turn_id=active.native_turn_id
            )
        phase = "completed" if finished else "started"
        self._publish(
            active,
            "status",
            f"Codex {kind} {phase}",
            {"item_id": item_id, "native_item_type": kind, "native_item_phase": phase},
        )

    def _preserve_partial(self, active: _ActiveTurn) -> None:
        """Keep verified partial assistant output when there is no final item."""

        for item_id, content in active.assistant_deltas.items():
            if content:
                self._publish(active, "assistant", content, {"item_id": item_id, "partial": True})
        active.assistant_deltas.clear()

    def _publish(
        self, active: _ActiveTurn, kind: str, message: str, extra: dict[str, Any] | None = None
    ) -> None:
        """Store canonical request-scoped progress with native turn provenance."""

        event = SessionEvent(
            kind,
            message,
            active.turn_index,
            {
                "native_session_id": self.m_thread_id,
                "native_turn_id": active.native_turn_id,
                **(extra or {}),
            },
        )
        active.events.append(event)
        active.operation.publish_event(event)

    def cancel(self, operation_id: str) -> bool:
        """Send one interrupt for the exact active native thread and turn."""

        with self.m_condition:
            active = self.m_active
            if (
                active is None
                or active.operation.request_id != operation_id
                or active.native_turn_id is None
                or active.cancelling
                or active.terminal
            ):
                return False
            active.cancelling = True
            active.cancel_deadline = time.monotonic() + _INTERRUPT_TIMEOUT
            turn_id = active.native_turn_id
        self.m_activity.record_cancelling(session_id=self.m_thread_id, turn_id=turn_id)
        try:
            deadline = time.monotonic() + _INTERRUPT_TIMEOUT
            guarded = self._connection().request(
                "turn/interrupt",
                {"threadId": self.m_thread_id, "turnId": turn_id},
                before_write=lambda: self._verify_cancel(active),
            )
            guarded.result(timeout=max(0.0, deadline - time.monotonic()))
            with self.m_condition:
                while active.terminal is None:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0 or self.m_active is not active:
                        return False
                    self.m_condition.wait(timeout=remaining)
                return active.terminal == "interrupted"
        except (DshAcpRequestError, BackendExecutionError):
            return False
        except (DshAcpProtocolError, TimeoutError):
            if not active.terminal:
                self.m_available = False
            return False

    def _verify_cancel(self, active: _ActiveTurn) -> None:
        """Fence a delayed interrupt at the locked pipe write boundary."""

        with self.m_condition:
            if self.m_active is not active or active.terminal:
                raise BackendExecutionError("Codex native turn settled before interruption")

    def _answer_native_request(
        self, request_id: ServerRequestId, method: str, params: dict[str, Any]
    ) -> ServerRequestOutcome:
        """Apply mode-aware policy to Codex server-initiated interactive requests."""

        if self.m_multi_client and self.m_operator_prompt_mode == "as_is":
            return self._defer_interactive_request(request_id, method, params)
        self.m_activity.record_permission_started(session_id=self.m_thread_id)
        try:
            with self.m_condition:
                active = self.m_active
                turn = _uuid(params.get("turnId"))
                if (
                    params.get("threadId") != self.m_thread_id
                    or turn is None
                    or method not in _INTERACTIVE_SERVER_REQUESTS
                ):
                    raise NotImplementedError
                is_managed_turn = (
                    active is not None
                    and active.authorized
                    and not active.terminal
                    and turn == (active.native_turn_id or active.hinted_turn_id)
                )
                is_residual_tui_turn = (
                    self.m_multi_client
                    and self.m_operator_prompt_mode == "unattended"
                    and turn not in self.m_retired_turns
                    and (turn == self.m_external_turn_id or self.m_thread_status == "active")
                )
                if not is_managed_turn and not is_residual_tui_turn:
                    raise NotImplementedError
                return _bounded_decline_response(method)
        finally:
            self.m_activity.record_permission_finished(session_id=self.m_thread_id)

    def _defer_interactive_request(
        self, request_id: ServerRequestId, method: str, params: dict[str, Any]
    ) -> ServerRequestOutcome:
        """Leave supported ``as_is`` TUI approvals pending until ``serverRequest/resolved``."""

        notify_turn_id: str | None = None
        with self.m_condition:
            turn = _uuid(params.get("turnId"))
            if (
                params.get("threadId") != self.m_thread_id
                or turn is None
                or method not in _INTERACTIVE_SERVER_REQUESTS
                or turn in self.m_retired_turns
            ):
                raise NotImplementedError
            if request_id in self.m_resolved_server_requests:
                self.m_resolved_server_requests.remove(request_id)
                return SERVER_REQUEST_PENDING
            active = self.m_active
            is_managed_turn = (
                active is not None
                and active.authorized
                and not active.terminal
                and turn == (active.native_turn_id or active.hinted_turn_id)
            )
            if request_id not in self.m_pending_approvals:
                if len(self.m_pending_approvals) >= _MAX_ITEMS:
                    raise DshAcpProtocolError("Codex app-server pending approval capacity exceeded")
                self.m_pending_approvals[request_id] = _PendingApproval(
                    request_id=request_id,
                    method=method,
                    turn_id=turn,
                    tracked_in_activity=False,
                )
                if is_managed_turn and active is not None and active.native_turn_id is not None:
                    notify_turn_id = active.native_turn_id
            self.m_condition.notify_all()
        if notify_turn_id is not None:
            self.m_activity.record_permission_started(
                session_id=self.m_thread_id, turn_id=notify_turn_id
            )
            already_resolved = False
            with self.m_condition:
                pending = self.m_pending_approvals.get(request_id)
                if pending is not None and not pending.tracked_in_activity:
                    pending.tracked_in_activity = True
                else:
                    already_resolved = True
            if already_resolved:
                self.m_activity.record_permission_finished(
                    session_id=self.m_thread_id, turn_id=notify_turn_id
                )
        return SERVER_REQUEST_PENDING

    def _begin_usage(self, active: _ActiveTurn) -> UsageService | None:
        """Preserve an accounting baseline before sending the prompt."""

        try:
            usage = UsageService.from_manifest(self.m_config.manifest_path)
            usage.begin_headless_turn(
                turn_id=active.operation.request_id,
                turn_dir=active.operation.turn_dir,
                turn_index=active.turn_index,
                new_session=False,
            )
            return usage
        except (OSError, ValueError, UsageStoreError):
            return None

    def _persist_turn(
        self,
        active: _ActiveTurn,
        outcome: ServiceOutcome,
        birth: str,
        usage: UsageService | None,
        began: float,
    ) -> None:
        """Persist exact native outcome and separate optional rollout accounting."""

        config = self.m_config
        timestamp = datetime.now(UTC).isoformat()
        rollout = self.m_rollout
        write_service_record(
            active.operation.turn_dir / "codex-native-turn.json",
            {
                "version": 1,
                "agent_id": config.agent_id,
                "runtime_session_id": config.runtime_session_id,
                "generation_id": config.generation_id,
                "service_incarnation": config.service_incarnation,
                "request_id": active.operation.request_id,
                "native_session_id": self.m_thread_id,
                "native_turn_id": active.native_turn_id,
                "native_client_message_id": active.operation.request_id
                if active.has_client_message
                else None,
                "process_id": self.process_id,
                "process_birth_token": birth,
                "working_directory": str(self.m_workspace),
                "rollout_baseline_offset": active.rollout_baseline_offset,
                "rollout_path": (
                    str(rollout)
                    if rollout is not None
                    and _rollout_matches(rollout, self.m_thread_id, self.m_workspace)
                    else None
                ),
                "terminal": outcome,
                "settled_at_utc": timestamp,
            },
        )
        if usage is not None:
            with suppress(OSError, ValueError, UsageStoreError):
                persist_terminal_evidence(
                    active.operation.turn_dir,
                    returncode=0 if outcome == "completed" else 1,
                    completed_at_utc=timestamp,
                    wall_time_ms=(time.monotonic() - began) * 1000,
                    interrupted=outcome == "interrupted",
                )
                usage.finalize_headless_turn(
                    active.operation.turn_dir, provider_session_id=self.m_thread_id
                )

    def close(self) -> None:
        """Close the private transport and reap the exact owned process on explicit stop."""

        with self.m_condition:
            self.m_available = False
            self.m_external_turn_id = None
            self.m_pending_approvals.clear()
            self.m_condition.notify_all()
        try:
            if self.m_connection is not None:
                self.m_connection.close(timeout=3.0)
        finally:
            if self.m_stderr is not None:
                self.m_stderr.close()
                self.m_stderr = None
            if self.m_home_lock is not None:
                os.close(self.m_home_lock)
                self.m_home_lock = None

    def _call(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        """Issue one bounded native handshake or read request."""

        return self._connection().request(method, params).result(timeout=_SETUP_TIMEOUT)

    def _connection(self) -> JsonRpcTransport:
        """Return the explicitly started private JSON-RPC transport."""

        if self.m_connection is None:
            raise BackendExecutionError("Codex app-server process has not started")
        return self.m_connection

    def _diagnostic_line(self, line: str) -> None:
        """Keep native stderr private and continuously drained."""

        if self.m_stderr is not None:
            self.m_stderr.write(line)


def create_codex_service_provider(
    config: ServiceOwnerConfig,
    *,
    multi_client: bool | None = None,
    operator_prompt_mode: OperatorPromptMode | None = None,
    transport_factory: JsonRpcTransportFactory | None = None,
) -> CodexAppServerProvider:
    """Create one Codex provider and clean up any partial startup."""

    provider = CodexAppServerProvider(
        config,
        multi_client=multi_client,
        operator_prompt_mode=operator_prompt_mode,
        transport_factory=transport_factory,
    )
    try:
        provider.start()
    except BaseException:
        with suppress(Exception):
            provider.close()
        raise
    return provider


def _bounded_decline_response(method: str) -> dict[str, Any]:
    """Return the protocol-valid bounded decline payload for one interactive Codex method."""

    if method in ("item/commandExecution/requestApproval", "item/fileChange/requestApproval"):
        return {"decision": "decline"}
    if method == "item/permissions/requestApproval":
        return {"permissions": {}, "scope": "turn"}
    if method == "item/tool/requestUserInput":
        return {"answers": {}}
    raise NotImplementedError


def _check_handshake(response: dict[str, Any], home: Path, expected_version: Version) -> str:
    """Verify the private home and identify the live build from the native handshake."""

    user_agent = response.get("userAgent")
    token = user_agent.partition(" ")[0] if isinstance(user_agent, str) else ""
    client, _, reported_version = token.partition("/")
    if client != "houmao" or not reported_version:
        raise ServiceStartupCompatibilityError(ServiceStartupCheck.CODEX_HANDSHAKE)
    try:
        version = Version(reported_version)
    except InvalidVersion as exc:
        raise ServiceStartupCompatibilityError(ServiceStartupCheck.CODEX_HANDSHAKE) from exc
    if version < MIN_CODEX_APP_SERVER_VERSION or version != expected_version:
        raise ServiceStartupCompatibilityError(ServiceStartupCheck.CODEX_VERSION)
    if not _is_workspace(response.get("codexHome"), home):
        raise ServiceStartupCompatibilityError(ServiceStartupCheck.CODEX_HOME)
    return reported_version


def _uuid(value: object) -> str | None:
    """Keep canonical native UUID strings and refuse empty or malformed selectors."""

    if not isinstance(value, str):
        return None
    try:
        return value if str(UUID(value)) == value else None
    except ValueError:
        return None


def _is_workspace(value: object, workspace: Path) -> bool:
    """Require the peer's absolute announced directory to be the selected directory."""

    if not isinstance(value, str) or not Path(value).is_absolute():
        return False
    try:
        return Path(value).resolve(strict=True) == workspace
    except (OSError, RuntimeError, ValueError):
        return False


def _rollout_path(value: object, *, home: Path, thread_id: str) -> Path | None:
    """Select only the thread-qualified native rollout inside the private sessions tree."""

    if not isinstance(value, str):
        return None
    path = Path(value)
    if (
        not path.is_absolute()
        or not path.is_relative_to(home / "sessions")
        or path.resolve() != path
        or not path.name.startswith("rollout-")
        or not path.name.endswith(f"-{thread_id}.jsonl")
    ):
        return None
    return path


def _rollout_matches(path: Path, thread_id: str, workdir: Path) -> bool:
    """Verify durable native metadata before exact resume or usage association."""

    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(descriptor, "rb") as stream:
            info = os.fstat(stream.fileno())
            if (
                not stat.S_ISREG(info.st_mode)
                or info.st_uid != os.geteuid()
                or info.st_mode & 0o022
            ):
                return False
            raw = stream.readline(_MAX_ROLLOUT_META + 1)
            if not raw.endswith(b"\n") or len(raw) > _MAX_ROLLOUT_META:
                return False
        row = json.loads(raw)
        if not isinstance(row, dict) or row.get("type") != "session_meta":
            return False
        meta = row.get("payload")
        return (
            isinstance(meta, dict)
            and meta.get("id") == thread_id
            and _is_workspace(meta.get("cwd"), workdir)
        )
    except (OSError, ValueError):
        return False


def _notification_turn(frame: dict[str, Any]) -> str | None:
    """Extract the exact native turn from typed stable notification forms."""

    params = frame.get("params", {})
    if frame.get("method") in ("turn/started", "turn/completed"):
        turn = params.get("turn")
        return _uuid(turn.get("id")) if isinstance(turn, dict) else None
    return _uuid(params.get("turnId"))
