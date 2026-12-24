"""Filesystem storage helpers for the shared managed-agent registry."""

from __future__ import annotations

from contextlib import ExitStack, contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from errno import EEXIST, ENOTEMPTY
import fcntl
import hashlib
import json
import os
from pathlib import Path
import stat
import threading
import uuid
from typing import Callable, Iterator, Literal, Mapping

from pydantic import ValidationError

from houmao.owned_mutation import remove_tree_or_path
from houmao.owned_paths import resolve_registry_root
from houmao.execution.context import require_owner_tmux_socket
from houmao.execution.tmux import TmuxCommandError, tmux_server_scope
from houmao.execution.locators import ExecutorLocatorError, load_executor_locator

from houmao.agents.realm_controller.agent_identity import (
    normalize_agent_identity_name,
    normalize_managed_agent_id,
    normalize_managed_agent_name,
    normalize_user_managed_agent_name,
)
from houmao.agents.realm_controller.backends.tmux_runtime import tmux_session_exists
from houmao.agents.realm_controller.errors import (
    RetiredJoinedSessionError,
    SchemaValidationError,
    SessionManifestError,
)
from houmao.agents.realm_controller.registry_models import (
    ExternalManagedAgentRegistryRecordV1,
    LiveAgentRegistryRecordV2,
    ManagedAgentRegistryRecordV3,
    canonicalize_registry_agent_name,
    format_registry_validation_error,
    parse_managed_agent_registry_record,
)
from houmao.agents.realm_controller.schema_validation import validate_payload
from houmao.agents.realm_controller.startup_rollback import current_runtime_startup

DEFAULT_REGISTRY_LEASE_TTL = timedelta(hours=24)
TMUX_BACKED_REGISTRY_SENTINEL_LEASE_TTL = timedelta(days=36500)
DEFAULT_REGISTRY_CLEANUP_GRACE_PERIOD = timedelta(minutes=5)
MANAGED_AGENT_REGISTRY_SCHEMA = "managed_agent_registry_record.v5.schema.json"
LIVE_AGENT_REGISTRY_SCHEMA = MANAGED_AGENT_REGISTRY_SCHEMA
EXTERNAL_MANAGED_AGENT_REGISTRY_SCHEMA = "external_managed_agent_registry_record.v1.schema.json"


def _record_tmux_session_exists(record: ManagedAgentRegistryRecordV3) -> bool | None:
    """Return checked presence, with None when the owner's server is unavailable."""

    session_name = record.terminal.current_session_name
    if session_name is None:
        return False
    try:
        socket_path = require_owner_tmux_socket(
            record.execution_binding, record.terminal.socket_path
        )
        with tmux_server_scope(socket_path):
            return tmux_session_exists(session_name=session_name)
    except (TmuxCommandError, OSError, ValueError):
        return None


def _record_retirement_for_cleanup(
    record: ManagedAgentRegistryRecordV3,
) -> RetiredJoinedSessionError | None:
    """Recognize retired records before lease or liveness cleanup."""

    from houmao.agents.realm_controller.manifest import load_session_manifest

    manifest_paths = {Path(record.runtime.manifest_path)}
    if record.runtime.session_root is not None:
        manifest_paths.add(Path(record.runtime.session_root) / "manifest.json")
    for manifest_path in manifest_paths:
        if not manifest_path.is_absolute():
            continue
        try:
            load_session_manifest(manifest_path)
        except RetiredJoinedSessionError as exc:
            return exc
        except SessionManifestError:
            continue
    return None


@dataclass(frozen=True)
class GlobalRegistryPaths:
    """Resolved filesystem layout for the shared managed-agent registry."""

    root: Path
    live_agents_dir: Path
    external_agents_dir: Path | None = None

    def __post_init__(self) -> None:
        """Fill newer registry subdirectories for older test fixtures."""

        if self.external_agents_dir is None:
            object.__setattr__(self, "external_agents_dir", self.root / "external_agents")


@dataclass(frozen=True)
class RegistryCleanupResult:
    """Summary of one stale-registry cleanup pass."""

    registry_root: Path
    removed_agent_ids: tuple[str, ...]
    preserved_agent_ids: tuple[str, ...]
    failed_agent_ids: tuple[str, ...]
    planned_agent_ids: tuple[str, ...] = ()
    actions: tuple["RegistryCleanupAction", ...] = ()


@dataclass(frozen=True)
class RegistryCleanupAction:
    """One registry cleanup decision."""

    agent_id: str
    path: Path
    outcome: Literal["planned", "removed", "preserved", "failed"]
    reason: str


def resolve_global_registry_root(*, env: Mapping[str, str] | None = None) -> Path:
    """Resolve the effective shared-registry root."""

    try:
        return resolve_registry_root(env=env)
    except ValueError as exc:
        raise SessionManifestError(str(exc)) from exc


def global_registry_paths(*, env: Mapping[str, str] | None = None) -> GlobalRegistryPaths:
    """Return the resolved shared-registry directory layout."""

    root = resolve_global_registry_root(env=env)
    return GlobalRegistryPaths(
        root=root,
        live_agents_dir=root / "live_agents",
        external_agents_dir=root / "external_agents",
    )


def new_registry_generation_id() -> str:
    """Return a new stable generation id for one registry record publication."""

    return str(uuid.uuid4())


def new_external_agent_id() -> str:
    """Return a new local id for one external communication-only record."""

    return f"external-{uuid.uuid4().hex}"


def record_path_for_agent_id(
    agent_id: str,
    *,
    env: Mapping[str, str] | None = None,
) -> Path:
    """Return the shared-registry ``record.json`` path for one agent id."""

    normalized_agent_id = _normalize_agent_id_component(agent_id)
    paths = global_registry_paths(env=env)
    return paths.live_agents_dir / normalized_agent_id / "record.json"


def external_record_path_for_agent_id(
    external_agent_id: str,
    *,
    env: Mapping[str, str] | None = None,
) -> Path:
    """Return the external-registry ``record.json`` path for one external id."""

    normalized_agent_id = _normalize_agent_id_component(external_agent_id)
    paths = global_registry_paths(env=env)
    assert paths.external_agents_dir is not None
    return paths.external_agents_dir / normalized_agent_id / "record.json"


def load_managed_agent_record_by_agent_id(
    agent_id: str,
    *,
    env: Mapping[str, str] | None = None,
) -> ManagedAgentRegistryRecordV3 | None:
    """Load one strict registry record regardless of lifecycle state or freshness."""

    path = record_path_for_agent_id(agent_id, env=env)
    if path.parent.is_symlink() or path.is_symlink():
        return None
    if not path.is_file():
        return None
    return _read_managed_agent_record(path)


