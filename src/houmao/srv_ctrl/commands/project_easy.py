"""Project easy specialist, profile, and instance commands."""

from __future__ import annotations

from dataclasses import dataclass
import json

from pydantic import JsonValue

from houmao.agents.realm_controller.agent_identity import AgentIdMode
from houmao.agents.realm_controller.backends.headless_output import (
    HeadlessDisplayDetail,
    HeadlessDisplayStyle,
)
from houmao.agents.realm_controller.errors import LaunchPlanError, SessionManifestError
from houmao.agents.realm_controller.gateway_access_runtime import (
    load_gateway_access_config,
    load_gateway_admin_seed,
)
from houmao.gateway.plugins import GatewayPluginConfiguration, PluginConfigurationError
from houmao.gateway.plugins.configuration import (
    apply_plugin_config_overrides,
    parse_plugin_config_overrides,
)
from houmao.agents.realm_controller.models import BackendKind, GatewayMode
from houmao.agents.realm_controller.run_modes import (
    RUN_MODES,
    RunMode,
    emit_codex_legacy_tui_tracking_warning,
    is_legacy_codex_tui_backend,
    resolve_run_mode,
)
from houmao.execution.tmux_selection import TMUX_SERVER_MODES, TmuxServerMode
from houmao.project.launch_request import (
    ProjectCreateRequest,
    ProjectLaunchRequest,
    ProjectRebuildRequest,
)
from houmao.project.launch_profiles import (
    HEADLESS_DISPLAY_DETAILS,
    HEADLESS_DISPLAY_STYLES,
    profile_headless_display,
    profile_run_mode,
)

from .agents.core import (
    LocalManagedAgentLaunchCompletion,
    build_local_launch_completion,
    build_local_prepared_completion,
    create_managed_agent_locally,
    rebuild_managed_agent_locally,
    render_local_launch_completion,
)
from .credentials import KimiConfigCredentialCommand
from .project_context import active_project_dir

# ruff: noqa: F403,F405
from .project_common import *


class ProjectRunModePreflightError(click.ClickException):
    """Report a failed project run-mode preflight without starting an agent."""


@click.group(name="easy")
def easy_project_group() -> None:
    """Use a higher-level specialist and instance view over the project overlay."""


@easy_project_group.group(name="profile")
def easy_profile_group() -> None:
    """Manage specialist-backed project profiles."""


@easy_profile_group.command(name="create")
@click.option("--name", required=True, help="Project profile name.")
@click.option("--specialist", required=True, help="Source specialist name.")
@click.option("--agent-name", default=None, help="Optional default managed-agent name.")
@click.option("--agent-id", default=None, help="Optional default managed-agent id.")
@click.option("--workdir", default=None, help="Optional default working directory.")
@click.option("--auth", default=None, help="Optional default auth bundle override.")
@click.option("--model", default=None, help="Optional launch-owned model override.")
@click.option(
    "--reasoning-level",
    type=click.IntRange(min=0),
    default=None,
    help="Optional launch-owned tool/model-specific reasoning preset index override (>=0).",
)
@click.option(
    "--prompt-mode",
    type=click.Choice(("unattended", "as_is")),
    default=None,
    help="Optional default operator prompt mode override.",
)
@click.option(
    "--env-set",
    "env_set",
    multiple=True,
    help="Repeatable persistent launch env record (`NAME=value`).",
)
@click.option(
    "--system-skill-set",
    "system_skill_sets",
    multiple=True,
    hidden=True,
    help="Obsolete selector; use --system-skill-pack admin or --system-skill-pack agent.",
)
@click.option(
    "--system-skill-pack",
    "system_skills",
    multiple=True,
    help="Add one complete Houmao actor pack to launches from this project profile.",
)
@click.option(
    "--system-skills-mode",
    type=click.Choice(("inherit", "extend", "replace", "none")),
    default=None,
    help="Persist profile-owned managed system-skill policy.",
)
@click.option(
    "--no-system-skills",
    is_flag=True,
    help="Disable managed system-skill installation for launches from this project profile.",
)
@click.option(
    "--clear-system-skills",
    is_flag=True,
    help="Clear stored managed system-skill policy on an existing project profile.",
)
@click.option(
    "--add-registered-skill",
    "add_registered_skill",
    multiple=True,
    help="Add an existing project skill to launches from this project profile.",
)
@click.option(
    "--remove-registered-skill",
    "remove_registered_skill",
    multiple=True,
    help="Remove a registered project skill override from this project profile.",
)
@click.option(
    "--add-private-skill",
    "add_private_skill",
    multiple=True,
    type=click.Path(path_type=Path, file_okay=False, dir_okay=True),
    help="Copy a profile-private skill directory into launches from this project profile.",
)
@click.option(
    "--add-private-skill-symlink",
    "add_private_skill_symlink",
    multiple=True,
    type=click.Path(path_type=Path, file_okay=False, dir_okay=True),
    help="Symlink a profile-private skill directory into launches from this project profile.",
)
@click.option(
    "--remove-private-skill",
    "remove_private_skill",
    multiple=True,
    type=click.Path(path_type=Path),
    help="Remove a profile-private skill source path from this project profile.",
)
@click.option(
    "--mail-transport",
    type=click.Choice(("filesystem", "stalwart")),
    default=None,
    help="Optional declarative mailbox transport.",
)
@click.option(
    "--mail-principal-id", default=None, help="Optional declarative mailbox principal id."
)
@click.option("--mail-address", default=None, help="Optional declarative mailbox address.")
@click.option("--mail-root", default=None, help="Optional declarative filesystem mailbox root.")
@click.option("--mail-base-url", default=None, help="Optional declarative Stalwart base URL.")
@click.option("--mail-jmap-url", default=None, help="Optional declarative Stalwart JMAP URL.")
@click.option(
    "--mail-management-url",
    default=None,
    help="Optional declarative Stalwart management URL.",
)
@click.option(
    "--mode",
    type=click.Choice(RUN_MODES),
    default=None,
    help="Persist the run mode for launches from this profile.",
)
@click.option(
    "--tmux-server", type=click.Choice(TMUX_SERVER_MODES), help="Store a tmux server mode."
)
@click.option("--tmux-socket-path", help="Store the absolute path for `--tmux-server socket`.")
@click.option(
    "--headless-display-style",
    type=click.Choice(HEADLESS_DISPLAY_STYLES),
    default=None,
    help="Persist the live pane style for headless launches.",
)
@click.option(
    "--headless-display-detail",
    type=click.Choice(HEADLESS_DISPLAY_DETAILS),
    default=None,
    help="Persist the live pane detail for headless launches.",
)
@click.option("--no-gateway", is_flag=True, help="Persist gateway auto-attach disabled.")
@click.option(
    "--managed-header/--no-managed-header",
    "managed_header",
    default=None,
    help="Persist managed prompt header policy for launches from this project profile.",
)
@click.option(
    "--managed-header-section",
    "managed_header_section",
    multiple=True,
    metavar="SECTION=STATE",
    help="Persist one managed-header section policy (`enabled` or `disabled`).",
)
@click.option(
    "--gateway-port",
    type=click.IntRange(1, 65535),
    default=None,
    help="Persist one fixed loopback gateway port for launches from this profile.",
)
@click.option(
    "--relaunch-chat-session-mode",
    type=click.Choice(_RELAUNCH_CHAT_SESSION_MODES),
    default=None,
    help="Persist relaunch chat-session policy: new, tool_last_or_new, or exact.",
)
@click.option(
    "--relaunch-chat-session-id",
    default=None,
    help="Persist provider chat-session id for relaunch when mode is exact.",
)
@click.option(
    "--prompt-overlay-mode",
    type=click.Choice(("append", "replace")),
    default=None,
    help="Optional prompt-overlay mode.",
)
@click.option("--prompt-overlay-text", default=None, help="Inline prompt-overlay text.")
@click.option(
    "--prompt-overlay-file",
    type=click.Path(path_type=Path, exists=True, file_okay=True, dir_okay=False),
    default=None,
    help="Path to a prompt-overlay text file.",
)
@click.option(
    "--gateway-mail-notifier-appendix-text",
    default=None,
    help="Default runtime guidance appended to mail-notifier prompts for launches from this profile.",
)
@click.option("--memo-seed-text", default=None, help="Inline profile memo seed text.")
@click.option(
    "--memo-seed-file",
    type=click.Path(path_type=Path, exists=True, file_okay=True, dir_okay=False),
    default=None,
    help="Path to a Markdown memo-seed file.",
)
@click.option(
    "--memo-seed-dir",
    type=click.Path(path_type=Path, exists=True, file_okay=False, dir_okay=True),
    default=None,
    help="Path to a memo-shaped seed directory containing `houmao-memo.md` and/or `pages/`.",
)
@overwrite_confirm_option
@click.option("--tool-params", metavar="JSON-OR-@PATH", help="Per-tool parameters for this layer.")
def create_easy_profile_command(
    name: str,
    specialist: str,
    agent_name: str | None,
    agent_id: str | None,
    workdir: str | None,
    auth: str | None,
    model: str | None,
    reasoning_level: int | None,
    prompt_mode: str | None,
    env_set: tuple[str, ...],
    system_skill_sets: tuple[str, ...],
    system_skills: tuple[str, ...],
    system_skills_mode: str | None,
    no_system_skills: bool,
    clear_system_skills: bool,
    add_registered_skill: tuple[str, ...],
    remove_registered_skill: tuple[str, ...],
    add_private_skill: tuple[Path, ...],
    add_private_skill_symlink: tuple[Path, ...],
    remove_private_skill: tuple[Path, ...],
    mail_transport: str | None,
    mail_principal_id: str | None,
    mail_address: str | None,
    mail_root: str | None,
    mail_base_url: str | None,
    mail_jmap_url: str | None,
    mail_management_url: str | None,
    mode: RunMode | None,
    no_gateway: bool,
    managed_header: bool | None,
    managed_header_section: tuple[str, ...],
    gateway_port: int | None,
    relaunch_chat_session_mode: str | None,
    relaunch_chat_session_id: str | None,
    prompt_overlay_mode: str | None,
    prompt_overlay_text: str | None,
    prompt_overlay_file: Path | None,
    gateway_mail_notifier_appendix_text: str | None,
    memo_seed_text: str | None,
    memo_seed_file: Path | None,
    memo_seed_dir: Path | None,
    yes: bool,
    tool_params: str | None = None,
    tmux_server: TmuxServerMode | None = None,
    tmux_socket_path: str | None = None,
    headless_display_style: HeadlessDisplayStyle | None = None,
    headless_display_detail: HeadlessDisplayDetail | None = None,
) -> None:
    """Create one specialist-backed project profile."""

    overlay = _ensure_project_overlay()
    profile_name = _require_non_empty_name(name, field_name="--name")
    payload = _store_launch_profile_from_cli(
        overlay=overlay,
        profile_name=profile_name,
        profile_lane="easy_profile",
        source_kind="specialist",
        source_name=_require_non_empty_name(specialist, field_name="--specialist"),
        operation=_resolve_launch_profile_create_operation_or_click(
            overlay=overlay,
            profile_name=profile_name,
            profile_lane="easy_profile",
            yes=yes,
        ),
        agent_name=agent_name,
        agent_id=agent_id,
        workdir=workdir,
        auth=auth,
        model=model,
        reasoning_level=reasoning_level,
        tool_params=tool_params,
        prompt_mode=prompt_mode,
        env_set=env_set,
        system_skill_sets=system_skill_sets,
        system_skills=system_skills,
        system_skills_mode=system_skills_mode,
        no_system_skills=no_system_skills,
        clear_system_skills=clear_system_skills,
        add_registered_skill=add_registered_skill,
        remove_registered_skill=remove_registered_skill,
        add_private_skill=add_private_skill,
        add_private_skill_symlink=add_private_skill_symlink,
        remove_private_skill=remove_private_skill,
        mail_transport=mail_transport,
        mail_principal_id=mail_principal_id,
        mail_address=mail_address,
        mail_root=mail_root,
        mail_base_url=mail_base_url,
        mail_jmap_url=mail_jmap_url,
        mail_management_url=mail_management_url,
        mode=mode,
        clear_mode=False,
        tmux_server=tmux_server,
        tmux_socket_path=tmux_socket_path,
        headless_display_style=headless_display_style,
        headless_display_detail=headless_display_detail,
        no_gateway=no_gateway,
        managed_header=managed_header,
        clear_managed_header=False,
        managed_header_section=managed_header_section,
        clear_managed_header_section=(),
        clear_managed_header_sections=False,
        gateway_port=gateway_port,
        relaunch_chat_session_mode=relaunch_chat_session_mode,
        relaunch_chat_session_id=relaunch_chat_session_id,
        clear_relaunch_chat_session=False,
        prompt_overlay_mode=prompt_overlay_mode,
        prompt_overlay_text=prompt_overlay_text,
        prompt_overlay_file=prompt_overlay_file,
        clear_prompt_overlay=False,
        memo_seed_text=memo_seed_text,
        memo_seed_file=memo_seed_file,
        memo_seed_dir=memo_seed_dir,
        clear_memo_seed=False,
        gateway_mail_notifier_appendix_text=gateway_mail_notifier_appendix_text,
        clear_gateway_mail_notifier_appendix=False,
        clear_mailbox=False,
        clear_env=False,
        clear_agent_name=False,
        clear_agent_id=False,
        clear_workdir=False,
        clear_auth=False,
        clear_model=False,
        clear_reasoning_level=False,
        clear_prompt_mode=False,
    )
    emit(payload)


