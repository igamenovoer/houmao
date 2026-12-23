"""Private client and provider contract for an owned persistent native service."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from contextlib import AbstractContextManager, suppress
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
import json
import os
from pathlib import Path
import select
import shlex
import signal
import socket
import stat
import subprocess
import sys
import time
from typing import Any, Literal, Protocol
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from houmao.execution.tmux import tmux_command as run_tmux

from houmao.agents.model_selection import ModelConfig
from houmao.agents.realm_controller.backends.dispatch_control import (
    HeadlessDispatchControl,
    _dispatch_origin_birth_token,
)
from houmao.agents.realm_controller.backends.service_activity import (
    ServiceTurnActivityV1,
    validate_optional_service_timeout,
)
from houmao.agents.realm_controller.backends.headless_runner import (
    HeadlessProcessMetadata,
    _pinned_worker,
    _signal_worker,
)
from houmao.agents.hermes_profile import HermesProfileBinding
from houmao.agents.realm_controller.backends.hermes_native import HermesDaemon
from houmao.agents.realm_controller.backends.tmux_runtime import (
    cleanup_tmux_session,
    create_tmux_session,
    detached_tool_environment,
    tmux_session_exists,
    list_tmux_panes,
    prepare_headless_agent_window,
    publish_tmux_launch_environment,
    TmuxCommandError,
    TmuxPaneRecord,
)
from houmao.agents.realm_controller.errors import (
    BackendExecutionError,
    ServiceStartupCheck,
    ServiceStartupCompatibilityError,
)
from houmao.agents.realm_controller.startup_rollback import current_runtime_startup
from houmao.agents.realm_controller.managed_control import ManagedControlObservationV1
from houmao.agents.realm_controller.models import (
    BackendKind,
    HeadlessTurnSessionSelection,
    LaunchPlan,
    RelaunchChatSessionSelection,
    SessionControlResult,
    SessionEvent,
)
from houmao.execution.tmux import tmux_server_scope


_MAX_FRAME = 16 * 1024 * 1024
_SERVICE_STARTUP_TIMEOUT = 45.0
_DISPATCH_ADMISSION_TIMEOUT = 300.0
_PROMPT_SOCKET_READ_TIMEOUT = 60.0
ServiceOutcome = Literal["completed", "interrupted", "failed", "uncertain"]
ServiceRequestState = Literal[
    "reserved", "submitting", "handed_off", "completed", "interrupted", "failed", "uncertain"
]


class ServiceOwnerConfig(BaseModel):
    """Private startup material consumed by the exact owner inside tmux."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    backend: BackendKind
    executable: str
    arguments: list[str]
    working_directory: Path
    home_path: Path
    environment: dict[str, str]
    publishable_env_var_names: list[str] = Field(default_factory=list)
    metadata: dict[str, Any]
    role_prompt: str | None = None
    root: Path
    manifest_path: Path
    agent_id: str
    runtime_session_id: str
    generation_id: str
    service_incarnation: str
    session_id: str | None = None
    hermes_profile: HermesProfileBinding | None = None
    turn_timeout_seconds: float | None = None
    inactivity_timeout_seconds: float | None = None

    @field_validator("turn_timeout_seconds", "inactivity_timeout_seconds", mode="before")
    @classmethod
    def _validate_timeout(cls, value: object) -> float | None:
        """Require optional positive finite service turn budgets."""

        return validate_optional_service_timeout(value, field_name="service timeout")

    @property
    def provider_stderr_path(self) -> Path:
        """Locate the provider's private stderr for this service incarnation."""

        return self.root / "provider-stderr.log"


def _noop_report_activity(_activity: ServiceTurnActivityV1) -> None:
    """Default no-op activity listener for callers that do not observe live progress."""

    return None


@dataclass(frozen=True)
class ServiceOperationContext:
    """Bind one native frame to its authorized request and private evidence path."""

    request_id: str
    turn_dir: Path
    authorize_native_write: Callable[[], None]
    record_handoff: Callable[[str | None], None]
    publish_event: Callable[[SessionEvent], None]
    report_activity: Callable[[ServiceTurnActivityV1], None] = _noop_report_activity
    turn_timeout_seconds: float | None = None
    inactivity_timeout_seconds: float | None = None

    def confirm_native_handoff(self, native_turn_id: str | None = None) -> None:
        """Record evidence of this request at the provider's actual handoff boundary."""

        self.record_handoff(native_turn_id)


@dataclass(frozen=True)
class ServicePromptResult:
    """Return semantic provider events and exact terminal attribution.

    After authorizing native input, report uncertainty if the provider may
    have accepted work whose outcome cannot be attributed to this request.
    """

    events: list[SessionEvent] = field(default_factory=list)
    outcome: ServiceOutcome = "uncertain"
    native_turn_id: str | None = None


class ServiceProvider(Protocol):
    """One initialized persistent native connection owned by the supervisor."""

    @property
    def native_session_id(self) -> str: ...

    @property
    def connection_ready(self) -> bool: ...

    @property
    def process_id(self) -> int: ...

    @property
    def process_birth_token(self) -> str | None: ...

    def prompt(
        self,
        prompt: str,
        *,
        execution_model: ModelConfig | None,
        operation: ServiceOperationContext,
    ) -> ServicePromptResult: ...

    def cancel(self, operation_id: str) -> bool: ...

    def close(self) -> None: ...


class ServiceRequestSnapshot(BaseModel):
    """Durable request state bound to one service incarnation and native session."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    request_id: str
    generation_id: str
    service_incarnation: str
    native_session_id: str
    native_turn_id: str | None = None
    state: ServiceRequestState
    accepted_at_utc: str
    handoff_at_utc: str | None = None
    completed_at_utc: str | None = None
    events: list[SessionEvent] = Field(default_factory=list)
    activity: ServiceTurnActivityV1 | None = None


class ManagedServiceSessionState(BaseModel):
    """Secret-free backend manifest state. No socket details cross this boundary."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    runtime_session_id: str
    generation_id: str
    service_incarnation: str = ""
    native_session_id: str = ""
    tmux_session_name: str
    tmux_pane_id: str = ""
    working_directory: str
    tmux_window_id: str | None = None
    prepared: bool = Field(default=False, exclude_if=lambda value: not value)

    @model_validator(mode="after")
    def _validate_live_binding(self) -> ManagedServiceSessionState:
        """Require active incarnation and native conversation identifiers unless prepared."""

        if self.prepared:
            return self
        if not self.service_incarnation or not self.native_session_id:
            raise ValueError(
                "Live service session state requires service_incarnation and native_session_id"
            )
        return self

    @classmethod
    def from_payload(cls, payload: object) -> ManagedServiceSessionState:
        """Read a persisted binding without starting a provider."""

        if isinstance(payload, Mapping) and payload.get("prepared") is True:
            normalized = dict(payload)
            for key in ("service_incarnation", "native_session_id", "tmux_pane_id"):
                if normalized.get(key) is None:
                    normalized[key] = ""
            return cls.model_validate(normalized)
        return cls.model_validate(payload)

    def to_payload(self) -> dict[str, Any]:
        """Return backend authority suitable for the private manifest."""

        return self.model_dump(mode="json")