def load_external_managed_agent_record_by_agent_id(
    external_agent_id: str,
    *,
    env: Mapping[str, str] | None = None,
) -> ExternalManagedAgentRegistryRecordV1 | None:
    """Load one external communication-only record by local external id."""

    path = external_record_path_for_agent_id(external_agent_id, env=env)
    if path.parent.parent.is_symlink() or path.parent.is_symlink() or path.is_symlink():
        return None
    if not path.is_file():
        return None
    return _read_external_managed_agent_record(path)


def list_external_managed_agent_records(
    *,
    env: Mapping[str, str] | None = None,
) -> tuple[ExternalManagedAgentRegistryRecordV1, ...]:
    """Return every valid external communication-only registry record."""

    paths = global_registry_paths(env=env)
    assert paths.external_agents_dir is not None
    if paths.external_agents_dir.is_symlink() or not paths.external_agents_dir.exists():
        return ()

    records: list[ExternalManagedAgentRegistryRecordV1] = []
    for candidate in sorted(paths.external_agents_dir.iterdir()):
        if candidate.is_symlink() or not candidate.is_dir():
            continue
        record_path = candidate / "record.json"
        if record_path.is_symlink() or not record_path.is_file():
            continue
        try:
            records.append(_read_external_managed_agent_record(record_path))
        except SessionManifestError:
            continue
    return tuple(records)


def resolve_external_managed_agent_records_by_name(
    local_name: str,
    *,
    env: Mapping[str, str] | None = None,
) -> tuple[ExternalManagedAgentRegistryRecordV1, ...]:
    """Resolve external communication-only records by local user-facing name."""

    try:
        normalized_name = canonicalize_external_registry_agent_name(local_name)
    except SessionManifestError:
        return ()
    return tuple(
        record
        for record in list_external_managed_agent_records(env=env)
        if record.local_name == normalized_name
    )


def resolve_external_managed_agent_record(
    agent_identity: str,
    *,
    env: Mapping[str, str] | None = None,
) -> ExternalManagedAgentRegistryRecordV1 | None:
    """Resolve one external record by local id or unique local name."""

    direct_record = load_external_managed_agent_record_by_agent_id(agent_identity, env=env)
    if direct_record is not None:
        return direct_record
    matches = resolve_external_managed_agent_records_by_name(agent_identity, env=env)
    if len(matches) == 1:
        return matches[0]
    return None


def resolve_active_managed_agent_record_by_agent_id(
    agent_id: str,
    *,
    env: Mapping[str, str] | None = None,
    now: datetime | None = None,
) -> ManagedAgentRegistryRecordV3 | None:
    """Resolve one active fresh registry record by authoritative ``agent_id``."""

    try:
        record = load_managed_agent_record_by_agent_id(agent_id, env=env)
    except SessionManifestError:
        return None
    if record is None:
        return None
    if not is_managed_agent_record_active(record, now=now):
        return None
    return record


def resolve_relaunchable_managed_agent_record_by_agent_id(
    agent_id: str,
    *,
    env: Mapping[str, str] | None = None,
    now: datetime | None = None,
) -> ManagedAgentRegistryRecordV3 | None:
    """Resolve one relaunchable registry record by authoritative ``agent_id``."""

    try:
        record = load_managed_agent_record_by_agent_id(agent_id, env=env)
    except SessionManifestError:
        return None
    if record is None:
        return None
    if not is_managed_agent_record_relaunchable(record, now=now):
        return None
    return record


def resolve_cleanup_managed_agent_record_by_agent_id(
    agent_id: str,
    *,
    env: Mapping[str, str] | None = None,
) -> ManagedAgentRegistryRecordV3 | None:
    """Resolve one cleanup-capable registry record by authoritative ``agent_id``."""

    try:
        record = load_managed_agent_record_by_agent_id(agent_id, env=env)
    except SessionManifestError:
        return None
    if record is None:
        return None
    if not is_managed_agent_record_cleanup_candidate(record):
        return None
    return record


def resolve_managed_agent_records_by_name(
    agent_name: str,
    *,
    env: Mapping[str, str] | None = None,
) -> tuple[ManagedAgentRegistryRecordV3, ...]:
    """Resolve every registry record that matches one canonical agent name."""

    return _resolve_records_by_name(
        agent_name=agent_name,
        env=env,
        include=lambda record: True,
    )


def resolve_known_managed_agent_records(
    agent_identity: str,
    *,
    env: Mapping[str, str] | None = None,
) -> tuple[ManagedAgentRegistryRecordV3, ...]:
    """Resolve known managed-agent records by authoritative id or friendly name.

    This helper deliberately ignores live-gateway presence and lease freshness.
    It is for stable agent-address resolution; callers that need a current live
    target must overlay live-discovery or active-record checks separately.
    """

    try:
        direct_record = load_managed_agent_record_by_agent_id(agent_identity, env=env)
    except SessionManifestError:
        direct_record = None
    if direct_record is not None:
        return (direct_record,)

    candidate_names: set[str] = set()
    try:
        candidate_names.add(normalize_managed_agent_name(agent_identity))
    except SessionManifestError:
        pass
    try:
        normalized_identity = normalize_agent_identity_name(agent_identity)
        candidate_names.add(normalized_identity.canonical_name)
        candidate_names.add(normalized_identity.name_portion)
    except SessionManifestError:
        pass

    matches: dict[str, ManagedAgentRegistryRecordV3] = {}
    for candidate_name in sorted(candidate_names):
        try:
            records = resolve_managed_agent_records_by_name(candidate_name, env=env)
        except SessionManifestError:
            continue
        for record in records:
            matches[record.agent_id] = record
    return tuple(matches[agent_id] for agent_id in sorted(matches))


def resolve_active_managed_agent_records_by_name(
    agent_name: str,
    *,
    env: Mapping[str, str] | None = None,
    now: datetime | None = None,
) -> tuple[ManagedAgentRegistryRecordV3, ...]:
    """Resolve every active fresh record that matches one canonical agent name."""

    current_time = _coerce_now(now)
    return _resolve_records_by_name(
        agent_name=agent_name,
        env=env,
        include=lambda record: is_managed_agent_record_active(record, now=current_time),
    )


def resolve_relaunchable_managed_agent_records_by_name(
    agent_name: str,
    *,
    env: Mapping[str, str] | None = None,
    now: datetime | None = None,
) -> tuple[ManagedAgentRegistryRecordV3, ...]:
    """Resolve every relaunchable record that matches one canonical agent name."""

    current_time = _coerce_now(now)
    return _resolve_records_by_name(
        agent_name=agent_name,
        env=env,
        include=lambda record: is_managed_agent_record_relaunchable(record, now=current_time),
    )


def resolve_cleanup_managed_agent_records_by_name(
    agent_name: str,
    *,
    env: Mapping[str, str] | None = None,
) -> tuple[ManagedAgentRegistryRecordV3, ...]:
    """Resolve every cleanup-capable record that matches one canonical agent name."""

    return _resolve_records_by_name(
        agent_name=agent_name,
        env=env,
        include=is_managed_agent_record_cleanup_candidate,
    )


