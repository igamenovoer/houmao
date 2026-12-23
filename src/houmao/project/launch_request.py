"""Typed inputs shared by project home and launch adapters."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from houmao.agents.realm_controller.agent_identity import AgentIdMode
from houmao.agents.realm_controller.backends.headless_output import (
    HeadlessDisplayDetail,
    HeadlessDisplayStyle,
)
from houmao.agents.realm_controller.gateway_models import GatewayTuiTrackingTimingOverridesV1
from houmao.agents.realm_controller.run_modes import RunMode
from houmao.execution.tmux_selection import TmuxServerMode


class _ProjectAgentRequestBase(BaseModel):
    """Shared birth-time options across project `create`, `launch`, and `rebuild`."""

    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)

    specialist: str | None = None
    profile: str | None = None
    name: str | None = None
    auth: str | None = None
    model: str | None = None
    reasoning_level: int | None = Field(default=None, ge=0)
    session_name: str | None = None
    tmux_server: TmuxServerMode | None = None
    tmux_socket_path: str | None = None
    mode: RunMode | None = None
    headless_display_style: HeadlessDisplayStyle | None = None
    headless_display_detail: HeadlessDisplayDetail | None = None
    gateway_port: int | None = Field(default=None, ge=1, le=65535)
    gateway_admin_seed_path: Path | None = None
    gateway_access_config: Path | None = None
    plugins_config: Path | None = None
    plugin_config_overrides: tuple[str, ...] = ()
    gateway_tui_watch_poll_interval_seconds: float | None = Field(default=None, gt=0)
    gateway_tui_stability_threshold_seconds: float | None = Field(default=None, gt=0)
    gateway_tui_completion_stability_seconds: float | None = Field(default=None, gt=0)
    gateway_tui_unknown_to_stalled_timeout_seconds: float | None = Field(default=None, gt=0)
    gateway_tui_stale_active_recovery_seconds: float | None = Field(default=None, gt=0)
    gateway_tui_final_stable_active_recovery_seconds: float | None = Field(default=None, gt=0)
    workdir: Path | None = None
    env_set: tuple[str, ...] = ()
    runtime_set: tuple[str, ...] = ()
    mail_transport: Literal["filesystem", "email"] | None = None
    mail_root: Path | None = None
    mail_account_dir: Path | None = None
    managed_header: bool | None = None
    managed_header_section: tuple[str, ...] = ()
    tool_params: str | None = None

    @field_validator(
        "env_set", "runtime_set", "managed_header_section", "plugin_config_overrides", mode="before"
    )
    @classmethod
    def _repeatable_option(cls, value: object) -> object:
        """Accept JSON arrays and the empty repeatable option accepted by v1."""

        if value is None:
            return ()
        return tuple(value) if isinstance(value, list) else value

    @field_validator(
        "workdir",
        "mail_root",
        "mail_account_dir",
        "gateway_admin_seed_path",
        "gateway_access_config",
        "plugins_config",
        mode="before",
    )
    @classmethod
    def _path(cls, value: object) -> object:
        """Carry owner paths without inspecting them on the submitting side."""

        return Path(value) if isinstance(value, str) else value

    def gateway_tracking_overrides(self) -> GatewayTuiTrackingTimingOverridesV1:
        """Collect the explicit gateway timing options into their shared model."""

        return GatewayTuiTrackingTimingOverridesV1(
            watch_poll_interval_seconds=self.gateway_tui_watch_poll_interval_seconds,
            stability_threshold_seconds=self.gateway_tui_stability_threshold_seconds,
            completion_stability_seconds=self.gateway_tui_completion_stability_seconds,
            unknown_to_stalled_timeout_seconds=self.gateway_tui_unknown_to_stalled_timeout_seconds,
            stale_active_recovery_seconds=self.gateway_tui_stale_active_recovery_seconds,
            final_stable_active_recovery_seconds=(
                self.gateway_tui_final_stable_active_recovery_seconds
            ),
        )

    def _validate_shared_combinations(
        self,
        *,
        command_name: str,
        no_gateway: bool,
        gateway_background: bool,
    ) -> None:
        """Reject intrinsically conflicting options before project setup."""

        if self.specialist is not None and self.profile is not None:
            raise ValueError("`--specialist` and `--profile` cannot be combined.")
        if self.specialist is None and self.profile is None:
            raise ValueError("Provide exactly one of `--specialist` or `--profile`.")
        if no_gateway and self.gateway_port is not None:
            raise ValueError("`--no-gateway` and `--gateway-port` cannot be combined.")
        if no_gateway and gateway_background:
            raise ValueError("`--no-gateway` and `--gateway-background` cannot be combined.")
        if no_gateway and (
            self.plugins_config
            or self.plugin_config_overrides
            or self.gateway_access_config
            or self.gateway_admin_seed_path
        ):
            raise ValueError("--no-gateway conflicts with gateway access and plugin configuration.")
        if no_gateway and self.gateway_tracking_overrides().has_values():
            raise ValueError("`--no-gateway` cannot be combined with gateway TUI timing overrides.")
        if self.mail_transport == "email":
            raise ValueError(
                f"Mailbox transport `email` is not implemented yet for `{command_name}`."
            )
        if self.mail_transport is None and (
            self.mail_root is not None or self.mail_account_dir is not None
        ):
            raise ValueError(
                "`--mail-root` and `--mail-account-dir` require `--mail-transport filesystem`."
            )


class ProjectLaunchRequest(_ProjectAgentRequestBase):
    """One fresh project agent launch (`create` followed by `start`)."""

    agent_id: str | None = None
    agent_id_mode: AgentIdMode | None = None
    no_gateway: bool = False
    gateway_background: bool = False

    @field_validator("no_gateway", "gateway_background", mode="before")
    @classmethod
    def _optional_flag(cls, value: object) -> object:
        """Keep the previous false posture for explicit null v1 flags."""

        return False if value is None else value

    def validate_combinations(self) -> None:
        """Reject intrinsically conflicting fresh-launch options before project setup."""

        self._validate_shared_combinations(
            command_name="project agents launch",
            no_gateway=self.no_gateway,
            gateway_background=self.gateway_background,
        )


class ProjectCreateRequest(ProjectLaunchRequest):
    """One non-starting project agent creation (`stopped`, `stop_reason='created'`)."""

    def validate_combinations(self) -> None:
        """Reject live-only and conflicting options before home materialization."""

        if self.env_set:
            raise ValueError(
                "`--env-set` applies only to live launches (`project agents launch`) "
                "and is not supported on `project agents create`."
            )
        self._validate_shared_combinations(
            command_name="project agents create",
            no_gateway=self.no_gateway,
            gateway_background=self.gateway_background,
        )


class ProjectRebuildRequest(_ProjectAgentRequestBase):
    """One in-place home rebuild for an existing `stopped` managed agent."""

    agent_id: str
    no_gateway: bool | None = None
    gateway_background: bool | None = None

    def validate_combinations(self) -> None:
        """Reject live-only, missing-identity, and conflicting rebuild options."""

        if not self.agent_id.strip():
            raise ValueError("`--agent-id` must be a non-empty managed-agent ID.")
        if self.env_set:
            raise ValueError(
                "`--env-set` applies only to live launches (`project agents launch`) "
                "and is not supported on `project agents rebuild`."
            )
        self._validate_shared_combinations(
            command_name="project agents rebuild",
            no_gateway=bool(self.no_gateway),
            gateway_background=bool(self.gateway_background),
        )