class ServiceDescriptor(BaseModel):
    """Owner socket and process identities published only in private runtime storage."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    agent_id: str
    manifest_path: Path
    runtime_session_id: str
    generation_id: str
    service_incarnation: str
    native_session_id: str
    owner_pid: int
    owner_birth_token: str
    native_pid: int
    native_birth_token: str
    socket_path: Path
    socket_device: int
    socket_inode: int


class ServiceRequest(BaseModel):
    """Finite service owner operations on a verified private local connection."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    operation: Literal["probe", "observe", "prompt", "interrupt", "stop"]
    generation_id: str
    service_incarnation: str
    request_id: str | None = None
    prompt: str | None = None
    execution_model: ModelConfig | None = None
    turn_timeout_seconds: float | None = None
    inactivity_timeout_seconds: float | None = None

    @field_validator("turn_timeout_seconds", "inactivity_timeout_seconds", mode="before")
    @classmethod
    def _validate_timeout(cls, value: object) -> float | None:
        """Require optional positive finite service turn budgets."""

        return validate_optional_service_timeout(value, field_name="service timeout")


def service_now() -> str:
    """Return a timestamp with enough precision to compare admission boundaries."""

    return datetime.now(UTC).isoformat(timespec="microseconds")


def service_component(value: str) -> str:
    """Use only one directory component for a private authority reference."""

    if value in {"", ".", ".."} or Path(value).name != value or any(c in value for c in "\x00\r\n"):
        raise BackendExecutionError("Invalid service authority identity")
    return value


def service_turn_dir(manifest: Path, request_id: str) -> Path:
    """Locate the common owner reservation's exact artifact directory."""

    return manifest.parent / f"{manifest.stem}.turn-artifacts" / service_component(request_id)


def write_service_record(path: Path, value: BaseModel | dict[str, Any]) -> None:
    """Atomically store a private data record, including process and native identity."""

    payload = value.model_dump(mode="json") if isinstance(value, BaseModel) else value
    temporary = path.with_name(f".{path.name}.{uuid4().hex}.tmp")
    try:
        descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            json.dump(payload, stream, ensure_ascii=False, separators=(",", ":"))
            stream.flush()
            os.fsync(stream.fileno())
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def _is_owner_private_file(entry: os.stat_result) -> bool:
    """Check regular file ownership and exclude group and other access."""

    return (
        stat.S_ISREG(entry.st_mode) and entry.st_uid == os.geteuid() and not entry.st_mode & 0o077
    )


def read_service_record(path: Path) -> bytes:
    """Open only a bounded, owner-private regular file without following links."""

    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(descriptor, "rb") as stream:
        entry = os.fstat(stream.fileno())
        if not _is_owner_private_file(entry):
            raise ValueError("Service record must remain private")
        payload = stream.read(_MAX_FRAME + 1)
        if len(payload) > _MAX_FRAME:
            raise ValueError("Service record exceeds its read bound")
        return payload


class HermesStartupPhase(StrEnum):
    """Steps the service supervisor can report before it publishes readiness."""

    PROFILE = "activating the Hermes profile"
    VERIFY_SESSION = "verifying the native session"
    START_CLIENT = "starting the ACP client"
    INITIALIZE = "negotiating ACP"
    CREATE_SESSION = "creating the ACP session"
    RESUME_SESSION = "resuming the ACP session"
    EDIT_MODE = "verifying the edit mode"
    PUBLISH_READY = "publishing service readiness"


class _HermesStartupProgress(BaseModel):
    """Attribute a known startup step to its exact service attempt."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    generation_id: str
    service_incarnation: str
    phase: HermesStartupPhase


def record_hermes_startup_phase(config: ServiceOwnerConfig, phase: HermesStartupPhase) -> None:
    """Publish a diagnostic step without interrupting native startup on a write error."""

    progress = _HermesStartupProgress(
        generation_id=config.generation_id,
        service_incarnation=config.service_incarnation,
        phase=phase,
    )
    with suppress(OSError):
        write_service_record(config.root / "startup-progress.json", progress)


def _read_hermes_startup_phase(config: ServiceOwnerConfig) -> HermesStartupPhase | None:
    """Read the latest verified step belonging to the manager's current attempt."""

    with suppress(OSError, ValueError):
        progress = _HermesStartupProgress.model_validate_json(
            read_service_record(config.root / "startup-progress.json")
        )
        if (progress.generation_id, progress.service_incarnation) == (
            config.generation_id,
            config.service_incarnation,
        ):
            return progress.phase
    return None


def _service_startup_failure(path: Path) -> BackendExecutionError:
    """Decode an allowlisted startup check and keep other diagnostics private."""

    with suppress(OSError, ValueError, KeyError):
        failure = json.loads(read_service_record(path))
        check = failure.get("check") if isinstance(failure, dict) else None
        if isinstance(check, str):
            return ServiceStartupCompatibilityError(ServiceStartupCheck[check])
    return BackendExecutionError("Native service startup failed. Inspect its private diagnostics.")