def resolve_active_managed_agent_records_by_terminal_session_name(
    session_name: str,
    *,
    env: Mapping[str, str] | None = None,
    now: datetime | None = None,
) -> tuple[ManagedAgentRegistryRecordV3, ...]:
    """Resolve every active fresh record that matches one exact live tmux session name."""

    candidate_session_name = session_name.strip()
    if not candidate_session_name:
        return ()

    current_time = _coerce_now(now)
    paths = global_registry_paths(env=env)
    if not paths.live_agents_dir.exists():
        return ()

    matches: list[ManagedAgentRegistryRecordV3] = []
    for candidate in sorted(paths.live_agents_dir.iterdir()):
        if not candidate.is_dir():
            continue
        record_path = candidate / "record.json"
        if not record_path.is_file():
            continue
        try:
            record = _read_managed_agent_record(record_path)
        except SessionManifestError:
            continue
        if record.terminal.current_session_name != candidate_session_name:
            continue
        if not is_managed_agent_record_active(record, now=current_time):
            continue
        matches.append(record)
    return tuple(matches)


def resolve_active_managed_agent_record(
    agent_identity: str,
    *,
    env: Mapping[str, str] | None = None,
    now: datetime | None = None,
) -> ManagedAgentRegistryRecordV3 | None:
    """Resolve one active fresh record by agent id or by unique canonical agent name."""

    direct_record = resolve_active_managed_agent_record_by_agent_id(
        agent_identity,
        env=env,
        now=now,
    )
    if direct_record is not None:
        return direct_record

    matches = resolve_active_managed_agent_records_by_name(
        agent_identity,
        env=env,
        now=now,
    )
    if len(matches) == 1:
        return matches[0]
    return None


def publish_managed_agent_record(
    record: ManagedAgentRegistryRecordV3 | LiveAgentRegistryRecordV2,
    *,
    env: Mapping[str, str] | None = None,
    now: datetime | None = None,
    expected_generation_id: str | None = None,
) -> ManagedAgentRegistryRecordV3:
    """Publish or refresh one shared managed-agent record atomically."""

    with _managed_agent_record_lock(record.agent_id, env=env):
        return _publish_managed_agent_record_locked(
            record, env=env, now=now, expected_generation_id=expected_generation_id
        )


def _publish_managed_agent_record_locked(
    record: ManagedAgentRegistryRecordV3 | LiveAgentRegistryRecordV2,
    *,
    env: Mapping[str, str] | None,
    now: datetime | None,
    expected_generation_id: str | None,
) -> ManagedAgentRegistryRecordV3:
    """Validate and replace one record while its logical owner lock is held."""

    _require_no_pending_removal(record.agent_id, env=env)
    current_time = _coerce_now(now)
    try:
        publish_record = _coerce_publish_record(record)
    except ValidationError as exc:
        agent_id = getattr(record, "agent_id", "<unknown>")
        raise SessionManifestError(
            format_registry_validation_error(
                f"Shared registry record schema validation failed before publish for `{agent_id}`",
                exc,
            )
        ) from exc
    try:
        execution_locator = load_executor_locator(publish_record.agent_id, env=env)
    except ExecutorLocatorError:
        raise SessionManifestError(
            "Known execution locator is invalid; local publication cannot replace its authority"
        ) from None
    if (
        execution_locator is not None
        and execution_locator.binding != publish_record.execution_binding
    ):
        raise SessionManifestError(
            "Authoritative agent ID already belongs to a different executor owner"
        )
    if publish_record.lifecycle.state == "active" and not is_managed_agent_record_fresh(
        publish_record,
        now=current_time,
    ):
        raise SessionManifestError("Refusing to publish an active record with an expired lease.")

    existing = load_managed_agent_record_by_agent_id(publish_record.agent_id, env=env)
    if expected_generation_id is not None:
        _require_runtime_generation_handoff(existing, publish_record, expected_generation_id)
    else:
        _raise_if_conflicting_active_generation(
            existing=existing,
            desired=publish_record,
            now=current_time,
        )
    _require_current_runtime_manifest_generation(publish_record)

    payload = publish_record.model_dump(mode="json")
    try:
        ManagedAgentRegistryRecordV3.model_validate(payload)
    except ValidationError as exc:
        raise SessionManifestError(
            format_registry_validation_error(
                "Shared registry record schema validation failed before publish for "
                f"`{publish_record.agent_id}`",
                exc,
            )
        ) from exc
    try:
        validate_payload(payload, MANAGED_AGENT_REGISTRY_SCHEMA)
    except SchemaValidationError as exc:
        raise SessionManifestError(
            "Shared registry record schema validation failed before publish for "
            f"`{publish_record.agent_id}`: {exc}"
        ) from exc

    path = record_path_for_agent_id(publish_record.agent_id, env=env)
    live_agents_dir = global_registry_paths(env=env).live_agents_dir
    startup = current_runtime_startup()
    owns_startup_publication = startup is not None and startup.owns_registry_publication(
        registry_root=live_agents_dir.parent,
        manifest_path=publish_record.runtime.manifest_path,
        generation_id=publish_record.generation_id,
    )
    if owns_startup_publication and (
        live_agents_dir.is_symlink() or path.parent.is_symlink() or path.is_symlink()
    ):
        raise SessionManifestError("Shared-registry startup publication path is unsafe")
    if live_agents_dir.is_symlink():
        remove_tree_or_path(live_agents_dir, allowed_roots=(global_registry_paths(env=env).root,))
    if path.parent.is_symlink():
        remove_tree_or_path(path.parent, allowed_roots=(live_agents_dir,))
    live_agents_dir.mkdir(parents=True, exist_ok=True)
    new_directory = owns_startup_publication and not path.parent.exists()
    path.parent.mkdir(parents=True, exist_ok=True)
    if startup is not None and owns_startup_publication:
        previous = json.loads(path.read_text(encoding="utf-8")) if existing is not None else None
        if new_directory:
            directory = path.parent.lstat()
            directory_identity = (directory.st_dev, directory.st_ino)
        else:
            directory_identity = None
        startup.add(
            "shared registry publication",
            lambda: _rollback_startup_registry_publication(
                publish_record, previous, directory_identity=directory_identity, env=env
            ),
        )
    _write_json_atomically(path, payload)

    observed = load_managed_agent_record_by_agent_id(publish_record.agent_id, env=env)
    if observed is None:
        raise SessionManifestError(
            f"Registry publish verification failed for agent_id `{publish_record.agent_id}`."
        )
    _raise_if_conflicting_active_generation(
        existing=observed,
        desired=publish_record,
        now=current_time,
        post_publish_check=True,
    )
    return observed


