"""Verify native execution and plugin registrations before recovering a lost gateway."""

from __future__ import annotations

from collections.abc import Mapping
import asyncio
import hashlib
import json
import os
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING

from pydantic import BaseModel, ConfigDict

from houmao.agents.realm_controller.backends.dispatch_control import _dispatch_origin_birth_token
from houmao.agents.realm_controller.errors import SessionManifestError
from houmao.agents.realm_controller.gateway_access_runtime import gateway_access_for_manifest
from houmao.agents.realm_controller.gateway_plugin_host import _CredentialReader, _checkout_root
from houmao.agents.realm_controller.gateway_storage import GatewayPaths, load_gateway_desired_config
from houmao.agents.realm_controller.managed_terminal import observe_primary_tmux
from houmao.agents.realm_controller.models import BackendKind
from houmao.agents.realm_controller.run_modes import (
    MANAGED_STRUCTURED_TUI_BACKENDS,
    codex_legacy_tui_tracking_rejection_message,
    emit_codex_legacy_tui_tracking_warning,
    is_codex_legacy_tui_tracking_enabled,
    is_legacy_codex_tui_backend,
)
from houmao.gateway._access_storage import read_private_access_file
from houmao.gateway.plugins import GatewayPluginConfiguration, load_plugin_definition

if TYPE_CHECKING:
    from houmao.agents.realm_controller.runtime import RuntimeSessionController


def ensure_legacy_codex_relaunch_allowed(
    tool: str,
    backend: BackendKind,
    *,
    env: Mapping[str, str] | None = None,
) -> str | None:
    """Enforce the ``HOUMAO_CODEX_LEGACY_TUI_TRACKING`` gate on persisted legacy Codex relaunches.

    Parameters
    ----------
    tool:
        Persisted managed tool identifier.
    backend:
        Persisted runtime backend kind.
    env:
        Optional environment mapping inspected for the legacy escape hatch.

    Returns
    -------
    str | None
        Emitted retirement warning when legacy Codex ``local_interactive`` relaunch is
        explicitly forced via ``HOUMAO_CODEX_LEGACY_TUI_TRACKING``; ``None`` for non-legacy
        backends.

    Raises
    ------
    SessionManifestError
        Raised before mutating runtime state when relaunching a persisted Codex
        ``local_interactive`` agent without ``HOUMAO_CODEX_LEGACY_TUI_TRACKING`` enabled.
    """

    if not is_legacy_codex_tui_backend(tool, backend):
        return None
    if not is_codex_legacy_tui_tracking_enabled(env):
        raise SessionManifestError(codex_legacy_tui_tracking_rejection_message(action="relaunch"))
    return emit_codex_legacy_tui_tracking_warning(context="relaunch")