@easy_profile_group.command(name="set")
@click.option("--name", required=True, help="Project profile name.")
@click.option("--agent-name", default=None, help="Optional default managed-agent name override.")
@click.option(
    "--clear-agent-name", is_flag=True, help="Clear the stored default managed-agent name."
)
@click.option("--agent-id", default=None, help="Optional default managed-agent id override.")
@click.option("--clear-agent-id", is_flag=True, help="Clear the stored default managed-agent id.")
@click.option("--workdir", default=None, help="Optional default working directory override.")
@click.option("--clear-workdir", is_flag=True, help="Clear the stored default working directory.")
@click.option("--auth", default=None, help="Optional default auth bundle override.")
@click.option("--clear-auth", is_flag=True, help="Clear the stored auth override.")
@click.option("--model", default=None, help="Optional launch-owned model override.")
@click.option("--clear-model", is_flag=True, help="Clear the stored launch-owned model.")
@click.option(
    "--reasoning-level",
    type=click.IntRange(min=0),
    default=None,
    help="Optional launch-owned tool/model-specific reasoning preset index override (>=0).",
)
@click.option(
    "--clear-reasoning-level",
    is_flag=True,
    help="Clear the stored launch-owned reasoning level.",
)
@click.option(
    "--prompt-mode",
    type=click.Choice(("unattended", "as_is")),
    default=None,
    help="Optional default operator prompt mode override.",
)
@click.option("--clear-prompt-mode", is_flag=True, help="Clear the stored operator prompt mode.")
@click.option(
    "--env-set",
    "env_set",
    multiple=True,
    help="Repeatable persistent launch env record replacement (`NAME=value`).",
)
@click.option("--clear-env", is_flag=True, help="Clear stored persistent launch env records.")
@click.option(
    "--system-skill-set",
    "system_skill_sets",
    multiple=True,
    hidden=True,
    help="Obsolete selector; use --system-skill-pack admin or --system-skill-pack agent.",
)
@click.option(
    "--system-skill-pack",
    "system_skills",
    multiple=True,
    help="Set one complete Houmao actor pack",
)
@click.option(
    "--system-skills-mode",
    type=click.Choice(("inherit", "extend", "replace", "none")),
    default=None,
    help="Set profile-owned managed system-skill policy mode.",
)
@click.option(
    "--no-system-skills",
    is_flag=True,
    help="Disable managed system-skill installation for launches from this project profile.",
)
@click.option(
    "--clear-system-skills",
    is_flag=True,
    help="Clear profile-owned managed system-skill policy.",
)
@click.option(
    "--add-registered-skill",
    "add_registered_skill",
    multiple=True,
    help="Add an existing project skill to launches from this project profile.",
)
@click.option(
    "--remove-registered-skill",
    "remove_registered_skill",
    multiple=True,
    help="Remove a registered project skill override from this project profile.",
)
@click.option(
    "--add-private-skill",
    "add_private_skill",
    multiple=True,
    type=click.Path(path_type=Path, file_okay=False, dir_okay=True),
    help="Copy a profile-private skill directory into launches from this project profile.",
)
@click.option(
    "--add-private-skill-symlink",
    "add_private_skill_symlink",
    multiple=True,
    type=click.Path(path_type=Path, file_okay=False, dir_okay=True),
    help="Symlink a profile-private skill directory into launches from this project profile.",
)
@click.option(
    "--remove-private-skill",
    "remove_private_skill",
    multiple=True,
    type=click.Path(path_type=Path),
    help="Remove a profile-private skill source path from this project profile.",
)
@click.option(
    "--mail-transport",
    type=click.Choice(("filesystem", "stalwart")),
    default=None,
    help="Optional declarative mailbox transport override.",
)
@click.option(
    "--mail-principal-id", default=None, help="Optional declarative mailbox principal id."
)
@click.option("--mail-address", default=None, help="Optional declarative mailbox address.")
@click.option("--mail-root", default=None, help="Optional declarative filesystem mailbox root.")
@click.option("--mail-base-url", default=None, help="Optional declarative Stalwart base URL.")
@click.option("--mail-jmap-url", default=None, help="Optional declarative Stalwart JMAP URL.")
@click.option(
    "--mail-management-url",
    default=None,
    help="Optional declarative Stalwart management URL.",
)
@click.option(
    "--clear-mailbox", is_flag=True, help="Clear the stored declarative mailbox defaults."
)
@click.option(
    "--mode",
    type=click.Choice(RUN_MODES),
    default=None,
    help="Persist the run mode for launches from this profile.",
)
@click.option("--clear-mode", is_flag=True, help="Clear the stored run mode.")
@click.option(
    "--tmux-server", type=click.Choice(TMUX_SERVER_MODES), help="Store a tmux server mode."
)
@click.option("--tmux-socket-path", help="Store the absolute path for `--tmux-server socket`.")
@click.option("--clear-tmux-server", is_flag=True, help="Clear the stored tmux server selector.")
@click.option(
    "--headless-display-style",
    type=click.Choice(HEADLESS_DISPLAY_STYLES),
    default=None,
    help="Persist the live pane style for headless launches.",
)
@click.option(
    "--clear-headless-display-style",
    is_flag=True,
    help="Clear the stored headless live pane style.",
)
@click.option(
    "--headless-display-detail",
    type=click.Choice(HEADLESS_DISPLAY_DETAILS),
    default=None,
    help="Persist the live pane detail for headless launches.",
)
@click.option(
    "--clear-headless-display-detail",
    is_flag=True,
    help="Clear the stored headless live pane detail.",
)
@click.option("--no-gateway", is_flag=True, help="Persist gateway auto-attach disabled.")
@click.option(
    "--managed-header/--no-managed-header",
    "managed_header",
    default=None,
    help="Persist managed prompt header policy for launches from this profile.",
)
@click.option(
    "--clear-managed-header",
    is_flag=True,
    help="Clear the stored managed prompt header policy back to inherit.",
)
@click.option(
    "--managed-header-section",
    "managed_header_section",
    multiple=True,
    metavar="SECTION=STATE",
    help="Persist or replace one managed-header section policy (`enabled` or `disabled`).",
)
@click.option(
    "--clear-managed-header-section",
    "clear_managed_header_section",
    multiple=True,
    metavar="SECTION",
    help="Clear one stored managed-header section policy entry.",
)
@click.option(
    "--clear-managed-header-sections",
    is_flag=True,
    help="Clear all stored managed-header section policy entries.",
)
@click.option(
    "--gateway-port",
    type=click.IntRange(1, 65535),
    default=None,
    help="Persist one fixed loopback gateway port for launches from this profile.",
)
@click.option(
    "--relaunch-chat-session-mode",
    type=click.Choice(_RELAUNCH_CHAT_SESSION_MODES),
    default=None,
    help="Persist relaunch chat-session policy override: new, tool_last_or_new, or exact.",
)
@click.option(
    "--relaunch-chat-session-id",
    default=None,
    help="Persist provider chat-session id for relaunch when mode is exact.",
)
@click.option(
    "--clear-relaunch-chat-session",
    is_flag=True,
    help="Clear the stored relaunch chat-session policy.",
)
@click.option(
    "--prompt-overlay-mode",
    type=click.Choice(("append", "replace")),
    default=None,
    help="Optional prompt-overlay mode override.",
)
@click.option("--prompt-overlay-text", default=None, help="Inline prompt-overlay text override.")
@click.option(
    "--prompt-overlay-file",
    type=click.Path(path_type=Path, exists=True, file_okay=True, dir_okay=False),
    default=None,
    help="Path to a prompt-overlay text file.",
)
@click.option("--clear-prompt-overlay", is_flag=True, help="Clear the stored prompt overlay.")
@click.option(
    "--gateway-mail-notifier-appendix-text",
    default=None,
    help="Default runtime guidance appended to mail-notifier prompts for launches from this profile.",
)
@click.option(
    "--clear-gateway-mail-notifier-appendix",
    is_flag=True,
    help="Clear the stored mail-notifier appendix default.",
)
@click.option("--memo-seed-text", default=None, help="Inline profile memo seed text.")
@click.option(
    "--memo-seed-file",
    type=click.Path(path_type=Path, exists=True, file_okay=True, dir_okay=False),
    default=None,
    help="Path to a Markdown memo-seed file.",
)
@click.option(
    "--memo-seed-dir",
    type=click.Path(path_type=Path, exists=True, file_okay=False, dir_okay=True),
    default=None,
    help="Path to a memo-shaped seed directory containing `houmao-memo.md` and/or `pages/`.",
)
@click.option("--clear-memo-seed", is_flag=True, help="Clear the stored memo seed.")
@click.option("--tool-params", metavar="JSON-OR-@PATH", help="Per-tool parameters for this layer.")
@click.option("--clear-tool-params", is_flag=True, help="Clear stored per-tool parameters.")
def set_easy_profile_command(
    name: str,
    agent_name: str | None,
    clear_agent_name: bool,
    agent_id: str | None,
    clear_agent_id: bool,
    workdir: str | None,
    clear_workdir: bool,
    auth: str | None,
    clear_auth: bool,
    model: str | None,
    clear_model: bool,
    reasoning_level: int | None,
    clear_reasoning_level: bool,
    prompt_mode: str | None,
    clear_prompt_mode: bool,
    env_set: tuple[str, ...],
    clear_env: bool,
    system_skill_sets: tuple[str, ...],
    system_skills: tuple[str, ...],
    system_skills_mode: str | None,
    no_system_skills: bool,
    clear_system_skills: bool,
    add_registered_skill: tuple[str, ...],
    remove_registered_skill: tuple[str, ...],
    add_private_skill: tuple[Path, ...],
    add_private_skill_symlink: tuple[Path, ...],
    remove_private_skill: tuple[Path, ...],
    mail_transport: str | None,
    mail_principal_id: str | None,
    mail_address: str | None,
    mail_root: str | None,
    mail_base_url: str | None,
    mail_jmap_url: str | None,
    mail_management_url: str | None,
    clear_mailbox: bool,
    mode: RunMode | None,
    clear_mode: bool,
    no_gateway: bool,
    managed_header: bool | None,
    clear_managed_header: bool,
    managed_header_section: tuple[str, ...],
    clear_managed_header_section: tuple[str, ...],
    clear_managed_header_sections: bool,
    gateway_port: int | None,
    relaunch_chat_session_mode: str | None,
    relaunch_chat_session_id: str | None,
    clear_relaunch_chat_session: bool,
    prompt_overlay_mode: str | None,
    prompt_overlay_text: str | None,
    prompt_overlay_file: Path | None,
    clear_prompt_overlay: bool,
    gateway_mail_notifier_appendix_text: str | None,
    clear_gateway_mail_notifier_appendix: bool,
    memo_seed_text: str | None,
    memo_seed_file: Path | None,
    memo_seed_dir: Path | None,
    clear_memo_seed: bool,
    tool_params: str | None = None,
    clear_tool_params: bool = False,
    tmux_server: TmuxServerMode | None = None,
    tmux_socket_path: str | None = None,
    clear_tmux_server: bool = False,
    headless_display_style: HeadlessDisplayStyle | None = None,
    headless_display_detail: HeadlessDisplayDetail | None = None,
    clear_headless_display_style: bool = False,
    clear_headless_display_detail: bool = False,
) -> None:
    """Update one specialist-backed project profile."""

    overlay = _ensure_project_overlay()
    profile_name = _require_non_empty_name(name, field_name="--name")
    payload = _store_launch_profile_from_cli(
        overlay=overlay,
        profile_name=profile_name,
        profile_lane="easy_profile",
        source_kind="specialist",
        source_name=_load_launch_profile_or_click(
            overlay=overlay,
            name=profile_name,
            expected_lane="easy_profile",
            action="set",
        ).entry.source_name,
        operation="patch",
        agent_name=agent_name,
        agent_id=agent_id,
        workdir=workdir,
        auth=auth,
        model=model,
        reasoning_level=reasoning_level,
        tool_params=tool_params,
        clear_tool_params=clear_tool_params,
        prompt_mode=prompt_mode,
        env_set=env_set,
        system_skill_sets=system_skill_sets,
        system_skills=system_skills,
        system_skills_mode=system_skills_mode,
        no_system_skills=no_system_skills,
        clear_system_skills=clear_system_skills,
        add_registered_skill=add_registered_skill,
        remove_registered_skill=remove_registered_skill,
        add_private_skill=add_private_skill,
        add_private_skill_symlink=add_private_skill_symlink,
        remove_private_skill=remove_private_skill,
        mail_transport=mail_transport,
        mail_principal_id=mail_principal_id,
        mail_address=mail_address,
        mail_root=mail_root,
        mail_base_url=mail_base_url,
        mail_jmap_url=mail_jmap_url,
        mail_management_url=mail_management_url,
        mode=mode,
        clear_mode=clear_mode,
        tmux_server=tmux_server,
        tmux_socket_path=tmux_socket_path,
        clear_tmux_server=clear_tmux_server,
        headless_display_style=headless_display_style,
        headless_display_detail=headless_display_detail,
        clear_headless_display_style=clear_headless_display_style,
        clear_headless_display_detail=clear_headless_display_detail,
        no_gateway=no_gateway,
        managed_header=managed_header,
        clear_managed_header=clear_managed_header,
        managed_header_section=managed_header_section,
        clear_managed_header_section=clear_managed_header_section,
        clear_managed_header_sections=clear_managed_header_sections,
        gateway_port=gateway_port,
        relaunch_chat_session_mode=relaunch_chat_session_mode,
        relaunch_chat_session_id=relaunch_chat_session_id,
        clear_relaunch_chat_session=clear_relaunch_chat_session,
        prompt_overlay_mode=prompt_overlay_mode,
        prompt_overlay_text=prompt_overlay_text,
        prompt_overlay_file=prompt_overlay_file,
        clear_prompt_overlay=clear_prompt_overlay,
        memo_seed_text=memo_seed_text,
        memo_seed_file=memo_seed_file,
        memo_seed_dir=memo_seed_dir,
        clear_memo_seed=clear_memo_seed,
        gateway_mail_notifier_appendix_text=gateway_mail_notifier_appendix_text,
        clear_gateway_mail_notifier_appendix=clear_gateway_mail_notifier_appendix,
        clear_mailbox=clear_mailbox,
        clear_env=clear_env,
        clear_agent_name=clear_agent_name,
        clear_agent_id=clear_agent_id,
        clear_workdir=clear_workdir,
        clear_auth=clear_auth,
        clear_model=clear_model,
        clear_reasoning_level=clear_reasoning_level,
        clear_prompt_mode=clear_prompt_mode,
    )
    emit(payload)