def _rollback_startup_registry_publication(
    published: ManagedAgentRegistryRecordV3,
    previous: dict[str, object] | None,
    *,
    directory_identity: tuple[int, int] | None,
    env: Mapping[str, str] | None,
) -> None:
    """Withdraw the failed birth only while it still owns the published record."""

    with _managed_agent_record_lock(published.agent_id, env=env):
        current = load_managed_agent_record_by_agent_id(published.agent_id, env=env)
        path = record_path_for_agent_id(published.agent_id, env=env)
        if current is not None:
            if (
                current.generation_id != published.generation_id
                or current.runtime != published.runtime
                or current.execution_binding != published.execution_binding
            ):
                return
            _require_current_runtime_manifest_generation(current)
            if previous is None:
                path.unlink()
            else:
                _write_json_atomically(path, previous)
        if directory_identity is not None and path.parent.exists():
            directory = path.parent.lstat()
            if (directory.st_dev, directory.st_ino) == directory_identity:
                try:
                    path.parent.rmdir()
                except OSError as exc:
                    if exc.errno not in {EEXIST, ENOTEMPTY}:
                        raise


def publish_external_managed_agent_record(
    record: ExternalManagedAgentRegistryRecordV1,
    *,
    env: Mapping[str, str] | None = None,
) -> ExternalManagedAgentRegistryRecordV1:
    """Publish or refresh one external communication-only record atomically."""

    try:
        publish_record = ExternalManagedAgentRegistryRecordV1.model_validate(
            record.model_dump(mode="json")
        )
    except ValidationError as exc:
        agent_id = getattr(record, "external_agent_id", "<unknown>")
        raise SessionManifestError(
            format_registry_validation_error(
                "External managed-agent registry record schema validation failed before "
                f"publish for `{agent_id}`",
                exc,
            )
        ) from exc

    payload = publish_record.model_dump(mode="json")
    try:
        validate_payload(payload, EXTERNAL_MANAGED_AGENT_REGISTRY_SCHEMA)
    except SchemaValidationError as exc:
        raise SessionManifestError(
            "External managed-agent registry record schema validation failed before publish for "
            f"`{publish_record.external_agent_id}`: {exc}"
        ) from exc

    _raise_if_external_name_conflicts_with_different_record(publish_record, env=env)

    path = external_record_path_for_agent_id(publish_record.external_agent_id, env=env)
    paths = global_registry_paths(env=env)
    assert paths.external_agents_dir is not None
    if paths.external_agents_dir.is_symlink():
        remove_tree_or_path(paths.external_agents_dir, allowed_roots=(paths.root,))
    if path.parent.is_symlink():
        remove_tree_or_path(path.parent, allowed_roots=(paths.external_agents_dir,))
    paths.external_agents_dir.mkdir(parents=True, exist_ok=True)
    path.parent.mkdir(parents=True, exist_ok=True)
    _write_json_atomically(path, payload)

    observed = load_external_managed_agent_record_by_agent_id(
        publish_record.external_agent_id,
        env=env,
    )
    if observed is None:
        raise SessionManifestError(
            "External registry publish verification failed for "
            f"external_agent_id `{publish_record.external_agent_id}`."
        )
    return observed


def remove_external_managed_agent_record(
    external_agent_id: str,
    *,
    generation_id: str | None = None,
    env: Mapping[str, str] | None = None,
) -> bool:
    """Remove one external communication-only registry record."""

    path = external_record_path_for_agent_id(external_agent_id, env=env)
    record_dir = path.parent

    if path.is_file():
        try:
            record = _read_external_managed_agent_record(path)
        except SessionManifestError:
            record = None
        if (
            generation_id is not None
            and record is not None
            and record.generation_id != generation_id
        ):
            return False

    if not record_dir.exists():
        return False

    paths = global_registry_paths(env=env)
    assert paths.external_agents_dir is not None
    remove_tree_or_path(record_dir, allowed_roots=(paths.external_agents_dir,))
    return True


def remove_managed_agent_record(
    agent_id: str,
    *,
    generation_id: str | None = None,
    env: Mapping[str, str] | None = None,
) -> bool:
    """Remove one registry directory when it still belongs to the caller."""

    with _managed_agent_record_lock(agent_id, env=env):
        return _remove_managed_agent_record_locked(agent_id, generation_id=generation_id, env=env)


def _remove_managed_agent_record_locked(
    agent_id: str,
    *,
    generation_id: str | None,
    env: Mapping[str, str] | None,
) -> bool:
    """Remove the captured owner while publication cannot replace its record."""

    _require_no_pending_removal(agent_id, env=env)
    path = record_path_for_agent_id(agent_id, env=env)
    record_dir = path.parent

    if path.is_file():
        try:
            record = _read_managed_agent_record(path)
        except SessionManifestError:
            record = None
        if (
            generation_id is not None
            and record is not None
            and record.generation_id != generation_id
        ):
            return False
        if record is not None and (record.mode == "web" or record.execution_binding is not None):
            try:
                _require_current_runtime_manifest_generation(record)
            except SessionManifestError:
                return False

    if not record_dir.exists():
        return False

    remove_tree_or_path(record_dir, allowed_roots=(global_registry_paths(env=env).live_agents_dir,))
    return True


