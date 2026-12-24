"""Verify and settle a saved Web or service owner without opening a terminal."""

from __future__ import annotations

from collections.abc import Callable
import json
from pathlib import Path

from houmao.agents.realm_controller.backends.dsh_web import DshWebSession, DshWebSessionState
from houmao.agents.realm_controller.backends.kimi_web import KimiWebSessionState
from houmao.agents.realm_controller.backends.service_runtime import (
    ManagedServiceSessionState,
    ServiceDescriptor,
    _remove_retired_service_socket,
    _stop_service_process,
    read_service_record,
    service_component,
)
from houmao.agents.realm_controller.boundary_models import SessionManifestPayloadV4
from houmao.agents.realm_controller.errors import SessionManifestError
from houmao.agents.realm_controller.owner_admission import owner_process_has_exited


def _web_shutdown(manifest: SessionManifestPayloadV4) -> Callable[[], None]:
    """Compare both private process births and the home-local generation receipt."""

    state = (
        KimiWebSessionState.from_payload(manifest.backend_state)
        if manifest.backend == "kimi_web"
        else DshWebSessionState.from_payload(manifest.backend_state)
    )
    home = Path(manifest.launch_plan.home_selector.home_path)
    root = Path(state.bootstrap_path).parent
    if (
        root.parent != home / "houmao-web"
        or root.resolve() != root
        or Path(state.control_path) != root / "control.json"
        or not state.native_pid
        or not state.native_birth_token
    ):
        raise SessionManifestError("Web supervisor home or process identity changed")
    control = json.loads(read_service_record(root / "control.json"))
    if not isinstance(control, dict) or any(
        control.get(key) != state.web_identity[key]
        for key in ("agent_id", "runtime_session_id", "generation")
    ):
        raise SessionManifestError("Web control generation differs from the saved execution")
    path = root / "supervisor.json"
    evidence = json.loads(read_service_record(path))
    if not isinstance(evidence, dict) or any(
        evidence.get(field) != getattr(state, field)
        for field in (
            "supervisor_pid",
            "supervisor_birth_token",
            "native_pid",
            "native_birth_token",
        )
    ):
        raise SessionManifestError("Web supervisor process identity changed")
    native = (state.native_pid, state.native_birth_token)
    supervisor = (state.supervisor_pid, state.supervisor_birth_token)

    def shutdown() -> None:
        """Recheck the captured owner before it can receive a shutdown request."""

        if json.loads(read_service_record(path)) != evidence:
            raise SessionManifestError("Web supervisor ownership changed during recovery")
        if not owner_process_has_exited(*supervisor) or not owner_process_has_exited(*native):
            DshWebSession._stop_supervisor_file(path)
        if not owner_process_has_exited(*supervisor) or not owner_process_has_exited(*native):
            raise SessionManifestError("Web supervisor or native process did not exit")

    return shutdown


def _service_shutdown(path: Path, manifest: SessionManifestPayloadV4) -> Callable[[], None]:
    """Use the saved generation, service incarnation and exact native conversation."""

    state = ManagedServiceSessionState.from_payload(manifest.backend_state)
    directory = path.parent / "service" / service_component(state.service_incarnation)
    if directory.resolve() != directory:
        raise SessionManifestError("Unsafe service descriptor directory")
    descriptor = directory / "descriptor.json"
    data = read_service_record(descriptor)
    owner = ServiceDescriptor.model_validate_json(data)
    if (
        owner.agent_id != manifest.agent_id
        or owner.manifest_path != path
        or owner.generation_id != manifest.registry_generation_id
        or owner.generation_id != state.generation_id
        or owner.runtime_session_id != manifest.runtime.session_id
        or owner.runtime_session_id != state.runtime_session_id
        or owner.service_incarnation != state.service_incarnation
        or owner.native_session_id != state.native_session_id
        or min(owner.owner_pid, owner.native_pid) <= 0
        or not owner.owner_birth_token
        or not owner.native_birth_token
    ):
        raise SessionManifestError("Service descriptor has a different owner or generation")

    def shutdown() -> None:
        """Give the verified owner an opportunity to close the native provider first."""

        if read_service_record(descriptor) != data:
            raise SessionManifestError("Service ownership changed during recovery")
        for pid, birth in (
            (owner.owner_pid, owner.owner_birth_token),
            (owner.native_pid, owner.native_birth_token),
        ):
            if not owner_process_has_exited(pid, birth):
                _stop_service_process(pid, birth)
            if not owner_process_has_exited(pid, birth):
                raise SessionManifestError("Service owner or native process did not exit")
        _remove_retired_service_socket(owner)

    return shutdown


def verified_provider_shutdown(
    path: Path, manifest: SessionManifestPayloadV4
) -> Callable[[], None] | None:
    """Preflight provider authority before disturbing any surviving gateway."""

    if not manifest.runtime.has_started or manifest.is_prepared_backend_state:
        return None
    if manifest.mode == "web":
        return _web_shutdown(manifest)
    if manifest.mode == "service":
        return _service_shutdown(path, manifest)
    return None
