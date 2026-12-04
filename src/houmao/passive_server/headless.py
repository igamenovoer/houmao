"""Headless agent lifecycle service for the passive server.

Manages the full lifecycle of server-launched headless agents: launch,
turn submission, turn status/events/artifacts, interrupt, stop, and
startup rebuild.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace
import json
import logging
import re
import threading
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal, cast

from houmao.agents.realm_controller.backends.headless_base import (
    HeadlessInteractiveSession,
)
from houmao.agents.realm_controller.backends.dispatch_control import (
    HeadlessDispatchControl,
    headless_dispatch_permission_allowed,
)
from houmao.agents.realm_controller.backends.headless_output import (
    HeadlessProvider,
    resolve_headless_provider,
)
from houmao.agents.realm_controller.backends.headless_runner import (
    load_headless_turn_events,
    read_headless_turn_return_code,
)
from houmao.agents.realm_controller.backends.hermes_headless import HermesHeadlessSession
from houmao.agents.realm_controller.backends.hermes_headless_protocol import (
    HERMES_HEADLESS_REQUEST,
    reconcile_hermes_headless_turn,
)
from houmao.agents.realm_controller.backends.tmux_runtime import (
    kill_tmux_session,
    tmux_session_exists,
)
from houmao.agents.realm_controller.errors import (
    BackendExecutionError,
    HeadlessTurnSettlementUnknown,
    LaunchPlanError,
    RuntimeStartupRollbackError,
    SessionManifestError,
)
from houmao.agents.realm_controller.startup_rollback import current_runtime_startup
from houmao.agents.realm_controller.gateway_access_runtime import gateway_access_for_manifest
from houmao.agents.realm_controller.gateway_models import GatewayChatSessionSelectorV1
from houmao.agents.realm_controller.headless_snapshots import (
    read_dsh_cli_safe_error,
    read_dsh_cli_terminal_source,
)
from houmao.agents.realm_controller.run_modes import resolve_run_mode
from houmao.agents.realm_controller.loaders import load_brain_manifest, load_role_package
from houmao.agents.realm_controller.manifest import (
    load_session_manifest,
    parse_session_manifest_payload,
)
from houmao.agents.realm_controller.models import HeadlessTurnSessionSelection, SessionEvent
from houmao.agents.realm_controller.owner_admission import (
    OwnerAdmissionError,
    OwnerPromptClaim,
    reserve_owner_prompt,
)
from houmao.agents.realm_controller.usage_models import UsagePage
from houmao.agents.realm_controller.usage_store import UsageStoreError
from houmao.agents.realm_controller.usage_support import (
    UsageService,
    headless_artifact_process_alive,
)
from houmao.agents.realm_controller.registry_storage import (
    publish_live_agent_record,
    remove_live_agent_record,
)
from houmao.agents.mailbox_runtime_support import parse_declarative_mailboxes_config
from houmao.agents.realm_controller.runtime import (
    RuntimeSessionController,
    resume_runtime_session,
    start_runtime_session,
)
from houmao.execution.context import execution_binding_scope, observed_local_binding
from houmao.execution.tmux import capture_tmux_socket_path, tmux_server_scope
from houmao.cao.models import CaoSuccessResponse
from houmao.gateway.access import GatewayAccessError
from houmao.gateway.owner_authority import PassiveBackingBinding, provision_passive_backing
from houmao.agents.model_selection import ModelConfig
from houmao.passive_server.config import PassiveServerConfig
from houmao.passive_server.models import (
    PassiveAgentActionResponse,
    PassiveHeadlessLaunchRequest,
    PassiveHeadlessLaunchResponse,
    PassiveHeadlessTurnAcceptedResponse,
    PassiveHeadlessTurnEventsResponse,
    PassiveHeadlessTurnStatusResponse,
    PassiveWorkRequestReceipt,
)
from houmao.server.managed_agents import (
    ManagedHeadlessActiveTurnRecord,
    ManagedHeadlessAuthorityRecord,
    ManagedHeadlessStore,
    ManagedHeadlessTurnRecord,
)
from houmao.server.models import (
    HoumaoHeadlessTurnEvent,
    HoumaoManagedAgentGatewayInternalHeadlessPromptRequest,
)

log = logging.getLogger(__name__)


def _authority_tmux_session_exists(authority: ManagedHeadlessAuthorityRecord) -> bool:
    """Probe only the concrete server selected by the persisted owner authority."""

    with tmux_server_scope(authority.tmux_socket_path):
        return tmux_session_exists(session_name=authority.tmux_session_name)


_HEADLESS_BACKENDS = frozenset(
    {"claude_headless", "codex_headless", "kimi_headless", "dsh_headless", "hermes_headless"}
)
_BACKING_HANDOFF_SECONDS = 5.0
_TURN_ID = re.compile(r"[A-Za-z0-9_-]{1,128}\Z")


def _headless_chat_selection(
    manifest_path: Path, chat: GatewayChatSessionSelectorV1 | None
) -> HeadlessTurnSessionSelection | None:
    """Resolve the requested native conversation under the current turn authority."""

    if chat is None or chat.mode == "auto":
        return None
    if chat.mode != "current":
        return HeadlessTurnSessionSelection(mode=chat.mode, session_id=chat.id)
    handle = load_session_manifest(manifest_path)
    manifest = parse_session_manifest_payload(handle.payload, source="runtime manifest")
    if manifest.headless is None or not manifest.headless.session_id:
        raise ValueError("The current native session is unavailable.")
    return HeadlessTurnSessionSelection(mode="exact", session_id=manifest.headless.session_id)


class _RelayedDispatchControl(HeadlessDispatchControl):
    """Use the gateway's selected fence without renewing or reactivating it."""

    def prepare_bridge_permission(
        self,
        turn_dir: Path,
        *,
        reader_gid: int | None = None,
        manifest_path: Path | None = None,
    ) -> Path:
        """Pass the current gateway permission through to the headless bridge."""

        del turn_dir, reader_gid, manifest_path
        self.require_allowed()
        if self.m_permission_path is None:
            raise BackendExecutionError("Immediate dispatch permission is unavailable")
        return self.m_permission_path


@dataclass(frozen=True)
class _BackingDispatch:
    """Current generation, launch options, and handoff signal for one fenced turn."""

    turn_id: str
    control: HeadlessDispatchControl
    settled: threading.Event
    deadline: float
    selection: HeadlessTurnSessionSelection | None
    execution: ModelConfig | None
    owner_claim: OwnerPromptClaim | None = None
    refused_before_launch: threading.Event | None = None


@dataclass(frozen=True)
class _WorkRequestHandoff:
    """Carry one detached request's proof fence and handoff evidence to its worker."""

    request_id: str
    deadline: float
    authorize: Callable[[str | None], None]
    settled: threading.Event
    confirmed: threading.Event
    refused: threading.Event


def _controller_primary_tmux_window_id(controller: RuntimeSessionController) -> str | None:
    """Return the controller primary tmux window id when state exposes it."""

    if not isinstance(controller.backend_session, HeadlessInteractiveSession):
        return None
    try:
        state = controller.backend_session.state
    except AttributeError:
        return None
    value = getattr(state, "tmux_window_id", None)
    return value if isinstance(value, str) and value.strip() else None


def _controller_primary_tmux_pane_id(controller: RuntimeSessionController) -> str | None:
    """Return the controller primary tmux pane id when state exposes it."""

    if not isinstance(controller.backend_session, HeadlessInteractiveSession):
        return None
    try:
        state = controller.backend_session.state
    except AttributeError:
        return None
    value = getattr(state, "tmux_pane_id", None)
    return value if isinstance(value, str) and value.strip() else None