def cleanup_stale_managed_agent_records(
    *,
    env: Mapping[str, str] | None = None,
    now: datetime | None = None,
    grace_period: timedelta = DEFAULT_REGISTRY_CLEANUP_GRACE_PERIOD,
    dry_run: bool = False,
    probe_local_tmux: bool = True,
) -> RegistryCleanupResult:
    """Remove malformed or stale active ``live_agents/`` directories beyond the grace period."""

    current_time = _coerce_now(now)
    paths = global_registry_paths(env=env)
    if paths.live_agents_dir.is_symlink():
        action = RegistryCleanupAction(
            agent_id="live_agents",
            path=paths.live_agents_dir,
            outcome="planned" if dry_run else "removed",
            reason="shared-registry live_agents root is a symlink",
        )
        if dry_run:
            return RegistryCleanupResult(
                registry_root=paths.root,
                removed_agent_ids=(),
                preserved_agent_ids=(),
                failed_agent_ids=(),
                planned_agent_ids=("live_agents",),
                actions=(action,),
            )
        remove_tree_or_path(paths.live_agents_dir, allowed_roots=(paths.root,))
        return RegistryCleanupResult(
            registry_root=paths.root,
            removed_agent_ids=("live_agents",),
            preserved_agent_ids=(),
            failed_agent_ids=(),
            planned_agent_ids=(),
            actions=(action,),
        )
    if not paths.live_agents_dir.exists():
        return RegistryCleanupResult(
            registry_root=paths.root,
            removed_agent_ids=(),
            preserved_agent_ids=(),
            failed_agent_ids=(),
            planned_agent_ids=(),
            actions=(),
        )

    removed: list[str] = []
    preserved: list[str] = []
    failed: list[str] = []
    planned: list[str] = []
    actions: list[RegistryCleanupAction] = []
    for candidate in sorted(paths.live_agents_dir.iterdir()):
        with _managed_agent_record_lock(candidate.name, env=env):
            if _pending_removal_path(candidate.name, env=env).exists():
                preserved.append(candidate.name)
                continue
            if candidate.is_symlink():
                should_remove = True
                remove_reason = "shared-registry entry is a symlink"
                preserve_reason = ""
                record_path = candidate / "record.json"
            elif not candidate.is_dir():
                continue
            else:
                record_path = candidate / "record.json"
                should_remove = False
                remove_reason = ""
                preserve_reason = "registry record remains valid"
                if record_path.is_symlink():
                    should_remove = True
                    remove_reason = "shared-registry record.json is a symlink"
                elif not record_path.is_file():
                    should_remove = True
                    remove_reason = "shared-registry record.json is missing"
                else:
                    try:
                        record = _read_managed_agent_record(record_path)
                    except SessionManifestError:
                        should_remove = True
                        remove_reason = "shared-registry record.json is malformed"
                    else:
                        retirement = _record_retirement_for_cleanup(record)
                        if retirement is not None:
                            preserve_reason = str(retirement)
                        elif record.lifecycle.state in {"stopped", "retired"}:
                            preserve_reason = (
                                f"lifecycle state `{record.lifecycle.state}` is durable"
                            )
                        else:
                            should_remove = _record_expired_beyond_grace(
                                record,
                                now=current_time,
                                grace_period=grace_period,
                            )
                            if should_remove:
                                remove_reason = (
                                    "registry lease expired beyond the cleanup grace period"
                                )
                            elif (
                                probe_local_tmux
                                and record.terminal.current_session_name is not None
                            ):
                                exists = _record_tmux_session_exists(record)
                                if exists is False:
                                    should_remove = True
                                    remove_reason = (
                                        "local tmux liveness probe found no owning session"
                                    )
                                elif exists is True:
                                    preserve_reason = (
                                        "local tmux liveness probe confirmed the owning session"
                                    )
                                else:
                                    preserve_reason = (
                                        "owner tmux inspection was unavailable. Verify the "
                                        "session from the recorded execution owner and retry"
                                    )
                            elif not probe_local_tmux:
                                preserve_reason = (
                                    "lease remains fresh and local tmux checking was disabled"
                                )

            if should_remove:
                if dry_run:
                    planned.append(candidate.name)
                    actions.append(
                        RegistryCleanupAction(
                            agent_id=candidate.name,
                            path=candidate,
                            outcome="planned",
                            reason=remove_reason,
                        )
                    )
                    continue
                try:
                    remove_tree_or_path(candidate, allowed_roots=(paths.live_agents_dir,))
                except OSError as exc:
                    failed.append(candidate.name)
                    actions.append(
                        RegistryCleanupAction(
                            agent_id=candidate.name,
                            path=candidate,
                            outcome="failed",
                            reason=f"{remove_reason}; removal failed: {exc}",
                        )
                    )
                else:
                    removed.append(candidate.name)
                    actions.append(
                        RegistryCleanupAction(
                            agent_id=candidate.name,
                            path=candidate,
                            outcome="removed",
                            reason=remove_reason,
                        )
                    )
                continue

            preserved.append(candidate.name)
            actions.append(
                RegistryCleanupAction(
                    agent_id=candidate.name,
                    path=candidate,
                    outcome="preserved",
                    reason=preserve_reason,
                )
            )

    return RegistryCleanupResult(
        registry_root=paths.root,
        removed_agent_ids=tuple(removed),
        preserved_agent_ids=tuple(preserved),
        failed_agent_ids=tuple(failed),
        planned_agent_ids=tuple(planned),
        actions=tuple(actions),
    )


def is_managed_agent_record_fresh(
    record: ManagedAgentRegistryRecordV3,
    *,
    now: datetime | None = None,
) -> bool:
    """Return whether a record's active lease remains live at the provided time."""

    if record.liveness is None:
        return False
    lease_expires_at = _parse_timestamp(record.liveness.lease_expires_at)
    return lease_expires_at >= _coerce_now(now)


def is_managed_agent_record_active(
    record: ManagedAgentRegistryRecordV3,
    *,
    now: datetime | None = None,
) -> bool:
    """Return whether a record is a live active registry target."""

    return record.lifecycle.state == "active" and is_managed_agent_record_fresh(record, now=now)


def is_managed_agent_record_relaunchable(
    record: ManagedAgentRegistryRecordV3,
    *,
    now: datetime | None = None,
) -> bool:
    """Return whether a record can be addressed by relaunch resolution."""

    if not record.lifecycle.relaunchable:
        return False
    if record.lifecycle.state == "stopped":
        return True
    if record.lifecycle.state == "active":
        return is_managed_agent_record_active(record, now=now)
    return False


def is_managed_agent_record_cleanup_candidate(record: ManagedAgentRegistryRecordV3) -> bool:
    """Return whether a record retains runtime authority useful for cleanup."""

    return (
        record.runtime.manifest_path.strip() != ""
        and record.runtime.session_root is not None
        and record.runtime.session_root.strip() != ""
    )


def canonicalize_external_registry_agent_name(value: str) -> str:
    """Validate and normalize an external registry local alias."""

    try:
        return normalize_user_managed_agent_name(value)
    except SessionManifestError:
        raise


def _resolve_records_by_name(
    *,
    agent_name: str,
    env: Mapping[str, str] | None,
    include: Callable[[ManagedAgentRegistryRecordV3], bool],
) -> tuple[ManagedAgentRegistryRecordV3, ...]:
    """Resolve registry records by canonical agent name with one inclusion predicate."""

    canonical_name = canonicalize_registry_agent_name(agent_name)
    paths = global_registry_paths(env=env)
    if not paths.live_agents_dir.exists():
        return ()

    matches: list[ManagedAgentRegistryRecordV3] = []
    for candidate in sorted(paths.live_agents_dir.iterdir()):
        if not candidate.is_dir():
            continue
        record_path = candidate / "record.json"
        if not record_path.is_file():
            continue
        try:
            record = _read_managed_agent_record(record_path)
        except SessionManifestError:
            continue
        if record.agent_name != canonical_name:
            continue
        if not include(record):
            continue
        matches.append(record)
    return tuple(matches)


def _raise_if_conflicting_active_generation(
    *,
    existing: ManagedAgentRegistryRecordV3 | None,
    desired: ManagedAgentRegistryRecordV3,
    now: datetime,
    post_publish_check: bool = False,
) -> None:
    """Reject a publish attempt when another active generation already owns the agent id."""

    if existing is None:
        return
    if not is_managed_agent_record_active(existing, now=now):
        return
    if existing.generation_id == desired.generation_id:
        return

    conflict_context = "after publish verification" if post_publish_check else "before publish"
    raise SessionManifestError(
        "Shared-registry ownership conflict for "
        f"agent_id `{desired.agent_id}` {conflict_context}: active generation "
        f"`{existing.generation_id}` already owns that logical identity, "
        f"so generation `{desired.generation_id}` must stand down."
    )


