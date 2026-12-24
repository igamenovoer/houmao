"""Session manifest read/write helpers."""

from __future__ import annotations

from houmao.gateway.access import GatewayLaunchSeed

import json
import uuid
import fcntl
import os
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
import hashlib
from typing import Any, Iterator

from pydantic import ValidationError

from houmao.execution.tmux import (
    capture_tmux_socket_path,
    current_tmux_allow_start,
    validate_tmux_socket_path,
)
from houmao.execution.models import ExecutionBindingV1

from .boundary_models import (
    LaunchPlanPayloadV1,
    RegistryLaunchAuthorityV1,
    SessionManifestAgentLaunchAuthorityV1,
    SessionManifestPayloadV4,
    SessionManifestTmuxSectionV1,
    format_pydantic_error,
)
from .errors import RetiredJoinedSessionError, SessionManifestError
from .models import GatewayMode, LaunchPlan, SessionManifestHandle
from houmao.agents.mailbox_runtime_models import MailboxChannel, MailboxResolvedConfig
from houmao.agents.realm_controller.native_surface import (
    TerminalNativeSurfaceV1,
    WebNativeSurfaceV1,
)
from houmao.agents.realm_controller.registry_models import ManagedAgentRegistryRecordV3

LAUNCH_PLAN_SCHEMA = "launch_plan.v3.schema.json"
SESSION_MANIFEST_SCHEMA = "session_manifest.v6.schema.json"
SESSION_MANIFEST_SCHEMA_VERSION = 6


@dataclass(frozen=True)
class SessionManifestRequest:
    """Inputs for creating a session manifest payload."""

    launch_plan: LaunchPlan
    role_name: str
    brain_manifest_path: Path
    backend_state: dict[str, Any]
    gateway_mode: GatewayMode = "managed"
    agent_name: str | None = None
    agent_id: str | None = None
    tmux_session_name: str | None = None
    session_id: str | None = None
    memory_root: Path | None = None
    memo_file: Path | None = None
    pages_dir: Path | None = None
    agent_def_dir: Path | None = None
    agent_pid: int | None = None
    created_at_utc: str | None = None
    registry_generation_id: str | None = None
    gateway_admin_seed: GatewayLaunchSeed | None = None
    registry_launch_authority: RegistryLaunchAuthorityV1 = "runtime"
    agent_launch_authority: SessionManifestAgentLaunchAuthorityV1 | dict[str, Any] | None = None
    tmux_binding: SessionManifestTmuxSectionV1 | None = None
    has_started: bool = True


def generate_session_id(prefix: str = "session") -> str:
    """Generate a stable session identifier.

    Parameters
    ----------
    prefix:
        Prefix for the generated identifier.

    Returns
    -------
    str
        Unique session id.
    """

    timestamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%SZ")
    return f"{prefix}-{timestamp}-{uuid.uuid4().hex[:8]}"


def default_session_root(runtime_root: Path, backend: str, session_id: str) -> Path:
    """Resolve the runtime-owned session root directory."""

    return runtime_root / "sessions" / backend / session_id


def default_manifest_path(runtime_root: Path, backend: str, session_id: str) -> Path:
    """Resolve a default manifest path under the runtime root."""

    return default_session_root(runtime_root, backend, session_id) / "manifest.json"


def runtime_owned_session_root_from_manifest_path(manifest_path: Path) -> Path | None:
    """Return the session root for runtime-owned manifests using the nested layout."""

    resolved = manifest_path.resolve()
    if resolved.name != "manifest.json":
        return None
    return resolved.parent