@easy_profile_group.command(name="list")
def list_easy_profiles_command() -> None:
    """List persisted project-local project profiles."""

    overlay = _resolve_existing_project_overlay()
    resolved_profiles = list_resolved_launch_profiles(overlay=overlay)
    profiles = [
        _launch_profile_payload_from_resolved(overlay=overlay, resolved=profile)
        for profile in resolved_profiles
        if profile.entry.profile_lane == "easy_profile"
    ]
    payload: dict[str, object] = {"project_root": str(overlay.project_root), "profiles": profiles}
    if not profiles:
        explicit_profile_count = sum(
            1 for profile in resolved_profiles if profile.entry.profile_lane == "launch_profile"
        )
        if explicit_profile_count > 0:
            profile_label = "profile" if explicit_profile_count == 1 else "profiles"
            payload["note"] = (
                "No project profiles found. "
                f"Found {explicit_profile_count} native launch {profile_label} in this overlay; "
                "use `houmao-mgr internals native-agent launch-dossiers list`."
            )
    emit(payload)


@easy_profile_group.command(name="get")
@click.option("--name", required=True, help="Project profile name.")
def get_easy_profile_command(name: str) -> None:
    """Inspect one persisted project profile definition."""

    overlay = _resolve_existing_project_overlay()
    emit(
        _launch_profile_payload(
            overlay=overlay,
            profile_name=_require_non_empty_name(name, field_name="--name"),
            expected_lane="easy_profile",
            action="get",
        )
    )


@easy_profile_group.command(name="remove")
@click.option("--name", required=True, help="Project profile name.")
def remove_easy_profile_command(name: str) -> None:
    """Remove one persisted project profile definition."""

    overlay = _resolve_existing_project_overlay()
    profile_name = _require_non_empty_name(name, field_name="--name")
    _load_launch_profile_or_click(
        overlay=overlay,
        name=profile_name,
        expected_lane="easy_profile",
        action="remove",
    )
    try:
        metadata_path = remove_profile_metadata(overlay=overlay, name=profile_name)
    except FileNotFoundError as exc:
        raise click.ClickException(str(exc)) from exc
    emit(
        {
            "project_root": str(overlay.project_root),
            "name": profile_name,
            "removed": True,
            "metadata_path": str(metadata_path),
            "path": str(
                (overlay.agents_root / "launch-profiles" / f"{profile_name}.yaml").resolve()
            ),
        }
    )


@easy_project_group.group(name="specialist")
def easy_specialist_group() -> None:
    """Manage high-level specialist definitions compiled into `.houmao/agents/`."""


@easy_specialist_group.command(name="create", cls=KimiConfigCredentialCommand)
@click.option("--name", required=True, help="Specialist name.")
@click.option("--system-prompt", default=None, help="Inline system prompt content.")
@click.option(
    "--system-prompt-file",
    type=click.Path(path_type=Path, exists=True, file_okay=True, dir_okay=False),
    default=None,
    help="Path to a Markdown system prompt file.",
)
@click.option(
    "--tool",
    "tool_name",
    required=True,
    type=click.Choice(_SUPPORTED_PROJECT_TOOLS),
    help="Tool lane for the specialist.",
)
@click.option("--setup", default="default", show_default=True, help="Preset setup name.")
@click.option("--credential", default=None, help="Credential bundle name.")
@click.option("--api-key", default=None, help="Common API key input for the selected tool.")
@click.option(
    "--base-url", default=None, help="Common base URL input for the selected tool when supported."
)
@click.option("--claude-auth-token", default=None, help="Optional Claude auth token input.")
@click.option("--claude-oauth-token", default=None, help="Optional Claude OAuth token input.")
@click.option("--model", default=None, help="Optional launch-owned default model name.")
@click.option(
    "--reasoning-level",
    type=click.IntRange(min=0),
    default=None,
    help="Optional launch-owned tool/model-specific reasoning preset index (>=0).",
)
@click.option(
    "--claude-model",
    default=None,
    help="Compatibility alias for `--model` on Claude specialists.",
)
@click.option(
    "--claude-state-template-file",
    type=click.Path(path_type=Path, exists=True, file_okay=True, dir_okay=False),
    default=None,
    help="Optional Claude bootstrap state template JSON file (not a credential).",
)
@click.option(
    "--claude-config-dir",
    type=click.Path(path_type=Path, exists=True, file_okay=False, dir_okay=True),
    default=None,
    help=(
        "Optional Claude config dir to import vendor login state from "
        "(`.credentials.json` plus companion `.claude.json` when present)."
    ),
)
@click.option("--codex-org-id", default=None, help="Optional Codex org id input.")
@click.option(
    "--codex-auth-json",
    type=click.Path(path_type=Path, exists=True, file_okay=True, dir_okay=False),
    default=None,
    help="Optional Codex `auth.json` file.",
)
@click.option(
    "--kimi-config-toml",
    type=click.Path(path_type=Path, exists=True, file_okay=True, dir_okay=False),
    default=None,
    help="Optional Kimi `config.toml` file.",
)
@click.option(
    "--kimi-credential-json",
    type=click.Path(path_type=Path, exists=True, file_okay=True, dir_okay=False),
    default=None,
    help="Optional Kimi `credentials/kimi-code.json` file.",
)
@click.option(
    "--kimi-code-home",
    type=click.Path(path_type=Path, exists=True, file_okay=False, dir_okay=True),
    default=None,
    help="Optional Kimi Code home to import `config.toml` and `credentials/kimi-code.json` from.",
)
@click.option(
    "--skill",
    "skill_names",
    multiple=True,
    help="Repeatable registered project skill name to bind.",
)
@click.option(
    "--with-skill",
    "skill_dirs",
    multiple=True,
    type=click.Path(path_type=Path, exists=True, file_okay=False, dir_okay=True),
    help="Repeatable skill directory to register in the project skill registry and bind without mutating the source directory.",
)
@click.option(
    "--env-set",
    "env_set",
    multiple=True,
    help="Repeatable persistent specialist env record (`NAME=value`).",
)
@click.option(
    "--system-skill-set",
    "system_skill_sets",
    multiple=True,
    hidden=True,
    help="Obsolete selector; use --system-skill-pack admin or --system-skill-pack agent.",
)
@click.option(
    "--system-skill-pack",
    "system_skills",
    multiple=True,
    help="Add one complete Houmao actor pack",
)
@click.option(
    "--system-skills-mode",
    type=click.Choice(("default", "extend", "replace", "none")),
    default=None,
    help="Persist specialist-owned managed system-skill policy.",
)
@click.option(
    "--no-system-skills",
    is_flag=True,
    help="Persist disabled managed system-skill installation for this specialist.",
)
@click.option(
    "--clear-system-skills",
    is_flag=True,
    help="Clear stored managed system-skill policy on an existing specialist.",
)
@click.option(
    "--no-unattended",
    is_flag=True,
    help="Persist `launch.prompt_mode: as_is` instead of the easy unattended default.",
)
@overwrite_confirm_option
@click.option("--tool-params", metavar="JSON-OR-@PATH", help="Per-tool parameters for this layer.")
def create_easy_specialist_command(
    name: str,
    system_prompt: str | None,
    system_prompt_file: Path | None,
    tool_name: str,
    setup: str,
    credential: str | None,
    api_key: str | None,
    base_url: str | None,
    claude_auth_token: str | None,
    claude_oauth_token: str | None,
    model: str | None,
    reasoning_level: int | None,
    claude_model: str | None,
    claude_state_template_file: Path | None,
    claude_config_dir: Path | None,
    codex_org_id: str | None,
    codex_auth_json: Path | None,
    kimi_config_toml: Path | None,
    kimi_credential_json: Path | None,
    kimi_code_home: Path | None,
    skill_names: tuple[str, ...],
    skill_dirs: tuple[Path, ...],
    env_set: tuple[str, ...],
    system_skill_sets: tuple[str, ...],
    system_skills: tuple[str, ...],
    system_skills_mode: str | None,
    no_system_skills: bool,
    clear_system_skills: bool,
    no_unattended: bool,
    yes: bool,
    tool_params: str | None = None,
) -> None:
    """Create one project-local specialist and compile it into the canonical tree."""

    if tool_name == "kimi" and base_url is not None:
        raise click.ClickException(
            "For Kimi, set providers.<provider>.base_url in --kimi-config-toml."
        )
    resolved_tool_params = _tool_params_or_click(
        tool_name, tool_params, source="specialist tool_params"
    )
    if tool_name == "hermes" and base_url is not None:
        if "base_url" in resolved_tool_params:
            raise click.ClickException(
                "Select the Hermes endpoint once through --base-url or --tool-params."
            )
        resolved_tool_params = _tool_params_or_click(
            tool_name, json.dumps({"base_url": base_url}), source="specialist --base-url"
        )
    overlay = _ensure_project_overlay()
    specialist_name = _require_non_empty_name(name, field_name="--name")
    credential_name = (
        _require_non_empty_name(credential, field_name="--credential")
        if credential is not None
        else f"{specialist_name}-creds"
    )
    replace_conflict = _validate_specialist_create_inputs(
        overlay=overlay,
        specialist_name=specialist_name,
        system_prompt=system_prompt,
        system_prompt_file=system_prompt_file,
    )
    existing_specialist = (
        load_specialist(overlay=overlay, name=specialist_name)
        if ProjectCatalog.from_overlay(overlay).specialist_exists(specialist_name)
        else None
    )
    if replace_conflict is not None:
        confirm_destructive_action(
            prompt=(
                f"Replace specialist `{specialist_name}` and regenerate its managed prompt/preset?"
            ),
            yes=yes,
            non_interactive_message=(
                f"Specialist `{specialist_name}` already exists ({replace_conflict}). "
                "Rerun with `--yes` to replace it non-interactively."
            ),
            cancelled_message="Specialist replacement cancelled.",
        )
    prompt_text = _resolve_system_prompt_text(
        system_prompt=system_prompt,
        system_prompt_file=system_prompt_file,
    )
    catalog = ProjectCatalog.from_overlay(overlay)
    bound_skill_names = list(
        _resolve_registered_project_skill_names_or_click(
            catalog=catalog,
            skill_names=skill_names,
            field_name="--skill",
        )
    )
    bound_skill_names.extend(
        _register_project_skills_from_directories_or_click(
            overlay=overlay,
            catalog=catalog,
            skill_dirs=skill_dirs,
        )
    )
    resolved_skill_names = tuple(_deduplicate_names(bound_skill_names))
    setup_name = _require_non_empty_name(setup, field_name="--setup")
    setup_path = _tool_setup_path(overlay=overlay, tool=tool_name, name=setup_name)
    if not setup_path.is_dir():
        raise click.ClickException(f"Setup bundle not found: {setup_path}")
    adapter = _load_overlay_tool_adapter(overlay=overlay, tool=tool_name)
    persistent_env_records = _parse_specialist_env_records_or_click(
        adapter=adapter,
        env_set=env_set,
    )
    system_skill_policy_supplied, system_skill_policy_payload = (
        _resolve_system_skill_policy_payload_or_click(
            system_skill_sets=system_skill_sets,
            system_skills=system_skills,
            system_skills_mode=system_skills_mode,
            no_system_skills=no_system_skills,
            clear_system_skills=clear_system_skills,
            allowed_modes=SOURCE_SYSTEM_SKILL_POLICY_MODES,
            default_mode="default",
            clear_allowed=False,
            source_label="project specialist create --system-skills",
        )
    )
    if model is not None and claude_model is not None:
        raise click.ClickException("`--model` cannot be combined with `--claude-model`.")
    if claude_model is not None and tool_name != "claude":
        raise click.ClickException("`--claude-model` is only supported with `--tool claude`.")
    resolved_model_name = _resolve_model_name_or_click(model or claude_model)
    resolved_model_config = _build_model_config_or_click(
        model_name=resolved_model_name,
        reasoning_level=reasoning_level,
    )
    auth_result = ensure_specialist_credential_bundle(
        overlay=overlay,
        tool=tool_name,
        credential_name=credential_name,
        api_key=api_key,
        base_url=base_url,
        claude_auth_token=claude_auth_token,
        claude_oauth_token=claude_oauth_token,
        claude_state_template_file=claude_state_template_file,
        claude_config_dir=claude_config_dir,
        codex_org_id=codex_org_id,
        codex_auth_json=codex_auth_json,
        kimi_config_toml=kimi_config_toml,
        kimi_credential_json=kimi_credential_json,
        kimi_code_home=kimi_code_home,
    )
    prompt_mode = (
        "as_is"
        if no_unattended or tool_name not in {"claude", "codex", "kimi", "dsh", "hermes"}
        else "unattended"
    )
    launch_mapping: dict[str, Any] = {"prompt_mode": prompt_mode}
    model_payload = _model_mapping_payload(resolved_model_config)
    if model_payload is not None:
        launch_mapping["model"] = model_payload
    if persistent_env_records:
        launch_mapping["env_records"] = dict(persistent_env_records)
    if system_skill_policy_supplied and system_skill_policy_payload:
        launch_mapping["system_skills"] = dict(system_skill_policy_payload)
    auth_profile = _load_auth_profile_or_click(
        overlay=overlay,
        tool=tool_name,
        name=credential_name,
    )

    role_root = _role_root(overlay=overlay, role_name=specialist_name)
    preset_name = _canonical_preset_name(
        role_name=specialist_name,
        tool=tool_name,
        setup=setup_name,
    )
    if replace_conflict is not None:
        _prepare_specialist_projection_for_replace(
            role_root=role_root,
            preset_path=(
                existing_specialist.resolved_preset_path(overlay)
                if existing_specialist is not None
                else _preset_path(overlay=overlay, preset_name=preset_name)
            ),
        )
    system_prompt_path = _write_role_prompt(
        role_root=role_root,
        prompt_text=prompt_text,
        overwrite=replace_conflict is not None,
    )
    preset_path = _write_named_preset(
        overlay=overlay,
        preset_name=preset_name,
        role_name=specialist_name,
        tool=tool_name,
        setup=setup_name,
        skills=list(resolved_skill_names),
        auth=credential_name,
        prompt_mode=prompt_mode,
        model_config=resolved_model_config,
        env_records=persistent_env_records,
        system_skills=system_skill_policy_payload if system_skill_policy_payload else None,
        overwrite=replace_conflict is not None,
        tool_params=resolved_tool_params,
    )
    metadata = catalog.store_specialist(
        name=specialist_name,
        preset_name=preset_name,
        tool=tool_name,
        provider=TOOL_PROVIDER_MAP[tool_name],
        auth_profile=auth_profile,
        role_name=specialist_name,
        setup_name=setup_name,
        prompt_path=system_prompt_path,
        skill_names=resolved_skill_names,
        setup_path=setup_path,
        launch_mapping=launch_mapping,
        tool_params=resolved_tool_params,
        mailbox_mapping=None,
        extra_mapping=None,
    )
    materialize_project_agent_catalog_projection(overlay)
    metadata_path = metadata.metadata_path or overlay.catalog_path
    payload: dict[str, object] = {
        "project_root": str(overlay.project_root),
        "specialist": specialist_name,
        "tool": tool_name,
        "setup": setup_name,
        "provider": metadata.provider,
        "credential": credential_name,
        "launch": dict(launch_mapping),
        "metadata_path": str(metadata_path),
        "generated": {
            "role_prompt": str(system_prompt_path),
            "preset": str(preset_path),
            "auth": str(auth_profile.resolved_projection_path(overlay)),
            "skills": [str(path) for path in metadata.resolved_canonical_skill_paths(overlay)],
        },
        "auth_result": auth_result,
    }
    if system_skill_policy_payload:
        payload["system_skills"] = dict(system_skill_policy_payload)
    emit(payload)