def _hermes_startup_timeout(config: ServiceOwnerConfig) -> BackendExecutionError:
    """Explain the readiness wait using only evidence from this Hermes service attempt."""

    detail = f"Native service startup timed out after {_SERVICE_STARTUP_TIMEOUT:g} s."
    phase = _read_hermes_startup_phase(config)
    if phase is None:
        detail += (
            " Waiting for the Hermes service supervisor to publish readiness."
            " Last step unavailable."
        )
    else:
        detail += f" Last reported Hermes step was {phase.value}."
    log_path = config.provider_stderr_path
    if _verified_hermes_log(log_path):
        startup = current_runtime_startup()
        if startup is not None:
            startup.retain_diagnostic(log_path)
        detail += f" See the private log on the execution owner at {log_path}"
    return BackendExecutionError(detail)


def _verified_hermes_log(path: Path) -> bool:
    """Verify the private provider log's metadata without reading its contents."""

    with suppress(OSError, RuntimeError):
        if path.parent.resolve(strict=True) != path.parent:
            return False
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        try:
            entry = os.fstat(descriptor)
            return _is_owner_private_file(entry) and bool(entry.st_mode & stat.S_IRUSR)
        finally:
            os.close(descriptor)
    return False


class ManagedServiceSession:
    """Reconnect manager and gateway callers to one long-lived private owner."""

    def __init__(self) -> None:
        """Initialize a controller with no authority until its factory binds it."""

        self.m_plan: LaunchPlan | None = None
        self.m_manifest_path: Path | None = None
        self.m_state: ManagedServiceSessionState | None = None
        self.m_dispatch_control: HeadlessDispatchControl | None = None
        self.m_force_cleanup: bool = False
        self.m_prompt_request_id: str | None = None
        self.m_detached_process: subprocess.Popen[bytes] | None = None

    @classmethod
    def from_launch_plan(
        cls,
        *,
        launch_plan: LaunchPlan,
        session_manifest_path: Path,
        role_name: str | None = None,
        agent_def_dir: Path | None = None,
        tmux_session_name: str | None = None,
        state: ManagedServiceSessionState | None = None,
        provider_start: bool = False,
        session_id: str | None = None,
    ) -> ManagedServiceSession:
        """Start a provider at birth or reconstruct a saved private controller."""

        del role_name, agent_def_dir
        instance = cls()
        instance.m_plan = launch_plan
        instance.m_manifest_path = session_manifest_path.resolve()
        instance.m_state = state
        if provider_start:
            instance._start_owner(tmux_session_name=tmux_session_name, session_id=session_id)
        elif (
            state is None
            or Path(state.working_directory) != launch_plan.working_directory.resolve()
        ):
            raise BackendExecutionError(
                "Service reconstruction requires its saved owner and workspace"
            )
        return instance

    @property
    def backend(self) -> BackendKind:
        """Return the backend belonging to the saved service owner."""

        return self.plan.backend

    @property
    def plan(self) -> LaunchPlan:
        """Return the immutable launch configuration for the managed home."""

        if self.m_plan is None:
            raise BackendExecutionError("Service launch configuration is unavailable")
        return self.m_plan

    @property
    def state(self) -> ManagedServiceSessionState:
        """Return the saved service identity without requiring a live listener."""

        if self.m_state is None:
            raise BackendExecutionError("Service owner identity is unavailable")
        return self.m_state

    def set_state(self, state: ManagedServiceSessionState) -> None:
        """Update the persisted service coordinates after validating workspace binding."""

        if Path(state.working_directory) != self.plan.working_directory.resolve():
            raise BackendExecutionError("Service state must match the recorded workspace")
        self.m_state = state

    def _is_detached_owner(self) -> bool:
        """Return whether this backend runs ServiceOwner detached outside tmux window 0."""

        return self.backend == "codex_app_server_tui"

    @property
    def manifest_path(self) -> Path:
        """Return the canonical private owner manifest path."""

        if self.m_manifest_path is None:
            raise BackendExecutionError("Service manifest path is unavailable")
        return self.m_manifest_path

    def runtime_state_payload(self) -> dict[str, Any]:
        """Persist the mode's current execution identity."""

        return self.state.to_payload()

    def update_launch_plan(self, launch_plan: LaunchPlan) -> None:
        """Advance generation metadata while preserving the service home and workspace."""

        if (
            launch_plan.backend != self.backend
            or launch_plan.home_path.resolve() != self.plan.home_path.resolve()
            or launch_plan.working_directory.resolve() != self.plan.working_directory.resolve()
        ):
            raise BackendExecutionError("Service relaunch requires its recorded home and workspace")
        self.m_plan = launch_plan

    def configure_stop_force_cleanup(self, *, force_cleanup: bool) -> None:
        """Select whether explicit stop also removes the owned tmux envelope."""

        self.m_force_cleanup = force_cleanup

    def set_force_cleanup(self, force_cleanup: bool) -> None:
        """Select exact envelope cleanup using the shared lifecycle setting."""

        self.configure_stop_force_cleanup(force_cleanup=force_cleanup)

    def configure_request_dispatch(self, control: HeadlessDispatchControl | None) -> None:
        """Use this caller's per-request dispatch permission and handoff callback."""

        self.m_dispatch_control = control

    def close(self) -> None:
        """Release caller-local state without closing the persistent provider."""

        self.m_dispatch_control = None

    def close_control_connection(self) -> None:
        """Release local connection state without stopping the owner."""

        self.close()

    def _owner_root(self, incarnation: str) -> Path:
        """Resolve a private incarnation-specific descriptor directory."""

        return self.manifest_path.parent / "service" / service_component(incarnation)

    def _managed_identity(self) -> dict[str, str]:
        """Read the explicit runtime identity selected by lifecycle authority."""

        identity = self.plan.metadata.get("managed_service_identity")
        if not isinstance(identity, dict) or any(
            not isinstance(identity.get(key), str) or not identity[key]
            for key in ("agent_id", "runtime_session_id", "generation")
        ):
            raise BackendExecutionError("Service launch requires its exact managed generation")
        return {key: str(identity[key]) for key in ("agent_id", "runtime_session_id", "generation")}

    def _socket_scope(self) -> AbstractContextManager[None]:
        """Select the saved tmux server for every supervisor lifecycle operation."""

        recorded = self.plan.metadata.get("tmux_socket_path")
        binding = self.plan.execution_binding
        socket_path = (binding.tmux_socket if binding is not None else None) or recorded
        if not isinstance(socket_path, str) or not socket_path:
            raise BackendExecutionError("Service lifecycle requires its recorded tmux server")
        return tmux_server_scope(socket_path)

    def _saved_supervisor_pane(self) -> TmuxPaneRecord:
        """Find the exact saved pane, including a stopped supervisor retaining its pane."""

        state = self.state
        candidates = [
            pane
            for pane in list_tmux_panes(session_name=state.tmux_session_name)
            if pane.pane_id == state.tmux_pane_id
            and pane.window_index == "0"
            and (state.tmux_window_id is None or pane.window_id == state.tmux_window_id)
        ]
        if len(candidates) != 1:
            raise BackendExecutionError("Service tmux owner identity changed")
        return candidates[0]

    def _build_owner_config(
        self,
        *,
        incarnation: str,
        root: Path,
        environment: dict[str, str],
        session_id: str | None,
    ) -> ServiceOwnerConfig:
        """Assemble the private owner configuration written to ``startup.json``."""

        identity = self._managed_identity()
        return ServiceOwnerConfig(
            backend=self.backend,
            executable=self.plan.executable,
            arguments=list(self.plan.args),
            working_directory=self.plan.working_directory.resolve(),
            home_path=self.plan.home_path.resolve(),
            environment=environment,
            publishable_env_var_names=sorted(self.plan.public_env or {}),
            metadata=dict(self.plan.metadata),
            role_prompt=self.plan.role_injection.prompt,
            root=root,
            manifest_path=self.manifest_path,
            agent_id=identity["agent_id"],
            runtime_session_id=identity["runtime_session_id"],
            generation_id=identity["generation"],
            service_incarnation=incarnation,
            session_id=session_id,
            hermes_profile=self.plan.hermes_profile,
            turn_timeout_seconds=self.plan.metadata.get("service_turn_timeout_seconds"),
            inactivity_timeout_seconds=self.plan.metadata.get("service_inactivity_timeout_seconds"),
        )

    def _start_owner(self, *, tmux_session_name: str | None, session_id: str | None) -> None:
        """Launch a fresh owner in tmux or as a detached process and await readiness."""

        if self._is_detached_owner():
            self._start_detached_owner(tmux_session_name=tmux_session_name, session_id=session_id)
            return
        identity = self._managed_identity()
        incarnation = uuid4().hex
        root = self._owner_root(incarnation)
        root.mkdir(parents=True, mode=0o700)
        root.parent.chmod(0o700)
        shared = self._shared_hermes(root)
        if shared is not None:
            shared.ensure_shared_host()
        name = tmux_session_name or f"HOUMAO-service-{incarnation[:12]}"
        with self._socket_scope():
            environment = detached_tool_environment(self.plan.env, session_name=name)
        config = self._build_owner_config(
            incarnation=incarnation,
            root=root,
            environment=environment,
            session_id=session_id,
        )
        path = root / "startup.json"
        write_service_record(path, config)
        created = False
        startup = current_runtime_startup()
        try:
            with self._socket_scope():
                if not tmux_session_exists(session_name=name, allow_missing_server=True):
                    create_tmux_session(
                        session_name=name,
                        working_directory=config.working_directory,
                        launch_plan=self.plan,
                    )
                    created = True
                elif self.m_state is None or self.state.tmux_session_name != name:
                    raise BackendExecutionError(
                        "Service refuses to reuse an unrelated tmux session"
                    )
                surface = (
                    prepare_headless_agent_window(session_name=name, fresh_session=True)
                    if created
                    else self._saved_supervisor_pane()
                )
                deadline = time.monotonic() + 1.0
                while not created and not surface.pane_dead:
                    if time.monotonic() >= deadline:
                        raise BackendExecutionError("Old service supervisor pane has not stopped")
                    time.sleep(0.02)
                    surface = self._saved_supervisor_pane()
                publish_tmux_launch_environment(session_name=name, launch_plan=self.plan)
                command = "exec " + shlex.join(
                    [
                        sys.executable,
                        "-m",
                        "houmao.agents.realm_controller.backends.service_owner",
                        "--input",
                        str(path),
                    ]
                )
                if run_tmux(
                    ["set-option", "-w", "-t", surface.window_id, "remain-on-exit", "on"]
                ).returncode:
                    raise BackendExecutionError("Service supervisor pane could not be retained")
                if startup is not None:
                    startup.add(
                        "new managed service process",
                        lambda: self._rollback_owner_startup(
                            root, incarnation, identity["generation"]
                        ),
                    )
                if run_tmux(["respawn-pane", "-k", "-t", surface.pane_id, command]).returncode:
                    raise BackendExecutionError("Service supervisor could not be launched")
            descriptor = self._wait_for_service_startup(config)
            self.m_state = ManagedServiceSessionState(
                runtime_session_id=descriptor.runtime_session_id,
                generation_id=descriptor.generation_id,
                service_incarnation=incarnation,
                native_session_id=descriptor.native_session_id,
                tmux_session_name=name,
                tmux_pane_id=surface.pane_id,
                tmux_window_id=surface.window_id,
                working_directory=str(config.working_directory),
            )
        except BaseException as exc:
            if startup is None:
                with suppress(OSError, ValueError, BackendExecutionError):
                    self._rollback_owner_startup(root, incarnation, identity["generation"])
                if created:
                    with self._socket_scope():
                        cleanup_tmux_session(session_name=name)
            if isinstance(exc, TmuxCommandError):
                raise BackendExecutionError(str(exc)) from None
            raise
        finally:
            path.unlink(missing_ok=True)

    def _start_detached_owner(
        self, *, tmux_session_name: str | None, session_id: str | None
    ) -> None:
        """Start ``service_owner`` as a detached OS session outside tmux window 0."""

        identity = self._managed_identity()
        incarnation = uuid4().hex
        root = self._owner_root(incarnation)
        root.mkdir(parents=True, mode=0o700)
        root.parent.chmod(0o700)
        name = tmux_session_name or f"HOUMAO-codex-tui-{incarnation[:12]}"
        recorded_socket = self.plan.metadata.get("tmux_socket_path")
        binding = self.plan.execution_binding
        socket_path = (binding.tmux_socket if binding is not None else None) or recorded_socket
        if isinstance(socket_path, str) and socket_path:
            with tmux_server_scope(socket_path):
                environment = detached_tool_environment(self.plan.env, session_name=name)
        else:
            environment = {
                key: value
                for key, value in self.plan.env.items()
                if key not in {"TMUX", "TMUX_PANE"}
            }
        config = self._build_owner_config(
            incarnation=incarnation,
            root=root,
            environment=environment,
            session_id=session_id,
        )
        path = root / "startup.json"
        write_service_record(path, config)
        owner_env = {
            key: value for key, value in os.environ.items() if key not in {"TMUX", "TMUX_PANE"}
        }
        startup = current_runtime_startup()
        process: subprocess.Popen[bytes] | None = None
        fallback_owner: tuple[int, str | None] | None = None
        try:
            process = subprocess.Popen(
                [
                    sys.executable,
                    "-m",
                    "houmao.agents.realm_controller.backends.service_owner",
                    "--input",
                    str(path),
                ],
                cwd=config.working_directory,
                env=owner_env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
                close_fds=True,
            )
            fallback_owner = (process.pid, _dispatch_origin_birth_token(process.pid))
            if startup is not None:
                captured_fallback = fallback_owner
                captured_process = process
                startup.add(
                    "new detached service owner process",
                    lambda: self._rollback_owner_startup(
                        root,
                        incarnation,
                        identity["generation"],
                        fallback_owner=captured_fallback,
                        detached_process=captured_process,
                    ),
                )
            descriptor = self._wait_for_service_startup(config, detached_process=process)
            self.m_detached_process = process
            self.m_state = ManagedServiceSessionState(
                runtime_session_id=descriptor.runtime_session_id,
                generation_id=descriptor.generation_id,
                service_incarnation=incarnation,
                native_session_id=descriptor.native_session_id,
                tmux_session_name=name,
                tmux_pane_id="",
                tmux_window_id=None,
                working_directory=str(config.working_directory),
            )
        except BaseException:
            if startup is None:
                with suppress(OSError, ValueError, BackendExecutionError):
                    self._rollback_owner_startup(
                        root,
                        incarnation,
                        identity["generation"],
                        fallback_owner=fallback_owner,
                        detached_process=process,
                    )
            raise
        finally:
            path.unlink(missing_ok=True)

    def _wait_for_service_startup(
        self,
        config: ServiceOwnerConfig,
        *,
        detached_process: subprocess.Popen[bytes] | None = None,
    ) -> ServiceDescriptor:
        """Wait for an explicit failure or the verified binding of this service."""

        deadline = time.monotonic() + _SERVICE_STARTUP_TIMEOUT
        failure = config.root / "startup-failure.json"
        ready = config.root / "descriptor.json"
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0 and config.backend != "hermes_service":
                raise BackendExecutionError("Native service startup timed out")
            if failure.is_file():
                raise _service_startup_failure(failure)
            if ready.is_file():
                descriptor = self._read_descriptor(
                    config.service_incarnation, generation=config.generation_id
                )
                if descriptor.runtime_session_id != config.runtime_session_id:
                    raise BackendExecutionError("Service supervisor reached the wrong runtime")
                response = self._exchange(descriptor, "probe")
                if response.get("native_session_id") != descriptor.native_session_id:
                    raise BackendExecutionError(
                        "Service startup did not establish native session authority"
                    )
                return descriptor
            if detached_process is not None and detached_process.poll() is not None:
                if failure.is_file():
                    raise _service_startup_failure(failure)
                raise BackendExecutionError(
                    "Detached native service owner exited before publishing readiness"
                )
            if remaining <= 0:
                raise _hermes_startup_timeout(config)
            time.sleep(min(0.05, remaining))

    def _rollback_owner_startup(
        self,
        root: Path,
        incarnation: str,
        generation: str,
        *,
        fallback_owner: tuple[int, str | None] | None = None,
        detached_process: subprocess.Popen[bytes] | None = None,
    ) -> None:
        """Stop the exact captured service owner and detached provider."""

        try:
            if (root / "descriptor.json").is_file():
                descriptor = self._read_descriptor(incarnation, generation=generation)
                _stop_service_process(descriptor.owner_pid, descriptor.owner_birth_token)
                _stop_service_process(descriptor.native_pid, descriptor.native_birth_token)
                _remove_retired_service_socket(descriptor)
                self._park_shared_hermes(root)
                return
            startup_path = root / "startup-owner.json"
            if startup_path.is_file():
                startup = json.loads(read_service_record(startup_path))
                if (
                    not isinstance(startup, dict)
                    or startup.get("service_incarnation") != incarnation
                    or startup.get("generation_id") != generation
                    or type(startup.get("pid")) is not int
                    or not isinstance(startup.get("birth_token"), str)
                ):
                    raise BackendExecutionError(
                        "Managed service startup owner could not be verified"
                    )
                _stop_service_process(startup["pid"], startup["birth_token"])
                self._park_shared_hermes(root)
                return
            if fallback_owner is not None:
                pid, birth = fallback_owner
                if birth is not None:
                    _stop_service_process(pid, birth)
            self._park_shared_hermes(root)
        finally:
            if detached_process is not None:
                with suppress(OSError, subprocess.TimeoutExpired):
                    detached_process.wait(timeout=1.0)

    def _shared_hermes(self, root: Path) -> HermesDaemon | None:
        """Bind this managed profile independently of the per-agent supervisor process."""

        if self.backend != "hermes_service" or self.plan.hermes_profile is None:
            return None
        return HermesDaemon.from_launch_plan(self.plan, root)

    def _park_shared_hermes(self, root: Path) -> None:
        """Confirm selected profile teardown even if its supervisor already exited."""

        shared = self._shared_hermes(root)
        if shared is not None:
            shared.stop()

    def _read_descriptor(self, incarnation: str, *, generation: str) -> ServiceDescriptor:
        """Read the exact private descriptor without following a replacement socket."""

        try:
            descriptor = ServiceDescriptor.model_validate_json(
                read_service_record(self._owner_root(incarnation) / "descriptor.json")
            )
        except (OSError, ValueError):
            raise BackendExecutionError("Service descriptor is unavailable") from None
        if (
            descriptor.manifest_path != self.manifest_path
            or descriptor.generation_id != generation
            or descriptor.service_incarnation != incarnation
            or descriptor.agent_id != self._managed_identity()["agent_id"]
        ):
            raise BackendExecutionError("Service descriptor belongs to another owner generation")
        return descriptor

    def _descriptor(self) -> ServiceDescriptor:
        """Bind the exact currently selected native service to its descriptor."""

        state = self.state
        descriptor = self._read_descriptor(
            state.service_incarnation, generation=state.generation_id
        )
        if (
            descriptor.runtime_session_id != state.runtime_session_id
            or descriptor.native_session_id != state.native_session_id
        ):
            raise BackendExecutionError("Service descriptor has a different native identity")
        return descriptor

    def model_input_observations(self, digests: frozenset[str]) -> dict[str, str]:
        """Read opt-in Codex model evidence for the private service incarnation."""

        if self.backend not in {"codex_app_server", "codex_app_server_tui"} or not digests:
            return {}
        from houmao.agents.realm_controller.backends.codex_model_input import (
            observe_codex_model_input,
        )

        try:
            descriptor = self._descriptor()
            binding = json.loads(
                read_service_record(
                    self._owner_root(descriptor.service_incarnation)
                    / "codex-app-server-binding.json"
                )
            )
            if (
                not isinstance(binding, dict)
                or binding.get("version") != 1
                or binding.get("agent_id") != descriptor.agent_id
                or binding.get("runtime_session_id") != descriptor.runtime_session_id
                or binding.get("generation_id") != descriptor.generation_id
                or binding.get("service_incarnation") != descriptor.service_incarnation
                or binding.get("native_session_id") != descriptor.native_session_id
                or binding.get("process_id") != descriptor.native_pid
                or binding.get("process_birth_token") != descriptor.native_birth_token
            ):
                return {}
            root = binding.get("rollout_trace_root")
            started_at_ms = binding.get("rollout_trace_started_at_ms")
            if not isinstance(root, str) or type(started_at_ms) is not int:
                return {}
            return observe_codex_model_input(
                Path(root),
                thread_id=descriptor.native_session_id,
                incarnation=descriptor.service_incarnation,
                started_at_ms=started_at_ms,
                requested=digests,
            )
        except (OSError, ValueError, BackendExecutionError):
            return {}

    def _exchange(
        self,
        descriptor: ServiceDescriptor,
        operation: Literal["probe", "observe", "prompt", "interrupt", "stop"],
        *,
        request_id: str | None = None,
        prompt: str | None = None,
        execution_model: ModelConfig | None = None,
        turn_timeout_seconds: float | None = None,
        inactivity_timeout_seconds: float | None = None,
        handoff: Callable[[], None] | None = None,
        on_progress: Callable[[ServiceTurnActivityV1], None] | None = None,
    ) -> dict[str, Any]:
        """Use the private socket once. A broken response never retries native input."""

        request = ServiceRequest(
            operation=operation,
            generation_id=descriptor.generation_id,
            service_incarnation=descriptor.service_incarnation,
            request_id=request_id,
            prompt=prompt,
            execution_model=execution_model,
            turn_timeout_seconds=turn_timeout_seconds,
            inactivity_timeout_seconds=inactivity_timeout_seconds,
        )
        payload = request.model_dump_json().encode() + b"\n"
        if len(payload) > _MAX_FRAME:
            raise BackendExecutionError("Service request exceeds its private transport bound")
        try:
            verify_service_socket(descriptor)
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
                client.settimeout(_PROMPT_SOCKET_READ_TIMEOUT if operation == "prompt" else 3.0)
                client.connect(str(descriptor.socket_path))
                if service_peer(client) != (descriptor.owner_pid, os.geteuid()):
                    raise ValueError("Service socket peer does not match its descriptor")
                client.sendall(payload)
                with client.makefile("rb") as stream:
                    while line := stream.readline(_MAX_FRAME + 1):
                        if len(line) > _MAX_FRAME or not line.endswith(b"\n"):
                            raise ValueError("Service response exceeded its bound")
                        result = json.loads(line)
                        if not isinstance(result, dict):
                            raise ValueError("Invalid service response")
                        if result.get("handoff") is True:
                            if handoff is not None:
                                handoff()
                            continue
                        if "heartbeat" in result:
                            if not isinstance(result["heartbeat"], dict):
                                raise ValueError("Invalid service heartbeat frame")
                            continue
                        if "progress" in result:
                            progress = result["progress"]
                            if not isinstance(progress, dict):
                                raise ValueError("Invalid service progress frame")
                            raw_activity = progress.get("activity")
                            if on_progress is not None and raw_activity is not None:
                                activity = ServiceTurnActivityV1.model_validate(raw_activity)
                                on_progress(activity)
                            continue
                        if result.get("ok") is not True:
                            detail = result.get("detail")
                            raise BackendExecutionError(
                                detail
                                if isinstance(detail, str)
                                else "Service operation was refused"
                            )
                        return result
        except (OSError, ValueError):
            raise BackendExecutionError(
                "Service connection was lost or failed identity verification"
            ) from None
        raise BackendExecutionError("Service owner closed its response before settlement")

    def observe_managed_service(self) -> ManagedControlObservationV1:
        """Report live owner and provider readiness, or attributable stale evidence."""

        try:
            result = self._exchange(self._descriptor(), "observe")
            return ManagedControlObservationV1.model_validate(result["observation"])
        except (BackendExecutionError, KeyError, ValueError):
            state = self.state
            root = self._owner_root(state.service_incarnation)
            try:
                saved = ManagedControlObservationV1.model_validate_json(
                    read_service_record(root / "last-observation.json")
                )
            except (OSError, ValueError):
                saved = ManagedControlObservationV1(
                    source="tui_native" if self._is_detached_owner() else "service_native",
                    freshness="unknown",
                    native_session_id=state.native_session_id,
                    service_incarnation=state.service_incarnation,
                )
            unavailable: dict[str, Any] = {
                "freshness": "stale",
                "owner_available": False,
                "connection_ready": False,
                "can_accept_prompt_now": False,
            }
            if saved.active_request_id is not None:
                request = self._read_snapshot(saved.active_request_id)
                if request is not None and request.state in {"completed", "interrupted", "failed"}:
                    unavailable.update(
                        active_request_id=None,
                        active_turn_id=None,
                        last_request_id=request.request_id,
                        last_turn_id=request.native_turn_id,
                        last_outcome=request.state,
                        activity_phase=None,
                        last_activity_at_utc=None,
                        activity_sequence=None,
                        active_tool_count=None,
                    )
                else:
                    unavailable.update(
                        last_request_id=saved.active_request_id,
                        last_turn_id=saved.active_turn_id,
                        last_outcome="uncertain",
                    )
            return saved.model_copy(update=unavailable)

    def read_request(self, request_id: str) -> ServiceRequestSnapshot | None:
        """Read exact durable evidence independently of the caller and live pipes."""

        request = self._read_snapshot(request_id)
        if request is not None and request.state in {"reserved", "submitting", "handed_off"}:
            current = self.observe_managed_service()
            if current.owner_available is not True or current.connection_ready is not True:
                return request.model_copy(update={"state": "uncertain"})
        return request

    def _read_snapshot(self, request_id: str) -> ServiceRequestSnapshot | None:
        """Accept only durable snapshots tied to the currently selected incarnation."""

        path = service_turn_dir(self.manifest_path, request_id) / "service-request.json"
        try:
            request = ServiceRequestSnapshot.model_validate_json(read_service_record(path))
        except (OSError, ValueError):
            return None
        state = self.state
        if (
            request.request_id != request_id
            or request.generation_id != state.generation_id
            or request.service_incarnation != state.service_incarnation
            or request.native_session_id != state.native_session_id
        ):
            return None
        return request

    def send_prompt(
        self,
        prompt: str,
        *,
        turn_artifact_dir_name: str | None = None,
        session_selection: HeadlessTurnSessionSelection | None = None,
        execution_model: ModelConfig | None = None,
        turn_timeout_seconds: float | None = None,
        inactivity_timeout_seconds: float | None = None,
        on_progress: Callable[[ServiceTurnActivityV1], None] | None = None,
    ) -> list[SessionEvent]:
        """Submit once to the currently bound provider without replacing its connection."""

        from houmao.agents.realm_controller.owner_admission import reserve_owner_prompt

        try:
            validated_turn_timeout = validate_optional_service_timeout(
                turn_timeout_seconds, field_name="turn_timeout_seconds"
            )
            validated_inactivity_timeout = validate_optional_service_timeout(
                inactivity_timeout_seconds, field_name="inactivity_timeout_seconds"
            )
        except ValueError as error:
            raise BackendExecutionError(str(error)) from None

        if not prompt.strip() or (
            session_selection is not None
            and (
                session_selection.mode != "exact"
                or session_selection.session_id != self.state.native_session_id
            )
        ):
            raise BackendExecutionError(
                "Service input requires a prompt and its bound native conversation"
            )
        control = self.m_dispatch_control
        request_id = turn_artifact_dir_name or f"svc-{uuid4().hex}"
        if control is None:
            claim = reserve_owner_prompt(
                self.manifest_path,
                self.state.generation_id,
                request_id=request_id,
                origin="runtime",
            )
            control = HeadlessDispatchControl.from_callbacks(
                allowed=claim.active,
                confirmed=claim.handoff,
                deadline=time.monotonic() + _DISPATCH_ADMISSION_TIMEOUT,
                manifest_path=self.manifest_path,
                generation_id=self.state.generation_id,
            )
        turn = service_turn_dir(self.manifest_path, request_id)
        turn.mkdir(parents=True, exist_ok=True, mode=0o700)
        control.prepare_bridge_permission(turn)
        self.m_prompt_request_id = request_id
        try:
            self._exchange(
                self._descriptor(),
                "prompt",
                request_id=request_id,
                prompt=prompt,
                execution_model=execution_model,
                turn_timeout_seconds=validated_turn_timeout,
                inactivity_timeout_seconds=validated_inactivity_timeout,
                handoff=control.confirm_durable_handoff,
                on_progress=on_progress,
            )
        finally:
            self.m_prompt_request_id = None
        settled = self.read_request(request_id)
        if (
            settled is None
            or settled.completed_at_utc is None
            or settled.state
            not in {
                "completed",
                "interrupted",
                "failed",
                "uncertain",
            }
        ):
            raise BackendExecutionError(
                "Service prompt has no attributable settlement; it was not retried"
            )
        if settled.handoff_at_utc is not None:
            control.confirm_durable_handoff()
        return [
            *settled.events,
            SessionEvent(
                kind="done",
                message=f"Native service outcome: {settled.state}",
                turn_index=settled.events[-1].turn_index if settled.events else 0,
                payload={
                    "outcome": settled.state,
                    "request_id": request_id,
                    "native_turn_id": settled.native_turn_id,
                },
            ),
        ]

    def cancel_request_dispatch(self, control: HeadlessDispatchControl) -> None:
        """Revoke this attempt and cancel only that same operation if it crossed the wire."""

        control.cancel()
        request = self.m_prompt_request_id
        if self.m_dispatch_control is control and request is not None:
            self.interrupt(operation_id=request)

    def interrupt(self, operation_id: str | None = None) -> SessionControlResult:
        """Fence cancellation to an exact operation captured before the request."""

        target = operation_id or self.observe_managed_service().active_request_id
        if target is None:
            return SessionControlResult(
                status="ok", action="interrupt", detail="No active service operation"
            )
        try:
            response = self._exchange(self._descriptor(), "interrupt", request_id=target)
        except BackendExecutionError as error:
            return SessionControlResult(status="error", action="interrupt", detail=str(error))
        return SessionControlResult(status="ok", action="interrupt", detail=str(response["detail"]))

    def plugin_execution_identity(self) -> tuple[str, ...]:
        """Return the verified generation and live native service binding."""

        current = self.observe_managed_service()
        if current.owner_available is not True or current.connection_ready is not True:
            raise BackendExecutionError("Native service connection is unavailable")
        return (
            self.state.generation_id,
            self.state.service_incarnation,
            self.state.native_session_id,
        )

    def terminate(self) -> SessionControlResult:
        """Stop only the selected owner and optionally remove its exact tmux envelope."""

        state = self.state
        if state.prepared is True:
            return SessionControlResult(
                status="ok", action="terminate", detail="Stopped prepared service session"
            )
        try:
            descriptor = self._descriptor()
            if _dispatch_origin_birth_token(descriptor.owner_pid) == descriptor.owner_birth_token:
                try:
                    self._exchange(descriptor, "stop")
                except BackendExecutionError:
                    _stop_service_process(descriptor.owner_pid, descriptor.owner_birth_token)
            deadline = time.monotonic() + 10.0
            while True:
                if self.m_detached_process is not None:
                    self.m_detached_process.poll()
                owner_alive = (
                    _dispatch_origin_birth_token(descriptor.owner_pid)
                    == descriptor.owner_birth_token
                )
                native_alive = (
                    _dispatch_origin_birth_token(descriptor.native_pid)
                    == descriptor.native_birth_token
                )
                if not owner_alive and not native_alive:
                    break
                if time.monotonic() >= deadline:
                    _stop_service_process(descriptor.owner_pid, descriptor.owner_birth_token)
                    _stop_service_process(descriptor.native_pid, descriptor.native_birth_token)
                    break
                if not owner_alive:
                    _stop_service_process(descriptor.native_pid, descriptor.native_birth_token)
                    break
                time.sleep(0.05)
            _remove_retired_service_socket(descriptor)
            self._park_shared_hermes(self._owner_root(state.service_incarnation))
            if self.m_detached_process is not None:
                with suppress(OSError, subprocess.TimeoutExpired):
                    self.m_detached_process.wait(timeout=1.0)
                self.m_detached_process = None
            if self.m_force_cleanup and not self._is_detached_owner():
                with self._socket_scope():
                    if tmux_session_exists(
                        session_name=state.tmux_session_name, allow_missing_server=True
                    ):
                        self._saved_supervisor_pane()
                        cleanup_tmux_session(session_name=state.tmux_session_name)
        except (OSError, TmuxCommandError, BackendExecutionError) as error:
            return SessionControlResult(status="error", action="terminate", detail=str(error))
        return SessionControlResult(
            status="ok", action="terminate", detail="Stopped the owned service"
        )

    def relaunch(
        self, *, chat_session: RelaunchChatSessionSelection | None = None
    ) -> SessionControlResult:
        """Explicitly start a new service incarnation with new or exact native selection."""

        selection = chat_session or RelaunchChatSessionSelection(mode="new")
        previous = self.state
        if selection.mode not in {"exact", "new"} or (
            selection.mode == "exact"
            and (
                not selection.session_id
                or (not previous.prepared and selection.session_id != previous.native_session_id)
            )
        ):
            return SessionControlResult(
                status="error",
                action="relaunch",
                detail="Service relaunch requires new or its exact recorded native session",
            )
        if self.backend == "hermes_service" and self.plan.hermes_profile is None:
            return SessionControlResult(
                "error", "relaunch", "Standalone Hermes requires a fresh managed launch."
            )
        force_cleanup, self.m_force_cleanup = self.m_force_cleanup, False
        try:
            if previous.prepared is not True:
                stopped = self.terminate()
                if stopped.status != "ok":
                    return SessionControlResult(
                        status="error", action="relaunch", detail=stopped.detail
                    )
            self._start_owner(
                tmux_session_name=previous.tmux_session_name,
                session_id=selection.session_id if selection.mode == "exact" else None,
            )
        except (OSError, TmuxCommandError, BackendExecutionError) as error:
            return SessionControlResult(status="error", action="relaunch", detail=str(error))
        finally:
            self.m_force_cleanup = force_cleanup
        return SessionControlResult(
            status="ok", action="relaunch", detail="Relaunched the owned service"
        )


