"""Unit tests for typed project create, launch, and rebuild request models."""

from __future__ import annotations

from pathlib import Path

from pydantic import ValidationError
import pytest

from houmao.project.launch_request import (
    ProjectCreateRequest,
    ProjectLaunchRequest,
    ProjectRebuildRequest,
)


def test_launch_request_rejects_retired_reuse_home_and_force_mode() -> None:
    """Fresh launch request rejects retired `--reuse-home` and `--force` fields."""

    with pytest.raises(ValidationError):
        ProjectLaunchRequest.model_validate({"profile": "reviewer", "reuse_home": True})
    with pytest.raises(ValidationError):
        ProjectLaunchRequest.model_validate({"profile": "reviewer", "force_mode": "clean"})


def test_launch_request_accepts_env_set_and_validates_conflicts() -> None:
    """Fresh launch permits `--env-set` and enforces standard conflict checks."""

    request = ProjectLaunchRequest(profile="reviewer", env_set=("FOO=bar",))
    request.validate_combinations()

    with pytest.raises(ValueError, match="--specialist.*--profile"):
        ProjectLaunchRequest(profile="reviewer", specialist="spec").validate_combinations()
    with pytest.raises(ValueError, match="Provide exactly one"):
        ProjectLaunchRequest().validate_combinations()
    with pytest.raises(ValueError, match="--no-gateway.*--gateway-port"):
        ProjectLaunchRequest(
            profile="reviewer", no_gateway=True, gateway_port=18080
        ).validate_combinations()


def test_create_request_rejects_env_set_and_allows_birth_options() -> None:
    """Create request accepts birth options and rejects live-only `--env-set`."""

    valid = ProjectCreateRequest(
        profile="reviewer",
        gateway_port=18080,
        gateway_background=True,
        plugins_config=Path("plugins.yaml"),
    )
    valid.validate_combinations()

    with pytest.raises(ValueError, match="--env-set.*live launches"):
        ProjectCreateRequest(profile="reviewer", env_set=("FOO=bar",)).validate_combinations()


def test_rebuild_request_requires_agent_id_preserves_unspecified_flags_and_rejects_env_set() -> (
    None
):
    """Rebuild request requires an explicit agent_id, keeps optional flags tri-state, and rejects `--env-set`."""

    with pytest.raises(ValidationError):
        ProjectRebuildRequest.model_validate({"profile": "reviewer"})
    with pytest.raises(ValidationError):
        ProjectRebuildRequest.model_validate(
            {"agent_id": "agent-1", "profile": "reviewer", "agent_id_mode": "uuid"}
        )

    valid = ProjectRebuildRequest(agent_id="agent-1", profile="reviewer")
    valid.validate_combinations()
    assert valid.no_gateway is None
    assert valid.gateway_background is None

    with pytest.raises(ValueError, match="--agent-id"):
        ProjectRebuildRequest(agent_id="   ", profile="reviewer").validate_combinations()
    with pytest.raises(ValueError, match="--env-set.*live launches"):
        ProjectRebuildRequest(
            agent_id="agent-1", profile="reviewer", env_set=("FOO=bar",)
        ).validate_combinations()
    with pytest.raises(ValueError, match="--no-gateway.*--gateway-background"):
        ProjectRebuildRequest(
            agent_id="agent-1",
            profile="reviewer",
            no_gateway=True,
            gateway_background=True,
        ).validate_combinations()
