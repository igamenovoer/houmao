"""Structured Codex TUI backend combining detached ServiceOwner RPC with live tmux TUI."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from contextlib import suppress
from pathlib import Path
import shlex
import time
from typing import TYPE_CHECKING, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from houmao.agents.model_selection import ModelConfig
from houmao.agents.realm_controller.backends.dispatch_control import (
    HeadlessDispatchControl,
    _dispatch_origin_birth_token,
)
from houmao.agents.realm_controller.backends.private_provider_exec import (
    prepare_private_provider_command,
)
from houmao.agents.realm_controller.backends.service_activity import ServiceTurnActivityV1
from houmao.agents.realm_controller.backends.service_runtime import (
    ManagedServiceSession,
    ManagedServiceSessionState,
    ServiceRequestSnapshot,
    service_component,
    service_now,
)
from houmao.agents.realm_controller.backends.tmux_runtime import (
    TmuxCommandError,
    TmuxPaneRecord,
    cleanup_tmux_session,
    create_tmux_session,
    detached_tool_environment,
    generate_tmux_session_name,
    kill_tmux_session,
    list_tmux_panes,
    overlay_tmux_rich_color_environment,
    prepare_headless_agent_window,
    publish_tmux_launch_environment,
    tmux_session_exists,
)
from houmao.agents.realm_controller.errors import BackendExecutionError, LaunchPlanError
from houmao.agents.realm_controller.launch_plan import (
    codex_app_server_tui_attach_command_for_plan,
)
from houmao.agents.realm_controller.managed_control import ManagedControlObservationV1
from houmao.agents.realm_controller.models import (
    BackendKind,
    HeadlessTurnSessionSelection,
    LaunchPlan,
    RelaunchChatSessionSelection,
    SessionControlResult,
    SessionEvent,
)
from houmao.agents.realm_controller.startup_rollback import current_runtime_startup
from houmao.execution.tmux import (
    capture_tmux_socket_path,
    tmux_command,
    tmux_server_scope,
)

if TYPE_CHECKING:
    from houmao.agents.realm_controller.owner_admission import OwnerPromptAttempt


CodexTerminalAttachment = Literal["attached", "detached", "unverified"]
_TUI_BOOTSTRAP_TIMEOUT_SECONDS = 5.0
_TUI_STARTUP_RETENTION_SECONDS = 0.35
_TUI_STARTUP_POLL_INTERVAL = 0.02


def _is_bootstrap_process(pid: int) -> bool:
    """Return whether ``pid`` is still executing the private-env bootstrap wrapper."""

    try:
        cmdline = Path(f"/proc/{pid}/cmdline").read_bytes()
    except OSError:
        return False
    return b"private_provider_exec" in cmdline


class CodexAppServerTuiSessionState(BaseModel):
    """Secret-free persisted binding for the detached app-server owner and tmux Codex TUI."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    runtime_session_id: str
    generation_id: str
    service_incarnation: str = ""
    native_session_id: str = ""
    tmux_session_name: str
    tmux_window_id: str = ""
    tmux_pane_id: str = ""
    tmux_session_id: str = ""
    tmux_socket_path: str
    pane_pid: int | None = None
    pane_birth_token: str | None = None
    home: str
    working_directory: str
    prepared: bool = Field(default=False, exclude_if=lambda value: not value)

    @model_validator(mode="after")
    def _validate_live_binding(self) -> CodexAppServerTuiSessionState:
        """Require complete live process and tmux identifiers unless prepared."""

        if self.prepared:
            return self
        required = (
            self.service_incarnation,
            self.native_session_id,
            self.tmux_window_id,
            self.tmux_pane_id,
            self.tmux_session_id,
        )
        if any(not value for value in required):
            raise ValueError("Live Codex structured TUI state requires active native and tmux IDs")
        return self

    @classmethod
    def from_payload(cls, payload: object) -> CodexAppServerTuiSessionState:
        """Restore a persisted structured TUI binding without starting any process."""

        if isinstance(payload, Mapping) and payload.get("prepared") is True:
            normalized = dict(payload)
            for key in (
                "service_incarnation",
                "native_session_id",
                "tmux_window_id",
                "tmux_pane_id",
                "tmux_session_id",
            ):
                if normalized.get(key) is None:
                    normalized[key] = ""
            return cls.model_validate(normalized)
        return cls.model_validate(payload)

    def to_payload(self) -> dict[str, Any]:
        """Return the credential-free backend_state mapping for manifest persistence."""

        return self.model_dump(mode="json")

    def to_service_state(self) -> ManagedServiceSessionState:
        """Project the service-owner identity fields consumed by ``ManagedServiceSession``."""

        return ManagedServiceSessionState(
            runtime_session_id=self.runtime_session_id,
            generation_id=self.generation_id,
            service_incarnation=self.service_incarnation,
            native_session_id=self.native_session_id,
            tmux_session_name=self.tmux_session_name,
            tmux_pane_id=self.tmux_pane_id,
            tmux_window_id=self.tmux_window_id or None,
            working_directory=self.working_directory,
            prepared=self.prepared,
        )

    @property
    def session_name(self) -> str:
        """Alias for ``tmux_session_name`` matching terminal-surface callers."""

        return self.tmux_session_name

    @property
    def pane_id(self) -> str:
        """Alias for ``tmux_pane_id`` matching terminal-surface callers."""

        return self.tmux_pane_id

    @property
    def window_id(self) -> str:
        """Alias for ``tmux_window_id`` matching terminal-surface callers."""

        return self.tmux_window_id