def _has_specialist_set_updates(
    *,
    system_prompt: str | None,
    system_prompt_file: Path | None,
    clear_system_prompt: bool,
    setup: str | None,
    credential: str | None,
    prompt_mode: str | None,
    clear_prompt_mode: bool,
    model: str | None,
    clear_model: bool,
    reasoning_level: int | None,
    clear_reasoning_level: bool,
    env_set: tuple[str, ...],
    clear_env: bool,
    system_skill_sets: tuple[str, ...],
    system_skills: tuple[str, ...],
    system_skills_mode: str | None,
    no_system_skills: bool,
    clear_system_skills: bool,
    skill_dirs: tuple[Path, ...],
    add_skill_names: tuple[str, ...],
    remove_skill_names: tuple[str, ...],
    clear_skills: bool,
) -> bool:
    """Return whether a specialist patch command requested any mutation."""

    return any(
        (
            system_prompt is not None,
            system_prompt_file is not None,
            clear_system_prompt,
            setup is not None,
            credential is not None,
            prompt_mode is not None,
            clear_prompt_mode,
            model is not None,
            clear_model,
            reasoning_level is not None,
            clear_reasoning_level,
            bool(env_set),
            clear_env,
            bool(system_skill_sets),
            bool(system_skills),
            system_skills_mode is not None,
            no_system_skills,
            clear_system_skills,
            bool(skill_dirs),
            bool(add_skill_names),
            bool(remove_skill_names),
            clear_skills,
        )
    )


def _resolve_specialist_set_prompt_path(
    *,
    overlay: HoumaoProjectOverlay,
    specialist: SpecialistMetadata,
    system_prompt: str | None,
    system_prompt_file: Path | None,
    clear_system_prompt: bool,
) -> Path:
    """Resolve the prompt file source for one specialist patch."""

    if clear_system_prompt and (system_prompt is not None or system_prompt_file is not None):
        raise click.ClickException(
            "`--clear-system-prompt` cannot be combined with `--system-prompt` or "
            "`--system-prompt-file`."
        )
    if clear_system_prompt:
        return _write_role_prompt(
            role_root=_role_root(overlay=overlay, role_name=specialist.role_name),
            prompt_text="",
            overwrite=True,
        )
    if system_prompt is not None or system_prompt_file is not None:
        return _write_role_prompt(
            role_root=_role_root(overlay=overlay, role_name=specialist.role_name),
            prompt_text=_resolve_system_prompt_text(
                system_prompt=system_prompt,
                system_prompt_file=system_prompt_file,
            ),
            overwrite=True,
        )
    prompt_path = specialist.resolved_system_prompt_path(overlay)
    if not prompt_path.is_file():
        raise click.ClickException(f"Specialist prompt projection was not found: {prompt_path}")
    return prompt_path


def _deduplicate_names(names: list[str]) -> list[str]:
    """Return unique non-empty names while preserving operator order."""

    result: list[str] = []
    seen: set[str] = set()
    for raw_name in names:
        name = raw_name.strip()
        if not name:
            continue
        if name in seen:
            continue
        seen.add(name)
        result.append(name)
    return result


def _resolve_registered_project_skill_names_or_click(
    *,
    catalog: ProjectCatalog,
    skill_names: tuple[str, ...],
    field_name: str,
) -> tuple[str, ...]:
    """Resolve one ordered set of registered project skill names."""

    resolved_names = _deduplicate_names(
        [_require_non_empty_name(raw_name, field_name=field_name) for raw_name in skill_names]
    )
    missing = [
        skill_name for skill_name in resolved_names if not catalog.project_skill_exists(skill_name)
    ]
    if missing:
        joined = ", ".join(missing)
        raise click.ClickException(f"Project skill(s) were not found: {joined}")
    return tuple(resolved_names)


def _register_project_skills_from_directories_or_click(
    *,
    overlay: HoumaoProjectOverlay,
    catalog: ProjectCatalog,
    skill_dirs: tuple[Path, ...],
) -> tuple[str, ...]:
    """Register one ordered set of skill directories in copy mode."""

    registered_names: list[str] = []
    for skill_dir in skill_dirs:
        source_dir = skill_dir.resolve()
        if not (source_dir / "SKILL.md").is_file():
            raise click.ClickException(f"Skill directory must contain `SKILL.md`: {source_dir}")
        try:
            metadata = catalog.ensure_project_skill_from_source(
                name=source_dir.name,
                source_path=source_dir,
                mode="copy",
            )
        except (FileNotFoundError, ValueError) as exc:
            raise click.ClickException(str(exc)) from exc
        registered_names.append(metadata.name)
    return tuple(_deduplicate_names(registered_names))


def _resolve_specialist_set_skill_names(
    *,
    overlay: HoumaoProjectOverlay,
    specialist: SpecialistMetadata,
    skill_dirs: tuple[Path, ...],
    add_skill_names: tuple[str, ...],
    remove_skill_names: tuple[str, ...],
    clear_skills: bool,
) -> tuple[str, ...]:
    """Resolve registered project skill names for one specialist patch."""

    catalog = ProjectCatalog.from_overlay(overlay)
    skill_names = [] if clear_skills else list(specialist.skills)
    for raw_name in remove_skill_names:
        remove_name = _require_non_empty_name(raw_name, field_name="--remove-skill")
        skill_names = [name for name in skill_names if name != remove_name]
    for raw_name in add_skill_names:
        skill_names.append(_require_non_empty_name(raw_name, field_name="--add-skill"))
    skill_names.extend(
        _register_project_skills_from_directories_or_click(
            overlay=overlay,
            catalog=catalog,
            skill_dirs=skill_dirs,
        )
    )
    return _resolve_registered_project_skill_names_or_click(
        catalog=catalog,
        skill_names=tuple(skill_names),
        field_name="--add-skill",
    )


def _load_specialist_auth_profile_by_id_or_click(
    *,
    catalog: ProjectCatalog,
    specialist: SpecialistMetadata,
) -> AuthProfileCatalogEntry:
    """Load the specialist's current auth profile."""

    try:
        return catalog.load_auth_profile_by_id(specialist.auth_profile_id)
    except FileNotFoundError as exc:
        raise click.ClickException(str(exc)) from exc


def _specialist_model_fields(launch_mapping: dict[str, Any]) -> tuple[str | None, int | None]:
    """Return stored model name and reasoning level from a launch mapping."""

    raw_model = launch_mapping.get("model")
    if not isinstance(raw_model, dict):
        return None, None
    raw_name = raw_model.get("name")
    model_name = raw_name.strip() if isinstance(raw_name, str) and raw_name.strip() else None
    raw_reasoning = raw_model.get("reasoning")
    raw_level = raw_reasoning.get("level") if isinstance(raw_reasoning, dict) else None
    if raw_level is None:
        return model_name, None
    try:
        return model_name, int(raw_level)
    except (TypeError, ValueError) as exc:
        raise click.ClickException(
            f"Specialist stores invalid launch.model.reasoning.level {raw_level!r}."
        ) from exc


def _resolve_specialist_set_launch_mapping(
    *,
    overlay: HoumaoProjectOverlay,
    specialist: SpecialistMetadata,
    prompt_mode: str | None,
    clear_prompt_mode: bool,
    model: str | None,
    clear_model: bool,
    reasoning_level: int | None,
    clear_reasoning_level: bool,
    env_set: tuple[str, ...],
    clear_env: bool,
    system_skill_sets: tuple[str, ...],
    system_skills: tuple[str, ...],
    system_skills_mode: str | None,
    no_system_skills: bool,
    clear_system_skills: bool,
) -> dict[str, Any]:
    """Resolve launch payload updates for one specialist patch."""

    if prompt_mode is not None and clear_prompt_mode:
        raise click.ClickException("`--prompt-mode` cannot be combined with `--clear-prompt-mode`.")
    if model is not None and clear_model:
        raise click.ClickException("`--model` cannot be combined with `--clear-model`.")
    if reasoning_level is not None and clear_reasoning_level:
        raise click.ClickException(
            "`--reasoning-level` cannot be combined with `--clear-reasoning-level`."
        )
    if env_set and clear_env:
        raise click.ClickException("`--env-set` cannot be combined with `--clear-env`.")
    system_skill_policy_supplied, system_skill_policy_payload = (
        _resolve_system_skill_policy_payload_or_click(
            system_skill_sets=system_skill_sets,
            system_skills=system_skills,
            system_skills_mode=system_skills_mode,
            no_system_skills=no_system_skills,
            clear_system_skills=clear_system_skills,
            allowed_modes=SOURCE_SYSTEM_SKILL_POLICY_MODES,
            default_mode="default",
            clear_allowed=True,
            source_label="project specialist set --system-skills",
        )
    )

    launch_mapping = dict(specialist.launch_payload)
    if system_skill_policy_supplied:
        if system_skill_policy_payload:
            launch_mapping["system_skills"] = dict(system_skill_policy_payload)
        else:
            launch_mapping.pop("system_skills", None)
    if clear_prompt_mode:
        launch_mapping.pop("prompt_mode", None)
    elif prompt_mode is not None:
        launch_mapping["prompt_mode"] = prompt_mode

    if any((model is not None, clear_model, reasoning_level is not None, clear_reasoning_level)):
        current_model_name, current_reasoning_level = _specialist_model_fields(launch_mapping)
        model_config = _merge_model_config_for_storage(
            current_name=current_model_name,
            current_reasoning_level=current_reasoning_level,
            model_name=_resolve_model_name_or_click(model),
            reasoning_level=reasoning_level,
            clear_model=clear_model,
            clear_reasoning_level=clear_reasoning_level,
        )
        model_payload = _model_mapping_payload(model_config)
        if model_payload is None:
            launch_mapping.pop("model", None)
        else:
            launch_mapping["model"] = model_payload

    if clear_env:
        launch_mapping.pop("env_records", None)
    elif env_set:
        adapter = _load_overlay_tool_adapter(overlay=overlay, tool=specialist.tool)
        launch_mapping["env_records"] = _parse_launch_profile_env_records_or_click(
            adapter=adapter,
            env_set=env_set,
            source_label="project specialist set --env-set",
        )
    return launch_mapping


def _store_specialist_patch_from_cli(
    *,
    overlay: HoumaoProjectOverlay,
    specialist: SpecialistMetadata,
    system_prompt: str | None,
    system_prompt_file: Path | None,
    clear_system_prompt: bool,
    setup: str | None,
    credential: str | None,
    prompt_mode: str | None,
    clear_prompt_mode: bool,
    model: str | None,
    clear_model: bool,
    reasoning_level: int | None,
    clear_reasoning_level: bool,
    env_set: tuple[str, ...],
    clear_env: bool,
    system_skill_sets: tuple[str, ...],
    system_skills: tuple[str, ...],
    system_skills_mode: str | None,
    no_system_skills: bool,
    clear_system_skills: bool,
    skill_dirs: tuple[Path, ...],
    add_skill_names: tuple[str, ...],
    remove_skill_names: tuple[str, ...],
    clear_skills: bool,
    tool_params: dict[str, Any],
) -> tuple[SpecialistMetadata, Path | None]:
    """Apply one specialist patch to the catalog and return the updated metadata."""

    materialize_project_agent_catalog_projection(overlay)
    catalog = ProjectCatalog.from_overlay(overlay)
    old_preset_path = specialist.resolved_preset_path(overlay)
    prompt_path = _resolve_specialist_set_prompt_path(
        overlay=overlay,
        specialist=specialist,
        system_prompt=system_prompt,
        system_prompt_file=system_prompt_file,
        clear_system_prompt=clear_system_prompt,
    )
    skill_names = _resolve_specialist_set_skill_names(
        overlay=overlay,
        specialist=specialist,
        skill_dirs=skill_dirs,
        add_skill_names=add_skill_names,
        remove_skill_names=remove_skill_names,
        clear_skills=clear_skills,
    )
    setup_name = (
        _require_non_empty_name(setup, field_name="--setup")
        if setup is not None
        else specialist.setup_name
    )
    setup_path = _tool_setup_path(overlay=overlay, tool=specialist.tool, name=setup_name)
    if not setup_path.is_dir():
        raise click.ClickException(f"Setup bundle not found: {setup_path}")
    credential_name = (
        _require_non_empty_name(credential, field_name="--credential")
        if credential is not None
        else specialist.credential_name
    )
    auth_profile = (
        _load_auth_profile_or_click(overlay=overlay, tool=specialist.tool, name=credential_name)
        if credential is not None
        else _load_specialist_auth_profile_by_id_or_click(
            catalog=catalog,
            specialist=specialist,
        )
    )
    launch_mapping = _resolve_specialist_set_launch_mapping(
        overlay=overlay,
        specialist=specialist,
        prompt_mode=prompt_mode,
        clear_prompt_mode=clear_prompt_mode,
        model=model,
        clear_model=clear_model,
        reasoning_level=reasoning_level,
        clear_reasoning_level=clear_reasoning_level,
        env_set=env_set,
        clear_env=clear_env,
        system_skill_sets=system_skill_sets,
        system_skills=system_skills,
        system_skills_mode=system_skills_mode,
        no_system_skills=no_system_skills,
        clear_system_skills=clear_system_skills,
    )
    metadata = catalog.store_specialist(
        name=specialist.name,
        preset_name=_canonical_preset_name(
            role_name=specialist.role_name,
            tool=specialist.tool,
            setup=setup_name,
        ),
        tool=specialist.tool,
        provider=specialist.provider,
        auth_profile=auth_profile,
        role_name=specialist.role_name,
        setup_name=setup_name,
        prompt_path=prompt_path,
        skill_names=skill_names,
        setup_path=setup_path,
        launch_mapping=launch_mapping,
        tool_params=tool_params,
        mailbox_mapping=specialist.mailbox_payload,
        extra_mapping=specialist.extra_payload,
    )
    removed_old_preset_path = (
        old_preset_path if metadata.preset_name != specialist.preset_name else None
    )
    materialize_project_agent_catalog_projection(overlay)
    if removed_old_preset_path is not None:
        removed_old_preset_path.unlink(missing_ok=True)
    return metadata, removed_old_preset_path