_LIFECYCLE_OWNER: ContextVar[tuple[Path, int, int] | None] = ContextVar(
    "managed_lifecycle_owner", default=None
)


def _lifecycle_directory(*, env: Mapping[str, str] | None = None) -> Path:
    """Keep lifecycle locks and pending removals outside both removable trees."""

    directory = resolve_global_registry_root(env=env) / ".managed-agent-lifecycle"
    directory.mkdir(parents=True, mode=0o700, exist_ok=True)
    info = directory.lstat()
    if directory.is_symlink() or info.st_uid != os.geteuid() or info.st_mode & 0o077:
        raise SessionManifestError("Unsafe managed-agent lifecycle directory")
    return directory


@contextmanager
def managed_lifecycle_lock(
    agent_id: str, *, env: Mapping[str, str] | None = None, removal: bool = False
) -> Iterator[None]:
    """Refuse contention, allowing synchronous nested stop and revival by this owner."""

    key = _normalize_agent_id_component(agent_id)
    path = _lifecycle_directory(env=env) / f"{key}.lock"
    owner = (path, os.getpid(), threading.get_ident())
    if _LIFECYCLE_OWNER.get() == owner:
        yield
        return
    descriptor = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise SessionManifestError(
                f"Managed agent `{agent_id}` lifecycle is busy. Retry."
            ) from exc
        if not removal and _read_removal(_pending_removal_path(agent_id, env=env)) is not None:
            raise SessionManifestError(
                f"Managed agent `{agent_id}` has a pending removal. Retry remove."
            )
        token = _LIFECYCLE_OWNER.set(owner)
        try:
            yield
        finally:
            _LIFECYCLE_OWNER.reset(token)
    finally:
        os.close(descriptor)


@contextmanager
def _managed_agent_record_lock(
    agent_id: str, *, env: Mapping[str, str] | None, blocking: bool = True
) -> Iterator[None]:
    """Serialize publication and removal on a stable lock outside the removable record."""

    normalized = _normalize_agent_id_component(agent_id)
    directory = resolve_global_registry_root(env=env) / ".managed-agent-locks"
    if directory.is_symlink():
        raise SessionManifestError("Shared-registry ownership lock directory is unsafe")
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{normalized}.lock"
    descriptor = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX if blocking else fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield
    finally:
        fcntl.flock(descriptor, fcntl.LOCK_UN)
        os.close(descriptor)


@contextmanager
def _removal_record_lock(agent_id: str) -> Iterator[None]:
    """Report a busy record to removal callers without waiting for publication."""

    with ExitStack() as stack:
        try:
            stack.enter_context(_managed_agent_record_lock(agent_id, env=None, blocking=False))
        except BlockingIOError as exc:
            raise SessionManifestError(
                f"Managed agent `{agent_id}` registry record is busy. Retry."
            ) from exc
        yield


def _pending_removal_path(agent_id: str, *, env: Mapping[str, str] | None = None) -> Path:
    """Locate a receipt without creating an owner directory during ordinary reads."""

    return (
        resolve_global_registry_root(env=env)
        / ".managed-agent-lifecycle"
        / f"{_normalize_agent_id_component(agent_id)}.removal.json"
    )


def _record_fingerprint(record: ManagedAgentRegistryRecordV3 | None) -> str:
    """Bind all selected fields without persisting another copy of private metadata."""

    if record is None:
        return "purged"
    return hashlib.sha256(
        json.dumps(record.model_dump(mode="json"), sort_keys=True).encode()
    ).hexdigest()


def _read_removal(path: Path) -> dict[str, object] | None:
    """Reject foreign, shared, linked, or malformed removal evidence."""

    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if (
        not stat.S_ISREG(info.st_mode)
        or info.st_nlink != 1
        or info.st_uid != os.geteuid()
        or info.st_mode & 0o077
        or path.parent.is_symlink()
    ):
        raise SessionManifestError("Unsafe pending removal receipt")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except ValueError as exc:
        raise SessionManifestError("Invalid pending removal receipt") from exc
    if not isinstance(data, dict):
        raise SessionManifestError("Invalid pending removal receipt")
    return data


def _require_no_pending_removal(agent_id: str, *, env: Mapping[str, str] | None = None) -> None:
    """Block refresh and teardown until the selected removal commits."""

    path = _pending_removal_path(agent_id, env=env)
    data = _read_removal(path)
    if data is not None:
        current = load_managed_agent_record_by_agent_id(agent_id, env=env)
        if data.get("agent_id") == agent_id and data.get("result") == _record_fingerprint(current):
            path.unlink()
            return
        raise SessionManifestError(
            f"Managed agent `{agent_id}` has a pending removal. Retry remove."
        )


def finish_committed_removal(agent_id: str, *, purge: bool) -> bool:
    """Discard only an exact completed receipt after a commit or unlink failure."""

    path = _pending_removal_path(agent_id)
    if not path.exists():
        return False
    with (
        managed_lifecycle_lock(agent_id, removal=True),
        _removal_record_lock(agent_id),
    ):
        receipt = _read_removal(path)
        if not receipt or receipt.get("purge") is not purge or receipt.get("agent_id") != agent_id:
            return False
        current = load_managed_agent_record_by_agent_id(agent_id)
        if (
            receipt.get("result") != _record_fingerprint(current)
            or (purge and current is not None)
            or (not purge and (current is None or current.lifecycle.state != "retired"))
            or not isinstance(receipt.get("root"), str)
        ):
            return False
        root = Path(str(receipt["root"]))
        if root.exists() or root.is_symlink():
            raise SessionManifestError(
                "Completed removal has a reappeared session. Verify its owner."
            )
        try:
            path.unlink()
        except OSError as exc:
            raise SessionManifestError(
                f"Removal for `{agent_id}` committed. Retry remove to clear the receipt."
            ) from exc
        return True


def require_unreserved_session(agent_id: str) -> None:
    """Never treat a reappeared directory as the subject of a prior reservation."""

    if _read_removal(_pending_removal_path(agent_id)) is not None:
        raise SessionManifestError("Pending removal conflicts with the present session directory")