def build_session_manifest_payload(request: SessionManifestRequest) -> dict[str, Any]:
    """Build a schema-valid session manifest payload.

    Parameters
    ----------
    request:
        Manifest creation input.

    Returns
    -------
    dict[str, Any]
        Session manifest payload.
    """

    launch_payload = _validate_launch_plan_payload(
        request.launch_plan.redacted_payload(),
        context="launch_plan.v3 validation failed",
    ).model_dump(mode="json")
    agent_name, agent_id, tmux_session_name = _resolve_manifest_identity(request)
    session_id = _resolve_manifest_session_id(
        request=request,
        agent_name=agent_name,
        agent_id=agent_id,
        tmux_session_name=tmux_session_name,
    )

    payload: dict[str, Any] = {
        "schema_version": SESSION_MANIFEST_SCHEMA_VERSION,
        "backend": request.launch_plan.backend,
        "gateway_mode": request.gateway_mode,
        "mode": request.launch_plan.mode,
        "tool": request.launch_plan.tool,
        "role_name": request.role_name,
        "created_at_utc": request.created_at_utc or datetime.now(UTC).isoformat(timespec="seconds"),
        "working_directory": str(request.launch_plan.working_directory),
        "brain_manifest_path": str(request.brain_manifest_path),
        "agent_name": agent_name,
        "agent_id": agent_id,
        "tmux_session_name": tmux_session_name,
        "registry_generation_id": request.registry_generation_id,
        "gateway_admin_seed": (
            request.gateway_admin_seed.model_dump(mode="json")
            if request.gateway_admin_seed is not None
            else None
        ),
        "registry_launch_authority": request.registry_launch_authority,
        "launch_plan": launch_payload,
        "launch_policy_provenance": (
            request.launch_plan.launch_policy_provenance.to_payload()
            if request.launch_plan.launch_policy_provenance is not None
            else None
        ),
        "system_prompt": _build_manifest_system_prompt_section(request=request),
        "backend_state": dict(request.backend_state),
        "native_surface": _build_manifest_native_surface(
            request=request, tmux_session_name=tmux_session_name
        ),
    }

    if request.launch_plan.backend in {
        "codex_headless",
        "claude_headless",
        "kimi_headless",
        "dsh_headless",
        "hermes_headless",
    }:
        payload["headless"] = {
            "session_id": request.backend_state.get("session_id"),
            "turn_index": int(request.backend_state.get("turn_index", 0)),
            "role_bootstrap_applied": bool(
                request.backend_state.get("role_bootstrap_applied", False)
            ),
            "working_directory": str(
                request.backend_state.get(
                    "working_directory", request.launch_plan.working_directory
                )
            ),
            "resume_selection_kind": str(
                request.backend_state.get("resume_selection_kind", "none")
            ),
            "resume_selection_value": _optional_non_empty_str(
                request.backend_state.get("resume_selection_value")
            ),
        }
    elif request.launch_plan.backend == "local_interactive":
        payload["local_interactive"] = {
            "turn_index": int(request.backend_state.get("turn_index", 0)),
            "role_bootstrap_applied": bool(
                request.backend_state.get("role_bootstrap_applied", False)
            ),
            "working_directory": str(
                request.backend_state.get(
                    "working_directory", request.launch_plan.working_directory
                )
            ),
        }
    elif request.launch_plan.backend == "cao_rest":
        payload["cao"] = {
            "api_base_url": str(request.backend_state.get("api_base_url", "")),
            "session_name": str(request.backend_state.get("session_name", "")),
            "terminal_id": str(request.backend_state.get("terminal_id", "")),
            "profile_name": str(request.backend_state.get("profile_name", "")),
            "profile_path": str(request.backend_state.get("profile_path", "")),
            "tmux_window_name": request.backend_state.get("tmux_window_name"),
            "parsing_mode": str(request.backend_state.get("parsing_mode", "")),
            "turn_index": int(request.backend_state.get("turn_index", 0)),
        }
    elif request.launch_plan.backend == "houmao_server_rest":
        payload["houmao_server"] = {
            "api_base_url": str(request.backend_state.get("api_base_url", "")),
            "session_name": str(request.backend_state.get("session_name", "")),
            "terminal_id": str(request.backend_state.get("terminal_id", "")),
            "parsing_mode": str(request.backend_state.get("parsing_mode", "")),
            "tmux_window_name": request.backend_state.get("tmux_window_name"),
            "turn_index": int(request.backend_state.get("turn_index", 0)),
        }

    payload["runtime"] = _build_manifest_runtime_section(
        request=request,
        session_id=session_id,
    )
    payload["tmux"] = _build_manifest_tmux_section(
        request=request,
        tmux_session_name=tmux_session_name,
    )
    payload["interactive"] = _build_manifest_interactive_section(request=request)
    payload["agent_launch_authority"] = _build_manifest_agent_launch_authority(
        request=request,
        session_id=session_id,
        tmux_session_name=tmux_session_name,
    )
    payload["gateway_authority"] = _build_manifest_gateway_authority(request=request)

    return _validate_session_manifest_payload(
        payload,
        context="session_manifest.v4 validation failed",
    ).model_dump(mode="json")


def _build_manifest_native_surface(
    *,
    request: SessionManifestRequest,
    tmux_session_name: str | None,
) -> dict[str, Any] | None:
    """Describe the native human interface independently of process supervision."""

    if not request.has_started or request.backend_state.get("prepared") is True:
        return None
    if request.launch_plan.mode == "web":
        identity = request.backend_state.get("web_identity")
        if not isinstance(identity, dict):
            raise SessionManifestError("Web manifest requires a native execution binding")
        try:
            return WebNativeSurfaceV1(
                origin=request.backend_state["origin"],
                native_session_id=identity["native_session_id"],
            ).model_dump(mode="json")
        except (KeyError, ValidationError) as exc:
            raise SessionManifestError(
                "Web manifest requires a verified token-free native surface"
            ) from exc
    if (
        request.launch_plan.backend
        in {
            "local_interactive",
            "cao_rest",
            "houmao_server_rest",
            "hermes_tui",
            "codex_app_server_tui",
        }
        and tmux_session_name is not None
    ):
        return TerminalNativeSurfaceV1(
            tmux_session_name=tmux_session_name,
            pane_id=(
                _optional_non_empty_str(request.backend_state.get("tmux_pane_id"))
                or _optional_non_empty_str(request.backend_state.get("pane_id"))
            ),
        ).model_dump(mode="json")
    return None


def _build_manifest_system_prompt_section(
    *,
    request: SessionManifestRequest,
) -> dict[str, str]:
    """Build the read-only effective system-prompt manifest section."""

    prompt = request.launch_plan.role_injection.prompt
    return {
        "format": "text",
        "role_name": request.launch_plan.role_injection.role_name,
        "text": prompt,
        "sha256": hashlib.sha256(prompt.encode("utf-8")).hexdigest(),
        "source": "launch_plan.role_injection.prompt",
    }