@easy_specialist_group.command(name="set")
@click.option("--name", required=True, help="Specialist name.")
@click.option("--system-prompt", default=None, help="Replace system prompt with inline content.")
@click.option(
    "--system-prompt-file",
    type=click.Path(path_type=Path, exists=True, file_okay=True, dir_okay=False),
    default=None,
    help="Replace system prompt from a Markdown file.",
)
@click.option("--clear-system-prompt", is_flag=True, help="Clear the stored system prompt.")
@click.option("--setup", default=None, help="Replace the specialist setup bundle name.")
@click.option("--credential", default=None, help="Replace the credential bundle name.")
@click.option(
    "--prompt-mode",
    type=click.Choice(("unattended", "as_is")),
    default=None,
    help="Replace the persisted operator prompt mode.",
)
@click.option("--clear-prompt-mode", is_flag=True, help="Clear the persisted prompt mode.")
@click.option("--model", default=None, help="Replace the launch-owned default model name.")
@click.option("--clear-model", is_flag=True, help="Clear the persisted default model name.")
@click.option(
    "--reasoning-level",
    type=click.IntRange(min=0),
    default=None,
    help="Replace the launch-owned tool/model-specific reasoning preset index (>=0).",
)
@click.option(
    "--clear-reasoning-level",
    is_flag=True,
    help="Clear the persisted reasoning preset index.",
)
@click.option(
    "--env-set",
    "env_set",
    multiple=True,
    help="Replace persistent specialist env records with repeatable `NAME=value` entries.",
)
@click.option("--clear-env", is_flag=True, help="Clear persistent specialist env records.")
@click.option(
    "--system-skill-set",
    "system_skill_sets",
    multiple=True,
    hidden=True,
    help="Obsolete selector; use --system-skill-pack admin or --system-skill-pack agent.",
)
@click.option(
    "--system-skill-pack",
    "system_skills",
    multiple=True,
    help="Set one complete Houmao actor pack",
)
@click.option(
    "--system-skills-mode",
    type=click.Choice(("default", "extend", "replace", "none")),
    default=None,
    help="Set specialist-owned managed system-skill policy mode.",
)
@click.option(
    "--no-system-skills",
    is_flag=True,
    help="Disable managed system-skill installation for this specialist.",
)
@click.option(
    "--clear-system-skills",
    is_flag=True,
    help="Clear specialist-owned managed system-skill policy.",
)
@click.option(
    "--with-skill",
    "skill_dirs",
    multiple=True,
    type=click.Path(path_type=Path, exists=True, file_okay=False, dir_okay=True),
    help="Repeatable skill directory to register in the project skill registry and bind without mutating the source directory.",
)
@click.option("--add-skill", "add_skill_names", multiple=True, help="Add a project skill by name.")
@click.option(
    "--remove-skill",
    "remove_skill_names",
    multiple=True,
    help="Remove a skill by name from this specialist.",
)
@click.option("--clear-skills", is_flag=True, help="Remove all skills from this specialist.")
@click.option("--tool-params", metavar="JSON-OR-@PATH", help="Per-tool parameters for this layer.")
@click.option("--clear-tool-params", is_flag=True, help="Clear stored per-tool parameters.")
def set_easy_specialist_command(
    name: str,
    system_prompt: str | None,
    system_prompt_file: Path | None,
    clear_system_prompt: bool,
    setup: str | None,
    credential: str | None,
    prompt_mode: str | None,
    clear_prompt_mode: bool,
    model: str | None,
    clear_model: bool,
    reasoning_level: int | None,
    clear_reasoning_level: bool,
    env_set: tuple[str, ...],
    clear_env: bool,
    system_skill_sets: tuple[str, ...],
    system_skills: tuple[str, ...],
    system_skills_mode: str | None,
    no_system_skills: bool,
    clear_system_skills: bool,
    skill_dirs: tuple[Path, ...],
    add_skill_names: tuple[str, ...],
    remove_skill_names: tuple[str, ...],
    clear_skills: bool,
    tool_params: str | None = None,
    clear_tool_params: bool = False,
) -> None:
    """Patch one existing project-local specialist without recreating it."""

    if (
        tool_params is None
        and not clear_tool_params
        and not _has_specialist_set_updates(
            system_prompt=system_prompt,
            system_prompt_file=system_prompt_file,
            clear_system_prompt=clear_system_prompt,
            setup=setup,
            credential=credential,
            prompt_mode=prompt_mode,
            clear_prompt_mode=clear_prompt_mode,
            model=model,
            clear_model=clear_model,
            reasoning_level=reasoning_level,
            clear_reasoning_level=clear_reasoning_level,
            env_set=env_set,
            clear_env=clear_env,
            system_skill_sets=system_skill_sets,
            system_skills=system_skills,
            system_skills_mode=system_skills_mode,
            no_system_skills=no_system_skills,
            clear_system_skills=clear_system_skills,
            skill_dirs=skill_dirs,
            add_skill_names=add_skill_names,
            remove_skill_names=remove_skill_names,
            clear_skills=clear_skills,
        )
    ):
        raise click.ClickException("No specialist updates requested.")

    overlay = _resolve_existing_project_overlay()
    specialist = _load_specialist_or_click(
        overlay=overlay,
        name=_require_non_empty_name(name, field_name="--name"),
    )
    resolved_tool_params = _tool_params_or_click(
        specialist.tool,
        tool_params,
        current=specialist.tool_params,
        clear=clear_tool_params,
        source="specialist tool_params",
    )
    metadata, removed_old_preset_path = _store_specialist_patch_from_cli(
        tool_params=resolved_tool_params,
        overlay=overlay,
        specialist=specialist,
        system_prompt=system_prompt,
        system_prompt_file=system_prompt_file,
        clear_system_prompt=clear_system_prompt,
        setup=setup,
        credential=credential,
        prompt_mode=prompt_mode,
        clear_prompt_mode=clear_prompt_mode,
        model=model,
        clear_model=clear_model,
        reasoning_level=reasoning_level,
        clear_reasoning_level=clear_reasoning_level,
        env_set=env_set,
        clear_env=clear_env,
        system_skill_sets=system_skill_sets,
        system_skills=system_skills,
        system_skills_mode=system_skills_mode,
        no_system_skills=no_system_skills,
        clear_system_skills=clear_system_skills,
        skill_dirs=skill_dirs,
        add_skill_names=add_skill_names,
        remove_skill_names=remove_skill_names,
        clear_skills=clear_skills,
    )
    payload = _specialist_payload(overlay=overlay, metadata=metadata)
    payload["updated"] = True
    if removed_old_preset_path is not None:
        payload["removed_old_preset_path"] = str(removed_old_preset_path)
    emit(payload)


@easy_specialist_group.command(name="list")
def list_easy_specialists_command() -> None:
    """List persisted project-local specialist definitions."""

    overlay = _resolve_existing_project_overlay()
    emit(
        {
            "project_root": str(overlay.project_root),
            "specialists": [
                _specialist_payload(overlay=overlay, metadata=metadata)
                for metadata in list_specialists(overlay=overlay)
            ],
        }
    )


@easy_specialist_group.command(name="get")
@click.option("--name", required=True, help="Specialist name.")
def get_easy_specialist_command(name: str) -> None:
    """Inspect one persisted specialist definition."""

    overlay = _resolve_existing_project_overlay()
    specialist = _load_specialist_or_click(overlay=overlay, name=name)
    emit(_specialist_payload(overlay=overlay, metadata=specialist))


@easy_specialist_group.command(name="remove")
@click.option("--name", required=True, help="Specialist name.")
def remove_easy_specialist_command(name: str) -> None:
    """Remove one persisted specialist definition and its generated role subtree."""

    overlay = _resolve_existing_project_overlay()
    specialist = _load_specialist_or_click(overlay=overlay, name=name)
    metadata_path = _remove_specialist_metadata_or_click(overlay=overlay, name=specialist.name)
    emit(
        {
            "project_root": str(overlay.project_root),
            "specialist": specialist.name,
            "removed": True,
            "metadata_path": str(metadata_path),
            "role_path": str(_role_root(overlay=overlay, role_name=specialist.role_name)),
            "preserved_auth_path": str(specialist.resolved_auth_path(overlay)),
            "preserved_skill_paths": [
                str(path) for path in specialist.resolved_skill_paths(overlay)
            ],
        }
    )


@easy_project_group.group(name="instance")
def easy_instance_group() -> None:
    """View managed-agent runtime state through project-local specialist names."""


class _FreshBirthLaunchCommand(click.Command):
    """Reject retired `--reuse-home` and `--force` flags on fresh `project agents launch`."""

    def parse_args(self, ctx: click.Context, args: list[str]) -> list[str]:
        """Parse fresh-birth options and emit migration guidance for retired flags."""

        try:
            return super().parse_args(ctx, args)
        except click.NoSuchOption as exc:
            if exc.option_name in {"--reuse-home", "--force"}:
                raise click.ClickException(
                    f"`{exc.option_name}` is retired on `project agents launch`. "
                    "To update a preserved home, run `houmao-mgr project agents rebuild "
                    "--agent-id <id> ...` followed by `houmao-mgr agents single --agent-id <id> start`. "
                    "For a clean replacement, run `houmao-mgr agents single --agent-id <id> "
                    "remove --force --purge` followed by `houmao-mgr project agents launch ...`."
                ) from None
            raise


class _NonLiveProjectAgentCommand(click.Command):
    """Reject live-only `--env-set` on non-starting `create` and `rebuild` commands."""

    def parse_args(self, ctx: click.Context, args: list[str]) -> list[str]:
        """Parse birth options and explain why `--env-set` applies only to live launches."""

        try:
            return super().parse_args(ctx, args)
        except click.NoSuchOption as exc:
            if exc.option_name == "--env-set":
                raise click.ClickException(
                    "`--env-set` applies only to live launches (`project agents launch`) "
                    f"and is not supported on `project agents {self.name}`."
                ) from None
            raise


def _shared_project_agent_birth_options(function: Any) -> Any:
    """Attach birth-time options shared across `create`, `launch`, and `rebuild`."""

    decorators = [
        click.option("--specialist", default=None, help="Specialist name."),
        click.option("--profile", default=None, help="Project profile name."),
        click.option("--name", default=None, help="Managed-agent instance name."),
        click.option(
            "--auth", default=None, help="Optional auth override for the compiled preset."
        ),
        click.option("--model", default=None, help="Optional one-off model override."),
        click.option(
            "--reasoning-level",
            type=click.IntRange(min=0),
            default=None,
            help="Optional one-off tool/model-specific reasoning preset index override (>=0).",
        ),
        click.option("--session-name", default=None, help="Optional tmux session name."),
        click.option(
            "--tmux-server",
            type=click.Choice(TMUX_SERVER_MODES),
            help="One-shot tmux server choice.",
        ),
        click.option(
            "--tmux-socket-path", help="Absolute owner-side path for --tmux-server socket."
        ),
        click.option(
            "--mode",
            type=click.Choice(RUN_MODES),
            default=None,
            help="Select the run mode for this agent.",
        ),
        click.option(
            "--headless-display-style",
            type=click.Choice(HEADLESS_DISPLAY_STYLES),
            help="Override the live pane style for headless mode.",
        ),
        click.option(
            "--headless-display-detail",
            type=click.Choice(HEADLESS_DISPLAY_DETAILS),
            help="Override the live pane detail for headless mode.",
        ),
        click.option(
            "--gateway-port",
            type=click.IntRange(1, 65535),
            default=None,
            help="Request one fixed loopback gateway listener port.",
        ),
        click.option(
            "--plugins-config",
            type=click.Path(dir_okay=False, path_type=Path),
            help="Versioned gateway plugin selection.",
        ),
        click.option(
            "--plugin-config-override",
            "plugin_config_overrides",
            multiple=True,
            metavar="INSTANCE=JSON",
            help="Override settings on a selected plugin instance.",
        ),
        click.option(
            "--gateway-access-config",
            type=click.Path(dir_okay=False, path_type=Path),
            help="Private owner-side gateway deployment configuration.",
        ),
        click.option(
            "--gateway-admin-seed",
            "gateway_admin_seed_path",
            type=click.Path(dir_okay=False, path_type=Path),
            help="Owner-side private JSON file with initial gateway admin public keys.",
        ),
        click.option(
            "--gateway-tui-watch-poll-interval-seconds",
            type=click.FloatRange(min=0.0, min_open=True),
            default=None,
            help="Override gateway-owned TUI watch poll interval seconds.",
        ),
        click.option(
            "--gateway-tui-stability-threshold-seconds",
            type=click.FloatRange(min=0.0, min_open=True),
            default=None,
            help="Override gateway-owned TUI stability threshold seconds.",
        ),
        click.option(
            "--gateway-tui-completion-stability-seconds",
            type=click.FloatRange(min=0.0, min_open=True),
            default=None,
            help="Override gateway-owned TUI completion stability seconds.",
        ),
        click.option(
            "--gateway-tui-unknown-to-stalled-timeout-seconds",
            type=click.FloatRange(min=0.0, min_open=True),
            default=None,
            help="Override gateway-owned TUI unknown-to-stalled timeout seconds.",
        ),
        click.option(
            "--gateway-tui-stale-active-recovery-seconds",
            type=click.FloatRange(min=0.0, min_open=True),
            default=None,
            help="Override gateway-owned TUI stale-active recovery seconds.",
        ),
        click.option(
            "--gateway-tui-final-stable-active-recovery-seconds",
            type=click.FloatRange(min=0.0, min_open=True),
            default=None,
            help="Override gateway-owned TUI final stable-active recovery seconds.",
        ),
        click.option(
            "--workdir",
            type=click.Path(path_type=Path, exists=False, file_okay=False, dir_okay=True),
            default=None,
            help="Optional runtime working directory override; defaults to the invocation cwd.",
        ),
        click.option(
            "--runtime-set",
            "runtime_set",
            multiple=True,
            metavar="KEY=VALUE",
            help="Repeatable per-instance Agent Runtime Variable assignment.",
        ),
        click.option(
            "--mail-transport",
            type=click.Choice(("filesystem", "email")),
            default=None,
            help="Optional easy-layer mailbox transport.",
        ),
        click.option(
            "--mail-root",
            type=click.Path(path_type=Path, exists=False, file_okay=False, dir_okay=True),
            default=None,
            help="Override the filesystem mailbox root selected from stored, shared, or project settings.",
        ),
        click.option(
            "--mail-account-dir",
            type=click.Path(path_type=Path, exists=False, file_okay=False, dir_okay=True),
            default=None,
            help="Optional private filesystem mailbox directory to symlink into the shared root.",
        ),
        click.option(
            "--managed-header/--no-managed-header",
            "managed_header",
            default=None,
            help="Force-enable or disable the Houmao-managed prompt header.",
        ),
        click.option(
            "--managed-header-section",
            "managed_header_section",
            multiple=True,
            metavar="SECTION=STATE",
            help="One-shot managed-header section override (`enabled` or `disabled`).",
        ),
        click.option(
            "--executor", default=None, help="Trusted execution profile for the target context."
        ),
        click.option(
            "--tool-params", metavar="JSON-OR-@PATH", help="Per-tool parameters for this layer."
        ),
    ]
    for decorator in reversed(decorators):
        function = decorator(function)
    return function


