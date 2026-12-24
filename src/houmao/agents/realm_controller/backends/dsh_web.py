"""Supervise an owned local DSH Web Host and control its exact native conversation."""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping
from contextlib import AbstractContextManager, contextmanager
from dataclasses import asdict, dataclass, fields
from importlib.resources import files
import json
import math
import os
from pathlib import Path
import shlex
import signal
import stat
import subprocess
import sys
import threading
import time
from typing import Any, Literal, cast
from urllib.parse import urlsplit
from uuid import uuid4

from houmao.execution.tmux import tmux_command as run_tmux

from houmao.agents.dsh_configuration import (
    DshEffectiveToolParams,
    prepare_dsh_home,
    read_dsh_mcp_environment,
)
from houmao.agents.launch_policy import LaunchPolicyError, validate_packaged_tool_version
from houmao.agents.model_mapping_policy import resolve_reasoning_mapping
from houmao.agents.model_selection import ModelConfig
from houmao.agents.realm_controller.backends.dispatch_control import (
    HeadlessDispatchControl,
    _dispatch_origin_birth_token,
)
from houmao.agents.realm_controller.backends.dsh_acp_driver import _write_private_json
from houmao.agents.realm_controller.backends.dsh_diagnostics import (
    dsh_diagnostic_secrets,
    dsh_diagnostic_tail,
    sanitize_dsh_diagnostic,
)
from houmao.agents.realm_controller.backends.dsh_web_client import DshWebClient, DshWebError
from houmao.agents.realm_controller.backends.dsh_web_file_mount import (
    QUALIFIED_BUILD,
    DshWebFileMount,
    file_home_lineage,
    validate_mcp_tree,
    validate_skill_tree,
)
from houmao.agents.realm_controller.backends.dsh_web_supervisor import _signal_owned
from houmao.agents.realm_controller.backends.native_identity import (
    ancestors_allow_native_traversal,
    ensure_native_ancestor_traversal,
)
from houmao.agents.realm_controller.backends.service_activity import (
    DEFAULT_CANCEL_SETTLEMENT_TIMEOUT_SECONDS,
    ServiceTimeoutReason,
    service_timeout_event,
    validate_optional_service_timeout,
)
from houmao.agents.realm_controller.backends.tmux_runtime import (
    create_tmux_session,
    detached_tool_environment,
    generate_tmux_session_name,
    tmux_session_exists,
    kill_tmux_session,
    prepare_headless_agent_window,
    resolve_primary_tmux_surface,
    publish_tmux_launch_environment,
    TmuxCommandError,
)
from houmao.agents.realm_controller.backends.web_entry import NativeWebEntry, owns_ipv4_web_listener
from houmao.agents.realm_controller.errors import BackendExecutionError, SessionManifestError
from houmao.agents.realm_controller.gateway_models import GatewayWebExecutionIdentityV1
from houmao.agents.realm_controller.owner_admission import owner_process_has_exited
from houmao.agents.realm_controller.runtime_launch_environment import (
    read_runtime_launch_environment,
)
from houmao.agents.realm_controller.startup_rollback import current_runtime_startup
from houmao.agents.realm_controller.gateway_access_runtime import gateway_access_for_manifest
from houmao.agents.realm_controller.models import (
    HeadlessTurnSessionSelection,
    LaunchPlan,
    RelaunchChatSessionSelection,
    SessionControlResult,
    SessionEvent,
)
from houmao.agents.realm_controller.native_surface import WebNativeSurfaceV1
from houmao.agents.realm_controller.usage_support import UsageService, write_usage_json
from houmao.agents.tool_params.dsh import DshPermissionParams, DshToolParamsAdapter
from houmao.gateway._access_storage import GatewayAccessError, _private_directory, _read_file
from houmao.gateway.access import owner_handoff_id
from houmao.gateway.access_models import GatewayOwner
from houmao.gateway.file_edits.projection import FileProjection, ProjectionConflict
from houmao.gateway.file_edits.publication import reconcile_projection_index
from houmao.gateway.file_edits.storage import MountStorage

_STARTUP_TIMEOUT_SECONDS = 45.0
_SUPERVISOR_STOP_TIMEOUT_SECONDS = 25.0
_RECEIPT_POLL_MIN_INTERVAL_SECONDS = 0.1
_RECEIPT_POLL_MAX_INTERVAL_SECONDS = 0.25
_RECEIPT_POLL_STEP_SECONDS = 0.05
_DISPATCH_FENCE_DEFAULT_SECONDS = 30.0
_RECOVERY_PEER_TIMEOUT_SECONDS = 3.0
_INTERRUPTED_RESULTS = frozenset({"aborted", "cancelled", "interrupted", "abandoned"})


def _persisted_receipt(receipt: Mapping[str, Any]) -> dict[str, Any]:
    """Copy durable receipt metadata without ephemeral mid-turn activity snapshots."""

    return {key: value for key, value in receipt.items() if key != "activity"}


def _receipt_material_key(receipt: Mapping[str, Any]) -> tuple[Any, ...]:
    """Return a hashable key for durable receipt fields to gate disk rewrites."""

    raw_turns = receipt.get("turns")
    turns = tuple(raw_turns) if isinstance(raw_turns, list) else ()
    raw_claims = receipt.get("claims")
    claims = (
        tuple(
            (claim.get("turn"), claim.get("native_sequence"))
            for claim in raw_claims
            if isinstance(claim, Mapping)
        )
        if isinstance(raw_claims, list)
        else ()
    )
    return (
        receipt.get("status"),
        receipt.get("message_id"),
        turns,
        claims,
        receipt.get("result"),
        receipt.get("end_sequence"),
    )


def _dsh_web_outcome(receipt: Mapping[str, Any]) -> Literal["completed", "interrupted", "failed"]:
    """Map a DSH native terminal receipt result into a managed turn outcome."""

    result = str(receipt.get("result", "abandoned"))
    if result == "completed":
        return "completed"
    if result in _INTERRUPTED_RESULTS:
        return "interrupted"
    return "failed"


def _startup_failure_detail(root: Path, secret_values: tuple[str, ...]) -> str:
    """Read the supervisor's exit reason and native log without exposing credentials."""

    try:
        recorded = json.loads(dsh_diagnostic_tail(root / "exit.json"))
    except ValueError:
        recorded = None
    try:
        boot = json.loads(dsh_diagnostic_tail(root / "bootstrap.json"))
    except ValueError:
        boot = None
    if isinstance(boot, dict) and isinstance(boot.get("launch_token"), str):
        secret_values = (*secret_values, boot["launch_token"])

    reason = recorded.get("error") if isinstance(recorded, dict) else None
    returncode = recorded.get("returncode") if isinstance(recorded, dict) else None
    diagnostic = "\n".join(
        filter(
            None,
            (
                reason if isinstance(reason, str) else "",
                dsh_diagnostic_tail(root / "native-private.log"),
            ),
        )
    )
    summary = sanitize_dsh_diagnostic(diagnostic, secret_values=secret_values)
    status = f" (native exit {returncode})" if type(returncode) is int else ""
    detail = summary or "verified native bootstrap is unavailable"
    return f"DSH Web startup failed{status}: {detail}"


@dataclass
class DshWebSessionState:
    """Persist public execution identity separately from private credential references."""

    origin: str
    web_identity: dict[str, Any]
    bootstrap_path: str
    cookie_path: str
    control_path: str
    supervisor_pid: int
    supervisor_birth_token: str
    tmux_session_name: str
    evidence_path: str
    working_directory: str
    turn_index: int = 0
    role_name: str = ""
    tmux_window_id: str | None = None
    tmux_pane_id: str | None = None
    native_pid: int | None = None
    native_birth_token: str | None = None
    managed_skill_lineage: str | None = None
    managed_mcp_lineage: str | None = None
    managed_mcp_connectors: tuple[str, ...] = ()
    prepared: bool = False

    @classmethod
    def from_payload(cls, payload: Mapping[str, Any]) -> DshWebSessionState:
        """Validate an existing owned binding without activating any native session."""

        names = {entry.name for entry in fields(cls)}
        if payload.get("prepared") is True:
            if payload.get("web_identity") is not None:
                raise BackendExecutionError("Prepared DSH Web state must omit web_identity")
            tmux_session_name = payload.get("tmux_session_name")
            working_directory = payload.get("working_directory")
            if (
                not isinstance(tmux_session_name, str)
                or not tmux_session_name.strip()
                or not isinstance(working_directory, str)
                or not Path(working_directory).is_absolute()
            ):
                raise BackendExecutionError("Prepared DSH Web state is incomplete")
            return cls(
                origin="",
                web_identity={},
                bootstrap_path="",
                cookie_path="",
                control_path="",
                supervisor_pid=0,
                supervisor_birth_token="",
                tmux_session_name=tmux_session_name,
                evidence_path="",
                working_directory=working_directory,
                turn_index=int(payload.get("turn_index", 0)),
                role_name=str(payload.get("role_name", "")),
                prepared=True,
            )
        state = cls(**{key: value for key, value in payload.items() if key in names})
        connectors = state.managed_mcp_connectors
        if not isinstance(connectors, (list, tuple)) or any(
            not isinstance(connector, str) for connector in connectors
        ):
            raise BackendExecutionError("DSH Web MCP connector identity is invalid")
        state.managed_mcp_connectors = tuple(connectors)
        if not isinstance(state.web_identity, dict):
            raise BackendExecutionError("DSH Web persisted ownership is incomplete")
        state.native_surface
        if (
            state.web_identity.get("protocol_version") != 1
            or any(
                not isinstance(state.web_identity.get(key), str) or not state.web_identity[key]
                for key in (
                    "agent_id",
                    "runtime_session_id",
                    "generation",
                    "host_incarnation",
                    "native_session_id",
                    "agent_incarnation",
                )
            )
            or type(state.supervisor_pid) is not int
            or state.supervisor_pid <= 0
            or not isinstance(state.supervisor_birth_token, str)
            or not state.supervisor_birth_token
            or type(state.native_pid) is not int
            or state.native_pid <= 0
            or not isinstance(state.native_birth_token, str)
            or not state.native_birth_token
        ):
            raise BackendExecutionError("DSH Web persisted ownership is incomplete")
        for value in (
            state.bootstrap_path,
            state.cookie_path,
            state.control_path,
            state.evidence_path,
        ):
            if not Path(value).is_absolute():
                raise BackendExecutionError("DSH Web private authority paths must be absolute")
        return state

    def to_payload(self) -> dict[str, Any]:
        """Return JSON-safe ownership metadata containing references rather than credentials."""

        payload = {
            **asdict(self),
            "managed_mcp_connectors": list(self.managed_mcp_connectors),
            "browser_url": self.browser_url,
        }
        if self.prepared:
            payload["web_identity"] = None
        else:
            payload.pop("prepared", None)
        return payload

    @property
    def browser_url(self) -> str:
        """Return the clean origin; native browser session selection remains explicit."""

        return self.origin

    @property
    def native_surface(self) -> WebNativeSurfaceV1:
        """Return the verified browser surface independently of its supervisor pane."""

        return WebNativeSurfaceV1(
            origin=self.origin, native_session_id=self.web_identity["native_session_id"]
        )