def _stop_service_process(pid: int, birth_token: str) -> None:
    """Escalate only the descriptor's exact process when orderly shutdown is unavailable."""

    if _dispatch_origin_birth_token(pid) != birth_token:
        return
    try:
        metadata = HeadlessProcessMetadata(child_pid=pid, child_birth_token=birth_token)
        with _pinned_worker(metadata) as descriptor:
            poll = select.poll()
            poll.register(descriptor, select.POLLIN)
            _signal_worker(descriptor, signal.SIGTERM)
            if not poll.poll(1500):
                _signal_worker(descriptor, signal.SIGKILL)
                if not poll.poll(1000):
                    raise BackendExecutionError("Owned service process cleanup has not settled")
    except (OSError, ValueError) as error:
        if _dispatch_origin_birth_token(pid) == birth_token:
            raise BackendExecutionError(
                "Owned service process could not be safely stopped"
            ) from error


def _remove_retired_service_socket(descriptor: ServiceDescriptor) -> None:
    """Remove only the recorded short socket after its exact owner has exited."""

    path = descriptor.socket_path
    prefix = f"houmao-svc-{os.geteuid()}-"
    if (
        path.name != "owner.sock"
        or path.parent.parent != Path("/tmp")
        or not path.parent.name.startswith(prefix)
        or _dispatch_origin_birth_token(descriptor.owner_pid) == descriptor.owner_birth_token
    ):
        return
    with suppress(OSError):
        parent = path.parent.lstat()
        entry = path.lstat()
        if (
            stat.S_ISDIR(parent.st_mode)
            and parent.st_uid == os.geteuid()
            and not parent.st_mode & 0o077
            and stat.S_ISSOCK(entry.st_mode)
            and entry.st_uid == os.geteuid()
            and entry.st_dev == descriptor.socket_device
            and entry.st_ino == descriptor.socket_inode
        ):
            path.unlink()
            path.parent.rmdir()


def verify_service_socket(descriptor: ServiceDescriptor) -> None:
    """Verify daemon, socket inode, and owner-private parent before connection."""

    path = descriptor.socket_path
    parent = path.parent.lstat()
    entry = path.lstat()
    if (
        _dispatch_origin_birth_token(descriptor.owner_pid) != descriptor.owner_birth_token
        or not stat.S_ISDIR(parent.st_mode)
        or parent.st_uid != os.geteuid()
        or parent.st_mode & 0o077
        or not stat.S_ISSOCK(entry.st_mode)
        or entry.st_uid != os.geteuid()
        or entry.st_mode & 0o077
        or entry.st_dev != descriptor.socket_device
        or entry.st_ino != descriptor.socket_inode
    ):
        raise ValueError("Stale or unsafe service socket")


def service_peer(connection: socket.socket) -> tuple[int, int]:
    """Read effective process and user identity from the kernel's private socket peer."""

    import struct

    if not hasattr(socket, "SO_PEERCRED"):
        raise OSError("Private service peer identity is unavailable")
    pid, uid, _ = struct.unpack(
        "3i", connection.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i"))
    )
    return pid, uid