@easy_instance_group.command(name="create", cls=_NonLiveProjectAgentCommand)
@_shared_project_agent_birth_options
@click.option("--agent-id", default=None, help="Explicit stable opaque agent identity.")
@click.option(
    "--agent-id-mode",
    type=click.Choice(("uuid", "name-hash")),
    default=None,
    help="Creation ID mode (default: uuid); mutually exclusive with --agent-id.",
)
@click.option(
    "--no-gateway",
    is_flag=True,
    help="Create a permanently bare agent with same-host control and one-off email.",
)
@click.option(
    "--gateway-background",
    is_flag=True,
    help="Persist detached background gateway execution mode for when this agent starts.",
)
def create_easy_instance_command(
    specialist: str | None,
    profile: str | None,
    name: str | None,
    agent_id: str | None,
    agent_id_mode: AgentIdMode | None,
    auth: str | None,
    model: str | None,
    reasoning_level: int | None,
    session_name: str | None,
    mode: RunMode | None,
    no_gateway: bool,
    gateway_port: int | None,
    gateway_background: bool,
    gateway_tui_watch_poll_interval_seconds: float | None,
    gateway_tui_stability_threshold_seconds: float | None,
    gateway_tui_completion_stability_seconds: float | None,
    gateway_tui_unknown_to_stalled_timeout_seconds: float | None,
    gateway_tui_stale_active_recovery_seconds: float | None,
    gateway_tui_final_stable_active_recovery_seconds: float | None,
    workdir: Path | None,
    runtime_set: tuple[str, ...],
    mail_transport: str | None,
    mail_root: Path | None,
    mail_account_dir: Path | None,
    managed_header: bool | None,
    managed_header_section: tuple[str, ...],
    executor: str | None,
    gateway_admin_seed_path: Path | None = None,
    plugins_config: Path | None = None,
    plugin_config_overrides: tuple[str, ...] = (),
    gateway_access_config: Path | None = None,
    tool_params: str | None = None,
    headless_display_style: HeadlessDisplayStyle | None = None,
    headless_display_detail: HeadlessDisplayDetail | None = None,
    tmux_server: TmuxServerMode | None = None,
    tmux_socket_path: str | None = None,
) -> None:
    """Materialize one managed-agent home in `stopped` state without starting live processes."""

    parameters = dict(locals())
    parameters.pop("executor")
    request = ProjectCreateRequest.model_validate(parameters)
    project_dir = active_project_dir()
    if executor is not None:
        from houmao.execution.router import create_with_executor

        create_with_executor(executor, request, project_dir=project_dir)
        return
    completion = create_project_agent(request, project_dir=project_dir)
    render_local_launch_completion(completion=completion)


@easy_instance_group.command(name="launch", cls=_FreshBirthLaunchCommand)
@_shared_project_agent_birth_options
@click.option("--agent-id", default=None, help="Explicit stable opaque agent identity.")
@click.option(
    "--agent-id-mode",
    type=click.Choice(("uuid", "name-hash")),
    default=None,
    help="Creation ID mode (default: uuid); mutually exclusive with --agent-id.",
)
@click.option(
    "--no-gateway",
    is_flag=True,
    help="Launch a permanently bare agent with same-host control and one-off email.",
)
@click.option(
    "--gateway-background",
    is_flag=True,
    help="Run the launch-coupled gateway in the background.",
)
@click.option(
    "--env-set",
    "env_set",
    multiple=True,
    help="Repeatable one-off launch env (`NAME=value` or `NAME`).",
)
def launch_easy_instance_command(
    specialist: str | None,
    profile: str | None,
    name: str | None,
    agent_id: str | None,
    agent_id_mode: AgentIdMode | None,
    auth: str | None,
    model: str | None,
    reasoning_level: int | None,
    session_name: str | None,
    mode: RunMode | None,
    no_gateway: bool,
    gateway_port: int | None,
    gateway_background: bool,
    gateway_tui_watch_poll_interval_seconds: float | None,
    gateway_tui_stability_threshold_seconds: float | None,
    gateway_tui_completion_stability_seconds: float | None,
    gateway_tui_unknown_to_stalled_timeout_seconds: float | None,
    gateway_tui_stale_active_recovery_seconds: float | None,
    gateway_tui_final_stable_active_recovery_seconds: float | None,
    workdir: Path | None,
    env_set: tuple[str, ...],
    runtime_set: tuple[str, ...],
    mail_transport: str | None,
    mail_root: Path | None,
    mail_account_dir: Path | None,
    managed_header: bool | None,
    managed_header_section: tuple[str, ...],
    executor: str | None,
    gateway_admin_seed_path: Path | None = None,
    plugins_config: Path | None = None,
    plugin_config_overrides: tuple[str, ...] = (),
    gateway_access_config: Path | None = None,
    tool_params: str | None = None,
    headless_display_style: HeadlessDisplayStyle | None = None,
    headless_display_detail: HeadlessDisplayDetail | None = None,
    tmux_server: TmuxServerMode | None = None,
    tmux_socket_path: str | None = None,
) -> None:
    """Create and immediately start one fresh managed-agent instance."""

    parameters = dict(locals())
    parameters.pop("executor")
    request = ProjectLaunchRequest.model_validate(parameters)
    project_dir = active_project_dir()
    if executor is not None:
        from houmao.execution.router import launch_with_executor

        launch_with_executor(executor, request, project_dir=project_dir)
        return
    completion = launch_project_agent(request, project_dir=project_dir)
    render_local_launch_completion(completion=completion)


@easy_instance_group.command(name="rebuild", cls=_NonLiveProjectAgentCommand)
@click.option(
    "--agent-id",
    required=True,
    help="Authoritative managed-agent ID of the stopped agent to rebuild.",
)
@_shared_project_agent_birth_options
@click.option(
    "--no-gateway",
    is_flag=True,
    default=None,
    help="Confirm bare gateway mode (changing managed <-> bare on rebuild is rejected).",
)
@click.option(
    "--gateway-background/--no-gateway-background",
    "gateway_background",
    default=None,
    help="Override persisted gateway execution mode (detached background vs tmux auxiliary window).",
)
def rebuild_easy_instance_command(
    agent_id: str,
    specialist: str | None,
    profile: str | None,
    name: str | None,
    auth: str | None,
    model: str | None,
    reasoning_level: int | None,
    session_name: str | None,
    mode: RunMode | None,
    no_gateway: bool | None,
    gateway_port: int | None,
    gateway_background: bool | None,
    gateway_tui_watch_poll_interval_seconds: float | None,
    gateway_tui_stability_threshold_seconds: float | None,
    gateway_tui_completion_stability_seconds: float | None,
    gateway_tui_unknown_to_stalled_timeout_seconds: float | None,
    gateway_tui_stale_active_recovery_seconds: float | None,
    gateway_tui_final_stable_active_recovery_seconds: float | None,
    workdir: Path | None,
    runtime_set: tuple[str, ...],
    mail_transport: str | None,
    mail_root: Path | None,
    mail_account_dir: Path | None,
    managed_header: bool | None,
    managed_header_section: tuple[str, ...],
    executor: str | None,
    gateway_admin_seed_path: Path | None = None,
    plugins_config: Path | None = None,
    plugin_config_overrides: tuple[str, ...] = (),
    gateway_access_config: Path | None = None,
    tool_params: str | None = None,
    headless_display_style: HeadlessDisplayStyle | None = None,
    headless_display_detail: HeadlessDisplayDetail | None = None,
    tmux_server: TmuxServerMode | None = None,
    tmux_socket_path: str | None = None,
) -> None:
    """Re-apply profile or specialist birth inputs onto one `stopped` agent's preserved home."""

    parameters = dict(locals())
    parameters.pop("executor")
    request = ProjectRebuildRequest.model_validate(parameters)
    project_dir = active_project_dir()
    if executor is not None:
        from houmao.execution.router import rebuild_with_executor

        rebuild_with_executor(executor, request, project_dir=project_dir)
        return
    from houmao.execution.locators import ExecutorLocatorError, load_executor_locator

    try:
        locator = load_executor_locator(request.agent_id)
    except (ExecutorLocatorError, OSError) as exc:
        raise click.ClickException(str(exc)) from None
    if locator is not None:
        from houmao.execution.router import rebuild_with_executor

        rebuild_with_executor(None, request, project_dir=project_dir)
        return
    completion = rebuild_project_agent(request, project_dir=project_dir)
    render_local_launch_completion(completion=completion)


@dataclass(frozen=True)
class _ResolvedProjectBirthInputs:
    """Resolved project overlay, profile/specialist, gateway, and runtime inputs."""

    overlay: Any
    specialist_metadata: Any
    resolved_name: str | None
    resolved_auth: str | None
    working_directory: Path | None
    requested_or_stored_mode: RunMode | None
    selection: Any
    display_style: HeadlessDisplayStyle | None
    display_detail: HeadlessDisplayDetail | None
    tmux_selector: Any
    declared_mailbox: Any
    operator_prompt_mode: OperatorPromptMode | None
    persistent_env_records: dict[str, str] | None
    launch_profile_model_config: ModelConfig | None
    direct_model_config: ModelConfig | None
    launch_profile_tool_params: Any
    direct_tool_params: Any
    prompt_overlay_mode: str | None
    prompt_overlay_text: str | None
    launch_profile_managed_header_policy: ManagedHeaderPolicy | None
    launch_profile_managed_header_section_policy: (
        dict[ManagedHeaderSectionName, ManagedHeaderSectionPolicy] | None
    )
    managed_header_section_overrides: dict[ManagedHeaderSectionName, ManagedHeaderSectionPolicy]
    launch_profile_provenance: Any
    launch_profile_memo_seed: Any
    launch_profile_mail_notifier_appendix_text: str | None
    launch_profile_registered_skill_names: tuple[str, ...]
    launch_profile_private_skills: tuple[Any, ...]
    launch_profile_system_skill_policy: SystemSkillSelectionPolicy | None
    agent_definition_deployment: dict[str, Any] | None
    instance_runtime_values: dict[str, Any]
    source_agent_def_dir: Path
    gateway_admin_seed: Any
    gateway_plugins: Any
    gateway_plugin_config_overrides: dict[str, dict[str, JsonValue]] | None
    deployment: Any
    default_gateway_host: str
    default_gateway_port: int
    gateway_tui_tracking_timing_overrides: Any
    profile_had_explicit_gateway_port: bool