class DshWebSession:
    """Manage one owned resident Web Host without adopting another local process."""

    backend = "dsh_web"

    def __init__(self) -> None:
        """Initialize inactive control; use ``from_launch_plan`` to bind ownership."""

        self.m_plan: LaunchPlan | None = None
        self.m_manifest_path: Path | None = None
        self.m_state: DshWebSessionState | None = None
        self.m_client: DshWebClient | None = None
        self.m_dispatch_control: HeadlessDispatchControl | None = None
        self.m_binding_changed: Callable[[], None] | None = None
        self.m_active_operations: dict[int, str] = {}
        self.m_abandoning_operations: set[str] = set()
        self.m_operation_lock: threading.RLock = threading.RLock()
        self.m_usage_service: UsageService | None = None
        self.m_force_cleanup: bool = False

    @classmethod
    def from_launch_plan(
        cls,
        *,
        launch_plan: LaunchPlan,
        session_manifest_path: Path,
        role_name: str,
        state: DshWebSessionState | None = None,
        agent_def_dir: Path | None = None,
        tmux_session_name: str | None = None,
        provider_start: bool = False,
    ) -> DshWebSession:
        """Start only at an explicit lifecycle boundary, otherwise reconstruct control."""

        del agent_def_dir
        instance = cls()
        instance.m_plan = launch_plan
        instance.m_manifest_path = session_manifest_path.resolve()
        instance.m_state = state
        if provider_start:
            instance._start_owned_host(role_name=role_name, tmux_session_name=tmux_session_name)
        elif state is None:
            raise BackendExecutionError(
                "DSH Web reconstruction requires an owned persisted binding"
            )
        elif Path(state.working_directory).resolve() != launch_plan.working_directory.resolve():
            raise BackendExecutionError("DSH Web continuation requires its recorded workspace")
        return instance

    @property
    def state(self) -> DshWebSessionState:
        """Return the owned native and supervisor binding."""

        if self.m_state is None:
            raise BackendExecutionError("DSH Web has no verified owned binding")
        return self.m_state

    @property
    def plan(self) -> LaunchPlan:
        """Return the explicit managed launch configuration."""

        if self.m_plan is None:
            raise BackendExecutionError("DSH Web launch configuration is unavailable")
        return self.m_plan

    def set_binding_changed_callback(self, callback: Callable[[], None]) -> None:
        """Publish intentional native binding changes before admitting new input."""

        self.m_binding_changed = callback

    def configure_request_dispatch(self, control: HeadlessDispatchControl | None) -> None:
        """Bind immediate dispatch to its captured generation and caller lifetime."""

        self.m_dispatch_control = control

    def configure_stop_force_cleanup(self, *, force_cleanup: bool) -> None:
        """Choose whether explicit stop also removes the owned supervisor session."""

        self.m_force_cleanup = force_cleanup

    def update_launch_plan(self, launch_plan: LaunchPlan) -> None:
        """Refresh managed bindings while preserving the owned home and workspace."""

        if (
            launch_plan.backend != self.backend
            or launch_plan.home_path.resolve() != self.plan.home_path.resolve()
            or launch_plan.working_directory.resolve() != self.plan.working_directory.resolve()
        ):
            raise BackendExecutionError(
                "DSH Web bindings require the same owned home and workspace"
            )
        self.m_plan = launch_plan

    def relaunch(
        self, *, chat_session: RelaunchChatSessionSelection | None = None
    ) -> SessionControlResult:
        """Explicitly replace the owned host with a new or exactly restored conversation."""

        selected = chat_session or RelaunchChatSessionSelection(mode="new")
        previous = self.state
        if previous.prepared is True:
            if selected.mode != "new":
                return SessionControlResult(
                    status="error",
                    action="relaunch",
                    detail="DSH Web first start requires chat-session mode `new`",
                )
            force_cleanup, self.m_force_cleanup = self.m_force_cleanup, False
            self.m_state = None
            try:
                self._start_owned_host(
                    role_name=previous.role_name,
                    tmux_session_name=previous.tmux_session_name,
                    new_session=True,
                )
                return SessionControlResult(
                    status="ok",
                    action="relaunch",
                    detail="Started the owned native Web Host",
                )
            except (OSError, ValueError, BackendExecutionError) as exc:
                self.m_state = previous
                return SessionControlResult(
                    status="error",
                    action="relaunch",
                    detail=f"DSH Web relaunch failed: {self._diagnostic_detail(exc)}",
                )
            finally:
                self.m_force_cleanup = force_cleanup
        if selected.mode not in {"new", "exact"} or (
            selected.mode == "exact"
            and selected.session_id != previous.web_identity["native_session_id"]
        ):
            return SessionControlResult(
                status="error",
                action="relaunch",
                detail="DSH Web relaunch requires new or its exact recorded native session",
            )
        force_cleanup, self.m_force_cleanup = self.m_force_cleanup, False
        try:
            stopped = self.terminate()
            if stopped.status != "ok":
                return SessionControlResult(
                    status="error", action="relaunch", detail=stopped.detail
                )
            self._start_owned_host(
                role_name=previous.role_name,
                tmux_session_name=previous.tmux_session_name,
                new_session=selected.mode == "new",
            )
            return SessionControlResult(
                status="ok", action="relaunch", detail="Relaunched the owned native Web Host"
            )
        except (OSError, ValueError, BackendExecutionError) as exc:
            return SessionControlResult(
                status="error",
                action="relaunch",
                detail=f"DSH Web relaunch failed: {self._diagnostic_detail(exc)}",
            )
        finally:
            self.m_force_cleanup = force_cleanup

    def _managed_identity(self) -> dict[str, str]:
        """Read launch-owned identity without deriving logical identity from a URL."""

        selected = self.plan.metadata.get("managed_web_identity")
        if not isinstance(selected, dict) and self.m_manifest_path is not None:
            manifest = json.loads(self.m_manifest_path.read_text(encoding="utf-8"))
            selected = {
                "agent_id": manifest.get("agent_id"),
                "runtime_session_id": manifest.get("runtime", {}).get("session_id"),
                "generation": manifest.get("registry_generation_id"),
            }
        if not isinstance(selected, dict) or any(
            not isinstance(selected.get(name), str) or not selected[name]
            for name in ("agent_id", "runtime_session_id", "generation")
        ):
            raise BackendExecutionError("DSH Web requires explicit managed execution identity")
        return {
            name: str(selected[name]) for name in ("agent_id", "runtime_session_id", "generation")
        }

    def _start_owned_host(
        self, *, role_name: str, tmux_session_name: str | None, new_session: bool = False
    ) -> None:
        """Prepare isolated native inputs and publish authority only after authenticated binding."""

        identity = self._managed_identity()
        existing = self.m_state
        if existing is not None and (
            _dispatch_origin_birth_token(existing.supervisor_pid) == existing.supervisor_birth_token
            or (
                existing.native_pid is not None
                and existing.native_birth_token is not None
                and _dispatch_origin_birth_token(existing.native_pid) == existing.native_birth_token
            )
        ):
            raise BackendExecutionError(
                "Explicit DSH Web relaunch requires stopping its owned host first"
            )
        setup_metadata = self.plan.metadata.get("dsh")
        if not isinstance(setup_metadata, dict) or not isinstance(
            setup_metadata.get("setup_path"), str
        ):
            raise BackendExecutionError("DSH Web requires an explicitly prepared tool setup")
        setup = DshEffectiveToolParams.from_file(Path(setup_metadata["setup_path"]))
        DshToolParamsAdapter().prepare_launch(setup, backend="dsh_web")
        permissions = setup_metadata.get("permissions")
        if not isinstance(permissions, dict):
            raise BackendExecutionError("DSH Web requires resolved launch permissions")
        mcp_environment = (
            read_dsh_mcp_environment(setup, self.plan.metadata.get("env_source_file"))
            if setup.mcp_servers
            else {}
        )
        prepared = prepare_dsh_home(
            self.plan.home_path,
            setup,
            self.plan.env,
            self.plan.role_injection.prompt,
            credential_environment=mcp_environment,
            selected_model=setup_metadata.get("model"),
            reasoning_level=setup_metadata.get("reasoning_level"),
            skill_roots=(self.plan.home_path / "skills",),
            operator_prompt_mode=setup_metadata.get("operator_prompt_mode", "unattended"),
            permissions=DshPermissionParams.model_validate(permissions),
        )
        environment = {**(self.plan.public_env or {}), **prepared.environment}
        secret_values = (
            *self._diagnostic_secrets(),
            *dsh_diagnostic_secrets(environment, key_name=setup.api_key_env),
            *mcp_environment.values(),
        )
        try:
            version = subprocess.run(
                [self.plan.executable, "--version"],
                env=environment,
                capture_output=True,
                text=True,
                check=True,
                timeout=15,
            ).stdout.strip()
        except subprocess.CalledProcessError as exc:
            diagnostic = sanitize_dsh_diagnostic(exc.stderr or "", secret_values=secret_values)
            suffix = f": {diagnostic}" if diagnostic else ""
            raise BackendExecutionError(
                f"DSH Web version probe exited with status {exc.returncode}{suffix}"
            ) from None
        except (OSError, subprocess.TimeoutExpired, UnicodeError) as exc:
            raise BackendExecutionError(
                f"DSH Web version probe failed: {type(exc).__name__}"
            ) from None
        try:
            validate_packaged_tool_version(tool="dsh", backend="dsh_web", version=version)
        except LaunchPolicyError as exc:
            raise BackendExecutionError(
                sanitize_dsh_diagnostic(str(exc), secret_values=secret_values)
            ) from None
        skill_lineage: str | None = None
        skill_control: dict[str, str] | None = None
        if setup.managed_web_skills and version == QUALIFIED_BUILD:
            skill_lineage, skill_control = self._provision_file_mount(identity["agent_id"])
        mcp_lineage: str | None = None
        mcp_connectors = frozenset(server.name for server in setup.mcp_servers)
        mcp_control: dict[str, object] | None = None
        aliases = {
            name: f"HOUMAO_DSH_MCP_CREDENTIAL_{index}"
            for index, name in enumerate(sorted(mcp_environment))
        }
        environment.update({aliases[name]: value for name, value in mcp_environment.items()})
        if setup.managed_web_mcp and version == QUALIFIED_BUILD:
            mcp_lineage, mount = self._provision_file_mount(
                identity["agent_id"], mcp_connectors=mcp_connectors
            )
            mcp_control = {
                **mount,
                "connectors": {
                    server.name: {
                        "url": server.url,
                        "headers": {
                            header.name: "${credential:" + aliases[header.env_ref] + "}"
                            for header in server.headers or []
                        },
                    }
                    for server in setup.mcp_servers
                },
            }
        root = self.plan.home_path / "houmao-web" / uuid4().hex
        startup = current_runtime_startup()
        if startup is None:
            root.mkdir(parents=True, mode=0o700)
        else:
            startup.create_directory(root)
        bootstrap = root / "bootstrap.json"
        control = root / "control.json"
        receipt_state = self.plan.home_path / "houmao-web-receipts.json"
        evidence = root / "native-evidence.jsonl"
        _write_private_json(
            control,
            {
                "version": 1,
                "mode": "web",
                **identity,
                "working_directory": str(self.plan.working_directory.resolve()),
                "expected_native_session_id": existing.web_identity["native_session_id"]
                if existing and not new_session
                else None,
                "state_path": str(receipt_state),
                "evidence_path": str(evidence),
                "bootstrap_path": str(bootstrap),
                "roleFile": str(prepared.role_path),
                "provider": prepared.provider,
                "model": prepared.model,
                "native_version": version,
                "permission_preset": prepared.metadata["permission_preset"],
                **({"skill_mount": skill_control} if skill_control is not None else {}),
                **({"mcp_mount": mcp_control} if mcp_control is not None else {}),
            },
        )
        patch = [
            entry
            for entry in json.loads(prepared.patch_path.read_text())
            if entry.get("id") != "acp"
        ]
        dsh_assets = files("houmao.agents").joinpath("assets/dsh")
        if setup.mcp_servers and not setup.managed_web_mcp:
            patch.append(
                {
                    "id": "mcp-manager",
                    "config": {
                        "servers": {
                            server.name: {
                                "transport": "streamable-http",
                                "url": server.url,
                                "headers": {
                                    header.name: "${credential:" + aliases[header.env_ref] + "}"
                                    for header in server.headers or []
                                },
                                "startupTimeoutMs": 30000,
                                "toolCallTimeoutMs": 90000,
                            }
                            for server in setup.mcp_servers
                        }
                    },
                }
            )
        patch.extend(
            [
                {
                    "id": "agent-default-model",
                    "config": {"provider": prepared.provider, "model": prepared.model},
                },
                {"id": "session-title-llm", "disabled": True},
                {
                    "insert": [
                        {
                            "id": "houmao-managed-web",
                            "name": str(dsh_assets.joinpath("managed-web.mjs")),
                            "config": {"controlFile": str(control)},
                        },
                        {
                            "id": "houmao-dsh-browser-entry",
                            "name": str(dsh_assets.joinpath("browser-entry/index.mjs")),
                        },
                    ]
                },
            ]
        )
        patch_path = root / "profile.patch.json"
        descriptor = os.open(patch_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            json.dump(patch, stream)
        name = tmux_session_name or (
            existing.tmux_session_name
            if existing
            else generate_tmux_session_name(tool="dsh", role_name=role_name)
        )
        invocation = root / "supervisor-input.json"
        created = not tmux_session_exists(session_name=name, allow_missing_server=True)
        if not created and (existing is None or existing.tmux_session_name != name):
            raise BackendExecutionError("DSH Web refuses to adopt an existing supervisor session")
        if not created:
            ownership = run_tmux(["show-options", "-v", "-t", f"={name}:", "@houmao_dsh_web_owner"])
            if (
                ownership.returncode != 0
                or existing is None
                or ownership.stdout.strip() != existing.control_path
            ):
                raise BackendExecutionError("DSH Web supervisor ownership has changed")
        try:
            _write_private_json(
                invocation,
                {
                    "provider": "dsh",
                    "root": str(root),
                    "working_directory": str(self.plan.working_directory),
                    "environment": detached_tool_environment(environment, session_name=name),
                    "command": [
                        self.plan.executable,
                        "--profile",
                        "web",
                        "--patch",
                        str(patch_path),
                        "--host",
                        "127.0.0.1",
                        "--port",
                        str(setup.native_web_port or 0),
                        "--no-open",
                    ],
                },
            )
            if created:
                create_tmux_session(
                    session_name=name,
                    working_directory=self.plan.working_directory,
                    launch_plan=self.plan,
                )
                ownership = run_tmux(
                    ["set-option", "-t", f"={name}:", "@houmao_dsh_web_owner", str(control)]
                )
                if ownership.returncode != 0:
                    raise BackendExecutionError(
                        "DSH Web supervisor ownership could not be recorded"
                    )
            if created:
                surface = prepare_headless_agent_window(session_name=name, fresh_session=True)
            else:
                assert existing is not None
                if existing.tmux_pane_id is None or existing.tmux_window_id is None:
                    raise BackendExecutionError("Saved supervisor pane identity is unavailable")
                surface = resolve_primary_tmux_surface(
                    session_name=name,
                    pane_id=existing.tmux_pane_id,
                    window_id=existing.tmux_window_id,
                )
            publish_tmux_launch_environment(session_name=name, launch_plan=self.plan)
            command = shlex.join(
                [
                    sys.executable,
                    "-m",
                    "houmao.agents.realm_controller.backends.dsh_web_supervisor",
                    "--input",
                    str(invocation),
                ]
            )
            if startup is not None:
                startup.add(
                    "new DSH Web supervisor",
                    lambda: self._rollback_supervisor(root),
                )
            result = run_tmux(["respawn-pane", "-k", "-t", surface.pane_id, command])
            if result.returncode != 0:
                raise BackendExecutionError("DSH Web supervisor could not start")
            deadline = time.monotonic() + _STARTUP_TIMEOUT_SECONDS
            while not bootstrap.is_file() or not (root / "supervisor.json").is_file():
                if (root / "exit.json").exists() or time.monotonic() >= deadline:
                    raise BackendExecutionError(_startup_failure_detail(root, secret_values))
                time.sleep(0.05)
            boot = json.loads(bootstrap.read_text())
            process = json.loads((root / "supervisor.json").read_text())
            self.m_client = DshWebClient.from_connection(
                boot["origin"],
                launch_token=boot["launch_token"],
                cookie_file=root / "api-credential.json",
                secret_values=secret_values,
            )
            native_identity = self.m_client.lifecycle_start(
                mode="exact" if existing and not new_session else "new",
                session_id=existing.web_identity["native_session_id"]
                if existing and not new_session
                else None,
                abandoned_operation_ids=self._abandoned_operations(receipt_state, existing)
                if not new_session
                else (),
            )
            if any(native_identity.get(key) != value for key, value in identity.items()):
                raise BackendExecutionError(
                    "DSH Web native identity does not match its launch owner"
                )
            self.m_state = DshWebSessionState(
                origin=boot["origin"],
                web_identity=native_identity,
                bootstrap_path=str(bootstrap),
                cookie_path=str(root / "api-credential.json"),
                control_path=str(control),
                supervisor_pid=process["supervisor_pid"],
                supervisor_birth_token=process["supervisor_birth_token"],
                tmux_session_name=name,
                evidence_path=str(evidence),
                working_directory=str(self.plan.working_directory.resolve()),
                turn_index=existing.turn_index if existing else 0,
                role_name=role_name,
                tmux_window_id=surface.window_id,
                tmux_pane_id=surface.pane_id,
                native_pid=process["native_pid"],
                native_birth_token=process["native_birth_token"],
                managed_skill_lineage=skill_lineage,
                managed_mcp_lineage=mcp_lineage,
                managed_mcp_connectors=tuple(sorted(mcp_connectors)) if mcp_lineage else (),
            )
            self.state.native_surface
            self._bind_managed_accounting(new_session=existing is None or new_session)
            ownership = run_tmux(
                ["set-option", "-t", f"={name}:", "@houmao_dsh_web_owner", str(control)]
            )
            if ownership.returncode != 0:
                raise BackendExecutionError("DSH Web supervisor ownership could not be recorded")
            write_usage_json(root / "owned-state.json", self.state.to_payload())
        except BaseException as exc:
            if startup is None:
                self._rollback_supervisor(root)
                if created and self._owns_supervisor_session(name, str(control)):
                    kill_tmux_session(session_name=name)
            if isinstance(exc, DshWebError):
                raise BackendExecutionError(f"DSH Web startup failed: {exc}") from None
            if isinstance(exc, TmuxCommandError):
                raise BackendExecutionError(str(exc)) from None
            raise
        finally:
            invocation.unlink(missing_ok=True)

    def _rollback_supervisor(self, root: Path) -> None:
        """Close this peer and stop the process born under the attempt's root."""

        try:
            self.close_control_connection()
        finally:
            self._stop_supervisor_file(root / "supervisor.json")

    def _abandoned_operations(
        self, receipt_state: Path, previous: DshWebSessionState | None
    ) -> tuple[str, ...]:
        """Select only proven failed ordinary operations during explicit continuation."""

        if previous is None or not receipt_state.is_file():
            return ()
        data = json.loads(receipt_state.read_text())
        receipts = data.get("receipts", [])
        if isinstance(receipts, dict):
            receipts = list(receipts.values())
        return tuple(
            str(receipt["operation_id"])
            for receipt in receipts
            if isinstance(receipt, dict)
            and receipt.get("operator") is False
            and receipt.get("status") not in {"terminal", "abandoned"}
            and receipt.get("identity", {}).get("native_session_id")
            == previous.web_identity["native_session_id"]
        )

    def _diagnostic_secrets(self) -> tuple[str, ...]:
        """Select only credential values from the current private launch plan."""

        if self.m_plan is None:
            return ()
        setup = self.m_plan.metadata.get("dsh")
        name = setup.get("api_key_env") if isinstance(setup, dict) else None
        return (
            *dsh_diagnostic_secrets(
                self.m_plan.env, key_name=name if isinstance(name, str) else None
            ),
            *(
                self.m_plan.env[key]
                for key in self.m_plan.private_env_var_names
                if key in self.m_plan.env
            ),
        )

    def _diagnostic_detail(self, error: BaseException) -> str:
        """Return safe detail from native refusals and client-owned runtime errors."""

        if isinstance(error, BackendExecutionError):
            return sanitize_dsh_diagnostic(str(error), secret_values=self._diagnostic_secrets())
        return type(error).__name__

    def _client(self) -> DshWebClient:
        """Reconnect authentication only to the exact already owned live host."""

        if self.m_client is None:
            state = self.state
            if _dispatch_origin_birth_token(state.supervisor_pid) != state.supervisor_birth_token:
                raise BackendExecutionError("DSH Web owned host is unavailable")
            bootstrap_path = Path(state.bootstrap_path)
            if bootstrap_path.stat().st_mode & 0o077:
                raise BackendExecutionError("DSH Web bootstrap credentials must remain private")
            boot = json.loads(bootstrap_path.read_text())
            if boot.get("origin") != state.origin:
                raise BackendExecutionError("DSH Web bootstrap origin changed")
            cookie = bootstrap_path.parent / f"api-{uuid4().hex}.json"
            client = DshWebClient.from_connection(
                state.origin,
                launch_token=boot["launch_token"],
                cookie_file=cookie,
                secret_values=self._diagnostic_secrets(),
            )
            try:
                client.state(state.web_identity)
            except BaseException:
                client.close()
                raise
            state.cookie_path = str(cookie)
            self.m_client = client
        return self.m_client

    def observe_web_state(self) -> dict[str, Any]:
        """Read fresh native state without creating, restoring, or retargeting an Agent."""

        return self._client().state(self.state.web_identity)

    def observe_web_state_read_only(self) -> dict[str, Any]:
        """Read native state without writing a credential file or retaining the API peer."""

        state = self.state
        return self._read_web_state_with_temporary_peer(
            state, dict(state.web_identity), self._read_web_launch_token(state)
        )

    def observe_web_history_read_only(self, *, after_sequence: int, limit: int) -> dict[str, Any]:
        """Read transition metadata through a temporary authenticated peer."""

        state = self.state
        with self._temporary_web_peer(state, self._read_web_launch_token(state)) as client:
            return client.history(state.web_identity, after_sequence=after_sequence, limit=limit)

    def browser_entry(self) -> NativeWebEntry:
        """Verify the live native binding through a temporary, independent API peer."""

        state = self.state
        identity = dict(state.web_identity)
        token = self._read_web_launch_token(state)
        live_state = self._read_web_state_with_temporary_peer(state, identity, token)
        if (
            live_state.get("available") is not True
            or live_state.get("identity") != identity
            or state.web_identity != identity
        ):
            raise DshWebError("stale_identity", "DSH Web execution identity changed")
        workspace_id = live_state.get("browser_workspace_id")
        incarnation = identity.get("agent_incarnation")
        if (
            not isinstance(workspace_id, str)
            or not workspace_id
            or not isinstance(incarnation, str)
            or not incarnation
        ):
            raise DshWebError(
                "workspace_membership_unavailable",
                "Managed native Session membership could not be verified",
            )
        # The fragment carries the target across DSH's redirect after token exchange.
        return NativeWebEntry(
            origin=state.native_surface.origin,
            query=(("token", token),),
            fragment=(("houmao-entry", incarnation),),
        )

    def _read_web_state_with_temporary_peer(
        self, state: DshWebSessionState, identity: dict[str, Any], token: str
    ) -> dict[str, Any]:
        """Fence a read-only native state query against changes in the owned listener."""

        with self._temporary_web_peer(state, token) as client:
            return client.state(identity)

    def _file_mount_home(self, kind: Literal["skills", "mcp"]) -> Path:
        """Locate managed file state under the retained launch home."""

        return self.plan.home_path / f"houmao-versioned-{kind}"

    def _file_mount_storage(
        self, agent_id: str, lineage: str, kind: Literal["skills", "mcp"]
    ) -> MountStorage:
        """Bind the owner, context, and retained home before opening file state."""

        binding = self.plan.execution_binding
        if binding is None:
            raise GatewayAccessError(503, "file_native_unavailable")
        owner = GatewayOwner(agent_id=agent_id, context_id=binding.context_id)
        return MountStorage(
            self._file_mount_home(kind), owner, lineage=lineage, name=kind, kind=kind
        )

    def _provision_file_mount(
        self, agent_id: str, *, mcp_connectors: frozenset[str] | None = None
    ) -> tuple[str, dict[str, str]]:
        """Prepare the owner-selected native projection before the host is started."""

        kind: Literal["skills", "mcp"] = "skills" if mcp_connectors is None else "mcp"

        def validate(tree: dict[str, bytes]) -> None:
            """Check retained content against this runtime's owner setup."""

            if mcp_connectors is None:
                validate_skill_tree(tree)
            else:
                validate_mcp_tree(tree, mcp_connectors)

        try:
            lineage = file_home_lineage(self._file_mount_home(kind), create=True)
            storage = self._file_mount_storage(agent_id, lineage, kind)
            mount = storage.initialize()
            projection = FileProjection(storage.root / "projection")
            tree = storage.published_files(mount.published_commit)
            validate(tree)
            try:
                projection.initialize(mount.mount_id, mount.published_commit, tree)
            except ProjectionConflict:
                with _private_directory(projection.root) as private:
                    if _read_file(private, "mount-id", 33) != (mount.mount_id + "\n").encode(
                        "ascii"
                    ):
                        raise
                if self.m_manifest_path is None:
                    raise
                access = gateway_access_for_manifest(self.m_manifest_path)
                if (
                    access.owner.agent_id != agent_id
                    or access.execution_binding != self.plan.execution_binding
                ):
                    raise
                reconcile_projection_index(
                    storage,
                    projection,
                    handoff_evidence=lambda operation_id: access.store.handoff_evidence(
                        owner_handoff_id(operation_id)
                    ),
                )
                revision = storage.published_commit()
                tree = storage.published_files(revision)
                validate(tree)
                projection.initialize(mount.mount_id, revision, tree)
        except (GatewayAccessError, OSError, SessionManifestError, ValueError):
            raise BackendExecutionError(f"DSH Web versioned {kind} state is unavailable") from None
        return lineage, {"mount_id": mount.mount_id, "projection_root": str(projection.root)}

    def skill_file_mount(self) -> DshWebFileMount | None:
        """Select the provisioned mount only while the matching native provider is live."""

        return self._file_mount("skills", self.state.managed_skill_lineage)

    def mcp_file_mount(self) -> DshWebFileMount | None:
        """Select the owner's current independently scoped MCP declarations."""

        state = self.state
        return self._file_mount(
            "mcp", state.managed_mcp_lineage, mcp_connectors=frozenset(state.managed_mcp_connectors)
        )

    def _file_mount(
        self,
        kind: Literal["skills", "mcp"],
        selected: str | None,
        *,
        mcp_connectors: frozenset[str] | None = None,
    ) -> DshWebFileMount | None:
        """Open a fresh native peer tied to the same verified mount inventory."""

        state = self.state
        if selected is None:
            return None
        identity = dict(state.web_identity)
        try:
            lineage = file_home_lineage(self._file_mount_home(kind))
            if lineage != selected or any(
                identity.get(key) != value for key, value in self._managed_identity().items()
            ):
                raise GatewayAccessError(503, "file_native_unavailable")
            storage = self._file_mount_storage(identity["agent_id"], lineage, kind)
            projection = FileProjection(storage.root / "projection")

            def open_peer(timeout: float) -> AbstractContextManager[DshWebClient]:
                """Open an independent credential scoped to the selected native listener."""

                if self.m_state is not state or state.web_identity != identity:
                    raise DshWebError("stale_identity", "DSH Web execution identity changed")
                return self._temporary_web_peer(
                    state, self._read_web_launch_token(state), timeout_seconds=timeout
                )

            mount = DshWebFileMount(
                storage, projection, identity, open_peer, mcp_connectors=mcp_connectors
            )
            with open_peer(3.0) as client:
                mount.require_native_mount(client)
            return mount
        except GatewayAccessError as error:
            if kind == "mcp" and error.code == "file_native_unsupported":
                return None
            raise
        except (DshWebError, ProjectionConflict, OSError, ValueError):
            raise GatewayAccessError(503, "file_native_unavailable") from None

    @contextmanager
    def _temporary_web_peer(
        self, state: DshWebSessionState, token: str, *, timeout_seconds: float = 15.0
    ) -> Iterator[DshWebClient]:
        """Authenticate a transient client without changing runtime credentials."""

        origin = state.native_surface.origin
        port = urlsplit(origin).port
        pid, birth = state.native_pid, state.native_birth_token
        if port is None or origin != f"http://127.0.0.1:{port}" or pid is None or birth is None:
            raise DshWebError("stale_identity", "DSH Web listener ownership is unavailable")

        def require_owned_listener() -> None:
            """Fence credential use against a lost or replaced process and listener."""

            if (
                _dispatch_origin_birth_token(state.supervisor_pid) != state.supervisor_birth_token
                or not owns_ipv4_web_listener(pid, birth, port)
                or self.m_state is not state
            ):
                raise DshWebError("stale_identity", "DSH Web listener ownership changed")

        require_owned_listener()
        client = DshWebClient.from_connection(
            origin,
            launch_token=token,
            timeout_seconds=timeout_seconds,
            secret_values=self._diagnostic_secrets(),
            verify_listener=require_owned_listener,
        )
        try:
            yield client
            require_owned_listener()
        finally:
            client.close()

    def _read_web_launch_token(
        self, state: DshWebSessionState, *, native_uid: int | None = None
    ) -> str:
        """Read only the private regular bootstrap for the persisted Web owner."""

        try:
            expected_uid = os.geteuid()
            if expected_uid == 0:
                if native_uid is not None:
                    expected_uid = native_uid
                    if expected_uid <= 0:
                        raise ValueError
                elif self.m_plan is not None:
                    selected_uid = self.m_plan.env.get("NATIVE_PROCESS_UID")
                    if selected_uid is not None:
                        expected_uid = int(selected_uid)
                        if expected_uid <= 0:
                            raise ValueError
            path = Path(state.bootstrap_path)
            if path.resolve(strict=True) != path:
                raise ValueError
            descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            with os.fdopen(descriptor, "rb") as stream:
                info = os.fstat(stream.fileno())
                if (
                    not stat.S_ISREG(info.st_mode)
                    or info.st_uid != expected_uid
                    or info.st_mode & 0o077
                    or info.st_size > 4096
                ):
                    raise ValueError
                bootstrap = stream.read(4097)
            if len(bootstrap) > 4096:
                raise ValueError
            payload = json.loads(bootstrap)
            token = payload.get("launch_token") if isinstance(payload, dict) else None
            if (
                isinstance(token, str)
                and token
                and type(payload.get("version")) is int
                and payload["version"] == 1
                and payload.get("origin") == state.origin
            ):
                return token
        except (OSError, ValueError, RuntimeError):
            pass
        raise DshWebError("invalid_credentials", "Private DSH Web bootstrap is unavailable")

    def observe_common_plugins(self) -> dict[str, Any]:
        """Read effective skill/MCP evidence from the already-owned native host."""

        return self._client().observe_common_plugins(self.state.web_identity)

    def refresh_common_plugins(
        self,
        timeout_seconds: float = 30.0,
        *,
        deadline_monotonic: float | None = None,
        expected_identity: Mapping[str, str] | None = None,
    ) -> dict[str, Any]:
        """Refresh through a separate owner connection so operator reads stay responsive.

        The native host retains maintenance authority if this request loses its
        response. Closing this connection never restarts or retries the agent.
        """

        if (
            not math.isfinite(timeout_seconds)
            or timeout_seconds <= 0
            or (deadline_monotonic is not None and not math.isfinite(deadline_monotonic))
        ):
            raise DshWebError("invalid_request", "Native refresh requires a finite deadline")
        deadline = min(
            deadline_monotonic if deadline_monotonic is not None else float("inf"),
            time.monotonic() + timeout_seconds,
        )
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise DshWebError("expired", "Native refresh deadline elapsed before authentication")
        state = self.state
        identity = dict(state.web_identity)
        native_keys = (
            "agent_id",
            "runtime_session_id",
            "generation",
            "host_incarnation",
            "native_session_id",
            "agent_incarnation",
        )
        if expected_identity is not None and any(
            identity.get(key) != expected_identity.get(key) for key in native_keys
        ):
            raise DshWebError(
                "stale_identity", "Native refresh identity changed before authentication"
            )
        if _dispatch_origin_birth_token(state.supervisor_pid) != state.supervisor_birth_token:
            raise BackendExecutionError("DSH Web owned host is unavailable")
        bootstrap = Path(state.bootstrap_path)
        if bootstrap.stat().st_mode & 0o077:
            raise BackendExecutionError("DSH Web bootstrap credentials must remain private")
        payload = json.loads(bootstrap.read_text(encoding="utf-8"))
        if payload.get("origin") != state.origin:
            raise BackendExecutionError("DSH Web bootstrap origin changed")
        client = DshWebClient.from_connection(
            state.origin,
            launch_token=payload["launch_token"],
            timeout_seconds=remaining,
            secret_values=self._diagnostic_secrets(),
        )
        try:
            if self.m_state is not state or state.web_identity != identity:
                raise DshWebError(
                    "stale_identity", "Native refresh identity changed during authentication"
                )
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise DshWebError(
                    "expired", "Native refresh deadline elapsed during authentication"
                )
            return client.refresh_common_plugins(
                identity, timeout_seconds=remaining, deadline_monotonic=deadline
            )
        finally:
            client.close()

    def observe_web_history(self, after_sequence: int = -1, limit: int = 100) -> dict[str, Any]:
        """Read bounded native metadata history from this exact live incarnation."""

        return self._client().history(
            self.state.web_identity, after_sequence=after_sequence, limit=limit
        )

    def plugin_execution_identity(self) -> tuple[str, ...]:
        """Capture the exact generation, host, Agent, and session for ordinary dispatch."""

        self.observe_web_state()
        identity = self.state.web_identity
        return tuple(
            str(identity[name])
            for name in ("generation", "host_incarnation", "agent_incarnation", "native_session_id")
        )

    def _native_host_has_exited(self) -> bool:
        """Return whether the bound native DSH Web Host process has demonstrably exited."""

        state = self.m_state
        if (
            state is None
            or type(state.native_pid) is not int
            or state.native_pid <= 0
            or not isinstance(state.native_birth_token, str)
            or not state.native_birth_token
        ):
            return False
        return owner_process_has_exited(state.native_pid, state.native_birth_token)

    def send_prompt(
        self,
        prompt: str,
        *,
        turn_artifact_dir_name: str | None = None,
        session_selection: HeadlessTurnSessionSelection | None = None,
        execution_model: ModelConfig | None = None,
        turn_timeout_seconds: float | None = None,
        inactivity_timeout_seconds: float | None = None,
    ) -> list[SessionEvent]:
        """Submit ready-only semantic input without terminal or cold-session fallback."""

        return self.send_web_prompt(
            prompt,
            turn_artifact_dir_name=turn_artifact_dir_name,
            session_selection=session_selection,
            execution_model=execution_model,
            operator=self.m_dispatch_control is None,
            turn_timeout_seconds=turn_timeout_seconds,
            inactivity_timeout_seconds=inactivity_timeout_seconds,
        )

    def send_web_prompt(
        self,
        prompt: str,
        *,
        admission_policy: str = "ready_only",
        operator: bool = True,
        turn_artifact_dir_name: str | None = None,
        session_selection: HeadlessTurnSessionSelection | None = None,
        execution_model: ModelConfig | None = None,
        deadline_epoch_ms: int | None = None,
        turn_timeout_seconds: float | None = None,
        inactivity_timeout_seconds: float | None = None,
    ) -> list[SessionEvent]:
        """Admit once, then observe only the native turn proven to have claimed this input."""

        if not prompt.strip():
            raise DshWebError("invalid_request", "DSH Web requires nonempty input")
        try:
            turn_timeout = validate_optional_service_timeout(
                turn_timeout_seconds, field_name="turn_timeout_seconds"
            )
            inactivity_timeout = validate_optional_service_timeout(
                inactivity_timeout_seconds, field_name="inactivity_timeout_seconds"
            )
        except ValueError as exc:
            raise DshWebError("invalid_request", str(exc)) from exc
        if admission_policy not in {"ready_only", "if_no_pending", "always"}:
            raise BackendExecutionError("Unsupported DSH Web admission policy")
        if not operator and admission_policy != "ready_only":
            raise BackendExecutionError("Ordinary DSH Web delivery requires ready_only")
        control = self.m_dispatch_control
        if control is not None:
            control.require_allowed()
        client = self._client()
        if session_selection is not None:
            if session_selection.mode == "new":
                if not operator or admission_policy != "ready_only":
                    raise BackendExecutionError(
                        "DSH Web reset requires explicit ready_only control"
                    )
                identity = client.lifecycle_reset(self.state.web_identity)
                self._bind_native_identity(identity)
            elif (
                session_selection.mode != "exact"
                or session_selection.session_id != self.state.web_identity["native_session_id"]
            ):
                raise BackendExecutionError("DSH Web addresses only its bound native conversation")
        if execution_model is not None and not execution_model.is_empty():
            if not operator:
                raise BackendExecutionError("Ordinary Web delivery cannot change native models")
            self._set_explicit_model(execution_model)
        operation = turn_artifact_dir_name or f"web-{uuid4().hex}"
        if Path(operation).name != operation or operation in {".", ".."}:
            raise BackendExecutionError("DSH Web operation ID must be one path component")
        if self.m_manifest_path is None:
            raise BackendExecutionError("DSH Web runtime manifest is unavailable")
        turn_dir = (
            self.m_manifest_path.parent / f"{self.m_manifest_path.stem}.turn-artifacts" / operation
        )
        turn_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        attempt_path = turn_dir / "web-attempt.json"
        if attempt_path.exists():
            raise BackendExecutionError("A DSH Web operation ID cannot be submitted twice")
        identity = dict(self.state.web_identity)
        _write_private_json(
            attempt_path,
            {
                "version": 1,
                "operation_id": operation,
                "identity": identity,
                "operator": operator,
                "admission_policy": admission_policy,
                "status": "submitting",
                "evidence_path": self.state.evidence_path,
            },
        )
        observed = client.conversation(identity, limit=1000)
        cursor = int(observed["current_cursor"])
        self._begin_managed_accounting(operation)
        if deadline_epoch_ms is None:
            remaining = (
                max(0.0, control.m_deadline - time.monotonic())
                if control
                else (
                    _DISPATCH_FENCE_DEFAULT_SECONDS
                    if turn_timeout is None
                    else min(turn_timeout, _DISPATCH_FENCE_DEFAULT_SECONDS)
                )
            )
            deadline_epoch_ms = int((time.time() + remaining) * 1000)
        events: list[SessionEvent] = []
        if control is not None:
            with self.m_operation_lock:
                self.m_active_operations[id(control)] = operation
        try:
            dispatch_permission = None
            if control is not None:
                native_gid_text = (
                    self.m_plan.env.get("NATIVE_PROCESS_GID") if self.m_plan is not None else None
                )
                if os.geteuid() == 0 and native_gid_text is not None:
                    native_gid = int(native_gid_text)
                    fence_root = self.plan.home_path.parent.parent / "native-dispatch"
                    fence_root.mkdir(mode=0o750, exist_ok=True)
                    os.chown(fence_root, 0, native_gid)
                    fence_root.chmod(0o750)
                    if not ancestors_allow_native_traversal((fence_root,)):
                        ensure_native_ancestor_traversal((fence_root,))
                    fence_dir = fence_root / operation
                    fence_dir.mkdir(mode=0o750)
                    os.chown(fence_dir, 0, native_gid)
                    fence_dir.chmod(0o750)
                    identity_path = fence_dir / "identity.json"
                    _write_private_json(
                        identity_path,
                        {
                            "registry_generation_id": identity["generation"],
                            "backend_state": {"web_identity": identity},
                        },
                    )
                    os.chown(identity_path, 0, native_gid)
                    identity_path.chmod(0o640)
                    dispatch_permission = control.prepare_bridge_permission(
                        fence_dir, reader_gid=native_gid, manifest_path=identity_path
                    )
                else:
                    dispatch_permission = control.prepare_bridge_permission(turn_dir)
            receipt = client.prompt(
                identity,
                prompt,
                operation_id=operation,
                deadline_epoch_ms=deadline_epoch_ms,
                admission_policy=admission_policy,
                operator=operator,
                dispatch_permission_path=dispatch_permission,
            )
            if receipt.get("identity") != identity or receipt.get("operation_id") != operation:
                raise DshWebError("identity_mismatch", "Native admission receipt is mismatched")
            persisted_receipt = _persisted_receipt(receipt)
            last_material_key = _receipt_material_key(receipt)
            write_usage_json(turn_dir / "web-receipt.json", persisted_receipt)
            if control is not None:
                control.confirm_handoff()
            began = time.monotonic()
            turn_deadline = began + turn_timeout if turn_timeout is not None else None
            inactivity_anchor = began
            last_activity_seq: int | None = None
            was_paused = False
            cancel_deadline: float | None = None
            timeout_reason: ServiceTimeoutReason | None = None
            timeout_budget: float | None = None
            poll_interval = _RECEIPT_POLL_MIN_INTERVAL_SECONDS
            unchanged_polls = 0
            while True:
                try:
                    current = client.receipt(identity, operation)
                except DshWebError:
                    if self._native_host_has_exited():
                        raise DshWebError(
                            "outcome_uncertain",
                            "DSH Web host exited before terminal evidence was available",
                        ) from None
                    raise
                if current is None:
                    if self._native_host_has_exited():
                        raise DshWebError(
                            "outcome_uncertain",
                            "DSH Web host exited before terminal evidence was available",
                        )
                    raise DshWebError(
                        "outcome_uncertain", "Native admission receipt is unavailable"
                    )
                receipt = current
                material_key = _receipt_material_key(receipt)
                material_changed = material_key != last_material_key
                if material_changed:
                    last_material_key = material_key
                    persisted_receipt = _persisted_receipt(receipt)
                    self._note_managed_claims(operation, persisted_receipt)
                    write_usage_json(turn_dir / "web-receipt.json", persisted_receipt)
                if receipt.get("status") in {"terminal", "abandoned"}:
                    break
                if self._native_host_has_exited():
                    raise DshWebError(
                        "outcome_uncertain",
                        "DSH Web host exited before terminal evidence was available",
                    )
                now = time.monotonic()
                if material_changed:
                    inactivity_anchor = now
                activity_changed = False
                inactivity_paused = False
                activity = receipt.get("activity")
                if isinstance(activity, Mapping):
                    raw_seq = activity.get("activity_sequence")
                    raw_tools = activity.get("active_tool_count", 0)
                    raw_phase = activity.get("phase")
                    seq = raw_seq if type(raw_seq) is int and raw_seq >= 1 else None
                    tools = raw_tools if type(raw_tools) is int and raw_tools >= 0 else 0
                    phase = raw_phase if isinstance(raw_phase, str) else None
                    if seq is not None and seq != last_activity_seq:
                        last_activity_seq = seq
                        inactivity_anchor = now
                        activity_changed = True
                    inactivity_paused = tools > 0 or phase in {"awaiting_permission", "cancelling"}
                    if was_paused and not inactivity_paused:
                        inactivity_anchor = now
                        activity_changed = True
                    was_paused = inactivity_paused
                else:
                    if was_paused:
                        inactivity_anchor = now
                        activity_changed = True
                    was_paused = False

                if cancel_deadline is not None:
                    if now >= cancel_deadline:
                        raise DshWebError(
                            "outcome_uncertain",
                            "DSH Web timeout cancellation did not settle before the settlement bound",
                        )
                    sleep_for = min(
                        _RECEIPT_POLL_MIN_INTERVAL_SECONDS, max(0.0, cancel_deadline - now)
                    )
                    if sleep_for > 0:
                        time.sleep(sleep_for)
                    continue

                triggered: tuple[ServiceTimeoutReason, float] | None = None
                if turn_deadline is not None and now >= turn_deadline:
                    triggered = ("turn_timeout", cast(float, turn_timeout))
                elif (
                    inactivity_timeout is not None
                    and not inactivity_paused
                    and (now - inactivity_anchor) >= inactivity_timeout
                ):
                    triggered = ("inactivity_timeout", inactivity_timeout)

                if triggered is not None:
                    timeout_reason, timeout_budget = triggered
                    turn_start_seq: int | None = None
                    try:
                        live_state = client.state(identity)
                    except DshWebError as exc:
                        if self._native_host_has_exited():
                            raise DshWebError(
                                "outcome_uncertain",
                                "DSH Web host exited before timeout cancellation could run",
                            ) from None
                        raise DshWebError(
                            "outcome_uncertain",
                            f"DSH Web {timeout_reason} state inspection failed ({exc.code})",
                        ) from None
                    active_turn = (
                        live_state.get("active_turn") if isinstance(live_state, Mapping) else None
                    )
                    if (
                        isinstance(active_turn, Mapping)
                        and type(active_turn.get("start_sequence")) is int
                    ):
                        turn_start_seq = active_turn["start_sequence"]
                    try:
                        client.interrupt(
                            identity,
                            turn_start_seq=turn_start_seq,
                            operation_id=operation,
                        )
                    except DshWebError as exc:
                        refreshed: dict[str, Any] | None = None
                        try:
                            refreshed = client.receipt(identity, operation)
                        except DshWebError:
                            refreshed = None
                        if refreshed is not None and refreshed.get("status") in {
                            "terminal",
                            "abandoned",
                        }:
                            receipt = refreshed
                            persisted_receipt = _persisted_receipt(receipt)
                            if _receipt_material_key(receipt) != last_material_key:
                                self._note_managed_claims(operation, persisted_receipt)
                                write_usage_json(turn_dir / "web-receipt.json", persisted_receipt)
                            break
                        if self._native_host_has_exited():
                            raise DshWebError(
                                "outcome_uncertain",
                                "DSH Web host exited during timeout cancellation",
                            ) from None
                        raise DshWebError(
                            "outcome_uncertain",
                            f"DSH Web {timeout_reason} cancellation failed ({exc.code})",
                        ) from None
                    cancel_deadline = time.monotonic() + DEFAULT_CANCEL_SETTLEMENT_TIMEOUT_SECONDS
                    poll_interval = _RECEIPT_POLL_MIN_INTERVAL_SECONDS
                    unchanged_polls = 0
                    continue

                if material_changed or activity_changed:
                    unchanged_polls = 0
                    poll_interval = _RECEIPT_POLL_MIN_INTERVAL_SECONDS
                else:
                    unchanged_polls += 1
                    if unchanged_polls > 1:
                        poll_interval = min(
                            _RECEIPT_POLL_MAX_INTERVAL_SECONDS,
                            round(poll_interval + _RECEIPT_POLL_STEP_SECONDS, 6),
                        )

                next_deadlines: list[float] = []
                if turn_deadline is not None:
                    next_deadlines.append(turn_deadline)
                if inactivity_timeout is not None and not inactivity_paused:
                    next_deadlines.append(inactivity_anchor + inactivity_timeout)
                sleep_for = poll_interval
                if next_deadlines:
                    sleep_for = min(sleep_for, max(0.0, min(next_deadlines) - now))
                if sleep_for > 0:
                    time.sleep(sleep_for)

            persisted_receipt = _persisted_receipt(receipt)
            while True:
                page = client.conversation(identity, after_native_sequence=cursor, limit=1000)
                entries = page.get("entries", [])
                own_turns = set(persisted_receipt.get("turns", []))
                for entry in entries:
                    events.extend(self._semantic_events(entry, own_turns))
                cursor = int(page["cursor"])
                if not page.get("has_more"):
                    break
            result = str(persisted_receipt.get("result", "abandoned"))
            outcome = _dsh_web_outcome(persisted_receipt)
            self.state.turn_index += 1
            self._settle_managed_accounting(operation, persisted_receipt, outcome)
            if (
                outcome == "interrupted"
                and timeout_reason is not None
                and timeout_budget is not None
            ):
                events.append(
                    service_timeout_event(
                        reason=timeout_reason,
                        timeout_seconds=timeout_budget,
                        turn_index=self.state.turn_index,
                        extra_payload={
                            "operation_id": operation,
                            "native_session_id": identity.get("native_session_id"),
                            "native_turn_ids": persisted_receipt.get("turns", []),
                        },
                    )
                )
            events.append(
                SessionEvent(
                    kind="done",
                    message=f"Web turn {outcome}",
                    turn_index=self.state.turn_index,
                    payload={
                        "outcome": outcome,
                        "operation_id": operation,
                        "native_input_id": persisted_receipt.get("message_id"),
                        "native_turn_ids": persisted_receipt.get("turns", []),
                        "identity": identity,
                        "native_result": result,
                        "mixed_input": persisted_receipt.get("mixed_input", "unknown"),
                    },
                )
            )
            write_usage_json(
                turn_dir / "web-result.json",
                {
                    "operation_id": operation,
                    "outcome": outcome,
                    "identity": identity,
                    "receipt": persisted_receipt,
                },
            )
            return events
        except DshWebError as exc:
            if self.m_usage_service is not None:
                self.m_usage_service.settle_dsh_web_turn(
                    operation_id=operation,
                    outcome="failed"
                    if exc.code
                    in {
                        "not_ready",
                        "pending_input",
                        "interaction_wait",
                        "expired",
                        "cancelled",
                        "forbidden",
                        "stale_identity",
                        "invalid_policy",
                        "invalid_request",
                        "unknown_state",
                        "unavailable",
                        "authentication_failed",
                    }
                    else None,
                )
            write_usage_json(
                turn_dir / "web-error.json",
                {
                    "operation_id": operation,
                    "error_code": exc.code,
                    "identity": identity,
                    "outcome": "uncertain",
                },
            )
            raise
        finally:
            if control is not None:
                if not control.m_handoff_confirmed.is_set():
                    self.cancel_request_dispatch(control)
                with self.m_operation_lock:
                    self.m_active_operations.pop(id(control), None)

    def _bind_native_identity(self, identity: Mapping[str, Any]) -> None:
        """Publish only the exact identity returned by this explicit native lifecycle."""

        previous = self.state.web_identity
        if any(
            identity.get(name) != previous[name]
            for name in ("agent_id", "runtime_session_id", "generation", "host_incarnation")
        ):
            raise BackendExecutionError("Native Web reset changed its owned execution host")
        self.state.web_identity = dict(identity)
        self.state.native_surface
        self._bind_managed_accounting(new_session=True)
        if self.m_binding_changed is not None:
            self.m_binding_changed()

    def _set_explicit_model(self, config: ModelConfig) -> None:
        """Apply an explicit operator override without reapplying birth defaults."""

        setup_metadata = cast(dict[str, Any], self.plan.metadata["dsh"])
        setup = DshEffectiveToolParams.from_file(Path(setup_metadata["setup_path"]))
        selected = config.name or self.observe_web_state().get("model", {}).get("model")
        reasoning = None
        if config.reasoning is not None:
            mapping = resolve_reasoning_mapping(
                tool="dsh",
                requested_level=config.reasoning.level,
                model_name=selected,
                home_path=self.plan.home_path,
            )
            reasoning = mapping.get("native_value")
        model, _ = setup.select_model(selected)
        self._client().set_model(
            self.state.web_identity,
            provider=setup.route,
            model=model.id,
            reasoning_effort=reasoning,
        )

    def _semantic_events(self, entry: Mapping[str, Any], own_turns: set[int]) -> list[SessionEvent]:
        """Project native committed content only from this operation's proven turns."""

        if entry.get("turn") not in own_turns:
            return []
        events: list[SessionEvent] = []
        common = {
            "native_sequence": entry.get("native_sequence"),
            "native_turn": entry.get("turn"),
            "identity": dict(self.state.web_identity),
        }
        for block in entry.get("content", []) if entry.get("type") == "assistant/message" else []:
            if not isinstance(block, dict):
                continue
            kind = block.get("type")
            if kind in {"text", "reasoning"}:
                events.append(
                    SessionEvent(
                        kind="assistant" if kind == "text" else "reasoning",
                        message=str(block.get("text", "")),
                        turn_index=self.state.turn_index + 1,
                        payload={**common, "text": block.get("text", "")},
                    )
                )
            elif kind == "tool-call":
                events.append(
                    SessionEvent(
                        kind="tool_call",
                        message=str(block.get("name", "Native tool")),
                        turn_index=self.state.turn_index + 1,
                        payload={**common, **block},
                    )
                )
        if entry.get("type") == "tool/result":
            events.append(
                SessionEvent(
                    kind="tool_result",
                    message=str(entry.get("name", "Native tool result")),
                    turn_index=self.state.turn_index + 1,
                    payload={
                        **common,
                        "call_id": entry.get("call_id"),
                        "is_error": entry.get("is_error"),
                        "content": entry.get("content", []),
                    },
                )
            )
        return events

    def _bind_managed_accounting(self, *, new_session: bool) -> None:
        """Persist the journal boundary before publishing native browser authority."""

        if self.m_manifest_path is None:
            return
        self.m_usage_service = UsageService.from_launch(
            self.m_manifest_path, self.plan, self.state.web_identity["native_session_id"]
        )
        self.m_usage_service.bind_dsh_web(
            identity=dict(self.state.web_identity),
            evidence_path=Path(self.state.evidence_path),
            new_session=new_session,
        )

    def _begin_managed_accounting(self, operation: str) -> None:
        """Register an operation before native mutation to prevent duplicate human charging."""

        if self.m_usage_service is None:
            self._bind_managed_accounting(new_session=False)
        if self.m_usage_service is not None:
            self.m_usage_service.begin_dsh_web_turn(
                operation_id=operation, turn_index=self.state.turn_index + 1
            )

    def _note_managed_claims(self, operation: str, receipt: Mapping[str, Any]) -> None:
        """Associate native input claims before immutable accounting finalization."""

        if self.m_usage_service is not None:
            self.m_usage_service.settle_dsh_web_turn(operation_id=operation, receipt=dict(receipt))

    def _settle_managed_accounting(
        self, operation: str, receipt: Mapping[str, Any], outcome: str
    ) -> None:
        """Collect settled journal evidence independently of Web API event copies."""

        if self.m_usage_service is not None:
            turns = receipt.get("turns")
            self.m_usage_service.settle_dsh_web_turn(
                operation_id=operation,
                receipt=dict(receipt) if turns else None,
                outcome=outcome,
            )
            self.m_usage_service.reconcile_dsh_web()

    def cancel_request_dispatch(self, control: HeadlessDispatchControl) -> None:
        """Abandon only native activity or pending input proven to belong to this attempt."""

        control.cancel()
        with self.m_operation_lock:
            operation = self.m_active_operations.get(id(control))
            if operation is None or operation in self.m_abandoning_operations:
                return
            self.m_abandoning_operations.add(operation)
        identity = dict(self.state.web_identity)

        def abandon() -> None:
            """Reconcile only this input after an in-flight HTTP preparation releases its lock."""

            try:
                self._client().interrupt(identity, turn_start_seq=None, operation_id=operation)
            except BackendExecutionError:
                pass
            finally:
                with self.m_operation_lock:
                    self.m_abandoning_operations.discard(operation)

        threading.Thread(target=abandon, name="dsh-web-abandon", daemon=True).start()

    def interrupt(self) -> SessionControlResult:
        """Capture and cancel one exact currently active native turn, including human work."""

        try:
            state = self.observe_web_state()
            active = state.get("active_turn")
            if active is None:
                return SessionControlResult(
                    status="ok", action="interrupt", detail="No active native Web turn"
                )
            return self.interrupt_web_turn(
                self.state.web_identity, turn_start_seq=active["start_sequence"]
            )
        except BackendExecutionError as exc:
            return SessionControlResult(
                status="error",
                action="interrupt",
                detail=f"Web interruption unavailable: {self._diagnostic_detail(exc)}",
            )

    def interrupt_web_turn(
        self,
        identity: Mapping[str, Any],
        *,
        turn_start_seq: int,
        operation_id: str | None = None,
    ) -> SessionControlResult:
        """Cancel a previously captured exact turn without recapturing newer human work."""

        if dict(identity) != self.state.web_identity:
            return SessionControlResult(
                status="error",
                action="interrupt",
                detail="Captured Web execution identity is no longer current",
            )
        try:
            self._client().interrupt(
                identity, turn_start_seq=turn_start_seq, operation_id=operation_id
            )
            return SessionControlResult(
                status="ok",
                action="interrupt",
                detail="Interrupted the captured native Web turn; retained inbox remains visible",
            )
        except BackendExecutionError as exc:
            return SessionControlResult(
                status="error",
                action="interrupt",
                detail=f"Captured Web interruption refused: {self._diagnostic_detail(exc)}",
            )

    def terminate(self) -> SessionControlResult:
        """Stop the owned host while preserving native history and accounting artifacts."""

        if self.state.prepared is True:
            return SessionControlResult(
                status="ok", action="terminate", detail="Stopped prepared native Web Host"
            )
        try:
            try:
                self._client().stop(self.state.web_identity)
            except BackendExecutionError:
                pass
            finally:
                self.close_control_connection()
            self._stop_supervisor_file(Path(self.state.bootstrap_path).parent / "supervisor.json")
            if self.m_force_cleanup and tmux_session_exists(
                session_name=self.state.tmux_session_name, allow_missing_server=True
            ):
                if not self._owns_supervisor_session(
                    self.state.tmux_session_name, self.state.control_path
                ):
                    raise BackendExecutionError("DSH Web supervisor ownership has changed")
                kill_tmux_session(session_name=self.state.tmux_session_name)
            return SessionControlResult(
                status="ok", action="terminate", detail="Stopped the owned native Web Host"
            )
        except (OSError, BackendExecutionError, TmuxCommandError) as exc:
            return SessionControlResult(
                status="error",
                action="terminate",
                detail=f"Web cleanup failed: {self._diagnostic_detail(exc)}",
            )

    def close_control_connection(self) -> None:
        """Close only this API Peer, retaining the native host and browser session."""

        client, self.m_client = self.m_client, None
        if client is not None:
            client.close()

    def close(self) -> None:
        """Release observation/control resources independently of managed stop."""

        self.close_control_connection()

    @staticmethod
    def _owns_supervisor_session(name: str, control_path: str) -> bool:
        """Fence pane/session cleanup against the exact recorded supervisor owner."""

        result = run_tmux(["show-options", "-v", "-t", f"={name}:", "@houmao_dsh_web_owner"])
        return result.returncode == 0 and result.stdout.strip() == control_path

    @staticmethod
    def _stop_supervisor_file(path: Path) -> None:
        """Stop only a captured supervisor while its process birth remains unchanged."""

        if not path.is_file():
            return
        process = json.loads(path.read_text())
        pid, birth = process.get("supervisor_pid"), process.get("supervisor_birth_token")
        if type(pid) is not int or not isinstance(birth, str):
            raise BackendExecutionError("DSH Web supervisor ownership is unavailable")
        if _dispatch_origin_birth_token(pid) == birth:
            os.kill(pid, signal.SIGTERM)
            deadline = time.monotonic() + _SUPERVISOR_STOP_TIMEOUT_SECONDS
            while _dispatch_origin_birth_token(pid) == birth and time.monotonic() < deadline:
                time.sleep(0.05)
            if _dispatch_origin_birth_token(pid) == birth:
                raise BackendExecutionError("DSH Web supervisor cleanup did not settle")
        native_pid, native_birth = process.get("native_pid"), process.get("native_birth_token")
        if (
            type(native_pid) is not int
            or not isinstance(native_birth, str)
            or _dispatch_origin_birth_token(native_pid) != native_birth
        ):
            return
        descendants: dict[int, str] = {}
        _signal_owned(native_pid, native_birth, signal.SIGTERM, descendants)
        deadline = time.monotonic() + 10
        while (
            _dispatch_origin_birth_token(native_pid) == native_birth and time.monotonic() < deadline
        ):
            time.sleep(0.05)
        _signal_owned(native_pid, native_birth, signal.SIGKILL, descendants)
        deadline = time.monotonic() + 5
        while any(
            _dispatch_origin_birth_token(child) == expected
            for child, expected in descendants.items()
        ):
            if time.monotonic() >= deadline:
                raise BackendExecutionError("DSH Web orphan process cleanup did not settle")
            time.sleep(0.05)


def _find_persisted_dsh_receipt(
    receipt_store_path: Path,
    *,
    request_id: str,
    expected_identity: Mapping[str, Any],
) -> dict[str, Any] | None:
    """Load one exact receipt from DSH's persisted receipt store without mutation."""

    if not receipt_store_path.is_file():
        return None
    stored = json.loads(receipt_store_path.read_text(encoding="utf-8"))
    if not isinstance(stored, dict) or stored.get("version") != 1:
        return None
    raw_receipts = stored.get("receipts", [])
    if isinstance(raw_receipts, dict):
        candidates = list(raw_receipts.values())
    elif isinstance(raw_receipts, list):
        candidates = raw_receipts
    else:
        return None
    for candidate in candidates:
        if (
            isinstance(candidate, dict)
            and candidate.get("operation_id") == request_id
            and candidate.get("identity") == expected_identity
        ):
            return candidate
    return None


def _valid_terminal_dsh_receipt(
    receipt: Any,
    *,
    request_id: str,
    expected_identity: Mapping[str, Any],
) -> tuple[dict[str, Any], Literal["completed", "interrupted", "failed"]] | None:
    """Validate terminal receipt invariants matching exact_web_prompt_result."""

    if not isinstance(receipt, Mapping):
        return None
    if (
        receipt.get("operation_id") != request_id
        or receipt.get("identity") != expected_identity
        or receipt.get("status") not in {"terminal", "abandoned"}
    ):
        return None
    turns = receipt.get("turns")
    if not isinstance(turns, list) or not all(type(turn) is int and turn >= 0 for turn in turns):
        return None
    outcome = _dsh_web_outcome(receipt)
    if outcome == "completed" and not turns:
        return None
    return _persisted_receipt(receipt), outcome


def recover_dsh_web_prompt_result(manifest_path: Path, generation_id: str, request_id: str) -> None:
    """Recover one exact DSH Web terminal result from live or persisted receipts without replay."""

    try:
        if not request_id or request_id in {".", ".."} or Path(request_id).name != request_id:
            return
        resolved_manifest = manifest_path.resolve()
        manifest = json.loads(resolved_manifest.read_text(encoding="utf-8"))
        if (
            not isinstance(manifest, dict)
            or manifest.get("backend") != "dsh_web"
            or manifest.get("registry_generation_id") != generation_id
        ):
            return
        state = DshWebSessionState.from_payload(manifest["backend_state"])
        expected_identity = dict(state.web_identity)
        if expected_identity.get("generation") != generation_id:
            return
        GatewayWebExecutionIdentityV1.model_validate(expected_identity)
        working_directory = manifest.get("working_directory")
        if (
            not isinstance(working_directory, str)
            or Path(state.working_directory).resolve() != Path(working_directory).resolve()
        ):
            return
        home_raw = manifest.get("launch_plan", {}).get("home_selector", {}).get("home_path")
        if not isinstance(home_raw, str) or not home_raw:
            return
        home_path = Path(home_raw).resolve()
        turn_dir = (
            resolved_manifest.parent / f"{resolved_manifest.stem}.turn-artifacts" / request_id
        )
        result_path = turn_dir / "web-result.json"
        if result_path.is_file():
            return
        attempt_path = turn_dir / "web-attempt.json"
        if not attempt_path.is_file():
            return
        attempt = json.loads(attempt_path.read_text(encoding="utf-8"))
        if (
            not isinstance(attempt, dict)
            or attempt.get("operation_id") != request_id
            or attempt.get("identity") != expected_identity
        ):
            return

        receipt: dict[str, Any] | None = None
        outcome: Literal["completed", "interrupted", "failed"] | None = None

        native_live = (
            state.native_pid is not None
            and state.native_birth_token is not None
            and not owner_process_has_exited(state.native_pid, state.native_birth_token)
            and _dispatch_origin_birth_token(state.supervisor_pid) == state.supervisor_birth_token
        )
        if native_live:
            native_uid: int | None = None
            if os.geteuid() == 0:
                env_file = manifest.get("runtime", {}).get("launch_environment_file")
                if isinstance(env_file, str) and env_file:
                    try:
                        env_data = read_runtime_launch_environment(
                            resolved_manifest.parent / env_file
                        ).environment
                        selected_uid = env_data.get("NATIVE_PROCESS_UID")
                        if selected_uid is not None:
                            parsed_uid = int(selected_uid)
                            if parsed_uid > 0:
                                native_uid = parsed_uid
                    except (OSError, ValueError):
                        pass
            adapter = DshWebSession()
            adapter.m_manifest_path = resolved_manifest
            adapter.m_state = state
            try:
                token = adapter._read_web_launch_token(state, native_uid=native_uid)
                with adapter._temporary_web_peer(
                    state, token, timeout_seconds=_RECOVERY_PEER_TIMEOUT_SECONDS
                ) as client:
                    live_receipt = client.receipt(expected_identity, request_id)
                validated = _valid_terminal_dsh_receipt(
                    live_receipt,
                    request_id=request_id,
                    expected_identity=expected_identity,
                )
                if validated is not None:
                    receipt, outcome = validated
            except (OSError, ValueError, RuntimeError, BackendExecutionError):
                pass

        if receipt is None or outcome is None:
            disk_receipt = _find_persisted_dsh_receipt(
                home_path / "houmao-web-receipts.json",
                request_id=request_id,
                expected_identity=expected_identity,
            )
            validated = _valid_terminal_dsh_receipt(
                disk_receipt,
                request_id=request_id,
                expected_identity=expected_identity,
            )
            if validated is None:
                return
            receipt, outcome = validated

        write_usage_json(turn_dir / "web-receipt.json", receipt)
        write_usage_json(
            result_path,
            {
                "operation_id": request_id,
                "outcome": outcome,
                "identity": expected_identity,
                "receipt": receipt,
            },
        )
        try:
            usage = UsageService.from_manifest(resolved_manifest)
            turns = receipt.get("turns")
            usage.settle_dsh_web_turn(
                operation_id=request_id,
                receipt=receipt if turns else None,
                outcome=outcome,
            )
            usage.reconcile_dsh_web()
        except (OSError, ValueError, RuntimeError):
            pass
    except (OSError, ValueError, RuntimeError, KeyError, TypeError, BackendExecutionError):
        return