def write_session_manifest(
    path: Path,
    payload: dict[str, Any],
    *,
    expected_web_identity: dict[str, Any] | None = None,
    expected_registry_generation_id: str | None = None,
    expected_tmux_binding: SessionManifestTmuxSectionV1 | None = None,
    allow_stopped_rebuild: bool = False,
) -> SessionManifestHandle:
    """Validate and persist a session manifest.

    Parameters
    ----------
    path:
        Target manifest file path.
    payload:
        Manifest payload.
    expected_web_identity:
        Exact previously published Web execution for an intentional lifecycle change.
    expected_registry_generation_id:
        Captured generation authorizing a deliberate execution-bound replacement.
    expected_tmux_binding:
        Captured primary binding for a controller writing an existing manifest.
    allow_stopped_rebuild:
        When true, permit an authorized stopped-home rebuild to refresh launch plan,
        mailboxes, optional gateway admin seed, and prepared backend state within the
        same logical agent, tool family, execution context, and gateway mode.

    Returns
    -------
    SessionManifestHandle
        Saved manifest handle.
    """

    _require_supported_session_origin(payload)
    handoff = (
        expected_registry_generation_id is not None
        and expected_registry_generation_id != payload.get("registry_generation_id")
    )
    with _session_manifest_lock(path, require_manifest=handoff):
        proposed = dict(payload)
        if path.exists():
            current = load_session_manifest(path).payload
            _require_same_manifest_owner(current, proposed)
            if allow_stopped_rebuild and current.get("tool") != proposed.get("tool"):
                raise SessionManifestError(
                    "Stopped-home rebuild cannot change the agent's tool family."
                )
            if (
                not allow_stopped_rebuild
                and expected_tmux_binding is not None
                and current.get("tmux") != expected_tmux_binding.model_dump(mode="json")
            ):
                raise SessionManifestError(
                    "Runtime primary tmux binding changed; resolve the current manifest again"
                )
            if allow_stopped_rebuild:
                if proposed.get("gateway_admin_seed") is None:
                    proposed["gateway_admin_seed"] = current.get("gateway_admin_seed")
            else:
                proposed["gateway_admin_seed"] = current.get("gateway_admin_seed")
            current_binding = current["runtime"].get("execution_binding")
            if current_binding is not None:
                accepted_generations = {
                    proposed.get("registry_generation_id"),
                    expected_registry_generation_id,
                }
                if proposed["runtime"].get("execution_binding") != current_binding or (
                    not allow_stopped_rebuild
                    and current.get("registry_generation_id") not in accepted_generations
                ):
                    raise SessionManifestError(
                        "Runtime execution generation changed; resolve the current manifest again"
                    )
            if not allow_stopped_rebuild and current.get("mode") == "web":
                current_identity = current["backend_state"].get("web_identity")
                proposed_identity = proposed["backend_state"].get("web_identity")
                current_prepared = current_identity is None and (
                    not current["runtime"].get("has_started", True)
                    or current["backend_state"].get("prepared") is True
                )
                if current_prepared:
                    if proposed.get("backend") != current.get("backend"):
                        raise SessionManifestError(
                            "Web execution binding changed; resolve the current manifest again"
                        )
                else:
                    expected = expected_web_identity or proposed_identity
                    if (
                        proposed.get("backend") != current.get("backend")
                        or current_identity != expected
                    ):
                        raise SessionManifestError(
                            "Web execution binding changed; resolve the current manifest again"
                        )
                    if current_identity == proposed_identity:
                        proposed["backend_state"] = {
                            **proposed["backend_state"],
                            "turn_index": max(
                                current["backend_state"].get("turn_index", 0),
                                proposed["backend_state"].get("turn_index", 0),
                            ),
                        }
            if not allow_stopped_rebuild:
                launch_plan = dict(proposed["launch_plan"])
                launch_plan["mailboxes"] = current["launch_plan"]["mailboxes"]
                proposed["launch_plan"] = launch_plan
                _preserve_headless_conversation(current, proposed)
                _preserve_headless_server_authority(current, proposed)
        return _write_session_manifest_locked(path, proposed)


def _preserve_headless_conversation(current: dict[str, Any], proposed: dict[str, Any]) -> None:
    """Keep the completed conversation when a same-generation reader writes stale state."""

    if (
        current.get("backend") not in {"dsh_headless", "hermes_headless"}
        or proposed.get("backend") != current.get("backend")
        or current.get("registry_generation_id") != proposed.get("registry_generation_id")
    ):
        return
    saved = current["headless"]
    offered = proposed["headless"]
    if saved["turn_index"] < offered["turn_index"]:
        return
    proposed["headless"] = saved
    proposed["backend_state"] = {
        **proposed["backend_state"],
        **{
            key: saved[key]
            for key in (
                "session_id",
                "turn_index",
                "resume_selection_kind",
                "resume_selection_value",
            )
        },
    }


def commit_hermes_headless_completion(
    path: Path, *, generation_id: str, session_id: str, turn_index: int
) -> bool:
    """Advance the exact generation's conversation before releasing its owner slot."""

    with _session_manifest_lock(path):
        current = load_session_manifest(path).payload
        if (
            current.get("backend") != "hermes_headless"
            or current.get("registry_generation_id") != generation_id
            or not isinstance(current.get("headless"), dict)
        ):
            return False
        headless = current["headless"]
        if headless["turn_index"] == turn_index:
            saved_session_id = headless.get("session_id")
            return isinstance(saved_session_id, str) and saved_session_id == session_id
        if headless["turn_index"] + 1 != turn_index:
            return False
        cursor = {
            "session_id": session_id,
            "turn_index": turn_index,
            "resume_selection_kind": "none",
            "resume_selection_value": None,
        }
        headless.update(cursor)
        current["backend_state"].update(cursor)
        _write_session_manifest_locked(path, current)
        return True