def _removal_binding(
    record: ManagedAgentRegistryRecordV3, root: Path, purge: bool
) -> dict[str, object]:
    """Check lexical containment and identify the exact selected registry action."""

    if (
        (
            record.lifecycle.state != "stopped"
            and not (
                purge
                and record.lifecycle.state == "retired"
                and not record.lifecycle.relaunchable
                and not root.exists()
                and not root.is_symlink()
            )
        )
        or root.resolve() != root
        or Path(record.runtime.manifest_path) != root / "manifest.json"
        or (record.runtime.session_root and Path(record.runtime.session_root) != root)
        or root.parent.parent.name != "sessions"
    ):
        raise SessionManifestError(
            "Removal requires the selected stopped runtime and canonical session root"
        )
    path = record_path_for_agent_id(record.agent_id)
    if path.is_symlink() or path.parent.is_symlink() or path.parent.parent.is_symlink():
        raise SessionManifestError("Unsafe registry path for removal")
    current = load_managed_agent_record_by_agent_id(record.agent_id)
    if current != record:
        raise SessionManifestError("Registry generation or owner changed before removal")
    locator = load_executor_locator(record.agent_id)
    if locator is not None and locator.binding != record.execution_binding:
        raise SessionManifestError("Execution owner changed before removal")
    return {
        "agent_id": record.agent_id,
        "generation": record.generation_id,
        "selected": _record_fingerprint(record),
        "root": str(root),
        "purge": purge,
    }


def prepare_managed_removal(
    record: ManagedAgentRegistryRecordV3, root: Path, *, purge: bool
) -> None:
    """Reserve one deletion, or accept a matching receipt for an already absent root."""

    _lifecycle_directory()
    path = _pending_removal_path(record.agent_id)
    with _removal_record_lock(record.agent_id):
        binding = _removal_binding(record, root, purge)
        existing = _read_removal(path)
        if existing is not None:
            existing.pop("result", None)
            if existing != binding or root.exists() or root.is_symlink():
                raise SessionManifestError(
                    "Pending removal conflicts with the selected action or session"
                )
            return
        if record.lifecycle.state == "retired":
            # A completed retirement already proves deletion. Only its exact tombstone may be purged.
            _write_json_atomically(path, binding, private=True)
            return
        manifest = root / "manifest.json"
        if not root.is_dir() or not manifest.is_file() or manifest.is_symlink():
            raise SessionManifestError("Missing verified session and no matching removal receipt")
        _require_current_runtime_manifest_generation(record)
        _write_json_atomically(path, binding, private=True)


def cancel_intact_removal(record: ManagedAgentRegistryRecordV3, root: Path, *, purge: bool) -> None:
    """Release a reservation only while the original manifest is still verified."""

    with _removal_record_lock(record.agent_id):
        binding = _removal_binding(record, root, purge)
        path = _pending_removal_path(record.agent_id)
        if _read_removal(path) == binding and (root / "manifest.json").is_file():
            _require_current_runtime_manifest_generation(record)
            path.unlink()


def finalize_managed_removal(
    record: ManagedAgentRegistryRecordV3,
    root: Path,
    *,
    retired: ManagedAgentRegistryRecordV3 | None,
) -> None:
    """Commit only the reserved record after its verified session was removed."""

    path = _pending_removal_path(record.agent_id)
    with _removal_record_lock(record.agent_id):
        binding = _removal_binding(record, root, retired is None)
        receipt = _read_removal(path)
        if receipt is not None:
            receipt.pop("result", None)
        if receipt != binding or root.exists() or root.is_symlink():
            raise SessionManifestError(
                "Session removal cannot be verified for the selected generation"
            )
        if retired is not None:
            _require_runtime_generation_handoff(record, retired, record.generation_id)
            if retired.lifecycle.state != "retired" or retired.lifecycle.relaunchable:
                raise SessionManifestError("Removal can only publish a retired record")
            payload = retired.model_dump(mode="json")
            ManagedAgentRegistryRecordV3.model_validate(payload)
            validate_payload(payload, MANAGED_AGENT_REGISTRY_SCHEMA)
        _write_json_atomically(
            path, {**binding, "result": _record_fingerprint(retired)}, private=True
        )
        target = record_path_for_agent_id(record.agent_id)
        if retired is None:
            remove_tree_or_path(
                target.parent, allowed_roots=(global_registry_paths().live_agents_dir,)
            )
        else:
            _write_json_atomically(target, payload)
        if load_managed_agent_record_by_agent_id(record.agent_id) != retired:
            raise SessionManifestError("Registry removal commit could not be verified")
        path.unlink()


def _require_runtime_generation_handoff(
    existing: ManagedAgentRegistryRecordV3 | None,
    desired: ManagedAgentRegistryRecordV3,
    expected_generation_id: str,
) -> None:
    """Authorize a captured same-runtime replacement without weakening ID ownership."""

    if (
        existing is None
        or existing.generation_id != expected_generation_id
        or existing.identity != desired.identity
        or existing.agent_id != desired.agent_id
        or existing.agent_name != desired.agent_name
        or existing.runtime != desired.runtime
        or existing.execution_binding != desired.execution_binding
        or existing.terminal.socket_path != desired.terminal.socket_path
    ):
        raise SessionManifestError("Runtime registry generation handoff lost its captured owner")


def _require_current_runtime_manifest_generation(record: ManagedAgentRegistryRecordV3) -> None:
    """Fence publication and teardown after an execution-bound generation changes."""

    if record.mode != "web" and (
        record.execution_binding is None or record.lifecycle.state != "active"
    ):
        return
    try:
        payload = json.loads(Path(record.runtime.manifest_path).read_text(encoding="utf-8"))
        if (
            payload["backend"] != record.identity.backend
            or payload["mode"] != record.mode
            or payload["agent_id"] != record.agent_id
            or payload["registry_generation_id"] != record.generation_id
        ):
            raise ValueError("Runtime manifest owner changed")
        if record.execution_binding is not None and payload["runtime"].get("execution_binding") != (
            record.execution_binding.model_dump(mode="json")
        ):
            raise ValueError("Runtime execution owner changed")
        if record.mode == "web":
            identity = payload["backend_state"].get("web_identity")
            if identity is None:
                if record.lifecycle.state == "active" or record.native_surface is not None:
                    raise ValueError("Web manifest owner changed")
            elif (
                not isinstance(identity, dict)
                or identity["generation"] != record.generation_id
                or identity["agent_id"] != record.agent_id
            ):
                raise ValueError("Web manifest owner changed")
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise SessionManifestError("Registry publication has stale manifest authority") from exc


def _raise_if_external_name_conflicts_with_different_record(
    desired: ExternalManagedAgentRegistryRecordV1,
    *,
    env: Mapping[str, str] | None,
) -> None:
    """Reject duplicate external local aliases owned by another external id."""

    for existing in resolve_external_managed_agent_records_by_name(desired.local_name, env=env):
        if existing.external_agent_id == desired.external_agent_id:
            continue
        raise SessionManifestError(
            "External managed-agent registry name conflict: local_name "
            f"`{desired.local_name}` is already owned by external_agent_id "
            f"`{existing.external_agent_id}`."
        )