def _resolve_project_birth_inputs(
    request: ProjectLaunchRequest | ProjectCreateRequest | ProjectRebuildRequest,
    *,
    project_dir: Path | None,
    verb: Literal["create", "launch", "rebuild"],
) -> _ResolvedProjectBirthInputs:
    """Validate and resolve shared project birth inputs for `create`, `launch`, or `rebuild`."""

    try:
        request.validate_combinations()
    except ValueError as exc:
        raise click.ClickException(str(exc)) from None
    overlay = _ensure_project_overlay(project_dir=project_dir)
    gateway_admin_seed = None
    gateway_plugin_config_overrides: dict[str, dict[str, JsonValue]] | None = None
    try:
        gateway_plugins = (
            GatewayPluginConfiguration.from_file(overlay.project_root / request.plugins_config)
            if request.plugins_config
            else None
        )
        if request.plugin_config_overrides:
            parsed_plugin_overrides = parse_plugin_config_overrides(request.plugin_config_overrides)
            if gateway_plugins is not None:
                gateway_plugins = apply_plugin_config_overrides(
                    gateway_plugins, parsed_plugin_overrides
                )
            elif verb == "rebuild":
                gateway_plugin_config_overrides = parsed_plugin_overrides
            else:
                gateway_plugins = apply_plugin_config_overrides(None, parsed_plugin_overrides)
        deployment = (
            load_gateway_access_config(overlay.project_root / request.gateway_access_config)
            if request.gateway_access_config
            else None
        )
    except (SessionManifestError, PluginConfigurationError) as exc:
        raise click.ClickException(str(exc)) from None
    if request.gateway_admin_seed_path is not None:
        try:
            gateway_admin_seed = load_gateway_admin_seed(
                overlay.project_root / request.gateway_admin_seed_path
            )
        except SessionManifestError as exc:
            raise click.ClickException(str(exc)) from None

    resolved_profile = None
    declared_mailbox = None
    operator_prompt_mode: OperatorPromptMode | None = None
    persistent_env_records: dict[str, str] | None = None
    launch_profile_model_config: ModelConfig | None = None
    prompt_overlay_mode = None
    prompt_overlay_text = None
    launch_profile_managed_header_policy: ManagedHeaderPolicy | None = None
    launch_profile_managed_header_section_policy: (
        dict[ManagedHeaderSectionName, ManagedHeaderSectionPolicy] | None
    ) = None
    launch_profile_provenance = None
    launch_profile_memo_seed = None
    launch_profile_mail_notifier_appendix_text: str | None = None
    launch_profile_registered_skill_names: tuple[str, ...] = ()
    launch_profile_private_skills: tuple[Any, ...] = ()
    launch_profile_system_skill_policy: SystemSkillSelectionPolicy | None = None
    agent_definition_deployment: dict[str, Any] | None = None
    direct_model_config = _build_model_config_or_click(
        model_name=_resolve_model_name_or_click(request.model),
        reasoning_level=request.reasoning_level,
    )
    managed_header_section_overrides = _managed_header_section_policy_from_options(
        request.managed_header_section
    )
    default_gateway_host = "127.0.0.1"
    default_gateway_port = 0
    profile_had_explicit_gateway_port = False
    stored_mode: RunMode | None = None
    stored_display_style: HeadlessDisplayStyle | None = None
    stored_display_detail: HeadlessDisplayDetail | None = None
    tmux_selector = _tmux_server_selector_or_click(
        tmux_server=request.tmux_server, tmux_socket_path=request.tmux_socket_path
    )
    working_directory: Path | None
    if request.profile is not None:
        resolved_profile = _load_launch_profile_or_click(
            overlay=overlay,
            name=_require_non_empty_name(request.profile, field_name="--profile"),
            expected_lane="easy_profile",
        )
        if resolved_profile.specialist is None or not resolved_profile.source_exists:
            raise click.ClickException(
                f"Project profile `{resolved_profile.entry.name}` references unavailable specialist "
                f"`{resolved_profile.entry.source_name}`."
            )
        specialist_metadata = resolved_profile.specialist
        declared_mailbox = _stored_mailbox_or_click(
            resolved_profile.entry.mailbox_payload,
            source=f"project profile `{resolved_profile.entry.name}`",
        )
        operator_prompt_mode = _resolve_operator_prompt_mode_or_click(
            resolved_profile.entry.operator_prompt_mode,
            source=f"project profile `{resolved_profile.entry.name}`",
        )
        persistent_env_records = dict(resolved_profile.entry.env_payload)
        launch_profile_model_config = _build_model_config_or_click(
            model_name=resolved_profile.entry.model_name,
            reasoning_level=resolved_profile.entry.reasoning_level,
        )
        launch_profile_managed_header_policy = resolved_profile.entry.managed_header_policy
        launch_profile_managed_header_section_policy = dict(
            getattr(resolved_profile.entry, "managed_header_section_policy", {})
        )
        prompt_overlay_mode = resolved_profile.entry.prompt_overlay_mode
        prompt_overlay_text = resolved_profile.prompt_overlay_text
        launch_profile_registered_skill_names = tuple(
            getattr(resolved_profile.entry, "registered_skill_names", ())
        )
        launch_profile_private_skills = tuple(getattr(resolved_profile, "private_skills", ()))
        launch_profile_system_skill_policy = _resolve_launch_profile_system_skill_policy_or_click(
            getattr(resolved_profile.entry, "system_skills_payload", {}),
            source=f"project profile `{resolved_profile.entry.name}` system_skills",
        )
        launch_profile_provenance = _launch_profile_provenance_payload(resolved_profile)
        launch_profile_memo_seed = resolved_profile.memo_seed
        launch_profile_mail_notifier_appendix_text = (
            resolved_profile.gateway_mail_notifier_appendix_text
        )
        posture_payload = dict(resolved_profile.entry.posture_payload)
        if tmux_selector is None and verb != "rebuild":
            tmux_selector = resolved_profile.entry.tmux_server_selector
        raw_agent_definition_deployment = posture_payload.get("houmao_agent_definition")
        if raw_agent_definition_deployment is not None:
            if not isinstance(raw_agent_definition_deployment, dict):
                raise click.ClickException(
                    "Project profile has invalid Agent Definition deployment metadata."
                )
            agent_definition_deployment = dict(raw_agent_definition_deployment)
        if posture_payload.get("gateway_port") is not None:
            default_gateway_port = int(posture_payload["gateway_port"])
            default_gateway_host = str(posture_payload.get("gateway_host") or "127.0.0.1")
            profile_had_explicit_gateway_port = True
        try:
            stored_mode = profile_run_mode(
                posture_payload,
                tool=specialist_metadata.tool,
                source=f"Project profile {resolved_profile.entry.name!r}",
            )
        except ValueError as exc:
            raise ProjectRunModePreflightError(str(exc)) from None
        resolved_name = (
            _optional_non_empty_value(request.name) or resolved_profile.entry.managed_agent_name
        )
        if resolved_name is None and verb != "rebuild":
            raise click.ClickException(
                f"`project agents {verb} --profile` requires `--name` unless the selected "
                "profile stores a default managed-agent name."
            )
        resolved_auth = _optional_non_empty_value(request.auth) or resolved_profile.entry.auth_name
        if request.workdir is not None:
            working_directory = request.workdir.resolve()
        elif resolved_profile.entry.workdir is not None:
            working_directory = Path(resolved_profile.entry.workdir).expanduser().resolve()
        else:
            working_directory = None if verb == "rebuild" else Path.cwd().resolve()
    else:
        assert request.specialist is not None
        specialist_metadata = _load_specialist_or_click(
            overlay=overlay,
            name=_require_non_empty_name(request.specialist, field_name="--specialist"),
        )
        resolved_name = _optional_non_empty_value(request.name)
        if resolved_name is None and verb != "rebuild":
            raise click.ClickException(f"`project agents {verb} --specialist` requires `--name`.")
        resolved_auth = _optional_non_empty_value(request.auth)
        if request.workdir is not None:
            working_directory = request.workdir.resolve()
        else:
            working_directory = None if verb == "rebuild" else Path.cwd().resolve()
        specialist_launch_payload = getattr(specialist_metadata, "launch_payload", {})
        specialist_prompt_mode = (
            specialist_launch_payload.get("prompt_mode")
            if isinstance(specialist_launch_payload, dict)
            else None
        )
        operator_prompt_mode = _resolve_operator_prompt_mode_or_click(
            specialist_prompt_mode,
            source=f"project specialist `{getattr(specialist_metadata, 'name', request.specialist)}`",
        )
        if request.runtime_set:
            raise click.ClickException(
                "`--runtime-set` requires a profile created by an Agent Definition deployment."
            )

    requested_or_stored_mode = request.mode if request.mode is not None else stored_mode
    try:
        selection = resolve_run_mode(
            specialist_metadata.tool,
            mode=requested_or_stored_mode,
            entrypoint="project",
        )
    except LaunchPlanError as exc:
        raise ProjectRunModePreflightError(str(exc)) from None

    if resolved_profile is not None:
        try:
            stored_display_style, stored_display_detail = profile_headless_display(
                resolved_profile.entry.posture_payload,
                source=f"Project profile {resolved_profile.entry.name!r}",
            )
        except ValueError as exc:
            raise ProjectRunModePreflightError(str(exc)) from None

    display_style = request.headless_display_style or stored_display_style
    display_detail = request.headless_display_detail or stored_display_detail
    if (
        (verb != "rebuild" or requested_or_stored_mode is not None)
        and selection.mode != "headless"
        and (display_style is not None or display_detail is not None)
    ):
        options = ", ".join(
            flag
            for flag, value in (
                ("--headless-display-style", display_style),
                ("--headless-display-detail", display_detail),
            )
            if value is not None
        )
        raise ProjectRunModePreflightError(
            f"Headless display settings ({options}) require headless mode. "
            f"The {verb} resolves to {selection.mode!r}."
        )

    direct_tool_params = (
        _tool_params_or_click(
            specialist_metadata.tool, request.tool_params, source=f"{verb} --tool-params"
        )
        if request.tool_params is not None
        else None
    )

    gateway_tui_tracking_timing_overrides = request.gateway_tracking_overrides()
    source_agent_def_dir = materialize_project_agent_catalog_projection(overlay)
    instance_runtime_values: dict[str, Any] = {}
    for assignment in request.runtime_set:
        key, separator, raw_value = assignment.partition("=")
        if not separator or not key:
            raise click.ClickException(f"Expected KEY=VALUE for `--runtime-set`: {assignment}")
        try:
            value = json.loads(raw_value)
        except json.JSONDecodeError:
            value = raw_value
        if value is not None and not isinstance(value, (str, int, float, bool)):
            raise click.ClickException(f"`--runtime-set {key}` must use one JSON scalar value.")
        instance_runtime_values[key] = value

    return _ResolvedProjectBirthInputs(
        overlay=overlay,
        specialist_metadata=specialist_metadata,
        resolved_name=resolved_name,
        resolved_auth=resolved_auth,
        working_directory=working_directory,
        requested_or_stored_mode=requested_or_stored_mode,
        selection=selection,
        display_style=display_style,
        display_detail=display_detail,
        tmux_selector=tmux_selector,
        declared_mailbox=declared_mailbox,
        operator_prompt_mode=operator_prompt_mode,
        persistent_env_records=persistent_env_records,
        launch_profile_model_config=launch_profile_model_config,
        direct_model_config=direct_model_config,
        launch_profile_tool_params=(
            getattr(resolved_profile.entry, "tool_params", None)
            if resolved_profile is not None
            else None
        ),
        direct_tool_params=direct_tool_params,
        prompt_overlay_mode=prompt_overlay_mode,
        prompt_overlay_text=prompt_overlay_text,
        launch_profile_managed_header_policy=launch_profile_managed_header_policy,
        launch_profile_managed_header_section_policy=launch_profile_managed_header_section_policy,
        managed_header_section_overrides=managed_header_section_overrides,
        launch_profile_provenance=launch_profile_provenance,
        launch_profile_memo_seed=launch_profile_memo_seed,
        launch_profile_mail_notifier_appendix_text=launch_profile_mail_notifier_appendix_text,
        launch_profile_registered_skill_names=launch_profile_registered_skill_names,
        launch_profile_private_skills=launch_profile_private_skills,
        launch_profile_system_skill_policy=launch_profile_system_skill_policy,
        agent_definition_deployment=agent_definition_deployment,
        instance_runtime_values=instance_runtime_values,
        source_agent_def_dir=source_agent_def_dir,
        gateway_admin_seed=gateway_admin_seed,
        gateway_plugins=gateway_plugins,
        gateway_plugin_config_overrides=gateway_plugin_config_overrides,
        deployment=deployment,
        default_gateway_host=default_gateway_host,
        default_gateway_port=default_gateway_port,
        gateway_tui_tracking_timing_overrides=gateway_tui_tracking_timing_overrides,
        profile_had_explicit_gateway_port=profile_had_explicit_gateway_port,
    )


def create_project_agent(
    request: ProjectCreateRequest, *, project_dir: Path | None
) -> LocalManagedAgentLaunchCompletion:
    """Create one stopped managed-agent home from a profile or specialist."""

    resolved = _resolve_project_birth_inputs(request, project_dir=project_dir, verb="create")
    assert resolved.working_directory is not None
    gateway_auto_attach = not request.no_gateway
    requested_gateway_port = (
        (request.gateway_port or resolved.default_gateway_port) if gateway_auto_attach else None
    )
    gateway_host = resolved.default_gateway_host if gateway_auto_attach else None
    gateway_execution_mode: GatewayCurrentExecutionMode | None = (
        "detached_process"
        if gateway_auto_attach and request.gateway_background
        else "tmux_auxiliary_window"
        if gateway_auto_attach
        else None
    )

    prepared_result = create_managed_agent_locally(
        agents=str(resolved.specialist_metadata.resolved_preset_path(resolved.overlay)),
        agent_name=resolved.resolved_name,
        agent_id=request.agent_id,
        agent_id_mode=request.agent_id_mode,
        auth=resolved.resolved_auth,
        session_name=_optional_non_empty_value(request.session_name),
        tmux_selector=resolved.tmux_selector,
        mode=resolved.selection.mode,
        provider=resolved.specialist_metadata.provider,
        working_directory=resolved.working_directory,
        source_working_directory=resolved.overlay.project_root,
        source_agent_def_dir=resolved.source_agent_def_dir,
        source_project_dir=resolved.overlay.project_root if project_dir is not None else None,
        headless_display_style=resolved.display_style or "plain",
        headless_display_detail=resolved.display_detail or "concise",
        gateway_auto_attach=gateway_auto_attach,
        gateway_admin_seed=resolved.gateway_admin_seed,
        gateway_plugins=resolved.gateway_plugins,
        gateway_access_config=resolved.deployment,
        gateway_host=None if resolved.deployment else gateway_host,
        gateway_port=request.gateway_port if resolved.deployment else requested_gateway_port,
        gateway_execution_mode=gateway_execution_mode,
        gateway_tui_tracking_timing_overrides=(
            resolved.gateway_tui_tracking_timing_overrides
            if resolved.gateway_tui_tracking_timing_overrides.has_values()
            else None
        ),
        mailbox_transport=request.mail_transport,
        mailbox_root=request.mail_root.resolve() if request.mail_root is not None else None,
        mailbox_account_dir=(
            request.mail_account_dir.resolve() if request.mail_account_dir is not None else None
        ),
        declared_mailboxes=resolved.declared_mailbox,
        operator_prompt_mode=resolved.operator_prompt_mode,
        persistent_env_records=resolved.persistent_env_records,
        launch_profile_model_config=resolved.launch_profile_model_config,
        direct_model_config=resolved.direct_model_config,
        launch_profile_tool_params=resolved.launch_profile_tool_params,
        direct_tool_params=resolved.direct_tool_params,
        prompt_overlay_mode=resolved.prompt_overlay_mode,
        prompt_overlay_text=resolved.prompt_overlay_text,
        managed_header_override=request.managed_header,
        launch_profile_managed_header_policy=resolved.launch_profile_managed_header_policy,
        managed_header_section_overrides=resolved.managed_header_section_overrides,
        launch_profile_managed_header_section_policy=(
            resolved.launch_profile_managed_header_section_policy
        ),
        launch_profile_provenance=resolved.launch_profile_provenance,
        launch_profile_memo_seed=resolved.launch_profile_memo_seed,
        launch_profile_mail_notifier_appendix_text=(
            resolved.launch_profile_mail_notifier_appendix_text
        ),
        launch_profile_registered_skill_names=resolved.launch_profile_registered_skill_names,
        launch_profile_private_skills=resolved.launch_profile_private_skills,
        launch_profile_system_skill_policy=resolved.launch_profile_system_skill_policy,
        agent_definition_deployment=resolved.agent_definition_deployment,
        instance_runtime_values=resolved.instance_runtime_values,
    )
    return build_local_prepared_completion(
        prepared_result=prepared_result,
        agent_name=resolved.resolved_name,
    )