def _preserve_headless_server_authority(current: dict[str, Any], proposed: dict[str, Any]) -> None:
    """Preserve server-owned endpoint fields while the manifest lock is held."""

    if current.get("backend") not in {
        "codex_headless",
        "codex_app_server",
        "codex_app_server_tui",
        "claude_headless",
        "kimi_headless",
        "dsh_headless",
        "dsh_acp",
        "kimi_acp",
        "dsh_web",
        "hermes_tui",
        "hermes_service",
        "hermes_headless",
        "kimi_web",
    }:
        return
    current_authority = current.get("gateway_authority")
    proposed_authority = proposed.get("gateway_authority")
    if not isinstance(current_authority, dict) or not isinstance(proposed_authority, dict):
        return
    merged_authority = dict(proposed_authority)
    for name in ("attach", "control"):
        current_endpoint = current_authority.get(name)
        proposed_endpoint = proposed_authority.get(name)
        if not isinstance(current_endpoint, dict) or not isinstance(proposed_endpoint, dict):
            continue
        merged_endpoint = dict(proposed_endpoint)
        for field_name in ("api_base_url", "managed_agent_ref"):
            merged_endpoint[field_name] = current_endpoint.get(field_name)
        merged_authority[name] = merged_endpoint
    proposed["gateway_authority"] = merged_authority


class MailboxBindingConflict(SessionManifestError):
    """A mailbox mutation targets stale slot or session authority."""