def _record_expired_beyond_grace(
    record: ManagedAgentRegistryRecordV3,
    *,
    now: datetime,
    grace_period: timedelta,
) -> bool:
    """Return whether an active record lease expired earlier than the cleanup grace period."""

    if record.liveness is None:
        return False
    return _parse_timestamp(record.liveness.lease_expires_at) + grace_period < now


def _normalize_agent_id_component(agent_id: str) -> str:
    """Validate and normalize one authoritative agent id path component."""

    return normalize_managed_agent_id(agent_id)


def _read_managed_agent_record(path: Path) -> ManagedAgentRegistryRecordV3:
    """Load and validate one managed-agent registry record from disk."""

    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise
    except json.JSONDecodeError as exc:
        raise SessionManifestError(f"Invalid JSON in registry record `{path}`.") from exc

    try:
        return parse_managed_agent_registry_record(payload)
    except ValidationError as exc:
        raise SessionManifestError(
            format_registry_validation_error(
                f"Invalid registry record `{path}`",
                exc,
            )
        ) from exc
    except ValueError as exc:
        raise SessionManifestError(f"Invalid registry record `{path}`: {exc}") from exc


def _read_external_managed_agent_record(path: Path) -> ExternalManagedAgentRegistryRecordV1:
    """Load and validate one external managed-agent registry record from disk."""

    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise
    except json.JSONDecodeError as exc:
        raise SessionManifestError(f"Invalid JSON in external registry record `{path}`.") from exc

    try:
        validate_payload(payload, EXTERNAL_MANAGED_AGENT_REGISTRY_SCHEMA)
    except SchemaValidationError as exc:
        raise SessionManifestError(f"Invalid external registry record `{path}`: {exc}") from exc

    try:
        return ExternalManagedAgentRegistryRecordV1.model_validate(payload)
    except ValidationError as exc:
        raise SessionManifestError(
            format_registry_validation_error(
                f"Invalid external registry record `{path}`",
                exc,
            )
        ) from exc


def _write_json_atomically(
    path: Path, payload: dict[str, object], *, private: bool = False
) -> None:
    """Persist one JSON payload atomically."""

    temp_path = path.with_suffix(path.suffix + f".{uuid.uuid4().hex}.tmp")
    try:
        with os.fdopen(
            os.open(temp_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600 if private else 0o666),
            "w",
            encoding="utf-8",
        ) as stream:
            stream.write(json.dumps(payload, indent=2, sort_keys=True) + "\n")
        temp_path.replace(path)
    finally:
        temp_path.unlink(missing_ok=True)


def _parse_timestamp(value: str) -> datetime:
    """Parse a timezone-aware ISO-8601 timestamp."""

    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise SessionManifestError("Registry timestamp must be timezone-aware.")
    return parsed.astimezone(UTC)


def _coerce_now(now: datetime | None) -> datetime:
    """Normalize the reference time used by freshness checks."""

    current = now or datetime.now(UTC)
    if current.tzinfo is None or current.utcoffset() is None:
        return current.replace(tzinfo=UTC)
    return current.astimezone(UTC)


def load_live_agent_record_by_agent_id(
    agent_id: str,
    *,
    env: Mapping[str, str] | None = None,
) -> ManagedAgentRegistryRecordV3 | None:
    """Compatibility wrapper for lifecycle-aware registry loading."""

    return load_managed_agent_record_by_agent_id(agent_id, env=env)


def resolve_live_agent_record_by_agent_id(
    agent_id: str,
    *,
    env: Mapping[str, str] | None = None,
    now: datetime | None = None,
) -> ManagedAgentRegistryRecordV3 | None:
    """Compatibility wrapper for active record resolution by authoritative id."""

    return resolve_active_managed_agent_record_by_agent_id(agent_id, env=env, now=now)


def resolve_live_agent_records_by_name(
    agent_name: str,
    *,
    env: Mapping[str, str] | None = None,
    now: datetime | None = None,
) -> tuple[ManagedAgentRegistryRecordV3, ...]:
    """Compatibility wrapper for active record resolution by friendly name."""

    return resolve_active_managed_agent_records_by_name(agent_name, env=env, now=now)


def resolve_live_agent_records_by_terminal_session_name(
    session_name: str,
    *,
    env: Mapping[str, str] | None = None,
    now: datetime | None = None,
) -> tuple[ManagedAgentRegistryRecordV3, ...]:
    """Compatibility wrapper for active record resolution by live tmux session."""

    return resolve_active_managed_agent_records_by_terminal_session_name(
        session_name,
        env=env,
        now=now,
    )


def resolve_live_agent_record(
    agent_identity: str,
    *,
    env: Mapping[str, str] | None = None,
    now: datetime | None = None,
) -> ManagedAgentRegistryRecordV3 | None:
    """Compatibility wrapper for active record resolution by id or unique name."""

    return resolve_active_managed_agent_record(agent_identity, env=env, now=now)


def publish_live_agent_record(
    record: ManagedAgentRegistryRecordV3 | LiveAgentRegistryRecordV2,
    *,
    env: Mapping[str, str] | None = None,
    now: datetime | None = None,
    expected_generation_id: str | None = None,
) -> ManagedAgentRegistryRecordV3:
    """Compatibility wrapper for active record publication."""

    return publish_managed_agent_record(
        record, env=env, now=now, expected_generation_id=expected_generation_id
    )


def remove_live_agent_record(
    agent_id: str,
    *,
    generation_id: str | None = None,
    env: Mapping[str, str] | None = None,
) -> bool:
    """Compatibility wrapper for registry record deletion."""

    return remove_managed_agent_record(agent_id, generation_id=generation_id, env=env)


def cleanup_stale_live_agent_records(
    *,
    env: Mapping[str, str] | None = None,
    now: datetime | None = None,
    grace_period: timedelta = DEFAULT_REGISTRY_CLEANUP_GRACE_PERIOD,
    dry_run: bool = False,
    probe_local_tmux: bool = True,
) -> RegistryCleanupResult:
    """Compatibility wrapper for lifecycle-aware stale-record cleanup."""

    return cleanup_stale_managed_agent_records(
        env=env,
        now=now,
        grace_period=grace_period,
        dry_run=dry_run,
        probe_local_tmux=probe_local_tmux,
    )


def is_live_agent_record_fresh(
    record: ManagedAgentRegistryRecordV3,
    *,
    now: datetime | None = None,
) -> bool:
    """Compatibility wrapper for active lease freshness checks."""

    return is_managed_agent_record_fresh(record, now=now)


def _coerce_publish_record(
    record: ManagedAgentRegistryRecordV3 | LiveAgentRegistryRecordV2,
) -> ManagedAgentRegistryRecordV3:
    """Normalize one publish request onto the lifecycle-aware registry model."""

    if isinstance(record, ManagedAgentRegistryRecordV3):
        return record
    payload = record.model_dump(mode="json")
    return parse_managed_agent_registry_record(payload)