def launch_project_agent(
    request: ProjectLaunchRequest, *, project_dir: Path | None
) -> LocalManagedAgentLaunchCompletion:
    """Create and launch one fresh managed-agent instance from a profile or specialist."""

    resolved = _resolve_project_birth_inputs(request, project_dir=project_dir, verb="launch")
    assert resolved.working_directory is not None
    launch_env_overrides = _resolve_instance_env_set_or_click(request.env_set)
    gateway_auto_attach = not request.no_gateway
    requested_gateway_port = (
        (request.gateway_port or resolved.default_gateway_port) if gateway_auto_attach else None
    )
    gateway_host = resolved.default_gateway_host if gateway_auto_attach else None
    gateway_execution_mode: GatewayCurrentExecutionMode | None = (
        "detached_process"
        if gateway_auto_attach and request.gateway_background
        else "tmux_auxiliary_window"
        if gateway_auto_attach
        else None
    )

    launch_result = launch_managed_agent_locally(
        agents=str(resolved.specialist_metadata.resolved_preset_path(resolved.overlay)),
        agent_name=resolved.resolved_name,
        agent_id=request.agent_id,
        agent_id_mode=request.agent_id_mode,
        auth=resolved.resolved_auth,
        session_name=_optional_non_empty_value(request.session_name),
        tmux_selector=resolved.tmux_selector,
        mode=resolved.selection.mode,
        provider=resolved.specialist_metadata.provider,
        working_directory=resolved.working_directory,
        source_working_directory=resolved.overlay.project_root,
        source_agent_def_dir=resolved.source_agent_def_dir,
        source_project_dir=resolved.overlay.project_root if project_dir is not None else None,
        headless_display_style=resolved.display_style or "plain",
        headless_display_detail=resolved.display_detail or "concise",
        launch_env_overrides=launch_env_overrides,
        gateway_auto_attach=gateway_auto_attach,
        gateway_admin_seed=resolved.gateway_admin_seed,
        gateway_plugins=resolved.gateway_plugins,
        gateway_access_config=resolved.deployment,
        gateway_host=None if resolved.deployment else gateway_host,
        gateway_port=request.gateway_port if resolved.deployment else requested_gateway_port,
        gateway_execution_mode=gateway_execution_mode,
        gateway_tui_tracking_timing_overrides=(
            resolved.gateway_tui_tracking_timing_overrides
            if resolved.gateway_tui_tracking_timing_overrides.has_values()
            else None
        ),
        mailbox_transport=request.mail_transport,
        mailbox_root=request.mail_root.resolve() if request.mail_root is not None else None,
        mailbox_account_dir=(
            request.mail_account_dir.resolve() if request.mail_account_dir is not None else None
        ),
        declared_mailboxes=resolved.declared_mailbox,
        operator_prompt_mode=resolved.operator_prompt_mode,
        persistent_env_records=resolved.persistent_env_records,
        launch_profile_model_config=resolved.launch_profile_model_config,
        direct_model_config=resolved.direct_model_config,
        launch_profile_tool_params=resolved.launch_profile_tool_params,
        direct_tool_params=resolved.direct_tool_params,
        prompt_overlay_mode=resolved.prompt_overlay_mode,
        prompt_overlay_text=resolved.prompt_overlay_text,
        managed_header_override=request.managed_header,
        launch_profile_managed_header_policy=resolved.launch_profile_managed_header_policy,
        managed_header_section_overrides=resolved.managed_header_section_overrides,
        launch_profile_managed_header_section_policy=(
            resolved.launch_profile_managed_header_section_policy
        ),
        launch_profile_provenance=resolved.launch_profile_provenance,
        launch_profile_memo_seed=resolved.launch_profile_memo_seed,
        launch_profile_mail_notifier_appendix_text=(
            resolved.launch_profile_mail_notifier_appendix_text
        ),
        launch_profile_registered_skill_names=resolved.launch_profile_registered_skill_names,
        launch_profile_private_skills=resolved.launch_profile_private_skills,
        launch_profile_system_skill_policy=resolved.launch_profile_system_skill_policy,
        agent_definition_deployment=resolved.agent_definition_deployment,
        instance_runtime_values=resolved.instance_runtime_values,
    )
    return build_local_launch_completion(
        launch_result=launch_result,
        agent_name=resolved.resolved_name,
        session_name=request.session_name,
    )


def rebuild_project_agent(
    request: ProjectRebuildRequest, *, project_dir: Path | None
) -> LocalManagedAgentLaunchCompletion:
    """Re-apply profile or specialist birth inputs onto one `stopped` agent's preserved home."""

    resolved = _resolve_project_birth_inputs(request, project_dir=project_dir, verb="rebuild")
    has_explicit_gateway_override = any(
        (
            request.gateway_port is not None,
            request.gateway_background is not None,
            resolved.gateway_plugins is not None,
            resolved.gateway_plugin_config_overrides is not None,
            resolved.deployment is not None,
            resolved.gateway_admin_seed is not None,
            resolved.gateway_tui_tracking_timing_overrides.has_values(),
        )
    )
    requested_gateway_mode: GatewayMode | None = (
        "bare"
        if request.no_gateway is True
        else "managed"
        if has_explicit_gateway_override
        else None
    )
    explicit_gateway_port = (
        request.gateway_port
        if request.gateway_port is not None
        else (resolved.default_gateway_port if resolved.profile_had_explicit_gateway_port else None)
    )
    explicit_gateway_host = (
        resolved.default_gateway_host
        if resolved.profile_had_explicit_gateway_port and resolved.deployment is None
        else None
    )
    gateway_execution_mode: GatewayCurrentExecutionMode | None = (
        "detached_process"
        if request.gateway_background is True
        else "tmux_auxiliary_window"
        if request.gateway_background is False
        else None
    )

    prepared_result = rebuild_managed_agent_locally(
        agent_id=request.agent_id,
        agents=str(resolved.specialist_metadata.resolved_preset_path(resolved.overlay)),
        agent_name=resolved.resolved_name,
        auth=resolved.resolved_auth,
        session_name=_optional_non_empty_value(request.session_name),
        tmux_selector=resolved.tmux_selector,
        mode=resolved.requested_or_stored_mode,
        provider=resolved.specialist_metadata.provider,
        working_directory=resolved.working_directory,
        source_working_directory=resolved.overlay.project_root,
        source_agent_def_dir=resolved.source_agent_def_dir,
        source_project_dir=resolved.overlay.project_root if project_dir is not None else None,
        headless_display_style=resolved.display_style,
        headless_display_detail=resolved.display_detail,
        gateway_mode=requested_gateway_mode,
        gateway_admin_seed=resolved.gateway_admin_seed,
        gateway_plugins=resolved.gateway_plugins,
        gateway_plugin_config_overrides=resolved.gateway_plugin_config_overrides,
        gateway_access_config=resolved.deployment,
        gateway_host=explicit_gateway_host,
        gateway_port=explicit_gateway_port,
        gateway_execution_mode=gateway_execution_mode,
        gateway_tui_tracking_timing_overrides=(
            resolved.gateway_tui_tracking_timing_overrides
            if resolved.gateway_tui_tracking_timing_overrides.has_values()
            else None
        ),
        mailbox_transport=request.mail_transport,
        mailbox_root=request.mail_root.resolve() if request.mail_root is not None else None,
        mailbox_account_dir=(
            request.mail_account_dir.resolve() if request.mail_account_dir is not None else None
        ),
        declared_mailboxes=resolved.declared_mailbox,
        operator_prompt_mode=resolved.operator_prompt_mode,
        persistent_env_records=resolved.persistent_env_records,
        launch_profile_model_config=resolved.launch_profile_model_config,
        direct_model_config=resolved.direct_model_config,
        launch_profile_tool_params=resolved.launch_profile_tool_params,
        direct_tool_params=resolved.direct_tool_params,
        prompt_overlay_mode=resolved.prompt_overlay_mode,
        prompt_overlay_text=resolved.prompt_overlay_text,
        managed_header_override=request.managed_header,
        launch_profile_managed_header_policy=resolved.launch_profile_managed_header_policy,
        managed_header_section_overrides=resolved.managed_header_section_overrides,
        launch_profile_managed_header_section_policy=(
            resolved.launch_profile_managed_header_section_policy
        ),
        launch_profile_provenance=resolved.launch_profile_provenance,
        launch_profile_memo_seed=resolved.launch_profile_memo_seed,
        launch_profile_mail_notifier_appendix_text=(
            resolved.launch_profile_mail_notifier_appendix_text
        ),
        launch_profile_registered_skill_names=resolved.launch_profile_registered_skill_names,
        launch_profile_private_skills=resolved.launch_profile_private_skills,
        launch_profile_system_skill_policy=resolved.launch_profile_system_skill_policy,
        agent_definition_deployment=resolved.agent_definition_deployment,
        instance_runtime_values=resolved.instance_runtime_values,
    )
    return build_local_prepared_completion(
        prepared_result=prepared_result,
        agent_name=resolved.resolved_name,
    )


@easy_instance_group.command(name="list")
def list_easy_instances_command() -> None:
    """List project-local managed agents as specialist instances when resolvable."""

    roots = _resolve_existing_project_roots()
    overlay = roots.project_overlay
    assert overlay is not None
    specialists_by_name = {
        metadata.name: metadata for metadata in list_specialists(overlay=overlay)
    }
    instances = _list_project_instances(overlay=overlay, specialists_by_name=specialists_by_name)
    emit(
        {
            "project_root": str(overlay.project_root),
            "selected_overlay_root": str(roots.overlay_root),
            "selected_overlay_detail": _selected_overlay_detail(roots),
            "instances": instances,
        }
    )


@easy_instance_group.command(name="get")
@click.option("--name", required=True, help="Managed-agent instance name.")
def get_easy_instance_command(name: str) -> None:
    """Inspect one managed-agent instance through the selected project overlay."""

    roots = _resolve_existing_project_roots()
    overlay = roots.project_overlay
    assert overlay is not None
    specialists_by_name = {
        metadata.name: metadata for metadata in list_specialists(overlay=overlay)
    }
    target = resolve_managed_agent_target(
        agent_id=None,
        agent_name=_require_non_empty_name(name, field_name="--name"),
        port=None,
    )
    identity = target.identity
    manifest_path = _require_manifest_path_for_identity(
        identity_payload=identity.model_dump(mode="json")
    )
    manifest_payload = _load_manifest_payload(manifest_path)
    if not _manifest_belongs_to_overlay(overlay=overlay, manifest_payload=manifest_payload):
        raise click.ClickException(
            f"Managed agent `{name}` does not belong to the selected project overlay."
        )
    payload: dict[str, Any] = {
        **_instance_payload(
            overlay=overlay,
            identity_payload=identity.model_dump(mode="json"),
            manifest_payload=manifest_payload,
            specialists_by_name=specialists_by_name,
        ),
        "selected_overlay_root": str(roots.overlay_root),
        "selected_overlay_detail": _selected_overlay_detail(roots),
    }
    launch_plan = manifest_payload.get("launch_plan")
    manifest_tool = launch_plan.get("tool") if isinstance(launch_plan, dict) else identity.tool
    manifest_backend = (
        launch_plan.get("backend") if isinstance(launch_plan, dict) else identity.backend
    )
    if (
        isinstance(manifest_tool, str)
        and isinstance(manifest_backend, str)
        and is_legacy_codex_tui_backend(manifest_tool, cast(BackendKind, manifest_backend))
    ):
        warning = emit_codex_legacy_tui_tracking_warning(context="project agent inspection")
        click.echo(f"Warning: {warning}", err=True)
        payload["warnings"] = [warning]
    emit(payload)


@easy_instance_group.command(name="stop")
@click.option("--name", required=True, help="Managed-agent instance name.")
def stop_easy_instance_command(name: str) -> None:
    """Stop one managed-agent instance through the selected project overlay."""

    roots = _resolve_existing_project_roots()
    overlay = roots.project_overlay
    assert overlay is not None
    target = resolve_managed_agent_target(
        agent_id=None,
        agent_name=_require_non_empty_name(name, field_name="--name"),
        port=None,
    )
    identity = target.identity
    manifest_path = _require_manifest_path_for_identity(
        identity_payload=identity.model_dump(mode="json")
    )
    manifest_payload = _load_manifest_payload(manifest_path)
    if not _manifest_belongs_to_overlay(overlay=overlay, manifest_payload=manifest_payload):
        raise click.ClickException(
            f"Managed agent `{name}` does not belong to the selected project overlay."
        )
    action_payload = stop_managed_agent(target).model_dump(mode="json")
    emit(
        {
            **action_payload,
            "selected_overlay_root": str(roots.overlay_root),
            "selected_overlay_detail": _selected_overlay_detail(roots),
        }
    )