@contextmanager
def _session_manifest_lock(
    path: Path, *, require_manifest: bool = False, blocking: bool = True
) -> Iterator[None]:
    """Serialize participating processes without holding a replaceable inode lock."""

    lock_path = path.with_name(f".{path.name}.lock")
    if not lock_path.exists() and path.is_file():
        # Declining a retired manifest must not create a lock artifact beside it.
        try:
            previous = _read_session_manifest_payload(path)
        except SessionManifestError:
            pass  # Ordinary readers handle invalid or unavailable payloads under the lock.
        else:
            _require_supported_session_origin(previous)
    if not require_manifest:
        path.parent.mkdir(parents=True, exist_ok=True)
    try:
        descriptor = os.open(lock_path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    except FileNotFoundError:
        if require_manifest:
            raise SessionManifestError(
                "Runtime generation handoff requires the existing session manifest"
            ) from None
        raise
    try:
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX if blocking else fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise SessionManifestError(
                "Runtime manifest is busy. Retry the lifecycle operation."
            ) from exc
        if require_manifest and not path.is_file():
            raise SessionManifestError(
                "Runtime generation handoff requires the existing session manifest"
            )
        yield
    finally:
        fcntl.flock(descriptor, fcntl.LOCK_UN)
        os.close(descriptor)


def _require_same_manifest_owner(current: dict[str, Any], proposed: dict[str, Any]) -> None:
    """Prevent an ordinary writer replacing another logical agent's authority."""

    if current.get("agent_id") != proposed.get("agent_id"):
        raise MailboxBindingConflict("manifest agent_id differs from current authority")
    if current.get("gateway_mode", "managed") != proposed.get("gateway_mode", "managed"):
        raise SessionManifestError("The session gateway_mode is immutable.")


def _write_session_manifest_locked(path: Path, payload: dict[str, Any]) -> SessionManifestHandle:
    """Validate, flush, and atomically replace a snapshot under its held lock."""

    validated = _validate_session_manifest_payload(
        payload, context=f"session_manifest.v6 validation failed for {path}"
    ).model_dump(mode="json")
    descriptor, temporary_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    temporary_path = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            stream.write(json.dumps(validated, indent=2, sort_keys=True) + "\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary_path, path)
        directory_descriptor = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory_descriptor)
        finally:
            os.close(directory_descriptor)
    finally:
        temporary_path.unlink(missing_ok=True)
    return SessionManifestHandle(path=path, payload=validated)


def mutate_session_mailbox_binding(
    path: Path,
    *,
    channel: MailboxChannel,
    expected_revision: str,
    binding: MailboxResolvedConfig | None,
    agent_id: str,
    session_id: str | None,
) -> SessionManifestHandle:
    """Compare and replace one slot, retaining the other and empty-slot revisions.

    Preparation and network work must finish before entering this function. A
    stale expected revision or session owner fails without modifying the file.
    """

    from houmao.agents.mailbox_runtime_support import mailboxes_resolved_config_from_payload

    with _session_manifest_lock(path):
        current = load_session_manifest(path).payload
        if current.get("agent_id") != agent_id or current["runtime"]["session_id"] != session_id:
            raise MailboxBindingConflict("mailbox mutation targets a different agent or session")
        mailboxes = mailboxes_resolved_config_from_payload(
            current["launch_plan"]["mailboxes"], manifest_path=path
        )
        if mailboxes.slot_for(channel).revision != expected_revision:
            raise MailboxBindingConflict("mailbox slot revision changed; resolve status again")
        if binding is not None and binding.agent_id != agent_id:
            raise MailboxBindingConflict("mailbox binding belongs to a different agent")
        updated = mailboxes.with_binding(channel, binding)
        current["launch_plan"]["mailboxes"] = updated.redacted_payload()
        return _write_session_manifest_locked(path, current)


def repair_session_tmux_binding(
    path: Path,
    *,
    expected_agent_id: str,
    expected_session_id: str | None,
    expected_generation_id: str,
    expected_binding: SessionManifestTmuxSectionV1,
    expected_execution_binding: ExecutionBindingV1,
    window_name: str,
    window_id: str,
    pane_id: str,
) -> SessionManifestHandle:
    """Commit a re-observed primary pane against the current owner and binding."""

    with _session_manifest_lock(path):
        current = load_session_manifest(path).payload
        if (
            current.get("agent_id") != expected_agent_id
            or current["runtime"].get("session_id") != expected_session_id
            or current.get("registry_generation_id") != expected_generation_id
            or current["runtime"].get("execution_binding")
            != expected_execution_binding.model_dump(mode="json")
            or current.get("tmux") != expected_binding.model_dump(mode="json")
        ):
            raise SessionManifestError(
                "Runtime owner, generation, or primary tmux binding changed; "
                "resolve the current manifest again"
            )
        current["tmux"] = {
            **current["tmux"],
            "primary_window_name": window_name,
            "primary_window_id": window_id,
            "primary_pane_id": pane_id,
        }
        return _write_session_manifest_locked(path, current)


def load_session_manifest(path: Path) -> SessionManifestHandle:
    """Load and validate a session manifest payload.

    Parameters
    ----------
    path:
        Existing manifest file path.

    Returns
    -------
    SessionManifestHandle
        Loaded manifest handle.
    """

    payload = _read_session_manifest_payload(path)
    model = parse_session_manifest_payload(payload, source=str(path))
    return SessionManifestHandle(path=path, payload=model.model_dump(mode="json"))


def _read_session_manifest_payload(path: Path) -> object:
    """Decode a manifest without treating its contents as runtime authority."""

    if not path.is_file():
        raise SessionManifestError(f"Session manifest not found: {path}")

    try:
        payload: object = json.loads(
            path.read_text(encoding="utf-8"), object_pairs_hook=_manifest_fields
        )
    except OSError as exc:
        raise SessionManifestError(f"Cannot read session manifest: {path}") from exc
    except ValueError as exc:
        raise SessionManifestError(f"Invalid JSON in session manifest: {path}") from exc
    return payload


def _manifest_fields(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    """Reject duplicate fields, including those in the owner launch seed."""

    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Session manifest contains a duplicate field.")
    return result


def parse_session_manifest_payload(payload: object, *, source: str) -> SessionManifestPayloadV4:
    """Parse a current session manifest payload into a typed Pydantic model."""

    _require_supported_session_origin(payload)
    schema_version = _schema_version_from_payload(payload)
    if schema_version != SESSION_MANIFEST_SCHEMA_VERSION:
        raise SessionManifestError(
            "Session manifest schema-version mismatch: "
            f"expected schema_version={SESSION_MANIFEST_SCHEMA_VERSION}, "
            f"got {schema_version!r} in `{source}`. "
            "Stop the old agent with its owning release. Start a fresh runtime session."
        )
    if (
        isinstance(payload, dict)
        and payload.get("backend") == "codex_app_server"
        and payload.get("codex") is not None
    ):
        raise SessionManifestError(
            "Retired Codex app-server process records lack current service authority. "
            "Stop the old agent with its owning release. Start a fresh runtime session."
        )
    return _validate_session_manifest_payload(
        payload,
        context=f"session_manifest.v6 validation failed for {source}",
        verify_service_projection=True,
    )


def require_registry_mode_authority(record: ManagedAgentRegistryRecordV3) -> None:
    """Require a registry pointer to match its current mode and native surface authority."""

    load_registry_mode_authority(record)


def load_registry_mode_authority(record: ManagedAgentRegistryRecordV3) -> SessionManifestPayloadV4:
    """Return the current manifest whose mode and surface agree with the registry record."""

    handle = load_session_manifest(Path(record.runtime.manifest_path))
    manifest = parse_session_manifest_payload(handle.payload, source=str(handle.path))
    validate_registry_mode_authority(record, manifest)
    return manifest


def validate_registry_mode_authority(
    record: ManagedAgentRegistryRecordV3, manifest: SessionManifestPayloadV4
) -> None:
    """Require a loaded manifest to match the selected registry authority."""

    if (
        record.agent_id != manifest.agent_id
        or record.generation_id != manifest.registry_generation_id
        or record.execution_binding != manifest.runtime.execution_binding
        or record.identity.tool != manifest.tool
        or record.identity.backend != manifest.backend
        or record.mode != manifest.mode
        or record.native_surface != manifest.native_surface
    ):
        raise SessionManifestError(
            "Registry mode and native surface differ from manifest authority."
        )


def update_session_manifest(path: Path, updates: dict[str, Any]) -> SessionManifestHandle:
    """Apply top-level updates to a persisted session manifest.

    Parameters
    ----------
    path:
        Existing manifest file path.
    updates:
        Top-level keys to merge into the manifest payload.

    Returns
    -------
    SessionManifestHandle
        Updated manifest handle.
    """

    with _session_manifest_lock(path):
        handle = load_session_manifest(path)
        payload = dict(handle.payload)
        payload.update(updates)
        _require_same_manifest_owner(handle.payload, payload)
        if "launch_plan" in updates:
            launch_plan = dict(payload["launch_plan"])
            launch_plan["mailboxes"] = handle.payload["launch_plan"]["mailboxes"]
            payload["launch_plan"] = launch_plan
        return _write_session_manifest_locked(path, payload)


def update_session_server_gateway_authority(
    path: Path,
    *,
    agent_id: str,
    session_id: str | None,
    api_base_url: str,
    managed_agent_ref: str,
) -> SessionManifestHandle:
    """Merge server-owned routing fields without restoring stale runtime endpoint state."""

    with _session_manifest_lock(path):
        payload = load_session_manifest(path).payload
        if payload["agent_id"] != agent_id or payload["runtime"]["session_id"] != session_id:
            raise MailboxBindingConflict("gateway publication targets a different agent or session")
        authority = payload.get("gateway_authority")
        if not isinstance(authority, dict):
            raise SessionManifestError("gateway publication requires existing runtime authority")
        for name in ("attach", "control"):
            endpoint = authority.get(name)
            if not isinstance(endpoint, dict):
                raise SessionManifestError(
                    "gateway publication requires complete endpoint authority"
                )
            endpoint["api_base_url"] = api_base_url
            endpoint["managed_agent_ref"] = managed_agent_ref
        return _write_session_manifest_locked(path, payload)


def _validate_launch_plan_payload(payload: object, *, context: str) -> LaunchPlanPayloadV1:
    try:
        return LaunchPlanPayloadV1.model_validate(payload)
    except ValidationError as exc:
        raise SessionManifestError(format_pydantic_error(context, exc)) from exc


def _validate_session_manifest_payload(
    payload: object, *, context: str, verify_service_projection: bool = False
) -> SessionManifestPayloadV4:
    _require_supported_session_origin(payload)
    try:
        if isinstance(payload, dict) and payload.get("tmux") is not None:
            binding = SessionManifestTmuxSectionV1.model_validate(payload["tmux"])
            payload = _project_manifest_tmux_binding(
                payload, binding, verify_service_projection=verify_service_projection
            )
        return SessionManifestPayloadV4.model_validate(payload)
    except ValidationError as exc:
        if "gateway_authority is required" in str(exc):
            raise SessionManifestError(
                f"{format_pydantic_error(context, exc)}. Start a fresh runtime session; "
                "legacy backend-specific authority synthesis is not supported before 1.0."
            ) from exc
        raise SessionManifestError(format_pydantic_error(context, exc)) from exc


def _require_supported_session_origin(payload: object) -> None:
    """Fence saved adoption markers before model validation can obscure retirement."""

    if not isinstance(payload, dict):
        return
    authority = payload.get("agent_launch_authority")
    launch_plan = payload.get("launch_plan")
    metadata = launch_plan.get("metadata") if isinstance(launch_plan, dict) else None
    if not (
        isinstance(authority, dict) and authority.get("session_origin") == "joined_tmux"
    ) and not (isinstance(metadata, dict) and metadata.get("session_origin") == "joined_tmux"):
        return

    home_selector = launch_plan.get("home_selector") if isinstance(launch_plan, dict) else None
    mailboxes = launch_plan.get("mailboxes") if isinstance(launch_plan, dict) else None
    credential_refs: list[str] = []
    if isinstance(mailboxes, dict):
        for channel in ("offline", "online"):
            slot = mailboxes.get(channel)
            binding = slot.get("binding") if isinstance(slot, dict) else None
            credential_ref = (
                _optional_non_empty_str(binding.get("credential_ref"))
                if isinstance(binding, dict)
                else None
            )
            if credential_ref is not None:
                credential_refs.append(credential_ref)
    raise RetiredJoinedSessionError(
        agent_id=_optional_non_empty_str(payload.get("agent_id")),
        agent_name=_optional_non_empty_str(payload.get("agent_name")),
        brain_manifest_path=_optional_non_empty_str(payload.get("brain_manifest_path")),
        home_path=_optional_non_empty_str(home_selector.get("home_path"))
        if isinstance(home_selector, dict)
        else None,
        mailbox_credential_refs=tuple(credential_refs),
    )


def _project_manifest_tmux_binding(
    payload: dict[str, Any],
    binding: SessionManifestTmuxSectionV1,
    *,
    verify_service_projection: bool,
) -> dict[str, Any]:
    """Derive serialized terminal coordinates from the validated managed binding."""

    projected = {**payload, "tmux_session_name": binding.session_name}
    backend_state = payload.get("backend_state")
    if isinstance(backend_state, dict) and not (
        verify_service_projection and payload.get("backend") == "codex_app_server"
    ):
        coordinates = {
            "tmux_session_name": binding.session_name,
            "tmux_window_name": binding.primary_window_name,
            "tmux_window_id": binding.primary_window_id,
            "tmux_pane_id": binding.primary_pane_id,
            "tmux_socket_path": binding.socket_path,
        }
        projected["backend_state"] = {
            **backend_state,
            **{key: value for key, value in coordinates.items() if key in backend_state},
        }
    authority = payload.get("agent_launch_authority")
    if isinstance(authority, dict):
        projected["agent_launch_authority"] = {
            **authority,
            "tmux_session_name": binding.session_name,
            "primary_window_index": binding.primary_window_index,
            "primary_window_id": binding.primary_window_id,
            "primary_pane_id": binding.primary_pane_id,
        }
    interactive = payload.get("interactive")
    if isinstance(interactive, dict):
        projected["interactive"] = {**interactive, "tmux_window_name": binding.primary_window_name}
    native_surface = payload.get("native_surface")
    if isinstance(native_surface, dict) and native_surface.get("kind") == "terminal":
        projected["native_surface"] = {
            **native_surface,
            "tmux_session_name": binding.session_name,
            "pane_id": binding.primary_pane_id,
        }
    cao = payload.get("cao")
    if isinstance(cao, dict) and isinstance(backend_state, dict):
        projected["cao"] = {
            **cao,
            "session_name": binding.session_name,
            "tmux_window_name": binding.primary_window_name,
        }
        projected["backend_state"].update(
            session_name=binding.session_name, tmux_window_name=binding.primary_window_name
        )
    launch_plan = payload.get("launch_plan")
    if isinstance(launch_plan, dict) and isinstance(launch_plan.get("metadata"), dict):
        metadata = dict(launch_plan["metadata"])
        if "tmux_socket_path" in metadata:
            metadata["tmux_socket_path"] = binding.socket_path
        if "tmux_window_name" in metadata:
            metadata["tmux_window_name"] = binding.primary_window_name
        projected["launch_plan"] = {**launch_plan, "metadata": metadata}
    gateway = payload.get("gateway_authority")
    if isinstance(gateway, dict):
        projected["gateway_authority"] = {
            **gateway,
            **{
                key: {**gateway[key], "tmux_window_name": binding.primary_window_name}
                for key in ("attach", "control")
                if isinstance(gateway.get(key), dict)
            },
        }
    return projected


def _resolve_manifest_identity(
    request: SessionManifestRequest,
) -> tuple[str | None, str | None, str | None]:
    """Resolve manifest identity metadata from explicit values and backend state."""

    agent_name = request.agent_name
    tmux_session_name = (
        request.tmux_binding.session_name
        if request.tmux_binding is not None
        else request.tmux_session_name
    )

    if request.launch_plan.backend in {
        "codex_headless",
        "codex_app_server",
        "codex_app_server_tui",
        "claude_headless",
        "kimi_headless",
        "dsh_headless",
        "dsh_acp",
        "kimi_acp",
        "dsh_web",
        "hermes_tui",
        "hermes_service",
        "hermes_headless",
        "kimi_web",
    }:
        if tmux_session_name is None:
            tmux_session_name = _optional_non_empty_str(
                request.backend_state.get("tmux_session_name")
            )
    elif request.launch_plan.backend == "cao_rest":
        backend_session_name = _optional_non_empty_str(request.backend_state.get("session_name"))
        if tmux_session_name is None:
            tmux_session_name = backend_session_name
    elif request.launch_plan.backend == "houmao_server_rest":
        backend_session_name = _optional_non_empty_str(request.backend_state.get("session_name"))
        if tmux_session_name is None:
            tmux_session_name = backend_session_name

    if tmux_session_name is None:
        tmux_session_name = agent_name

    agent_id = request.agent_id
    if agent_id is None and agent_name is not None:
        raise SessionManifestError("Agent manifest is missing required resolved agent_id.")

    return agent_name, agent_id, tmux_session_name


def _resolve_manifest_session_id(
    *,
    request: SessionManifestRequest,
    agent_name: str | None,
    agent_id: str | None,
    tmux_session_name: str | None,
) -> str | None:
    """Resolve the persisted session identifier for one manifest request."""

    return (
        request.session_id
        or _optional_non_empty_str(request.backend_state.get("session_id"))
        or _optional_non_empty_str(request.backend_state.get("session_name"))
        or tmux_session_name
        or agent_id
        or agent_name
    )


def _build_manifest_runtime_section(
    *,
    request: SessionManifestRequest,
    session_id: str | None,
) -> dict[str, Any]:
    """Build the normalized v4 runtime section."""

    agent_pid = request.agent_pid
    if agent_pid is None:
        raw_agent_pid = request.backend_state.get("pid")
        agent_pid = raw_agent_pid if isinstance(raw_agent_pid, int) and raw_agent_pid > 0 else None
    return {
        "session_id": session_id,
        "launch_environment_file": request.launch_plan.runtime_launch_environment_file,
        "execution_binding": (
            request.launch_plan.execution_binding.model_dump(mode="json")
            if request.launch_plan.execution_binding is not None
            else None
        ),
        "memory_root": (
            str(request.memory_root.resolve()) if request.memory_root is not None else None
        ),
        "memo_file": str(request.memo_file.resolve()) if request.memo_file is not None else None,
        "pages_dir": (str(request.pages_dir.resolve()) if request.pages_dir is not None else None),
        "agent_def_dir": (
            str(request.agent_def_dir) if request.agent_def_dir is not None else None
        ),
        "agent_pid": agent_pid,
        "registry_generation_id": request.registry_generation_id,
        "registry_launch_authority": request.registry_launch_authority,
        "has_started": request.has_started,
    }


def _build_manifest_tmux_section(
    *,
    request: SessionManifestRequest,
    tmux_session_name: str | None,
) -> dict[str, Any] | None:
    """Build the normalized v4 tmux section for tmux-backed sessions."""

    if request.tmux_binding is not None:
        return request.tmux_binding.model_dump(mode="json")
    if tmux_session_name is None:
        return None
    selected_socket = request.backend_state.get(
        "tmux_socket_path"
    ) or request.launch_plan.metadata.get("tmux_socket_path")
    socket_path = (
        validate_tmux_socket_path(str(selected_socket))
        if selected_socket is not None
        else capture_tmux_socket_path()
    )
    return {
        "session_name": tmux_session_name,
        "socket_path": socket_path,
        "server_allow_start": current_tmux_allow_start(),
        "server_pid": None,
        "server_birth_token": None,
        "primary_window_index": "0",
        "primary_window_role": "supervisor_logs"
        if request.launch_plan.mode in {"service", "web"}
        else "managed_agent_surface",
        "primary_window_name": request.backend_state.get("tmux_window_name"),
        "primary_window_id": _optional_non_empty_str(request.backend_state.get("tmux_window_id")),
        "primary_pane_id": _optional_non_empty_str(request.backend_state.get("tmux_pane_id")),
    }


def _build_manifest_interactive_section(
    *,
    request: SessionManifestRequest,
) -> dict[str, Any] | None:
    """Build the normalized v4 interactive/control section."""

    if request.launch_plan.backend not in {
        "local_interactive",
        "codex_headless",
        "codex_app_server",
        "codex_app_server_tui",
        "claude_headless",
        "kimi_headless",
        "dsh_headless",
        "dsh_acp",
        "kimi_acp",
        "dsh_web",
        "hermes_tui",
        "hermes_service",
        "hermes_headless",
        "kimi_web",
        "cao_rest",
        "houmao_server_rest",
    }:
        return None
    return {
        "turn_index": int(request.backend_state.get("turn_index", 0)),
        "working_directory": str(
            request.backend_state.get("working_directory", request.launch_plan.working_directory)
        ),
        "role_bootstrap_applied": (
            bool(request.backend_state.get("role_bootstrap_applied", False))
            if request.launch_plan.backend
            in {
                "local_interactive",
                "codex_headless",
                "claude_headless",
                "kimi_headless",
                "dsh_headless",
                "dsh_acp",
                "hermes_tui",
                "hermes_service",
                "hermes_headless",
                "kimi_acp",
            }
            else None
        ),
        "terminal_id": _optional_non_empty_str(request.backend_state.get("terminal_id")),
        "parsing_mode": _optional_non_empty_str(request.backend_state.get("parsing_mode")),
        "tmux_window_name": _optional_non_empty_str(request.backend_state.get("tmux_window_name")),
    }


def _build_manifest_agent_launch_authority(
    *,
    request: SessionManifestRequest,
    session_id: str | None,
    tmux_session_name: str | None,
) -> dict[str, Any] | None:
    """Build the normalized v4 relaunch posture section."""

    if request.agent_launch_authority is not None:
        authority = request.agent_launch_authority
        if isinstance(authority, SessionManifestAgentLaunchAuthorityV1):
            return authority.model_dump(mode="json")
        validated = SessionManifestAgentLaunchAuthorityV1.model_validate(authority)
        return validated.model_dump(mode="json")
    if tmux_session_name is None:
        return None
    return {
        "backend": request.launch_plan.backend,
        "tool": request.launch_plan.tool,
        "tmux_session_name": tmux_session_name,
        "primary_window_index": "0",
        "primary_window_id": _optional_non_empty_str(request.backend_state.get("tmux_window_id")),
        "primary_pane_id": _optional_non_empty_str(request.backend_state.get("tmux_pane_id")),
        "working_directory": str(request.launch_plan.working_directory),
        "session_id": session_id,
        "profile_name": _optional_non_empty_str(request.backend_state.get("profile_name")),
        "profile_path": _optional_non_empty_str(request.backend_state.get("profile_path")),
        "posture_kind": "runtime_launch_plan",
    }


def _build_manifest_gateway_authority(
    *,
    request: SessionManifestRequest,
) -> dict[str, Any] | None:
    """Build the normalized v4 gateway attach/control authority section."""

    if request.launch_plan.backend not in {
        "local_interactive",
        "codex_headless",
        "codex_app_server",
        "codex_app_server_tui",
        "claude_headless",
        "kimi_headless",
        "dsh_headless",
        "dsh_acp",
        "kimi_acp",
        "dsh_web",
        "hermes_tui",
        "hermes_service",
        "hermes_headless",
        "kimi_web",
        "cao_rest",
        "houmao_server_rest",
    }:
        return None

    api_base_url = _optional_non_empty_str(request.backend_state.get("api_base_url"))
    terminal_id = _optional_non_empty_str(request.backend_state.get("terminal_id"))
    profile_name = _optional_non_empty_str(request.backend_state.get("profile_name"))
    profile_path = _optional_non_empty_str(request.backend_state.get("profile_path"))
    parsing_mode = _optional_non_empty_str(request.backend_state.get("parsing_mode"))
    tmux_window_name = _optional_non_empty_str(request.backend_state.get("tmux_window_name"))
    attach = {
        "api_base_url": api_base_url,
        "managed_agent_ref": (
            _optional_non_empty_str(request.backend_state.get("session_name"))
            if request.launch_plan.backend == "houmao_server_rest"
            else _optional_non_empty_str(request.backend_state.get("managed_agent_ref"))
        ),
        "terminal_id": terminal_id,
        "profile_name": profile_name,
        "profile_path": profile_path,
        "parsing_mode": parsing_mode,
        "tmux_window_name": tmux_window_name,
    }
    return {
        "attach": dict(attach),
        "control": dict(attach),
    }


def _schema_version_from_payload(payload: object) -> int | None:
    """Read the manifest schema version when the payload is a mapping."""

    if not isinstance(payload, dict):
        return None
    schema_version = payload.get("schema_version")
    return schema_version if isinstance(schema_version, int) else None


def _optional_non_empty_str(value: object) -> str | None:
    """Normalize one optional string value to a stripped non-empty string."""

    if not isinstance(value, str):
        return None
    stripped = value.strip()
    return stripped or None