class _RecoveryEvidence(BaseModel):
    """Record the original process, managed signing key and configured provider bindings."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    generation: str
    self_key: str
    registration_revision: int
    surface_digest: str
    pane_pid: int
    pane_birth: str
    configuration_digest: str


def _body_evidence(
    controller: RuntimeSessionController, selection: GatewayPluginConfiguration
) -> _RecoveryEvidence:
    """Observe the exact native body and process birth on the verified owner socket."""

    manifest = controller.require_managed_control_owner()
    if manifest.tmux is None or manifest.registry_generation_id is None:
        raise ValueError("Missing managed generation or primary terminal")
    observed = observe_primary_tmux(manifest.tmux)
    pane = observed.pane
    if observed.state != "valid" or pane is None or pane.pane_pid is None:
        raise ValueError("Original primary pane is unavailable")
    birth = _dispatch_origin_birth_token(pane.pane_pid)
    if birth is None:
        raise ValueError("Original primary process is unavailable")
    native = getattr(controller.backend_session, "plugin_execution_identity", None)
    if callable(native):
        identity = native()
    elif manifest.backend in MANAGED_STRUCTURED_TUI_BACKENDS:
        state = controller.observe_managed_tui()
        if not (state.connection_ready and state.native_session_id and state.service_incarnation):
            raise ValueError("Missing native session identity")
        identity = (state.native_session_id, state.service_incarnation)
    else:
        raise ValueError("Native execution identity is unavailable")
    if (
        not isinstance(identity, tuple)
        or not identity
        or not all(isinstance(v, str) and v for v in identity)
    ):
        raise ValueError("Invalid native execution identity")
    access = gateway_access_for_manifest(controller.manifest_path)
    key = access.require_self_registration()
    access.store.load_self_signer(access.target.incarnation, expected=key)
    material = [
        manifest.agent_id,
        manifest.runtime.session_id,
        manifest.tmux.socket_path,
        pane.session_id,
        pane.window_id,
        pane.pane_id,
        identity,
    ]
    return _RecoveryEvidence(
        generation=manifest.registry_generation_id,
        self_key=key.key_id,
        registration_revision=key.registration_revision,
        configuration_digest=selection.configuration_digest,
        pane_pid=pane.pane_pid,
        pane_birth=birth,
        surface_digest=hashlib.sha256(json.dumps(material).encode()).hexdigest(),
    )


def record_gateway_birth(controller: RuntimeSessionController, paths: GatewayPaths) -> None:
    """Save continuity evidence when this generation has a verifiable native body."""

    destination = paths.gateway_root / "relaunch-continuity.json"
    selection = load_gateway_desired_config(paths.desired_config_path).desired_plugins
    if selection is None or not selection.plugins:
        return
    try:
        stamp = _body_evidence(controller, selection)
    except (RuntimeError, OSError, ValueError):
        # A starting or disconnected native body can still serve other gateway operations.
        return
    _save_evidence(destination, stamp)


def _save_evidence(destination: Path, stamp: _RecoveryEvidence) -> None:
    """Atomically replace the complete private recovery evidence."""
    with tempfile.NamedTemporaryFile(dir=destination.parent, mode="w", delete=False) as output:
        temp = Path(output.name)
        try:
            output.write(stamp.model_dump_json())
            output.flush()
            os.fsync(output.fileno())
            os.replace(temp, destination)
        finally:
            temp.unlink(missing_ok=True)


def headless_turn_predecessor(
    controller: RuntimeSessionController, paths: GatewayPaths
) -> _RecoveryEvidence | None:
    """Accept an authorized headless transition only from the recorded original body."""
    try:
        state = paths.gateway_root / "relaunch-continuity.json"
        if not state.is_file():
            return None
        saved = _RecoveryEvidence.model_validate_json(read_private_access_file(state))
        selection = load_gateway_desired_config(paths.desired_config_path).desired_plugins
        if selection and _body_evidence(controller, selection) == saved:
            return saved
    except (OSError, RuntimeError, ValueError):
        pass
    return None


def record_headless_turn_successor(
    controller: RuntimeSessionController,
    paths: GatewayPaths,
    previous: _RecoveryEvidence,
    expected_process: tuple[int, str],
) -> None:
    """Advance only the pane process replaced by this completed, verified headless turn."""
    try:
        state = paths.gateway_root / "relaunch-continuity.json"
        selection = load_gateway_desired_config(paths.desired_config_path).desired_plugins
        if (
            not selection
            or _RecoveryEvidence.model_validate_json(read_private_access_file(state)) != previous
        ):
            return
        current = _body_evidence(controller, selection)
        if (current.pane_pid, current.pane_birth) != expected_process:
            return
        if (
            current.model_copy(
                update={"pane_pid": previous.pane_pid, "pane_birth": previous.pane_birth}
            )
            == previous
        ):
            _save_evidence(state, current)
    except (OSError, RuntimeError, ValueError):
        return


async def _verify_registrations(
    selection: GatewayPluginConfiguration, *, owner_id: str, project_root: Path
) -> bool:
    """Ask each selected provider to attest its original registration without a lease."""

    for entry in selection.plugins.values():
        definition = load_plugin_definition(entry.implementation).definition
        verify = definition.verify_registration
        if verify is None:
            return False
        settings = definition.config_model.model_validate(entry.config, strict=True)
        reader = _CredentialReader.from_reference(
            entry.credential_ref.file if entry.credential_ref else None,
            project_root=_checkout_root(project_root),
            is_active=lambda: True,
        )
        async with asyncio.timeout(selection.startup_timeout_seconds):
            await verify(settings, owner_id, reader)
    return True


def verify_gateway_recovery(controller: RuntimeSessionController, paths: GatewayPaths) -> bool:
    """Require the saved body, same managed key, and current provider registrations."""

    if (
        is_legacy_codex_tui_backend(controller.launch_plan.tool, controller.launch_plan.backend)
        and not is_codex_legacy_tui_tracking_enabled()
    ):
        return False
    try:
        stamp = _RecoveryEvidence.model_validate_json(
            read_private_access_file(paths.gateway_root / "relaunch-continuity.json")
        )
        selection = load_gateway_desired_config(paths.desired_config_path).desired_plugins
        if not selection or not selection.plugins or not controller.agent_id:
            return False
        if _body_evidence(controller, selection) != stamp:
            return False
        if not asyncio.run(
            _verify_registrations(
                selection,
                owner_id=controller.agent_id,
                project_root=controller.launch_plan.working_directory,
            )
        ):
            return False
        return _body_evidence(controller, selection) == stamp
    except (OSError, RuntimeError, ValueError):
        return False