class _StoreConfigAdapter:
    """Minimal adapter so ``ManagedHeadlessStore`` can use passive-server config."""

    def __init__(self, managed_agents_root: Path) -> None:
        self.managed_agents_root = managed_agents_root


class _ManagedHeadlessHandle:
    """In-memory handle for one live server-managed headless agent."""

    def __init__(
        self,
        *,
        authority: ManagedHeadlessAuthorityRecord,
        controller: RuntimeSessionController | None,
    ) -> None:
        self.authority = authority
        self.controller = controller
        self.turn_worker: threading.Thread | None = None


@dataclass(frozen=True)
class PassiveManagedHeadlessControlState:
    """Live compatibility posture for one passive-server-managed headless agent."""

    authority: ManagedHeadlessAuthorityRecord
    controller: RuntimeSessionController | None
    runtime_resumable: bool
    tmux_session_live: bool
    can_accept_prompt_now: bool
    interruptible: bool
    active_turn: ManagedHeadlessActiveTurnRecord | None
    latest_turn: ManagedHeadlessTurnRecord | None


class _HeadlessStartupPublicationError(RuntimeError):
    """Signal a failure to establish passive managed owner authority."""


class HeadlessAgentService:
    """Manages server-launched headless agent lifecycle.

    Responsibilities:
    - Launch headless agents via ``start_runtime_session()``
    - Manage turn submission, status, events, and artifacts
    - Rebuild in-memory handles on startup
    - Stop / interrupt individual agents
    """

    def __init__(self, config: PassiveServerConfig) -> None:
        self.m_config = config
        adapter = _StoreConfigAdapter(config.managed_agents_root)
        self.m_store = ManagedHeadlessStore(config=cast(Any, adapter))
        self.m_handles: dict[str, _ManagedHeadlessHandle] = {}
        self.m_lock = threading.RLock()
        self.m_usage_services: dict[str, UsageService] = {}

    # -- lifecycle ------------------------------------------------------------

    def start(self) -> None:
        """Ensure directories exist and rebuild handles for surviving agents."""

        self.m_store.ensure_directories()
        self._rebuild_handles()

    def stop(self) -> None:
        """Best-effort cleanup (handles stay; no forced termination)."""

        with self.m_lock:
            services = list(self.m_usage_services.values())
        for service in services:
            service.stop()

    # -- launch ---------------------------------------------------------------

    def launch(
        self, request: PassiveHeadlessLaunchRequest
    ) -> PassiveHeadlessLaunchResponse | tuple[int, dict[str, Any]]:
        """Launch a new headless agent and return its tracked identity."""

        resolved_tool = request.tool.strip()
        working_dir = Path(request.working_directory).expanduser().resolve()
        if not working_dir.is_dir():
            return (
                422,
                {
                    "detail": "Native headless launch requires an existing working_directory directory."
                },
            )

        agent_def_dir = Path(request.agent_def_dir).expanduser().resolve()
        if not agent_def_dir.is_dir():
            return (
                422,
                {"detail": "Native headless launch requires an existing agent_def_dir directory."},
            )

        manifest_path = Path(request.brain_manifest_path).expanduser().resolve()
        if not manifest_path.is_file():
            return (
                422,
                {"detail": "Native headless launch requires an existing brain_manifest_path file."},
            )

        resolved_role_name = None
        if request.role_name is not None and request.role_name.strip():
            resolved_role_name = request.role_name.strip()

        try:
            manifest = load_brain_manifest(manifest_path)
            if resolved_role_name is not None:
                load_role_package(agent_def_dir, resolved_role_name)
        except (LaunchPlanError, SessionManifestError) as exc:
            return (422, {"detail": str(exc)})

        manifest_tool = str(manifest.get("inputs", {}).get("tool", "")).strip()
        if manifest_tool != resolved_tool:
            return (
                422,
                {
                    "detail": (
                        "Native headless launch requires tool to match "
                        f"brain_manifest_path inputs.tool; got request={resolved_tool!r} "
                        f"manifest={manifest_tool!r}."
                    )
                },
            )

        try:
            resolved_backend = resolve_run_mode(
                resolved_tool, entrypoint="passive_headless"
            ).backend
        except LaunchPlanError as exc:
            return (422, {"detail": str(exc)})
        if resolved_backend not in _HEADLESS_BACKENDS:
            return (
                422,
                {
                    "detail": (
                        f"Native headless launch for tool `{resolved_tool}` did not resolve to "
                        "a supported headless backend."
                    )
                },
            )
        backend = cast(
            Literal[
                "claude_headless",
                "codex_headless",
                "kimi_headless",
                "dsh_headless",
                "hermes_headless",
            ],
            resolved_backend,
        )

        declared_mailboxes = (
            parse_declarative_mailboxes_config(
                request.mailboxes.model_dump(mode="json"), source="headless launch mailboxes"
            )
            if request.mailboxes is not None
            else None
        )

        tracked_agent_id = uuid.uuid4().hex[:12]
        now_utc = datetime.now(UTC).isoformat(timespec="seconds")
        authority: ManagedHeadlessAuthorityRecord | None = None

        def publish_startup(controller: RuntimeSessionController) -> None:
            """Commit the passive owner's discovery before returning a live handle."""

            nonlocal authority
            manifest = controller.manifest_path.resolve()
            try:
                access = gateway_access_for_manifest(manifest)
                self._publish_controller_registry_record(controller)
                authority = ManagedHeadlessAuthorityRecord(
                    tracked_agent_id=tracked_agent_id,
                    backend=backend,
                    tool=resolved_tool,
                    manifest_path=str(manifest),
                    session_root=str(manifest.parent),
                    tmux_session_name=controller.tmux_session_name or tracked_agent_id,
                    tmux_socket_path=controller.launch_plan.metadata.get("tmux_socket_path"),
                    tmux_window_id=_controller_primary_tmux_window_id(controller),
                    tmux_pane_id=_controller_primary_tmux_pane_id(controller),
                    agent_def_dir=str(agent_def_dir),
                    agent_name=controller.agent_identity,
                    agent_id=controller.agent_id,
                    created_at_utc=now_utc,
                    updated_at_utc=now_utc,
                )
                startup = current_runtime_startup()
                assert startup is not None
                startup.create_directory(self.m_store.agent_root(tracked_agent_id=tracked_agent_id))
                self.m_store.write_authority(authority)
                provision_passive_backing(
                    access.private_root,
                    PassiveBackingBinding(
                        target=access.target,
                        api_base_url=self.m_config.api_base_url,
                        tracked_agent_id=tracked_agent_id,
                    ),
                )
            except (OSError, SessionManifestError, GatewayAccessError, ValueError) as exc:
                raise _HeadlessStartupPublicationError(
                    "Managed headless launch could not establish current owner authority"
                ) from exc

        try:
            execution = observed_local_binding(
                working_directory=working_dir,
                runtime_root=self.m_config.runtime_root,
                registry_root=self.m_config.registry_root,
                tmux_socket=capture_tmux_socket_path(),
            )
            with execution_binding_scope(execution), tmux_server_scope(execution.tmux_socket):
                controller = start_runtime_session(
                    agent_def_dir=agent_def_dir,
                    brain_manifest_path=manifest_path,
                    role_name=resolved_role_name,
                    backend=backend,
                    mode="headless",
                    runtime_root=self.m_config.runtime_root,
                    shared_runtime_root=self.m_config.runtime_root,
                    working_directory=working_dir,
                    api_base_url=self.m_config.api_base_url,
                    agent_name=request.agent_name,
                    agent_id=request.agent_id,
                    agent_id_mode=request.agent_id_mode,
                    mailboxes=declared_mailboxes,
                    headless_display_style=request.headless_display_style,
                    headless_display_detail=request.headless_display_detail,
                    registry_launch_authority="external",
                    gateway_admin_seed=request.gateway_admin_seed,
                    publish_external_startup=publish_startup,
                )
        except _HeadlessStartupPublicationError as exc:
            return (503, {"detail": str(exc)})
        except RuntimeStartupRollbackError as exc:
            if isinstance(exc.startup_error, _HeadlessStartupPublicationError):
                return (503, {"detail": str(exc)})
            if isinstance(exc.startup_error, RuntimeError):
                return (422, {"detail": str(exc)})
            return (500, {"detail": f"Failed to start headless agent: {exc}"})
        except (LaunchPlanError, SessionManifestError, RuntimeError) as exc:
            return (422, {"detail": str(exc)})
        except Exception as exc:
            log.error("Failed to start runtime session for headless agent: %s", exc)
            return (500, {"detail": f"Failed to start headless agent: {exc}"})

        assert authority is not None
        handle = _ManagedHeadlessHandle(authority=authority, controller=controller)
        with self.m_lock:
            self.m_handles[tracked_agent_id] = handle
        self._start_usage_service(authority)

        log.info(
            "Launched headless agent %s (tool=%s, backend=%s)",
            tracked_agent_id,
            resolved_tool,
            backend,
        )

        return PassiveHeadlessLaunchResponse(
            tracked_agent_id=tracked_agent_id,
            agent_name=controller.agent_identity or tracked_agent_id,
            manifest_path=authority.manifest_path,
            session_root=authority.session_root,
            detail=f"Headless agent launched: {tracked_agent_id}",
        )

    # -- turns ----------------------------------------------------------------

    def submit_turn(
        self,
        tracked_agent_id: str,
        prompt: str,
        *,
        chat_session: GatewayChatSessionSelectorV1 | None = None,
        execution: ModelConfig | None = None,
        authorize_effect: Callable[[], None] | None = None,
    ) -> PassiveHeadlessTurnAcceptedResponse | tuple[int, dict[str, Any]]:
        """Submit a turn to a managed headless agent."""

        with self.m_lock:
            return self._submit_turn_locked(
                tracked_agent_id,
                prompt,
                chat_session=chat_session,
                execution=execution,
                authorize_effect=authorize_effect,
            )

    def submit_work_request(
        self,
        tracked_agent_id: str,
        prompt: str,
        *,
        authorize_handoff: Callable[[str | None], None],
    ) -> PassiveWorkRequestReceipt | tuple[int, dict[str, Any]]:
        """Dispatch once through the qualified detached DSH owner and wait for handoff."""

        request = _WorkRequestHandoff(
            request_id=uuid.uuid4().hex[:12],
            deadline=time.monotonic() + _BACKING_HANDOFF_SECONDS,
            authorize=authorize_handoff,
            settled=threading.Event(),
            confirmed=threading.Event(),
            refused=threading.Event(),
        )
        with self.m_lock:
            result = self._submit_turn_locked(tracked_agent_id, prompt, work_request=request)
        if isinstance(result, tuple):
            return result
        request.settled.wait(timeout=max(0.0, request.deadline - time.monotonic()))
        if request.confirmed.is_set():
            return PassiveWorkRequestReceipt(request_id=request.request_id, outcome="handed_off")
        if request.refused.is_set():
            return PassiveWorkRequestReceipt(
                request_id=request.request_id, outcome="not_sent", error_code="authority_changed"
            )
        return PassiveWorkRequestReceipt(
            request_id=request.request_id, outcome="unknown", error_code="handoff_unconfirmed"
        )

    def _submit_turn_locked(
        self,
        tracked_agent_id: str,
        prompt: str,
        *,
        backing: _BackingDispatch | None = None,
        chat_session: GatewayChatSessionSelectorV1 | None = None,
        execution: ModelConfig | None = None,
        authorize_effect: Callable[[], None] | None = None,
        work_request: _WorkRequestHandoff | None = None,
    ) -> PassiveHeadlessTurnAcceptedResponse | tuple[int, dict[str, Any]]:
        """Reserve durable admission before another caller can start a worker."""

        self._refresh_recovered_active_turn(tracked_agent_id)
        handle = self._require_handle(tracked_agent_id)
        if handle is None:
            if work_request is not None:
                return (404, {"error_code": "target_unavailable"})
            return (404, {"detail": f"Managed headless agent not found: {tracked_agent_id}"})
        if work_request is not None and handle.authority.backend != "dsh_headless":
            return (501, {"error_code": "unsupported_backend"})

        if handle.controller is None:
            if work_request is not None:
                return (503, {"error_code": "target_unavailable"})
            return (
                503,
                {"detail": f"No live controller for agent {tracked_agent_id} (rebuild pending)"},
            )

        backend_session = handle.controller.backend_session
        if not isinstance(backend_session, HeadlessInteractiveSession):
            return (500, {"detail": "Agent backend does not support headless turns"})

        existing_active = self.m_store.read_active_turn(tracked_agent_id=tracked_agent_id)
        if existing_active is not None:
            if work_request is not None:
                return (409, {"error_code": "not_ready"})
            return (
                409,
                {
                    "detail": (
                        f"Agent {tracked_agent_id} already has an active turn: "
                        f"{existing_active.turn_id}"
                    )
                },
            )

        existing_turns = self.m_store.list_turn_records(tracked_agent_id=tracked_agent_id)
        turn_index = len(existing_turns) + 1
        turn_id = (
            work_request.request_id
            if work_request is not None
            else backing.turn_id
            if backing is not None
            else uuid.uuid4().hex[:12]
        )
        if any(record.turn_id == turn_id for record in existing_turns):
            return (409, {"detail": "The selected turn has already been admitted"})
        if handle.authority.backend == "hermes_headless" and execution is not None:
            return (422, {"detail": "Hermes uses its launch-selected model for every turn."})
        now_utc = datetime.now(UTC).isoformat(timespec="seconds")

        manifest_path = Path(handle.authority.manifest_path)
        if (
            handle.authority.backend in {"dsh_headless", "hermes_headless"}
            and chat_session is not None
            and chat_session.mode == "tool_last_or_new"
        ):
            detail = (
                "DSH requires an explicit new or exact native session."
                if handle.authority.backend == "dsh_headless"
                else "Hermes does not support latest-session selection."
            )
            return (422, {"detail": detail})
        try:
            selection = _headless_chat_selection(manifest_path, chat_session)
        except (OSError, SessionManifestError, ValueError) as exc:
            return (422, {"detail": str(exc)})
        if authorize_effect is not None:
            authorize_effect()
        if backing is None and handle.authority.backend in {"dsh_headless", "hermes_headless"}:
            generation = handle.controller.registry_generation_id
            if generation is None:
                return (503, {"detail": "Managed headless generation is unavailable"})
            try:
                claim = reserve_owner_prompt(
                    manifest_path, generation, request_id=turn_id, origin="passive"
                )
            except OwnerAdmissionError as exc:
                status = 409 if exc.code in {"not_ready", "uncertain", "duplicate_request"} else 503
                return (status, {"detail": str(exc), "error_code": exc.code})
            deadline = work_request.deadline if work_request is not None else time.monotonic() + 300
            authorization_claimed = False

            def allowed() -> bool:
                """Recheck the original detached selection at the native launch fence."""

                nonlocal authorization_claimed
                if not claim.active():
                    if work_request is not None and control.m_permission_path is None:
                        work_request.refused.set()
                    return False
                try:
                    if work_request is not None:
                        work_request.authorize(None if authorization_claimed else turn_id)
                        authorization_claimed = True
                    elif authorize_effect is not None:
                        authorize_effect()
                except GatewayAccessError:
                    if work_request is not None and control.m_permission_path is None:
                        work_request.refused.set()
                    return False
                return True

            def confirm() -> None:
                """Publish the durable owner receipt before waking the HTTP caller."""

                claim.handoff()
                if work_request is not None:
                    work_request.confirmed.set()
                    work_request.settled.set()

            control = HeadlessDispatchControl.from_callbacks(
                allowed=allowed,
                confirmed=confirm,
                deadline=deadline,
                manifest_path=manifest_path,
                generation_id=generation,
            )
            if work_request is not None:
                try:
                    work_request.authorize(None)
                except GatewayAccessError as exc:
                    claim.finish("failed", evidence="detached_request_fence_refused")
                    return (exc.status_code, {"error_code": exc.code})
            backing = _BackingDispatch(
                turn_id,
                control,
                work_request.settled if work_request is not None else threading.Event(),
                deadline,
                None,
                execution,
                owner_claim=claim,
                refused_before_launch=work_request.refused if work_request is not None else None,
            )
        if backing is not None and backing.owner_claim is not None:
            backing = replace(backing, selection=selection)
        turn_artifact_dir = str(
            manifest_path.parent / f"{manifest_path.stem}.turn-artifacts" / turn_id
        )
        active_turn = ManagedHeadlessActiveTurnRecord(
            tracked_agent_id=tracked_agent_id,
            turn_id=turn_id,
            turn_index=turn_index,
            turn_artifact_dir=turn_artifact_dir,
            started_at_utc=now_utc,
            tmux_session_name=handle.authority.tmux_session_name,
            tmux_window_id=handle.authority.tmux_window_id,
            tmux_pane_id=handle.authority.tmux_pane_id,
        )
        turn_record = ManagedHeadlessTurnRecord(
            tracked_agent_id=tracked_agent_id,
            turn_id=turn_id,
            turn_index=turn_index,
            status="active",
            started_at_utc=now_utc,
            turn_artifact_dir=turn_artifact_dir,
            tmux_session_name=handle.authority.tmux_session_name,
            tmux_window_id=handle.authority.tmux_window_id,
            tmux_pane_id=handle.authority.tmux_pane_id,
        )
        worker_arguments = (tracked_agent_id, turn_id, prompt, handle.controller)
        worker_options: dict[str, Any] = {}
        if backing is not None:
            worker_options["backing"] = backing
        else:
            if selection is not None:
                worker_options["selection"] = selection
            if execution is not None:
                worker_options["execution"] = execution
            if authorize_effect is not None:
                worker_options["authorize_effect"] = authorize_effect
        worker = threading.Thread(
            target=self._run_turn_worker,
            args=worker_arguments,
            kwargs=worker_options,
            name=f"houmao-headless-turn-{tracked_agent_id}-{turn_id}",
            daemon=True,
        )
        try:
            Path(turn_artifact_dir).mkdir(parents=True, exist_ok=True, mode=0o700)
            self.m_store.write_active_turn(active_turn)
            self.m_store.write_turn_record(turn_record)
            handle.turn_worker = worker
            worker.start()
        except BaseException:
            if backing is not None and backing.owner_claim is not None:
                backing.owner_claim.finish("failed", evidence="passive_start_refused")
            raise

        return PassiveHeadlessTurnAcceptedResponse(
            tracked_agent_id=tracked_agent_id,
            turn_id=turn_id,
            turn_index=turn_index,
            turn_status="active",
            detail=f"Turn {turn_id} submitted (index={turn_index})",
        )

    def dispatch_backing(
        self, tracked_agent_id: str, payload: HoumaoManagedAgentGatewayInternalHeadlessPromptRequest
    ) -> CaoSuccessResponse | tuple[int, dict[str, Any]]:
        """Accept a fenced turn and wait only for confirmed process handoff."""

        turn_id = payload.turn_id or uuid.uuid4().hex[:12]
        if not _TURN_ID.fullmatch(turn_id):
            return (422, {"detail": "Invalid backing turn identifier"})
        with self.m_lock:
            handle = self._require_handle(tracked_agent_id)
            if handle is None or handle.controller is None:
                return (503, {"detail": "Managed backing controller is unavailable"})
            try:
                dispatch = self._backing_dispatch(handle.authority, payload, turn_id=turn_id)
            except (OSError, RuntimeError, ValueError):
                return (503, {"detail": "Managed backing dispatch permission is unavailable"})
            result = self._submit_turn_locked(tracked_agent_id, payload.prompt, backing=dispatch)
        if isinstance(result, tuple):
            return result
        dispatch.settled.wait(timeout=max(0.0, dispatch.deadline - time.monotonic()))
        if not dispatch.control.m_handoff_confirmed.is_set():
            dispatch.control.cancel()
            return (503, {"detail": "Managed backing handoff could not be confirmed"})
        return CaoSuccessResponse(success=True)

    def _backing_dispatch(
        self,
        authority: ManagedHeadlessAuthorityRecord,
        payload: HoumaoManagedAgentGatewayInternalHeadlessPromptRequest,
        *,
        turn_id: str,
    ) -> _BackingDispatch:
        """Capture owner scope and the original gateway launch fence, when present."""

        manifest_path = Path(authority.manifest_path)
        access = gateway_access_for_manifest(manifest_path)
        settled = threading.Event()
        deadline = time.monotonic() + _BACKING_HANDOFF_SECONDS
        guard: Path | None = None
        if payload.dispatch_guard_file is not None:
            turn_root = manifest_path.parent / f"{manifest_path.stem}.turn-artifacts"
            guard = turn_root / turn_id / ".dispatch-permission.json"
            if (
                Path(payload.dispatch_guard_file) != guard
                or any(path.is_symlink() for path in (turn_root, guard.parent, guard))
                or guard.stat().st_size > 4096
            ):
                raise ValueError("invalid backing dispatch permission")
            raw_guard = json.loads(guard.read_text(encoding="utf-8"))
            if (
                not isinstance(raw_guard, dict)
                or raw_guard.get("manifest_path") != str(manifest_path)
                or raw_guard.get("registry_generation_id") != access.target.incarnation
                or not headless_dispatch_permission_allowed(guard)
            ):
                raise ValueError("invalid backing dispatch permission")
            deadline = min(
                deadline, time.monotonic() + float(raw_guard["expires_at"]) - time.time()
            )

        def allowed() -> bool:
            """Recheck the current managed body before input or handoff."""

            access.require_current()
            return self.access_body_is_live(
                authority.tracked_agent_id, manifest_path=manifest_path
            ) and (guard is None or headless_dispatch_permission_allowed(guard))

        control_type = _RelayedDispatchControl if guard is not None else HeadlessDispatchControl
        control = control_type.from_callbacks(
            allowed=allowed,
            confirmed=settled.set,
            deadline=deadline,
            manifest_path=manifest_path,
            generation_id=access.target.incarnation,
        )
        if guard is not None:
            control.m_permission_path = guard
        control.require_allowed()
        return _BackingDispatch(
            turn_id,
            control,
            settled,
            deadline,
            _headless_chat_selection(manifest_path, payload.chat_session),
            payload.execution.to_model_config() if payload.execution else None,
        )

    def turn_status(
        self, tracked_agent_id: str, turn_id: str
    ) -> PassiveHeadlessTurnStatusResponse | tuple[int, dict[str, Any]]:
        """Return the status of one turn."""

        self._refresh_recovered_active_turn(tracked_agent_id)
        record = self.m_store.read_turn_record(tracked_agent_id=tracked_agent_id, turn_id=turn_id)
        if record is None:
            return (404, {"detail": f"Turn not found: {turn_id}"})

        return PassiveHeadlessTurnStatusResponse(
            tracked_agent_id=tracked_agent_id,
            turn_id=turn_id,
            turn_index=record.turn_index,
            status=record.status,
            started_at_utc=record.started_at_utc,
            completed_at_utc=record.completed_at_utc,
            returncode=record.returncode,
            completion_source=record.completion_source,
            stdout_path=record.stdout_path,
            stderr_path=record.stderr_path,
            error=record.error,
        )

    def turn_events(
        self, tracked_agent_id: str, turn_id: str
    ) -> PassiveHeadlessTurnEventsResponse | tuple[int, dict[str, Any]]:
        """Return structured events from the turn's finalized stdout artifact."""

        self._refresh_recovered_active_turn(tracked_agent_id)
        record = self.m_store.read_turn_record(tracked_agent_id=tracked_agent_id, turn_id=turn_id)
        if record is None:
            return (404, {"detail": f"Turn not found: {turn_id}"})

        entries: list[HoumaoHeadlessTurnEvent] = []
        turn_dir = Path(record.turn_artifact_dir)
        if turn_dir.is_dir():
            try:
                events = load_headless_turn_events(
                    turn_dir=turn_dir,
                    provider=self._headless_provider(tracked_agent_id=tracked_agent_id),
                    output_format=self._headless_output_format(tracked_agent_id=tracked_agent_id),
                    turn_index=record.turn_index,
                )
                for event in events:
                    entries.append(
                        HoumaoHeadlessTurnEvent(
                            kind=event.kind,
                            message=event.message,
                            turn_index=event.turn_index,
                            timestamp_utc=event.timestamp_utc,
                            payload=event.payload,
                        )
                    )
            except (OSError, RuntimeError, ValueError):
                log.warning(
                    "Failed to load persisted headless turn events for %s/%s",
                    tracked_agent_id,
                    turn_id,
                )

        return PassiveHeadlessTurnEventsResponse(
            tracked_agent_id=tracked_agent_id,
            turn_id=turn_id,
            entries=entries,
        )

    def turn_artifact_text(
        self, tracked_agent_id: str, turn_id: str, name: str
    ) -> str | tuple[int, dict[str, Any]]:
        """Return the text content of a named turn artifact (stdout / stderr)."""

        record = self.m_store.read_turn_record(tracked_agent_id=tracked_agent_id, turn_id=turn_id)
        if record is None:
            return (404, {"detail": f"Turn not found: {turn_id}"})

        if name == "stdout":
            path_str = record.stdout_path
        elif name == "stderr":
            path_str = record.stderr_path
        else:
            return (404, {"detail": f"Unknown artifact: {name}"})

        if not path_str:
            return (404, {"detail": f"Artifact '{name}' not available for turn {turn_id}"})

        artifact_path = Path(path_str)
        if not artifact_path.is_file():
            return (404, {"detail": "The selected artifact file is unavailable"})

        return artifact_path.read_text(encoding="utf-8", errors="replace")

    # -- interrupt / stop -----------------------------------------------------

    def interrupt_managed(
        self, tracked_agent_id: str, *, authorize_effect: Callable[[], None] | None = None
    ) -> PassiveAgentActionResponse | tuple[int, dict[str, Any]]:
        """Send interrupt to a managed headless agent."""

        handle = self._require_handle(tracked_agent_id)
        if handle is None:
            return (404, {"detail": f"Managed headless agent not found: {tracked_agent_id}"})

        if handle.controller is None:
            return (
                503,
                {"detail": f"No live controller for agent {tracked_agent_id}"},
            )

        backend_session = handle.controller.backend_session
        if not isinstance(backend_session, HeadlessInteractiveSession):
            return (500, {"detail": "Agent backend does not support interrupt"})

        if handle.authority.backend == "hermes_headless":
            if authorize_effect is not None:
                authorize_effect()
            with tmux_server_scope(handle.authority.tmux_socket_path):
                hermes_result = backend_session.interrupt()
            if hermes_result.status != "ok":
                return (409, {"detail": hermes_result.detail})
            return PassiveAgentActionResponse(
                agent_id=tracked_agent_id, detail=hermes_result.detail
            )

        with self.m_lock:
            if authorize_effect is not None:
                authorize_effect()
            active = self.m_store.read_active_turn(tracked_agent_id=tracked_agent_id)
            if active is not None:
                requested_at = active.interrupt_requested_at_utc or datetime.now(UTC).isoformat()
                self.m_store.write_active_turn(
                    active.model_copy(update={"interrupt_requested_at_utc": requested_at})
                )
                record = self.m_store.read_turn_record(
                    tracked_agent_id=tracked_agent_id, turn_id=active.turn_id
                )
                if record is not None and record.status == "active":
                    self.m_store.write_turn_record(
                        record.model_copy(update={"interrupt_requested_at_utc": requested_at})
                    )

        try:
            with tmux_server_scope(handle.authority.tmux_socket_path):
                result = backend_session.interrupt()
            if handle.authority.backend == "dsh_headless" and result.status != "ok":
                return (409, {"detail": result.detail or "The DSH worker identity is unresolved."})
            detail = f"Interrupt sent: {result.detail}" if result.detail else "Interrupt sent"
        except Exception as exc:
            detail = f"Interrupt attempted with error: {exc}"

        return PassiveAgentActionResponse(
            agent_id=tracked_agent_id,
            detail=detail,
        )

    def stop_managed(
        self, tracked_agent_id: str, *, authorize_effect: Callable[[], None] | None = None
    ) -> PassiveAgentActionResponse | tuple[int, dict[str, Any]]:
        """Stop managed execution while preserving any owned finalized usage."""

        handle = self._require_handle(tracked_agent_id)
        if handle is None:
            return (404, {"detail": f"Managed headless agent not found: {tracked_agent_id}"})

        authority = handle.authority

        # Join any active turn worker
        if handle.turn_worker is not None and handle.turn_worker.is_alive():
            handle.turn_worker.join(timeout=5.0)

        if authorize_effect is not None:
            authorize_effect()

        # Stop the runtime controller
        if handle.controller is not None:
            try:
                with tmux_server_scope(authority.tmux_socket_path):
                    handle.controller.backend_session.close()
            except Exception as exc:
                log.warning("Error closing backend session for %s: %s", tracked_agent_id, exc)

        # Kill tmux session
        try:
            with tmux_server_scope(authority.tmux_socket_path):
                kill_tmux_session(session_name=authority.tmux_session_name)
        except Exception as exc:
            log.warning("Error killing tmux session for %s: %s", tracked_agent_id, exc)

        # Clear shared registry
        agent_id = authority.agent_id or tracked_agent_id
        try:
            remove_live_agent_record(agent_id, env=self.m_config.registry_helper_env())
        except Exception as exc:
            log.warning("Error clearing registry for %s: %s", tracked_agent_id, exc)

        usage_path = Path(authority.session_root) / "usage" / "records.sqlite3"
        if usage_path.is_file():
            self._reconcile_usage(authority)
            self._usage_service(authority).stop()
            with self.m_lock:
                self.m_handles[tracked_agent_id] = _ManagedHeadlessHandle(
                    authority=authority, controller=None
                )
        else:
            self.m_store.delete_agent(tracked_agent_id=tracked_agent_id)
            with self.m_lock:
                self.m_handles.pop(tracked_agent_id, None)

        log.info("Stopped managed headless agent %s", tracked_agent_id)

        return PassiveAgentActionResponse(
            agent_id=tracked_agent_id,
            detail=f"Agent {tracked_agent_id} stopped and cleaned up",
        )

    # -- queries --------------------------------------------------------------

    def is_managed(self, tracked_agent_id: str) -> bool:
        """Return whether a tracked agent id is owned by this service."""

        with self.m_lock:
            return tracked_agent_id in self.m_handles

    def resolve_managed_matches(self, agent_ref: str) -> tuple[str, ...]:
        """Return managed tracked ids matching one tracked/published/name reference."""

        candidate = agent_ref.strip()
        if not candidate:
            return ()

        matches: list[str] = []
        with self.m_lock:
            handles = list(self.m_handles.items())
        for tracked_agent_id, handle in handles:
            authority = handle.authority
            aliases = {tracked_agent_id}
            if authority.agent_name is not None:
                aliases.add(authority.agent_name)
            if authority.agent_id is not None:
                aliases.add(authority.agent_id)
            if candidate in aliases:
                matches.append(tracked_agent_id)
        return tuple(sorted(set(matches)))

    def resolve_managed_tracked_id(self, agent_ref: str) -> str | None:
        """Resolve one managed tracked id when the reference is unambiguous."""

        matches = self.resolve_managed_matches(agent_ref)
        if len(matches) != 1:
            return None
        return matches[0]

    def resolve_usage_matches(self, agent_ref: str) -> tuple[str, ...]:
        """Resolve durable authority aliases without requiring a live controller."""

        candidate = agent_ref.strip()
        if not candidate:
            return ()
        authorities = {
            authority.tracked_agent_id: authority
            for authority in self.m_store.list_authority_records()
        }
        with self.m_lock:
            authorities.update(
                (tracked_id, handle.authority) for tracked_id, handle in self.m_handles.items()
            )
        return tuple(
            sorted(
                tracked_id
                for tracked_id, authority in authorities.items()
                if candidate in {tracked_id, authority.agent_id, authority.agent_name}
            )
        )

    def access_authority(self, tracked_agent_id: str) -> ManagedHeadlessAuthorityRecord | None:
        """Return retained authority without probing or resuming a body."""

        handle = self._require_handle(tracked_agent_id)
        if handle is not None:
            return handle.authority
        return self.m_store.read_authority(tracked_agent_id=tracked_agent_id)

    def access_body_is_live(self, tracked_agent_id: str, *, manifest_path: Path) -> bool:
        """Check the matched controller and its specific tmux session."""

        handle = self._require_handle(tracked_agent_id)
        return (
            handle is not None
            and handle.controller is not None
            and Path(handle.authority.manifest_path) == manifest_path
            and _authority_tmux_session_exists(handle.authority)
        )

    def get_usage(
        self, tracked_agent_id: str, *, after: str | None = None, limit: int = 100
    ) -> UsagePage | tuple[int, dict[str, Any]]:
        """Read finalized authority-owned usage without starting or scanning a source."""

        handle = self._require_handle(tracked_agent_id)
        authority = (
            handle.authority
            if handle is not None
            else self.m_store.read_authority(tracked_agent_id=tracked_agent_id)
        )
        if authority is None:
            return (404, {"detail": f"Managed agent not found: {tracked_agent_id}"})
        try:
            return self._usage_service(authority).get_usage(after=after, limit=limit)
        except UsageStoreError:
            return (503, {"detail": "Usage history is unavailable"})
        except ValueError:
            return (422, {"detail": "Invalid usage cursor or page limit"})

    def _usage_service(self, authority: ManagedHeadlessAuthorityRecord) -> UsageService:
        """Get a manifest-bound accounting reader, leaving collection lifecycle explicit."""

        manifest_path = Path(authority.manifest_path).expanduser().resolve()
        key = str(manifest_path)
        with self.m_lock:
            cached = self.m_usage_services.get(key)
        if cached is not None:
            return cached
        service = UsageService.from_manifest(manifest_path)
        with self.m_lock:
            return self.m_usage_services.setdefault(key, service)

    def _start_usage_service(self, authority: ManagedHeadlessAuthorityRecord) -> None:
        """Resume accounting recovery outside ordinary history queries."""

        try:
            self._usage_service(authority).start()
        except (UsageStoreError, ValueError, OSError):
            log.warning("Usage startup failed for managed agent %s", authority.tracked_agent_id)

    def _reconcile_usage(self, authority: ManagedHeadlessAuthorityRecord) -> None:
        """Retry durable finalization without replacing existing usage records."""

        try:
            self._usage_service(authority).reconcile()
        except (UsageStoreError, ValueError, OSError):
            log.warning("Usage recovery failed for managed agent %s", authority.tracked_agent_id)

    def get_managed_control_state(
        self,
        tracked_agent_id: str,
    ) -> PassiveManagedHeadlessControlState | None:
        """Return live control posture for one passive-server-managed headless agent."""

        self._refresh_recovered_active_turn(tracked_agent_id)
        handle = self._require_handle(tracked_agent_id)
        authority = (
            handle.authority
            if handle is not None
            else self.m_store.read_authority(tracked_agent_id=tracked_agent_id)
        )
        if authority is None:
            return None
        active_turn = self.m_store.read_active_turn(tracked_agent_id=tracked_agent_id)
        latest_turn = self._latest_turn_record(tracked_agent_id=tracked_agent_id)
        runtime_resumable = handle is not None and handle.controller is not None
        tmux_session_live = _authority_tmux_session_exists(authority)
        return PassiveManagedHeadlessControlState(
            authority=authority,
            controller=handle.controller if handle is not None else None,
            runtime_resumable=runtime_resumable,
            tmux_session_live=tmux_session_live,
            can_accept_prompt_now=runtime_resumable and tmux_session_live and active_turn is None,
            interruptible=authority.backend != "hermes_headless"
            and active_turn is not None
            and (latest_turn is None or latest_turn.status != "unknown"),
            active_turn=active_turn,
            latest_turn=latest_turn,
        )

    # -- internal -------------------------------------------------------------

    def _require_handle(self, tracked_agent_id: str) -> _ManagedHeadlessHandle | None:
        """Return the in-memory handle or ``None``."""

        with self.m_lock:
            return self.m_handles.get(tracked_agent_id)

    def _latest_turn_record(self, *, tracked_agent_id: str) -> ManagedHeadlessTurnRecord | None:
        """Return the latest persisted turn record when present."""

        turn_records = self.m_store.list_turn_records(tracked_agent_id=tracked_agent_id)
        if not turn_records:
            return None
        turn_records.sort(
            key=lambda record: (
                record.completed_at_utc or "",
                record.started_at_utc,
                record.turn_id,
            ),
            reverse=True,
        )
        return turn_records[0]

    def _rebuild_handles(self) -> None:
        """Scan persisted authority records and rebuild live resumable handles."""

        rebuilt: dict[str, _ManagedHeadlessHandle] = {}
        for authority in self.m_store.list_authority_records():
            tracked_agent_id = authority.tracked_agent_id
            usage_path = Path(authority.session_root) / "usage" / "records.sqlite3"
            preserve_history = usage_path.is_file() or bool(
                self.m_store.list_turn_records(tracked_agent_id=tracked_agent_id)
            )
            if not _authority_tmux_session_exists(authority):
                if preserve_history:
                    rebuilt[tracked_agent_id] = _ManagedHeadlessHandle(
                        authority=authority, controller=None
                    )
                    self._reconcile_usage(authority)
                    continue
                log.info(
                    "Cleaning up stale managed headless agent %s (tmux session gone)",
                    tracked_agent_id,
                )
                self._delete_authority(authority)
                continue

            manifest_path = Path(authority.manifest_path).expanduser().resolve()
            if not manifest_path.is_file():
                if preserve_history:
                    rebuilt[tracked_agent_id] = _ManagedHeadlessHandle(
                        authority=authority, controller=None
                    )
                    self._reconcile_usage(authority)
                    continue
                log.warning(
                    "Cleaning up stale managed headless agent %s (runtime manifest missing)",
                    tracked_agent_id,
                )
                self._delete_authority(authority)
                continue

            try:
                controller = resume_runtime_session(session_manifest_path=manifest_path)
            except (LaunchPlanError, SessionManifestError, RuntimeError) as exc:
                if preserve_history:
                    rebuilt[tracked_agent_id] = _ManagedHeadlessHandle(
                        authority=authority, controller=None
                    )
                    self._reconcile_usage(authority)
                    continue
                log.warning(
                    "Cleaning up unrecoverable managed headless agent %s after resume failure: %s",
                    tracked_agent_id,
                    exc,
                )
                self._delete_authority(authority)
                continue

            if controller.registry_launch_authority != "runtime":
                try:
                    self._publish_controller_registry_record(controller)
                except (OSError, SessionManifestError) as exc:
                    log.warning(
                        "Shared-registry refresh failed while rebuilding managed headless %s: %s",
                        tracked_agent_id,
                        exc,
                    )

            rebuilt_authority = authority.model_copy(
                update={
                    "manifest_path": str(controller.manifest_path.resolve()),
                    "session_root": str(controller.manifest_path.resolve().parent),
                    "tmux_session_name": controller.tmux_session_name
                    or authority.tmux_session_name,
                    "agent_name": controller.agent_identity or authority.agent_name,
                    "agent_id": controller.agent_id or authority.agent_id,
                    "updated_at_utc": datetime.now(UTC).isoformat(timespec="seconds"),
                }
            )
            self.m_store.write_authority(rebuilt_authority)
            rebuilt[tracked_agent_id] = _ManagedHeadlessHandle(
                authority=rebuilt_authority,
                controller=controller,
            )
            self._start_usage_service(rebuilt_authority)

        with self.m_lock:
            self.m_handles = rebuilt
        for tracked_agent_id in rebuilt:
            self._refresh_recovered_active_turn(tracked_agent_id)

    def _refresh_recovered_active_turn(self, tracked_agent_id: str) -> None:
        """Reconcile an inherited attempt from artifacts without restarting its work."""

        with self.m_lock:
            handle = self.m_handles.get(tracked_agent_id)
            if handle is None or (handle.turn_worker is not None and handle.turn_worker.is_alive()):
                return
            active = self.m_store.read_active_turn(tracked_agent_id=tracked_agent_id)
            if active is not None:
                self._refresh_turn_record_locked(
                    tracked_agent_id=tracked_agent_id,
                    turn_id=active.turn_id,
                    completion_events=None,
                    error_detail=None,
                )

    def _run_turn_worker(
        self,
        tracked_agent_id: str,
        turn_id: str,
        prompt: str,
        controller: RuntimeSessionController,
        *,
        backing: _BackingDispatch | None = None,
        selection: HeadlessTurnSessionSelection | None = None,
        execution: ModelConfig | None = None,
        authorize_effect: Callable[[], None] | None = None,
    ) -> None:
        """Worker thread: send prompt and finalize turn record."""

        backend = controller.backend_session if backing is not None else None
        record: ManagedHeadlessTurnRecord | None = None
        try:
            if backing is None:
                if authorize_effect is not None:
                    authorize_effect()
                events = controller.send_prompt(
                    prompt=prompt,
                    turn_artifact_dir_name=turn_id,
                    refresh_registry=False,
                    session_selection=selection,
                    execution_model=execution,
                )
            else:
                if (
                    not isinstance(backend, HeadlessInteractiveSession)
                    or backend.m_dispatch_control is not None
                ):
                    raise BackendExecutionError("Managed backing controller is busy or unavailable")
                backing.control.require_allowed()
                backend.configure_request_dispatch(backing.control)
                events = controller.send_prompt(
                    prompt=prompt,
                    turn_artifact_dir_name=turn_id,
                    refresh_registry=False,
                    session_selection=backing.selection,
                    execution_model=backing.execution,
                )
            record = self._refresh_turn_record(
                tracked_agent_id=tracked_agent_id,
                turn_id=turn_id,
                completion_events=events,
                error_detail=None,
            )
            log.info("Turn %s completed for agent %s", turn_id, tracked_agent_id)
        except Exception as exc:
            if isinstance(exc, HeadlessTurnSettlementUnknown):
                log.info(
                    "Turn %s has unresolved native work for agent %s", turn_id, tracked_agent_id
                )
            else:
                log.error("Turn %s failed for agent %s: %s", turn_id, tracked_agent_id, exc)
            record = self._refresh_turn_record(
                tracked_agent_id=tracked_agent_id,
                turn_id=turn_id,
                completion_events=None,
                error_detail=str(exc),
                refused_before_launch=(
                    backing is not None
                    and backing.refused_before_launch is not None
                    and backing.refused_before_launch.is_set()
                ),
            )
        finally:
            if backing is not None:
                if (
                    isinstance(backend, HeadlessInteractiveSession)
                    and backend.m_dispatch_control is backing.control
                ):
                    backend.configure_request_dispatch(None)
                try:
                    if backing.owner_claim is not None:
                        status = (
                            record.status
                            if record is not None
                            and (
                                record.returncode is not None
                                or isinstance(backend, HermesHeadlessSession)
                            )
                            else None
                        )
                        if (
                            backing.refused_before_launch is not None
                            and backing.refused_before_launch.is_set()
                        ):
                            backing.owner_claim.finish(
                                "failed", evidence="detached_request_fence_refused"
                            )
                        else:
                            match status:
                                case "completed" | "interrupted" | "failed":
                                    backing.owner_claim.finish(
                                        status, evidence="headless_artifacts"
                                    )
                                case _:
                                    backing.owner_claim.finish("uncertain")
                finally:
                    backing.settled.set()
            authority = self.m_store.read_authority(tracked_agent_id=tracked_agent_id)
            if authority is not None:
                self._reconcile_usage(authority)

    def _headless_output_format(self, *, tracked_agent_id: str) -> str:
        """Return the configured headless output format for one managed agent."""

        handle = self._require_handle(tracked_agent_id)
        if handle is None or handle.controller is None:
            return "stream-json"
        output_format = handle.controller.launch_plan.metadata.get("headless_output_format")
        if isinstance(output_format, str) and output_format.strip():
            return output_format
        return "stream-json"

    def _headless_provider(self, *, tracked_agent_id: str) -> HeadlessProvider:
        """Return the canonical provider identity for one managed headless agent."""

        handle = self._require_handle(tracked_agent_id)
        if handle is None:
            raise RuntimeError(f"Managed headless agent not found: {tracked_agent_id}")
        if (
            handle.controller is not None
            and getattr(handle.controller.launch_plan, "tool", None) is not None
            and getattr(handle.controller.launch_plan, "backend", None) is not None
        ):
            return resolve_headless_provider(
                tool=handle.controller.launch_plan.tool,
                backend=handle.controller.launch_plan.backend,
            )
        return resolve_headless_provider(
            tool=handle.authority.tool,
            backend=handle.authority.backend,
        )

    def _refresh_turn_record(
        self,
        *,
        tracked_agent_id: str,
        turn_id: str,
        completion_events: list[SessionEvent] | None,
        error_detail: str | None,
        refused_before_launch: bool = False,
    ) -> ManagedHeadlessTurnRecord | None:
        """Serialize terminal status with pre-signal interruption persistence."""

        with self.m_lock:
            return self._refresh_turn_record_locked(
                tracked_agent_id=tracked_agent_id,
                turn_id=turn_id,
                completion_events=completion_events,
                error_detail=error_detail,
                refused_before_launch=refused_before_launch,
            )

    def _refresh_turn_record_locked(
        self,
        *,
        tracked_agent_id: str,
        turn_id: str,
        completion_events: list[SessionEvent] | None,
        error_detail: str | None,
        refused_before_launch: bool = False,
    ) -> ManagedHeadlessTurnRecord | None:
        """Refresh one completed turn record from durable artifacts and final events."""

        record = self.m_store.read_turn_record(
            tracked_agent_id=tracked_agent_id,
            turn_id=turn_id,
        )
        active_turn = self.m_store.read_active_turn(tracked_agent_id=tracked_agent_id)
        if record is None:
            if active_turn is not None and active_turn.turn_id == turn_id:
                self.m_store.clear_active_turn(tracked_agent_id=tracked_agent_id)
            return None
        if active_turn is not None and active_turn.turn_id != turn_id:
            active_turn = None

        turn_dir = Path(record.turn_artifact_dir)
        stdout_path = turn_dir / "stdout.jsonl"
        if (turn_dir / "provider-stdout.jsonl").is_file():
            stdout_path = turn_dir / "provider-stdout.jsonl"
        stderr_path = turn_dir / "stderr.log"
        status_path = turn_dir / "exitcode"
        if not status_path.exists() and headless_artifact_process_alive(turn_dir):
            return record
        interrupt_requested_at_utc = (
            active_turn.interrupt_requested_at_utc if active_turn is not None else None
        ) or record.interrupt_requested_at_utc

        completion_source = (
            self._completion_source_from_events(completion_events) or record.completion_source
        )
        returncode = record.returncode
        final_status: Literal["completed", "failed", "interrupted", "unknown"]
        handle = self._require_handle(tracked_agent_id)
        dsh_cli = handle is not None and handle.authority.backend == "dsh_headless"
        hermes_cli = handle is not None and handle.authority.backend == "hermes_headless"

        if refused_before_launch:
            final_status = "failed"
            error_detail = "Work request authority changed before native handoff."
        elif hermes_cli:
            generation = (
                handle.controller.registry_generation_id
                if handle is not None and handle.controller is not None
                else None
            )
            evidence = reconcile_hermes_headless_turn(turn_dir, generation_id=generation)
            returncode = evidence.returncode
            completion_source = evidence.completion_source
            if evidence.status == "uncertain":
                if error_detail is not None and not (turn_dir / HERMES_HEADLESS_REQUEST).exists():
                    final_status = "failed"
                else:
                    final_status = "unknown"
                    error_detail = "The Hermes client did not establish its native turn outcome."
            else:
                final_status = evidence.status
        elif status_path.exists():
            try:
                returncode = read_headless_turn_return_code(status_path=status_path)
            except Exception as exc:
                final_status = "failed"
                if error_detail is None:
                    error_detail = str(exc)
            else:
                if returncode == 0:
                    final_status = "completed"
                elif interrupt_requested_at_utc is not None:
                    final_status = "interrupted"
                else:
                    final_status = "failed"
                if completion_source is None and turn_dir.exists():
                    try:
                        completion_source = self._completion_source_from_events(
                            load_headless_turn_events(
                                turn_dir=turn_dir,
                                provider=self._headless_provider(tracked_agent_id=tracked_agent_id),
                                output_format=self._headless_output_format(
                                    tracked_agent_id=tracked_agent_id
                                ),
                                turn_index=record.turn_index,
                            )
                        )
                    except Exception:
                        log.warning(
                            "Failed to parse completion source from persisted stdout for %s/%s",
                            tracked_agent_id,
                            turn_id,
                        )
        elif dsh_cli:
            final_status = "unknown"
            error_detail = "The DSH worker has no durable terminal status."
        elif interrupt_requested_at_utc is not None:
            final_status = "interrupted"
        else:
            final_status = "failed"
            if error_detail is None:
                error_detail = "Headless execution ended without a durable completion marker."

        if dsh_cli and returncode is not None:
            if returncode in {0, 130}:
                completion_source = read_dsh_cli_terminal_source(turn_dir, returncode=returncode)
                if completion_source is None:
                    final_status = "unknown"
                    error_detail = "The DSH worker exited without a matching native closure record."
                elif returncode == 130:
                    final_status = "interrupted"
            else:
                final_status = "failed"
                error_detail = error_detail or read_dsh_cli_safe_error(turn_dir)

        updated_record = record.model_copy(
            update={
                "status": final_status,
                "completed_at_utc": (
                    datetime.now(UTC).isoformat(timespec="seconds")
                    if final_status != "unknown"
                    else None
                ),
                "stdout_path": str(stdout_path) if stdout_path.exists() else None,
                "stderr_path": str(stderr_path) if stderr_path.exists() else None,
                "status_path": str(status_path) if status_path.exists() else None,
                "completion_source": completion_source,
                "returncode": returncode,
                "error": error_detail,
                "interrupt_requested_at_utc": interrupt_requested_at_utc,
            }
        )
        self.m_store.write_turn_record(updated_record)
        if final_status != "unknown" and active_turn is not None:
            self.m_store.clear_active_turn(tracked_agent_id=tracked_agent_id)
        return updated_record

    def _completion_source_from_events(
        self,
        events: list[SessionEvent] | None,
    ) -> str | None:
        """Extract one completion-source hint from the final runtime events."""

        if not events:
            return None
        for event in reversed(events):
            payload = event.payload
            if not isinstance(payload, dict):
                continue
            value = payload.get("completion_source")
            if isinstance(value, str) and value.strip():
                return value.strip()
        return None

    def _publish_controller_registry_record(self, controller: RuntimeSessionController) -> None:
        """Publish the current runtime controller state into the shared registry."""

        record = controller.build_shared_registry_record()
        if record is None:
            raise SessionManifestError(
                "Managed runtime controller could not build a shared-registry record."
            )
        publish_live_agent_record(record, env=self.m_config.registry_helper_env())

    def _delete_authority(self, authority: ManagedHeadlessAuthorityRecord) -> None:
        """Remove one stale managed authority from registry and local storage."""

        agent_id = authority.agent_id or authority.tracked_agent_id
        try:
            remove_live_agent_record(agent_id, env=self.m_config.registry_helper_env())
        except Exception as exc:
            log.warning("Error clearing shared registry for stale agent %s: %s", agent_id, exc)
        self.m_store.delete_agent(tracked_agent_id=authority.tracked_agent_id)