class CodexAppServerTuiSession:
    """Manage an owner-private Codex app-server and its attached stock tmux Codex TUI."""

    backend: BackendKind = "codex_app_server_tui"

    def __init__(self) -> None:
        """Initialize an unbound controller; use ``from_launch_plan`` to bind or start."""

        self.m_plan: LaunchPlan | None = None
        self.m_manifest_path: Path | None = None
        self.m_state: CodexAppServerTuiSessionState | None = None
        self.m_service: ManagedServiceSession | None = None
        self.m_force_cleanup: bool = False
        self.m_binding_changed_callback: Callable[[], None] | None = None

    @classmethod
    def from_launch_plan(
        cls,
        *,
        launch_plan: LaunchPlan,
        session_manifest_path: Path,
        role_name: str | None = None,
        agent_def_dir: Path | None = None,
        tmux_session_name: str | None = None,
        state: CodexAppServerTuiSessionState | None = None,
        provider_start: bool = False,
        session_id: str | None = None,
    ) -> CodexAppServerTuiSession:
        """Start detached app-server + tmux Codex TUI at birth or reconstruct saved state."""

        del role_name, agent_def_dir
        if launch_plan.backend != "codex_app_server_tui":
            raise BackendExecutionError(
                "CodexAppServerTuiSession requires backend='codex_app_server_tui', "
                f"got {launch_plan.backend!r}"
            )
        instance = cls()
        instance.m_plan = launch_plan
        instance.m_manifest_path = session_manifest_path.resolve()
        instance.m_state = state
        if state is not None:
            instance._verify_launch_binding(launch_plan, state)
        if provider_start:
            instance._start_session(tmux_session_name=tmux_session_name, session_id=session_id)
        else:
            if state is None:
                raise BackendExecutionError(
                    "Codex structured TUI reconstruction requires a saved native binding"
                )
            instance.m_service = ManagedServiceSession.from_launch_plan(
                launch_plan=launch_plan,
                session_manifest_path=session_manifest_path,
                state=state.to_service_state(),
                provider_start=False,
            )
        return instance

    @property
    def state(self) -> CodexAppServerTuiSessionState:
        """Return the saved structured TUI and owner identity."""

        if self.m_state is None:
            raise BackendExecutionError("Codex structured TUI binding is unavailable")
        return self.m_state

    @property
    def plan(self) -> LaunchPlan:
        """Return the resolved launch plan for this managed home and workspace."""

        if self.m_plan is None:
            raise BackendExecutionError("Codex structured TUI launch configuration is unavailable")
        return self.m_plan

    @property
    def manifest_path(self) -> Path:
        """Return the owning runtime manifest path."""

        if self.m_manifest_path is None:
            raise BackendExecutionError("Codex structured TUI manifest path is unavailable")
        return self.m_manifest_path

    @property
    def service(self) -> ManagedServiceSession:
        """Return the backing detached ServiceOwner RPC client."""

        if self.m_service is None:
            raise BackendExecutionError("Codex structured TUI service client is unavailable")
        return self.m_service

    @property
    def native_session_id(self) -> str:
        """Return the exact bound Codex thread identifier."""

        return self.state.native_session_id

    def runtime_state_payload(self) -> dict[str, Any]:
        """Persist this backend's secret-free execution and terminal binding."""

        return self.state.to_payload()

    def set_binding_changed_callback(self, callback: Callable[[], None] | None) -> None:
        """Register a hook invoked after launch or relaunch updates the binding."""

        self.m_binding_changed_callback = callback

    def update_launch_plan(self, launch_plan: LaunchPlan) -> None:
        """Refresh launch plan metadata while keeping the recorded home and workspace."""

        if launch_plan.backend != "codex_app_server_tui":
            raise BackendExecutionError(
                "Codex structured TUI relaunch requires backend='codex_app_server_tui'"
            )
        self._verify_launch_binding(launch_plan, self.state)
        self.m_plan = launch_plan
        self.service.update_launch_plan(launch_plan)

    def configure_stop_force_cleanup(self, *, force_cleanup: bool) -> None:
        """Accept the shared stop cleanup setting (stop always removes the managed TUI pane)."""

        self.m_force_cleanup = force_cleanup

    def set_force_cleanup(self, force_cleanup: bool) -> None:
        """Configure force cleanup using the shared lifecycle setter."""

        self.configure_stop_force_cleanup(force_cleanup=force_cleanup)

    def configure_request_dispatch(self, control: HeadlessDispatchControl | None) -> None:
        """Bind a caller's per-request dispatch permission and handoff callback."""

        self.service.configure_request_dispatch(control)

    def cancel_request_dispatch(self, control: HeadlessDispatchControl) -> None:
        """Revoke dispatch authority and interrupt the active RPC turn if handed off."""

        self.service.cancel_request_dispatch(control)

    def close(self) -> None:
        """Release caller-local dispatch state without stopping the owner or tmux TUI."""

        if self.m_service is not None:
            self.m_service.close()

    def close_control_connection(self) -> None:
        """Release local control state without stopping the live owner or TUI pane."""

        self.close()

    def terminal_attachment(self) -> CodexTerminalAttachment:
        """Inspect the recorded tmux Codex TUI pane independently of ServiceOwner readiness."""

        state = self.state
        try:
            with tmux_server_scope(state.tmux_socket_path, allow_start=False):
                if not tmux_session_exists(
                    session_name=state.tmux_session_name, allow_missing_server=True
                ):
                    return "detached"
                pane = next(
                    (
                        item
                        for item in list_tmux_panes(session_name=state.tmux_session_name)
                        if item.pane_id == state.tmux_pane_id
                        and item.window_id == state.tmux_window_id
                        and item.session_id == state.tmux_session_id
                    ),
                    None,
                )
        except (OSError, TmuxCommandError):
            return "unverified"
        if pane is None or pane.pane_dead:
            return "detached"
        if (
            pane.pane_pid is None
            or pane.pane_pid != state.pane_pid
            or state.pane_birth_token is None
            or _dispatch_origin_birth_token(pane.pane_pid) != state.pane_birth_token
        ):
            return "unverified"
        return "attached"

    def observe_managed_tui(self) -> ManagedControlObservationV1:
        """Project native app-server readiness and activity alongside terminal attachment."""

        attachment = self.terminal_attachment()
        try:
            observation = self.service.observe_managed_service()
            return observation.model_copy(
                update={
                    "source": "tui_native",
                    "terminal_attachment": attachment,
                }
            )
        except (OSError, ValueError, BackendExecutionError):
            state = self.state
            return ManagedControlObservationV1(
                source="tui_native",
                freshness="unknown",
                observed_at_utc=service_now(),
                owner_available=False,
                connection_ready=False,
                can_accept_prompt_now=False,
                service_incarnation=state.service_incarnation,
                native_session_id=state.native_session_id,
                terminal_attachment=attachment,
            )

    def observe_managed_control(self) -> ManagedControlObservationV1:
        """Alias for ``observe_managed_tui`` matching structured TUI runtime callers."""

        return self.observe_managed_tui()

    def read_request(self, request_id: str) -> ServiceRequestSnapshot | None:
        """Read durable request evidence for one managed prompt turn."""

        return self.service.read_request(request_id)

    def reconcile_owner_attempt(self, attempt: OwnerPromptAttempt) -> bool:
        """Report whether a persisted TUI prompt claim has settled in ServiceOwner records."""

        snapshot = self.read_request(attempt.request_id)
        return snapshot is not None and snapshot.state in {"completed", "interrupted", "failed"}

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
        """Submit one prompt through the detached ServiceOwner RPC channel."""

        return self.service.send_prompt(
            prompt,
            turn_artifact_dir_name=turn_artifact_dir_name,
            session_selection=session_selection,
            execution_model=execution_model,
            turn_timeout_seconds=turn_timeout_seconds,
            inactivity_timeout_seconds=inactivity_timeout_seconds,
            on_progress=on_progress,
        )

    def interrupt(self, operation_id: str | None = None) -> SessionControlResult:
        """Cancel the active managed turn over the detached ServiceOwner RPC channel."""

        return self.service.interrupt(operation_id=operation_id)

    def plugin_execution_identity(self) -> tuple[str, ...]:
        """Return verified generation, owner incarnation, and native Codex thread identity."""

        return self.service.plugin_execution_identity()

    def model_input_observations(self, digests: frozenset[str]) -> dict[str, str]:
        """Read opt-in Codex model input evidence from the bound incarnation."""

        return self.service.model_input_observations(digests)

    def terminate(self) -> SessionControlResult:
        """Stop both the detached ServiceOwner (with descendants) and the managed tmux TUI."""

        state = self.state
        if state.prepared is True:
            return SessionControlResult(
                status="ok",
                action="terminate",
                detail="Stopped prepared Codex app-server TUI session",
            )
        errors: list[str] = []
        service_result = self.service.terminate()
        if service_result.status != "ok":
            errors.append(service_result.detail)
        try:
            with tmux_server_scope(state.tmux_socket_path, allow_start=False):
                if tmux_session_exists(
                    session_name=state.tmux_session_name, allow_missing_server=True
                ):
                    panes = list_tmux_panes(session_name=state.tmux_session_name)
                    if panes and all(pane.session_id == state.tmux_session_id for pane in panes):
                        kill_tmux_session(
                            session_name=state.tmux_session_name,
                            session_id=state.tmux_session_id,
                        )
        except (OSError, ValueError, BackendExecutionError, TmuxCommandError) as exc:
            errors.append(str(exc))
        if errors:
            return SessionControlResult(
                status="error", action="terminate", detail="; ".join(errors)
            )
        return SessionControlResult(
            status="ok",
            action="terminate",
            detail="Stopped the Codex app-server owner and managed tmux TUI",
        )

    def stop(self) -> SessionControlResult:
        """Alias for ``terminate`` performing dual owner and tmux TUI teardown."""

        return self.terminate()

    def relaunch(
        self, *, chat_session: RelaunchChatSessionSelection | None = None
    ) -> SessionControlResult:
        """Start a fresh owner incarnation and tmux TUI pane for exact continue or fresh mode."""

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
                detail="Codex structured TUI relaunch requires new or its exact saved thread ID",
            )
        if previous.prepared is not True:
            stopped = self.terminate()
            if stopped.status != "ok":
                return SessionControlResult(
                    status="error", action="relaunch", detail=stopped.detail
                )
        try:
            self._start_session(
                tmux_session_name=previous.tmux_session_name,
                session_id=selection.session_id if selection.mode == "exact" else None,
            )
        except (OSError, ValueError, BackendExecutionError, TmuxCommandError) as exc:
            return SessionControlResult(status="error", action="relaunch", detail=str(exc))
        return SessionControlResult(
            status="ok",
            action="relaunch",
            detail="Relaunched the Codex app-server owner and managed tmux TUI",
        )

    def _verify_launch_binding(
        self, launch_plan: LaunchPlan, state: CodexAppServerTuiSessionState
    ) -> None:
        """Reject launch plans that retarget the saved private home or workspace."""

        if launch_plan.home_path.resolve() != Path(
            state.home
        ) or launch_plan.working_directory.resolve() != Path(state.working_directory):
            raise BackendExecutionError(
                "Codex structured TUI requires its recorded private home and workspace"
            )

    def _resolve_tmux_socket_path(self) -> str:
        """Resolve the target tmux server socket path for the managed viewport."""

        binding = self.plan.execution_binding
        recorded = self.plan.metadata.get("tmux_socket_path")
        if binding is not None and binding.tmux_socket:
            return binding.tmux_socket
        if isinstance(recorded, str) and recorded.strip():
            return recorded.strip()
        return capture_tmux_socket_path()

    def _tui_launch_root(self, incarnation: str) -> Path:
        """Return the owner-private directory for one tmux TUI wrapper invocation."""

        root = self.manifest_path.parent / "service" / service_component(incarnation) / "tui"
        root.mkdir(parents=True, mode=0o700, exist_ok=True)
        return root

    def _start_session(self, *, tmux_session_name: str | None, session_id: str | None) -> None:
        """Start detached ServiceOwner first, then attach the stock Codex TUI in tmux."""

        socket_path = self._resolve_tmux_socket_path()
        session_name = tmux_session_name or generate_tmux_session_name(
            tool="codex", role_name=self.plan.role_injection.role_name
        )
        with tmux_server_scope(socket_path):
            if tmux_session_exists(session_name=session_name, allow_missing_server=True):
                raise BackendExecutionError(
                    "Codex structured TUI refuses to reuse an existing tmux session"
                )

        # Step 1: start detached ServiceOwner and verify thread subscription BEFORE launching TUI.
        service = ManagedServiceSession.from_launch_plan(
            launch_plan=self.plan,
            session_manifest_path=self.manifest_path,
            tmux_session_name=session_name,
            provider_start=True,
            session_id=session_id,
        )
        startup = current_runtime_startup()
        try:
            state = self._launch_tmux_tui(
                service=service, session_name=session_name, socket_path=socket_path
            )
        except BaseException:
            if startup is None:
                with suppress(OSError, ValueError, BackendExecutionError):
                    service.terminate()
            raise
        service.set_state(state.to_service_state())
        self.m_service = service
        self.m_state = state
        if self.m_binding_changed_callback is not None:
            self.m_binding_changed_callback()

    def _launch_tmux_tui(
        self,
        *,
        service: ManagedServiceSession,
        session_name: str,
        socket_path: str,
    ) -> CodexAppServerTuiSessionState:
        """Create window 0 for the stock Codex TUI attached to the bound thread and verify it."""

        thread_id = service.state.native_session_id
        try:
            attach_command = codex_app_server_tui_attach_command_for_plan(
                self.plan, thread_id=thread_id
            )
        except LaunchPlanError as exc:
            raise BackendExecutionError(str(exc)) from exc

        launch_root = self._tui_launch_root(service.state.service_incarnation)
        created_tmux = False
        attached_session_id: str | None = None
        startup = current_runtime_startup()
        with tmux_server_scope(socket_path):
            try:
                if tmux_session_exists(session_name=session_name, allow_missing_server=True):
                    raise BackendExecutionError(
                        "Codex structured TUI refuses to overwrite an existing tmux session"
                    )
                create_tmux_session(
                    session_name=session_name,
                    working_directory=self.plan.working_directory.resolve(),
                    launch_plan=self.plan,
                )
                created_tmux = True
                created = prepare_headless_agent_window(
                    session_name=session_name, fresh_session=True
                )
                attached_session_id = created.session_id
                if attached_session_id is None:
                    raise BackendExecutionError("Could not verify the Codex TUI tmux session ID")
                environment = detached_tool_environment(self.plan.env, session_name=session_name)
                environment["CODEX_HOME"] = str(self.plan.home_path.resolve())
                overlay_tmux_rich_color_environment(environment)
                argv, _ = prepare_private_provider_command(
                    session_root=launch_root,
                    environment=environment,
                    command=attach_command,
                )
                publish_tmux_launch_environment(session_name=session_name, launch_plan=self.plan)
                if tmux_command(
                    ["set-option", "-w", "-t", created.window_id, "remain-on-exit", "on"]
                ).returncode:
                    raise BackendExecutionError("Could not retain the Codex TUI tmux pane")
                if tmux_command(
                    ["respawn-pane", "-k", "-t", created.pane_id, "exec " + shlex.join(argv)]
                ).returncode:
                    raise BackendExecutionError(
                        "Could not start the stock Codex TUI in the primary tmux pane"
                    )
                pane = self._verify_tui_pane_retained(
                    session_name=session_name,
                    pane_id=created.pane_id,
                    window_id=created.window_id,
                    session_id=attached_session_id,
                )
                pid = pane.pane_pid
                birth_token = None if pid is None else _dispatch_origin_birth_token(pid)
                if pid is None or birth_token is None:
                    raise BackendExecutionError("Could not verify the Codex TUI process identity")
                if service.observe_managed_service().connection_ready is not True:
                    raise BackendExecutionError(
                        "Codex app-server owner lost readiness while attaching the tmux TUI"
                    )
                return CodexAppServerTuiSessionState(
                    runtime_session_id=service.state.runtime_session_id,
                    generation_id=service.state.generation_id,
                    service_incarnation=service.state.service_incarnation,
                    native_session_id=thread_id,
                    tmux_session_name=session_name,
                    tmux_window_id=pane.window_id,
                    tmux_pane_id=pane.pane_id,
                    tmux_session_id=attached_session_id,
                    tmux_socket_path=socket_path,
                    pane_pid=pid,
                    pane_birth_token=birth_token,
                    home=str(self.plan.home_path.resolve()),
                    working_directory=str(self.plan.working_directory.resolve()),
                )
            except BaseException as exc:
                if startup is None:
                    if attached_session_id is not None:
                        with suppress(OSError, TmuxCommandError):
                            kill_tmux_session(
                                session_name=session_name, session_id=attached_session_id
                            )
                    elif created_tmux:
                        with suppress(OSError, TmuxCommandError):
                            cleanup_tmux_session(session_name=session_name)
                if isinstance(exc, TmuxCommandError):
                    raise BackendExecutionError(str(exc)) from None
                raise

    def _verify_tui_pane_retained(
        self,
        *,
        session_name: str,
        pane_id: str,
        window_id: str,
        session_id: str,
    ) -> TmuxPaneRecord:
        """Confirm bootstrap hands off to Codex TUI and the process survives startup grace."""

        def _find_pane() -> TmuxPaneRecord:
            """Resolve the live pane handle or raise when it exits during startup."""

            pane = next(
                (
                    item
                    for item in list_tmux_panes(session_name=session_name)
                    if item.pane_id == pane_id
                    and item.window_id == window_id
                    and item.session_id == session_id
                ),
                None,
            )
            if pane is None or pane.pane_dead:
                raise BackendExecutionError("Codex TUI exited during terminal startup")
            return pane

        bootstrap_deadline = time.monotonic() + _TUI_BOOTSTRAP_TIMEOUT_SECONDS
        while True:
            pane = _find_pane()
            if pane.pane_pid is None or not _is_bootstrap_process(pane.pane_pid):
                break
            remaining = bootstrap_deadline - time.monotonic()
            if remaining <= 0:
                raise BackendExecutionError(
                    "Codex TUI bootstrap wrapper did not hand off during terminal startup"
                )
            time.sleep(min(_TUI_STARTUP_POLL_INTERVAL, remaining))

        retention_deadline = time.monotonic() + _TUI_STARTUP_RETENTION_SECONDS
        while True:
            pane = _find_pane()
            remaining = retention_deadline - time.monotonic()
            if remaining <= 0:
                return pane
            time.sleep(min(_TUI_STARTUP_POLL_INTERVAL, remaining))
