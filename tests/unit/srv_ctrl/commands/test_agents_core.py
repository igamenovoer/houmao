from __future__ import annotations

from contextlib import nullcontext
import json
from pathlib import Path
import shutil
from types import SimpleNamespace
from unittest.mock import Mock

import click
from click.testing import CliRunner
import pytest

from houmao.agents.managed_prompt_header import compose_managed_launch_prompt
from houmao.agents.model_selection import ModelConfig, ModelReasoningConfig
from houmao.agents.mailbox_runtime_models import (
    FilesystemMailboxDeclarativeConfig,
    FilesystemMailboxResolvedConfig,
    MailboxesDeclarativeConfig,
    MailboxesResolvedConfig,
    MailboxSlotConfig,
)
from houmao.agents.realm_controller.agent_identity import derive_agent_id_from_name
from houmao.agents.realm_controller.backends.kimi_web import KimiWebSession
from houmao.agents.realm_controller.errors import SessionManifestError
from houmao.agents.realm_controller.gateway_models import GatewayTuiTrackingTimingOverridesV1
from houmao.agents.realm_controller.gateway_storage import (
    gateway_paths_from_manifest_path,
    read_gateway_mail_notifier_record,
)
from houmao.agents.realm_controller.manifest import default_manifest_path
from houmao.agents.realm_controller.models import SessionControlResult
from houmao.agents.system_skills import SystemSkillSelectionPolicy
from houmao.execution.context import execution_binding_scope, observed_local_binding
from houmao.owned_paths import (
    HOUMAO_GLOBAL_MAILBOX_DIR_ENV_VAR,
    HOUMAO_GLOBAL_RUNTIME_DIR_ENV_VAR,
)
from houmao.project.catalog import ManagedContentRef
from houmao.project.launch_profiles import ResolvedLaunchProfileMemoSeed
from houmao.srv_ctrl.commands.agents.core import (
    LocalManagedAgentPreparedResult,
    _resolve_launch_profile_system_skill_policy_or_click,
    build_local_prepared_completion,
    create_managed_agent_locally,
    launch_managed_agent_locally,
    rebuild_managed_agent_locally,
    render_local_launch_completion,
)
from houmao.srv_ctrl.commands.main import cli


@pytest.mark.parametrize("style", ["plain", "fancy", "json"])
@pytest.mark.parametrize("owner_available", [True, False])
def test_native_open_browser_reports_one_verified_outcome(
    monkeypatch: pytest.MonkeyPatch, style: str, owner_available: bool
) -> None:
    """Format a verified browser outcome after one local action."""

    backend = KimiWebSession()
    calls: list[str] = []

    def require_owner() -> None:
        """Check the current owner before opening a browser."""

        calls.append("owner")
        if not owner_available:
            raise SessionManifestError("Stale browser owner.")

    def open_browser() -> SessionControlResult:
        """Return a control result without invoking a real browser."""

        calls.append("browser")
        return SessionControlResult(
            status="ok", action="open_browser", detail="Opened the browser."
        )

    target = SimpleNamespace(
        mode="local",
        identity=SimpleNamespace(backend="kimi_web"),
        self_manifest=None,
        record=None,
        controller=SimpleNamespace(
            backend_session=backend,
            execution_scope=nullcontext,
            require_managed_control_owner=require_owner,
        ),
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.managed_agents._read_running_agent_manifest",
        lambda _: SimpleNamespace(gateway_mode="bare"),
    )
    monkeypatch.setattr(backend, "open_browser", open_browser)
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.agents.core.resolve_managed_agent_target",
        lambda **kwargs: target,
    )

    result = CliRunner().invoke(
        cli, [f"--print-{style}", "agents", "single", "--agent-id", "kimi-web", "open-browser"]
    )
    if not owner_available:
        assert result.exit_code != 0
        assert "Stale browser owner." in result.output
        assert calls == ["owner"]
        return

    assert result.exit_code == 0, result.output
    fields = {"status": "ok", "action": "open_browser", "detail": "Opened the browser."}
    if style == "json":
        assert json.loads(result.output) == fields
    else:
        for name, value in fields.items():
            assert name in result.output
            assert value in result.output
    assert "SessionControlResult" not in result.output
    assert "#token=" not in result.output
    assert "open-browser.html" not in result.output
    assert calls == ["owner", "browser"]


@pytest.fixture
def stub_brain_preflight(monkeypatch: pytest.MonkeyPatch) -> None:
    """Stub preflight for orchestration tests with mocked builders and source assets."""

    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.agents.core.validate_brain_inputs",
        lambda request, **kwargs: None,
    )


def _expected_default_section_metadata(*, header_enabled: bool) -> dict[str, object]:
    """Return expected default managed-header section metadata."""

    return {
        "identity": {
            "tag": "identity",
            "enabled": True,
            "rendered": header_enabled,
            "resolution_source": "default",
            "stored_policy": None,
            "default_enabled": True,
        },
        "memo-cue": {
            "tag": "memo_cue",
            "enabled": True,
            "rendered": header_enabled,
            "resolution_source": "default",
            "stored_policy": None,
            "default_enabled": True,
        },
        "houmao-runtime-guidance": {
            "tag": "houmao_runtime_guidance",
            "enabled": True,
            "rendered": header_enabled,
            "resolution_source": "default",
            "stored_policy": None,
            "default_enabled": True,
        },
        "automation-notice": {
            "tag": "automation_notice",
            "enabled": True,
            "rendered": header_enabled,
            "resolution_source": "default",
            "stored_policy": None,
            "default_enabled": True,
        },
        "task-reminder": {
            "tag": "task_reminder",
            "enabled": False,
            "rendered": False,
            "resolution_source": "default",
            "stored_policy": None,
            "default_enabled": False,
        },
        "mail-ack": {
            "tag": "mail_ack",
            "enabled": False,
            "rendered": False,
            "resolution_source": "default",
            "stored_policy": None,
            "default_enabled": False,
        },
    }


def _install_basic_launch_patches(
    monkeypatch: pytest.MonkeyPatch,
    *,
    runtime_root: Path,
    jobs_root: Path,
    mailbox_root: Path,
    overlay_root: Path,
    source_agent_def_dir: Path,
    tool: str = "codex",
) -> None:
    """Install one minimal direct-launch environment for `launch_managed_agent_locally()`."""

    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.agents.core.ensure_project_aware_local_roots",
        lambda **kwargs: SimpleNamespace(
            runtime_root=runtime_root,
            jobs_root=jobs_root,
            mailbox_root=mailbox_root,
            overlay_root=overlay_root,
            overlay_root_source="discovered",
            overlay_discovery_mode="ancestor",
            created_overlay=False,
            project_overlay=None,
        ),
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.agents.core.resolve_native_launch_target",
        lambda **kwargs: SimpleNamespace(
            agent_def_dir=source_agent_def_dir,
            preset=SimpleNamespace(
                tool_params={},
                tool=tool,
                skills=(),
                setup="default",
                auth="work",
                launch_overrides=None,
                operator_prompt_mode=None,
                launch_env_records=None,
                mailboxes=None,
                extra=None,
            ),
            preset_path=source_agent_def_dir / "presets" / "researcher-codex-default.yaml",
            role_name="researcher",
            role_prompt="You are a precise repo researcher.",
            tool=tool,
        ),
    )


@pytest.mark.parametrize("explicit_timings", [False, True])
@pytest.mark.parametrize(
    ("tool", "mode", "refusal"),
    [
        ("claude", "tui", None),
        (
            "codex",
            "tui",
            "Structured TUI backend `codex_app_server_tui` uses native readiness",
        ),
        ("codex", "headless", "require a terminal native surface"),
        ("codex", "service", "require a terminal native surface"),
        ("dsh", "web", "require a terminal native surface"),
        ("hermes", "tui", "Hermes TUI uses native readiness"),
    ],
)
def test_manager_launch_checks_only_explicit_timings(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    tool: str,
    mode: str,
    refusal: str | None,
    explicit_timings: bool,
) -> None:
    """Gate explicit choices at the manager entry point before brain preparation."""

    _install_basic_launch_patches(
        monkeypatch,
        runtime_root=tmp_path / "runtime",
        jobs_root=tmp_path / "jobs",
        mailbox_root=tmp_path / "mailbox",
        overlay_root=tmp_path / "overlay",
        source_agent_def_dir=tmp_path,
        tool=tool,
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.agents.core.load_prepared_hermes_installation",
        lambda **_: SimpleNamespace(root=tmp_path),
    )
    prepare = Mock(side_effect=RuntimeError("reached brain preparation"))
    monkeypatch.setattr("houmao.srv_ctrl.commands.agents.core.validate_brain_inputs", prepare)
    expected = refusal if explicit_timings and refusal is not None else "reached brain preparation"

    with pytest.raises(click.ClickException, match=expected):
        launch_managed_agent_locally(
            agents="researcher",
            agent_name=None,
            agent_id=None,
            auth=None,
            session_name=None,
            mode=mode,
            provider="codex",
            working_directory=tmp_path,
            source_agent_def_dir=tmp_path,
            source_env={},
            headless_display_style="plain",
            headless_display_detail="concise",
            gateway_auto_attach=True,
            gateway_tui_tracking_timing_overrides=(
                GatewayTuiTrackingTimingOverridesV1(watch_poll_interval_seconds=0.25)
                if explicit_timings
                else None
            ),
        )
    assert prepare.call_count == int(expected == "reached brain preparation")


@pytest.mark.usefixtures("stub_brain_preflight")
def test_launch_managed_agent_locally_merges_launch_profile_skill_overlays(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    runtime_root = (tmp_path / "runtime").resolve()
    jobs_root = (tmp_path / "jobs").resolve()
    mailbox_root = (tmp_path / "mailbox").resolve()
    overlay_root = (tmp_path / "overlay").resolve()
    working_directory = (tmp_path / "workdir").resolve()
    source_agent_def_dir = (tmp_path / "agents").resolve()
    manifest_path = (tmp_path / "manifest.json").resolve()
    private_source = (tmp_path / "private" / "notes").resolve()

    for path in (
        runtime_root,
        jobs_root,
        mailbox_root,
        overlay_root,
        working_directory,
        source_agent_def_dir,
        private_source,
    ):
        path.mkdir(parents=True, exist_ok=True)
    (private_source / "SKILL.md").write_text("# notes\n\nPrivate.\n", encoding="utf-8")
    manifest_path.write_text("{}\n", encoding="utf-8")
    source_system_skill_policy = SystemSkillSelectionPolicy(
        mode="extend",
        pack_ids=("admin",),
    )
    profile_system_skill_policy = SystemSkillSelectionPolicy(
        mode="replace",
        pack_ids=("agent",),
    )
    _install_basic_launch_patches(
        monkeypatch,
        runtime_root=runtime_root,
        jobs_root=jobs_root,
        mailbox_root=mailbox_root,
        overlay_root=overlay_root,
        source_agent_def_dir=source_agent_def_dir,
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.agents.core.resolve_native_launch_target",
        lambda **kwargs: SimpleNamespace(
            agent_def_dir=source_agent_def_dir,
            preset=SimpleNamespace(
                tool_params={},
                tool="codex",
                skills=("notes",),
                setup="default",
                auth="work",
                launch_overrides=None,
                operator_prompt_mode=None,
                launch_env_records=None,
                launch_system_skill_policy=source_system_skill_policy,
                mailboxes=None,
                extra=None,
            ),
            preset_path=source_agent_def_dir / "presets" / "researcher-codex-default.yaml",
            role_name="researcher",
            role_prompt="You are a precise repo researcher.",
            tool="codex",
        ),
    )
    captured: dict[str, object] = {}
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.agents.core.build_brain_home",
        lambda request: (
            captured.setdefault("build_request", request),
            SimpleNamespace(manifest_path=manifest_path),
        )[1],
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.agents.core.start_runtime_session",
        lambda **kwargs: SimpleNamespace(
            agent_identity="repo-research",
            agent_id="agent-123",
            tmux_session_name="HOUMAO-repo-research",
            manifest_path=manifest_path,
        ),
    )

    launch_managed_agent_locally(
        agents="researcher",
        agent_name="repo-research",
        agent_id=None,
        agent_id_mode="name-hash",
        auth=None,
        session_name=None,
        mode="headless",
        provider="codex",
        working_directory=working_directory,
        source_agent_def_dir=source_agent_def_dir,
        headless_display_style="plain",
        headless_display_detail="concise",
        launch_profile_registered_skill_names=("mailbox", "notes"),
        launch_profile_private_skills=(
            SimpleNamespace(name="notes", source_path=private_source, mode="copy"),
        ),
        launch_profile_system_skill_policy=profile_system_skill_policy,
        launch_profile_provenance={"name": "alice", "lane": "launch_profile"},
    )

    build_request = captured["build_request"]
    assert build_request.skills == ["notes", "mailbox"]
    assert build_request.private_skills[0].name == "notes"
    assert build_request.private_skills[0].source_path == private_source
    assert build_request.source_system_skill_policy == source_system_skill_policy
    assert build_request.launch_profile_system_skill_policy == profile_system_skill_policy
    assert build_request.launch_profile_provenance["skills"] == {
        "registered": ["mailbox", "notes"],
        "private": [
            {
                "name": "notes",
                "resolved_path": str(private_source),
                "mode": "copy",
            }
        ],
        "private_shadowed_names": ["notes"],
    }


@pytest.mark.usefixtures("stub_brain_preflight")
def test_launch_managed_agent_locally_passes_complete_kimi_prompt_to_builder(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    runtime_root = (tmp_path / "runtime").resolve()
    jobs_root = (tmp_path / "jobs").resolve()
    mailbox_root = (tmp_path / "mailbox").resolve()
    overlay_root = (tmp_path / "overlay").resolve()
    working_directory = (tmp_path / "workdir").resolve()
    source_agent_def_dir = (tmp_path / "agents").resolve()
    manifest_path = (tmp_path / "manifest.json").resolve()

    for path in (
        runtime_root,
        jobs_root,
        mailbox_root,
        overlay_root,
        working_directory,
        source_agent_def_dir,
    ):
        path.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text("{}\n", encoding="utf-8")

    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.agents.core.ensure_project_aware_local_roots",
        lambda **kwargs: SimpleNamespace(
            runtime_root=runtime_root,
            jobs_root=jobs_root,
            mailbox_root=mailbox_root,
            overlay_root=overlay_root,
            overlay_root_source="discovered",
            overlay_discovery_mode="ancestor",
            created_overlay=False,
            project_overlay=None,
        ),
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.agents.core.resolve_native_launch_target",
        lambda **kwargs: SimpleNamespace(
            agent_def_dir=source_agent_def_dir,
            preset=SimpleNamespace(
                tool_params={},
                tool="kimi",
                skills=(),
                setup="default",
                auth="oauth",
                launch_overrides=None,
                operator_prompt_mode="unattended",
                launch_env_records=None,
                launch_system_skill_policy=None,
                mailboxes=None,
                extra=None,
            ),
            preset_path=source_agent_def_dir / "presets" / "researcher-kimi-default.yaml",
            role_name="researcher",
            role_prompt="You are a precise repo researcher.",
            tool="kimi",
        ),
    )
    captured: dict[str, object] = {}
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.agents.core.build_brain_home",
        lambda request: (
            captured.setdefault("build_request", request),
            SimpleNamespace(manifest_path=manifest_path),
        )[1],
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.agents.core.start_runtime_session",
        lambda **kwargs: SimpleNamespace(
            agent_identity="repo-research-kimi",
            agent_id="agent-123",
            tmux_session_name="HOUMAO-repo-research-kimi",
            manifest_path=manifest_path,
        ),
    )

    launch_managed_agent_locally(
        agents="researcher",
        agent_name="repo-research-kimi",
        agent_id=None,
        agent_id_mode="name-hash",
        auth=None,
        session_name="HOUMAO-repo-research-kimi",
        mode="tui",
        provider="kimi",
        working_directory=working_directory,
        source_agent_def_dir=source_agent_def_dir,
        headless_display_style="plain",
        headless_display_detail="concise",
    )

    build_request = captured["build_request"]
    assert build_request.role_prompt_override
    assert "You are a precise repo researcher." in build_request.role_prompt_override
    assert not hasattr(build_request, "required_auto_skill_names")


def test_launch_profile_policy_rejects_removed_individual_system_skill_selector() -> None:
    with pytest.raises(click.ClickException, match="obsolete system-skills selector field.*skills"):
        _resolve_launch_profile_system_skill_policy_or_click(
            {
                "mode": "extend",
                "skills": ["houmao-utils-llm-wiki"],
            },
            source="launch dossier `alice` system_skills",
        )


@pytest.mark.usefixtures("stub_brain_preflight")
def test_launch_managed_agent_locally_forwards_gateway_args_to_runtime(
    monkeypatch,
    tmp_path: Path,
) -> None:
    repo_root = (tmp_path / "repo").resolve()
    runtime_root = (tmp_path / "runtime").resolve()
    jobs_root = (tmp_path / "jobs").resolve()
    mailbox_root = (tmp_path / "mailbox").resolve()
    overlay_root = (tmp_path / "overlay").resolve()
    working_directory = (tmp_path / "workdir").resolve()
    source_agent_def_dir = (tmp_path / "agents").resolve()
    manifest_path = (tmp_path / "manifest.json").resolve()

    for path in (
        repo_root,
        runtime_root,
        jobs_root,
        mailbox_root,
        overlay_root,
        working_directory,
        source_agent_def_dir,
    ):
        path.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text("{}\n", encoding="utf-8")

    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.agents.core.ensure_project_aware_local_roots",
        lambda **kwargs: SimpleNamespace(
            runtime_root=runtime_root,
            jobs_root=jobs_root,
            mailbox_root=mailbox_root,
            overlay_root=overlay_root,
            overlay_root_source="discovered",
            overlay_discovery_mode="ancestor",
            created_overlay=False,
            project_overlay=None,
        ),
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.agents.core.resolve_native_launch_target",
        lambda **kwargs: SimpleNamespace(
            agent_def_dir=source_agent_def_dir,
            preset=SimpleNamespace(
                tool_params={},
                tool="claude",
                skills=(),
                setup="default",
                auth="work",
                launch_overrides=None,
                operator_prompt_mode=None,
                launch_env_records=None,
                mailboxes=None,
                extra=None,
            ),
            preset_path=source_agent_def_dir / "presets" / "researcher-claude-default.yaml",
            role_name="researcher",
            role_prompt="You are a precise repo researcher.",
            tool="claude",
        ),
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.agents.core.build_brain_home",
        lambda request: SimpleNamespace(manifest_path=manifest_path),
    )

    captured: dict[str, object] = {}
    timing_overrides = GatewayTuiTrackingTimingOverridesV1(
        watch_poll_interval_seconds=0.25,
        stale_active_recovery_seconds=6.0,
        final_stable_active_recovery_seconds=18.0,
    )

    def _fake_start_runtime_session(**kwargs: object) -> SimpleNamespace:
        captured.update(kwargs)
        return SimpleNamespace(
            agent_identity="repo-research-1",
            agent_id="agent-123",
            tmux_session_name="HOUMAO-repo-research-1",
            manifest_path=manifest_path,
        )

    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.agents.core.start_runtime_session",
        _fake_start_runtime_session,
    )

    launch_result = launch_managed_agent_locally(
        agents="researcher",
        agent_name="repo-research-1",
        agent_id=None,
        agent_id_mode="name-hash",
        auth=None,
        session_name="HOUMAO-repo-research-1",
        mode="tui",
        provider="claude_code",
        working_directory=working_directory,
        source_working_directory=repo_root,
        source_agent_def_dir=source_agent_def_dir,
        headless_display_style="plain",
        headless_display_detail="concise",
        gateway_auto_attach=True,
        gateway_host="127.0.0.1",
        gateway_port=0,
        gateway_tui_tracking_timing_overrides=timing_overrides,
    )

    assert captured["gateway_auto_attach"] is True
    assert captured["gateway_host"] == "127.0.0.1"
    assert captured["gateway_port"] == 0
    assert captured["gateway_execution_mode_override"] == "tmux_auxiliary_window"
    assert captured["gateway_tui_tracking_timing_overrides"] == timing_overrides
    memory_paths = captured["memory_paths"]
    expected_memory_root = (
        overlay_root / "memory" / "agents" / "6ee1c825367e868092eda76cb18a96e0"
    ).resolve()
    assert getattr(memory_paths, "memory_root") == expected_memory_root
    assert getattr(memory_paths, "memo_file") == (expected_memory_root / "houmao-memo.md").resolve()
    assert getattr(memory_paths, "pages_dir") == (expected_memory_root / "pages").resolve()
    assert launch_result.controller.agent_identity == "repo-research-1"


@pytest.mark.usefixtures("stub_brain_preflight")
@pytest.mark.parametrize("selection", ["overlay", "shared", "explicit", "declared", "owner"])
def test_launch_managed_agent_locally_selects_owner_roots(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    selection: str,
) -> None:
    """Record the paths chosen from the owner and the launch project's overlay."""

    project_dir = tmp_path / "project"
    overlay = project_dir / ".houmao"
    working_dir = tmp_path / "workdir"
    shared_runtime = tmp_path / "shared-runtime"
    owner_runtime = tmp_path / "owner-runtime"
    shared_mailbox = tmp_path / "shared-mailbox"
    explicit_mailbox = tmp_path / "explicit-mailbox" if selection == "explicit" else None
    declared_mailboxes = (
        MailboxesDeclarativeConfig(
            offline=FilesystemMailboxDeclarativeConfig(
                transport="filesystem", filesystem_root="declared-mailbox"
            )
        )
        if selection == "declared"
        else None
    )
    if selection == "overlay":
        monkeypatch.delenv(HOUMAO_GLOBAL_RUNTIME_DIR_ENV_VAR, raising=False)
        monkeypatch.delenv(HOUMAO_GLOBAL_MAILBOX_DIR_ENV_VAR, raising=False)
    else:
        monkeypatch.setenv(HOUMAO_GLOBAL_RUNTIME_DIR_ENV_VAR, str(shared_runtime))
        monkeypatch.setenv(HOUMAO_GLOBAL_MAILBOX_DIR_ENV_VAR, str(shared_mailbox))
    owner = (
        observed_local_binding(
            working_directory=project_dir,
            runtime_root=owner_runtime,
            registry_root=tmp_path / "owner-registry",
            tmux_socket=None,
        )
        if selection == "owner"
        else None
    )
    _install_basic_launch_patches(
        monkeypatch,
        runtime_root=overlay / "runtime",
        jobs_root=overlay / "jobs",
        mailbox_root=overlay / "mailbox",
        overlay_root=overlay,
        source_agent_def_dir=overlay / "agents",
    )
    build = Mock(return_value=SimpleNamespace(manifest_path=tmp_path / "manifest.json"))
    start = Mock(return_value=SimpleNamespace())
    monkeypatch.setattr("houmao.srv_ctrl.commands.agents.core.build_brain_home", build)
    monkeypatch.setattr("houmao.srv_ctrl.commands.agents.core.start_runtime_session", start)

    with execution_binding_scope(owner):
        result = launch_managed_agent_locally(
            agents="researcher",
            agent_name="root-selection",
            agent_id=None,
            auth=None,
            session_name=None,
            mode="headless",
            provider="codex",
            working_directory=working_dir,
            source_working_directory=project_dir,
            source_agent_def_dir=overlay / "agents",
            headless_display_style="plain",
            headless_display_detail="concise",
            mailbox_root=explicit_mailbox,
            declared_mailboxes=declared_mailboxes,
        )

    expected_runtime = {
        "overlay": overlay / "runtime",
        "owner": owner_runtime,
    }.get(selection, shared_runtime)
    expected_mailbox = {
        "overlay": overlay / "mailbox",
        "explicit": tmp_path / "explicit-mailbox",
        "declared": expected_runtime / "declared-mailbox",
    }.get(selection, shared_mailbox)
    assert build.call_args.args[0].runtime_root == expected_runtime
    assert start.call_args.kwargs["runtime_root"] == result.runtime_root == expected_runtime
    assert start.call_args.kwargs["mailbox_root"] == result.mailbox_root == expected_mailbox
    assert start.call_args.kwargs["project_overlay_dir"] == overlay
    assert start.call_args.kwargs["working_directory"] == working_dir
    assert start.call_args.kwargs["shared_runtime_root"] == (
        None if selection == "overlay" else expected_runtime
    )
    assert start.call_args.kwargs["shared_mailbox_root"] == (
        None if selection == "overlay" else expected_mailbox
    )


@pytest.mark.usefixtures("stub_brain_preflight")
def test_launch_managed_agent_locally_forwards_launch_profile_inputs_to_builder(
    monkeypatch,
    tmp_path: Path,
) -> None:
    repo_root = (tmp_path / "repo").resolve()
    runtime_root = (tmp_path / "runtime").resolve()
    jobs_root = (tmp_path / "jobs").resolve()
    mailbox_root = (tmp_path / "mailbox").resolve()
    overlay_root = (tmp_path / "overlay").resolve()
    working_directory = (tmp_path / "workdir").resolve()
    source_agent_def_dir = (tmp_path / "agents").resolve()
    manifest_path = (tmp_path / "manifest.json").resolve()

    for path in (
        repo_root,
        runtime_root,
        jobs_root,
        mailbox_root,
        overlay_root,
        working_directory,
        source_agent_def_dir,
    ):
        path.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text("{}\n", encoding="utf-8")

    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.agents.core.ensure_project_aware_local_roots",
        lambda **kwargs: SimpleNamespace(
            runtime_root=runtime_root,
            jobs_root=jobs_root,
            mailbox_root=mailbox_root,
            overlay_root=overlay_root,
            overlay_root_source="discovered",
            overlay_discovery_mode="ancestor",
            created_overlay=False,
            project_overlay=None,
        ),
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.agents.core.resolve_native_launch_target",
        lambda **kwargs: SimpleNamespace(
            agent_def_dir=source_agent_def_dir,
            preset=SimpleNamespace(
                tool_params={},
                tool="codex",
                skills=(),
                setup="default",
                auth="work",
                launch_overrides=None,
                operator_prompt_mode="unattended",
                launch_env_records={"OPENAI_BASE_URL": "https://profile.example/v1"},
                mailboxes=None,
                extra=None,
            ),
            preset_path=source_agent_def_dir / "presets" / "researcher-codex-default.yaml",
            role_name="researcher",
            role_prompt="You are a precise repo researcher.",
            tool="codex",
        ),
    )
    captured: dict[str, object] = {}
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.agents.core.build_brain_home",
        lambda request: (
            captured.setdefault("build_request", request),
            SimpleNamespace(manifest_path=manifest_path),
        )[1],
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.agents.core.start_runtime_session",
        lambda **kwargs: SimpleNamespace(
            agent_identity="repo-research-1",
            agent_id="agent-123",
            tmux_session_name="HOUMAO-repo-research-1",
            manifest_path=manifest_path,
        ),
    )

    launch_managed_agent_locally(
        agents="researcher",
        agent_name="repo-research-1",
        agent_id=None,
        agent_id_mode="name-hash",
        auth="breakglass",
        session_name="HOUMAO-repo-research-1",
        mode="headless",
        provider="codex",
        working_directory=working_directory,
        source_working_directory=repo_root,
        source_agent_def_dir=source_agent_def_dir,
        headless_display_style="plain",
        headless_display_detail="concise",
        declared_mailboxes=MailboxesDeclarativeConfig(
            offline=FilesystemMailboxDeclarativeConfig(
                transport="filesystem",
                principal_id="alice",
                address="alice@agents.localhost",
                filesystem_root="/shared-mail-root",
            )
        ),
        operator_prompt_mode="as_is",
        persistent_env_records={"OPENAI_ORG_ID": "org-alice"},
        prompt_overlay_mode="append",
        prompt_overlay_text="Prefer Alice repository conventions.",
        launch_profile_provenance={
            "name": "alice",
            "lane": "launch_profile",
        },
    )

    build_request = captured["build_request"]
    assert build_request.auth == "breakglass"
    assert build_request.operator_prompt_mode == "as_is"
    assert build_request.mailboxes == MailboxesDeclarativeConfig(
        offline=FilesystemMailboxDeclarativeConfig(
            transport="filesystem",
            principal_id="alice",
            address="alice@agents.localhost",
            filesystem_root="/shared-mail-root",
        )
    )
    assert build_request.persistent_env_records == {
        "OPENAI_BASE_URL": "https://profile.example/v1",
        "OPENAI_ORG_ID": "org-alice",
    }
    expected_memo_file = (
        overlay_root / "memory" / "agents" / "6ee1c825367e868092eda76cb18a96e0" / "houmao-memo.md"
    ).resolve()
    assert build_request.role_prompt_override == compose_managed_launch_prompt(
        base_prompt="You are a precise repo researcher.",
        overlay_mode="append",
        overlay_text="Prefer Alice repository conventions.",
        managed_header_enabled=True,
        agent_name="repo-research-1",
        agent_id="6ee1c825367e868092eda76cb18a96e0",
        memo_file=str(expected_memo_file),
    )
    assert build_request.managed_prompt_header == {
        "version": 2,
        "enabled": True,
        "resolution_source": "default",
        "stored_policy": None,
        "agent_name": "repo-research-1",
        "agent_id": "6ee1c825367e868092eda76cb18a96e0",
        "id_provenance": "name-hash",
        "sections": _expected_default_section_metadata(header_enabled=True),
    }
    assert build_request.houmao_system_prompt_layout["managed_header"] == {
        "enabled": True,
        "sections": _expected_default_section_metadata(header_enabled=True),
    }
    assert build_request.launch_profile_provenance == {
        "name": "alice",
        "lane": "launch_profile",
    }


@pytest.mark.usefixtures("stub_brain_preflight")
def test_launch_managed_agent_locally_applies_launch_profile_memo_seed_before_build(
    monkeypatch,
    tmp_path: Path,
) -> None:
    repo_root = (tmp_path / "repo").resolve()
    runtime_root = (tmp_path / "runtime").resolve()
    jobs_root = (tmp_path / "jobs").resolve()
    mailbox_root = (tmp_path / "mailbox").resolve()
    overlay_root = (tmp_path / "overlay").resolve()
    working_directory = (tmp_path / "workdir").resolve()
    source_agent_def_dir = (tmp_path / "agents").resolve()
    manifest_path = (tmp_path / "manifest.json").resolve()
    memo_seed_root = (tmp_path / "seed").resolve()

    for path in (
        repo_root,
        runtime_root,
        jobs_root,
        mailbox_root,
        overlay_root,
        working_directory,
        source_agent_def_dir,
        memo_seed_root,
    ):
        path.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text("{}\n", encoding="utf-8")
    (memo_seed_root / "houmao-memo.md").write_text(
        "Read the launch memo before doing anything else.\n",
        encoding="utf-8",
    )
    (memo_seed_root / "pages" / "checklists").mkdir(parents=True, exist_ok=True)
    (memo_seed_root / "pages" / "checklists" / "launch.md").write_text(
        "Confirm the repo target.\n",
        encoding="utf-8",
    )

    _install_basic_launch_patches(
        monkeypatch,
        runtime_root=runtime_root,
        jobs_root=jobs_root,
        mailbox_root=mailbox_root,
        overlay_root=overlay_root,
        source_agent_def_dir=source_agent_def_dir,
    )

    captured: dict[str, object] = {}

    def _fake_build_brain_home(request: object) -> SimpleNamespace:
        captured["build_request"] = request
        agent_id = derive_agent_id_from_name("repo-research-1")
        expected_memory_root = (overlay_root / "memory" / "agents" / agent_id).resolve()
        assert (expected_memory_root / "houmao-memo.md").read_text(encoding="utf-8") == (
            "Read the launch memo before doing anything else.\n"
        )
        assert (expected_memory_root / "pages" / "checklists" / "launch.md").read_text(
            encoding="utf-8"
        ) == "Confirm the repo target.\n"
        return SimpleNamespace(manifest_path=manifest_path)

    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.agents.core.build_brain_home",
        _fake_build_brain_home,
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.agents.core.start_runtime_session",
        lambda **kwargs: SimpleNamespace(
            agent_identity="repo-research-1",
            agent_id=derive_agent_id_from_name("repo-research-1"),
            tmux_session_name="HOUMAO-repo-research-1",
            manifest_path=manifest_path,
        ),
    )

    launch_result = launch_managed_agent_locally(
        agents="researcher",
        agent_name="repo-research-1",
        agent_id=None,
        agent_id_mode="name-hash",
        auth=None,
        session_name="HOUMAO-repo-research-1",
        mode="headless",
        provider="codex",
        working_directory=working_directory,
        source_working_directory=repo_root,
        source_agent_def_dir=source_agent_def_dir,
        headless_display_style="plain",
        headless_display_detail="concise",
        launch_profile_memo_seed=ResolvedLaunchProfileMemoSeed(
            source_kind="tree",
            content_ref=ManagedContentRef(
                content_kind="memo_seed",
                storage_kind="tree",
                relative_path="memo-seeds/launch-profiles/alice/seed",
            ),
            source_path=memo_seed_root,
        ),
    )

    build_request = captured["build_request"]
    expected_memo_file = (
        overlay_root
        / "memory"
        / "agents"
        / derive_agent_id_from_name("repo-research-1")
        / "houmao-memo.md"
    ).resolve()
    assert build_request.role_prompt_override == compose_managed_launch_prompt(
        base_prompt="You are a precise repo researcher.",
        overlay_mode=None,
        overlay_text=None,
        managed_header_enabled=True,
        agent_name="repo-research-1",
        agent_id=derive_agent_id_from_name("repo-research-1"),
        memo_file=str(expected_memo_file),
    )
    assert launch_result.memo_seed_application is not None
    assert launch_result.memo_seed_application.to_payload() == {
        "status": "applied",
        "source_kind": "tree",
        "memo_written": True,
        "page_file_count": 1,
        "page_directory_count": 1,
    }


@pytest.mark.usefixtures("stub_brain_preflight")
def test_launch_managed_agent_locally_seeds_profile_mail_notifier_appendix(
    monkeypatch,
    tmp_path: Path,
) -> None:
    repo_root = (tmp_path / "repo").resolve()
    runtime_root = (tmp_path / "runtime").resolve()
    jobs_root = (tmp_path / "jobs").resolve()
    mailbox_root = (tmp_path / "mailbox").resolve()
    overlay_root = (tmp_path / "overlay").resolve()
    working_directory = (tmp_path / "workdir").resolve()
    source_agent_def_dir = (tmp_path / "agents").resolve()
    manifest_path = default_manifest_path(
        runtime_root,
        "codex_headless",
        "codex-headless-1",
    ).resolve()

    for path in (
        repo_root,
        runtime_root,
        jobs_root,
        mailbox_root,
        overlay_root,
        working_directory,
        source_agent_def_dir,
        manifest_path.parent,
    ):
        path.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text("{}\n", encoding="utf-8")

    _install_basic_launch_patches(
        monkeypatch,
        runtime_root=runtime_root,
        jobs_root=jobs_root,
        mailbox_root=mailbox_root,
        overlay_root=overlay_root,
        source_agent_def_dir=source_agent_def_dir,
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.agents.core.build_brain_home",
        lambda request: SimpleNamespace(manifest_path=manifest_path),
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.agents.core.start_runtime_session",
        lambda **kwargs: SimpleNamespace(
            agent_identity="repo-research-1",
            agent_id=derive_agent_id_from_name("repo-research-1"),
            tmux_session_name="HOUMAO-repo-research-1",
            manifest_path=manifest_path,
            launch_plan=SimpleNamespace(
                mailboxes=MailboxesResolvedConfig(
                    offline=MailboxSlotConfig(
                        binding=FilesystemMailboxResolvedConfig(
                            transport="filesystem",
                            principal_id="agent-seed",
                            agent_id="agent-seed",
                            binding_id="binding-seed",
                            address="seed@houmao.localhost",
                            filesystem_root=mailbox_root,
                            bindings_version="seed-revision",
                        )
                    ),
                )
            ),
        ),
    )

    launch_managed_agent_locally(
        agents="researcher",
        agent_name="repo-research-1",
        agent_id=None,
        agent_id_mode="name-hash",
        auth=None,
        session_name="HOUMAO-repo-research-1",
        mode="headless",
        provider="codex",
        working_directory=working_directory,
        source_working_directory=repo_root,
        source_agent_def_dir=source_agent_def_dir,
        headless_display_style="plain",
        headless_display_detail="concise",
        launch_profile_mail_notifier_appendix_text=(
            "Prefer urgent legal mail before routine updates."
        ),
    )

    paths = gateway_paths_from_manifest_path(manifest_path)
    assert paths is not None
    record = read_gateway_mail_notifier_record(
        paths.queue_path, scope_key='["agent-seed","offline","binding-seed"]'
    )
    assert record.enabled is False
    assert record.appendix_text == "Prefer urgent legal mail before routine updates."


@pytest.mark.usefixtures("stub_brain_preflight")
def test_launch_managed_agent_locally_memo_only_seed_preserves_pages(
    monkeypatch,
    tmp_path: Path,
) -> None:
    repo_root = (tmp_path / "repo").resolve()
    runtime_root = (tmp_path / "runtime").resolve()
    jobs_root = (tmp_path / "jobs").resolve()
    mailbox_root = (tmp_path / "mailbox").resolve()
    overlay_root = (tmp_path / "overlay").resolve()
    working_directory = (tmp_path / "workdir").resolve()
    source_agent_def_dir = (tmp_path / "agents").resolve()
    manifest_path = (tmp_path / "manifest.json").resolve()
    memo_seed_path = (tmp_path / "seed.md").resolve()

    for path in (
        repo_root,
        runtime_root,
        jobs_root,
        mailbox_root,
        overlay_root,
        working_directory,
        source_agent_def_dir,
    ):
        path.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text("{}\n", encoding="utf-8")
    memo_seed_path.write_text("Replacement launch memo.\n", encoding="utf-8")

    agent_id = derive_agent_id_from_name("repo-research-1")
    expected_memory_root = (overlay_root / "memory" / "agents" / agent_id).resolve()
    expected_memory_root.mkdir(parents=True, exist_ok=True)
    (expected_memory_root / "houmao-memo.md").write_text("Existing memo.\n", encoding="utf-8")
    (expected_memory_root / "pages").mkdir(parents=True, exist_ok=True)
    (expected_memory_root / "pages" / "notes.md").write_text(
        "Existing page.\n",
        encoding="utf-8",
    )

    _install_basic_launch_patches(
        monkeypatch,
        runtime_root=runtime_root,
        jobs_root=jobs_root,
        mailbox_root=mailbox_root,
        overlay_root=overlay_root,
        source_agent_def_dir=source_agent_def_dir,
    )

    def _fake_build_brain_home(request: object) -> SimpleNamespace:
        assert (expected_memory_root / "houmao-memo.md").read_text(encoding="utf-8") == (
            "Replacement launch memo.\n"
        )
        assert (expected_memory_root / "pages" / "notes.md").read_text(encoding="utf-8") == (
            "Existing page.\n"
        )
        return SimpleNamespace(manifest_path=manifest_path)

    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.agents.core.build_brain_home",
        _fake_build_brain_home,
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.agents.core.start_runtime_session",
        lambda **kwargs: SimpleNamespace(
            agent_identity="repo-research-1",
            agent_id=agent_id,
            tmux_session_name="HOUMAO-repo-research-1",
            manifest_path=manifest_path,
        ),
    )

    launch_result = launch_managed_agent_locally(
        agents="researcher",
        agent_name="repo-research-1",
        agent_id=None,
        agent_id_mode="name-hash",
        auth=None,
        session_name="HOUMAO-repo-research-1",
        mode="headless",
        provider="codex",
        working_directory=working_directory,
        source_working_directory=repo_root,
        source_agent_def_dir=source_agent_def_dir,
        headless_display_style="plain",
        headless_display_detail="concise",
        launch_profile_memo_seed=ResolvedLaunchProfileMemoSeed(
            source_kind="memo",
            content_ref=ManagedContentRef(
                content_kind="memo_seed",
                storage_kind="file",
                relative_path="memo-seeds/launch-profiles/alice/seed",
            ),
            source_path=memo_seed_path,
        ),
    )

    assert launch_result.memo_seed_application is not None
    assert launch_result.memo_seed_application.to_payload() == {
        "status": "applied",
        "source_kind": "memo",
        "memo_written": True,
        "page_file_count": 0,
        "page_directory_count": 0,
    }


@pytest.mark.usefixtures("stub_brain_preflight")
def test_launch_managed_agent_locally_can_disable_default_managed_header(
    monkeypatch,
    tmp_path: Path,
) -> None:
    runtime_root = (tmp_path / "runtime").resolve()
    jobs_root = (tmp_path / "jobs").resolve()
    mailbox_root = (tmp_path / "mailbox").resolve()
    overlay_root = (tmp_path / "overlay").resolve()
    working_directory = (tmp_path / "workdir").resolve()
    source_agent_def_dir = (tmp_path / "agents").resolve()
    manifest_path = (tmp_path / "manifest.json").resolve()

    for path in (
        runtime_root,
        jobs_root,
        mailbox_root,
        overlay_root,
        working_directory,
        source_agent_def_dir,
    ):
        path.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text("{}\n", encoding="utf-8")

    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.agents.core.ensure_project_aware_local_roots",
        lambda **kwargs: SimpleNamespace(
            runtime_root=runtime_root,
            jobs_root=jobs_root,
            mailbox_root=mailbox_root,
            overlay_root=overlay_root,
            overlay_root_source="discovered",
            overlay_discovery_mode="ancestor",
            created_overlay=False,
            project_overlay=None,
        ),
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.agents.core.resolve_native_launch_target",
        lambda **kwargs: SimpleNamespace(
            agent_def_dir=source_agent_def_dir,
            preset=SimpleNamespace(
                tool_params={},
                tool="codex",
                skills=(),
                setup="default",
                auth="work",
                launch_overrides=None,
                operator_prompt_mode=None,
                launch_env_records=None,
                mailboxes=None,
                extra=None,
            ),
            preset_path=source_agent_def_dir / "presets" / "researcher-codex-default.yaml",
            role_name="researcher",
            role_prompt="",
            tool="codex",
        ),
    )
    captured: dict[str, object] = {}
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.agents.core.build_brain_home",
        lambda request: (
            captured.setdefault("build_request", request),
            SimpleNamespace(manifest_path=manifest_path),
        )[1],
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.agents.core.start_runtime_session",
        lambda **kwargs: SimpleNamespace(
            agent_identity="HOUMAO-codex-researcher",
            agent_id="agent-123",
            tmux_session_name="HOUMAO-codex-researcher",
            manifest_path=manifest_path,
        ),
    )

    launch_managed_agent_locally(
        agents="researcher",
        agent_name=None,
        agent_id=None,
        agent_id_mode="name-hash",
        auth=None,
        session_name="HOUMAO-codex-researcher",
        mode="headless",
        provider="codex",
        working_directory=working_directory,
        source_agent_def_dir=source_agent_def_dir,
        headless_display_style="plain",
        headless_display_detail="concise",
        managed_header_override=False,
    )

    build_request = captured["build_request"]
    assert build_request.role_prompt_override == ""
    assert build_request.managed_prompt_header == {
        "version": 2,
        "enabled": False,
        "resolution_source": "launch_override",
        "stored_policy": None,
        "agent_name": "HOUMAO-codex-researcher",
        "agent_id": derive_agent_id_from_name("HOUMAO-codex-researcher"),
        "id_provenance": "name-hash",
        "sections": _expected_default_section_metadata(header_enabled=False),
    }
    assert build_request.houmao_system_prompt_layout["managed_header"] == {
        "enabled": False,
        "sections": _expected_default_section_metadata(header_enabled=False),
    }


@pytest.mark.parametrize(
    ("lifecycle_state", "expected_guidance"),
    [
        ("active", "remove --force --purge"),
        ("stopped", "project agents rebuild --agent-id"),
        ("retired", "remove --purge"),
    ],
)
def test_launch_managed_agent_locally_rejects_existing_agent_id_for_fresh_birth(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    lifecycle_state: str,
    expected_guidance: str,
) -> None:
    """Fresh `launch` refuses any active, stopped, or retired agent_id before building."""

    runtime_root = (tmp_path / "runtime").resolve()
    jobs_root = (tmp_path / "jobs").resolve()
    mailbox_root = (tmp_path / "mailbox").resolve()
    overlay_root = (tmp_path / "overlay").resolve()
    working_directory = (tmp_path / "workdir").resolve()
    source_agent_def_dir = (tmp_path / "agents").resolve()

    for path in (
        runtime_root,
        jobs_root,
        mailbox_root,
        overlay_root,
        working_directory,
        source_agent_def_dir,
    ):
        path.mkdir(parents=True, exist_ok=True)

    _install_basic_launch_patches(
        monkeypatch,
        runtime_root=runtime_root,
        jobs_root=jobs_root,
        mailbox_root=mailbox_root,
        overlay_root=overlay_root,
        source_agent_def_dir=source_agent_def_dir,
    )
    existing_id = derive_agent_id_from_name("worker-a")
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.agents.core.load_managed_agent_record_by_agent_id",
        lambda agent_id: SimpleNamespace(
            agent_id=existing_id,
            agent_name="worker-a",
            lifecycle=SimpleNamespace(state=lifecycle_state),
            identity=SimpleNamespace(backend="codex_headless", tool="codex"),
            runtime=SimpleNamespace(manifest_path=str(tmp_path / "manifest.json")),
        ),
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.agents.core.build_brain_home",
        lambda request: pytest.fail("builder should not run on an existing agent_id"),
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.agents.core.start_runtime_session",
        lambda **kwargs: pytest.fail("runtime should not start on an existing agent_id"),
    )

    with pytest.raises(click.ClickException) as exc_info:
        launch_managed_agent_locally(
            agents="researcher",
            agent_name="worker-a",
            agent_id=None,
            agent_id_mode="name-hash",
            auth=None,
            session_name="worker-a",
            mode="headless",
            provider="codex",
            working_directory=working_directory,
            source_agent_def_dir=source_agent_def_dir,
            headless_display_style="plain",
            headless_display_detail="concise",
        )

    assert expected_guidance in str(exc_info.value)


@pytest.mark.usefixtures("stub_brain_preflight")
def test_create_managed_agent_locally_prepares_stopped_session_without_starting_processes(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """`create_managed_agent_locally` builds the home and calls `prepare_runtime_session` only."""

    runtime_root = (tmp_path / "runtime").resolve()
    jobs_root = (tmp_path / "jobs").resolve()
    mailbox_root = (tmp_path / "mailbox").resolve()
    overlay_root = (tmp_path / "overlay").resolve()
    working_directory = (tmp_path / "workdir").resolve()
    source_agent_def_dir = (tmp_path / "agents").resolve()
    build_manifest_path = (tmp_path / "build-manifest.yaml").resolve()
    session_manifest_path = (runtime_root / "codex_headless" / "sess-1" / "manifest.json").resolve()
    home_path = (runtime_root / "homes" / "home-1").resolve()

    for path in (
        runtime_root,
        jobs_root,
        mailbox_root,
        overlay_root,
        working_directory,
        source_agent_def_dir,
        home_path,
    ):
        path.mkdir(parents=True, exist_ok=True)
    build_manifest_path.write_text("{}\n", encoding="utf-8")

    _install_basic_launch_patches(
        monkeypatch,
        runtime_root=runtime_root,
        jobs_root=jobs_root,
        mailbox_root=mailbox_root,
        overlay_root=overlay_root,
        source_agent_def_dir=source_agent_def_dir,
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.agents.core.load_managed_agent_record_by_agent_id",
        lambda agent_id: None,
    )
    captured: dict[str, object] = {}
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.agents.core.build_brain_home",
        lambda request: (
            captured.setdefault("build_request", request),
            SimpleNamespace(manifest_path=build_manifest_path, acquired_hermes_profile=None),
        )[1],
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.agents.core.start_runtime_session",
        lambda **kwargs: pytest.fail("create must not invoke start_runtime_session"),
    )
    prepared_stub = SimpleNamespace(
        agent_id=derive_agent_id_from_name("worker-created"),
        agent_name="worker-created",
        agent_identity="worker-created",
        tool="codex",
        mode="headless",
        backend="codex_headless",
        gateway_mode="managed",
        role_name="researcher",
        brain_manifest_path=build_manifest_path,
        home_path=home_path,
        manifest_path=session_manifest_path,
        session_root=session_manifest_path.parent,
        agent_def_dir=source_agent_def_dir,
        tmux_session_name="HOUMAO-worker-created",
        registry_generation_id="gen-1",
        lifecycle_state="stopped",
        stop_reason="created",
        has_started=False,
        gateway_desired_config_path=None,
        agent_identity_warnings=(),
        startup_warnings=(),
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.agents.core.prepare_runtime_session",
        lambda **kwargs: (captured.setdefault("prepare_kwargs", kwargs), prepared_stub)[1],
    )

    result = create_managed_agent_locally(
        agents="researcher",
        agent_name="worker-created",
        agent_id=None,
        agent_id_mode="name-hash",
        auth=None,
        session_name=None,
        mode="headless",
        provider="codex",
        working_directory=working_directory,
        source_agent_def_dir=source_agent_def_dir,
        headless_display_style="plain",
        headless_display_detail="concise",
        launch_profile_mail_notifier_appendix_text="Check inbox first.",
    )

    assert isinstance(result, LocalManagedAgentPreparedResult)
    assert result.prepared is prepared_stub
    assert captured["prepare_kwargs"]["mail_notifier_appendix_text"] == "Check inbox first."
    assert captured["prepare_kwargs"]["gateway_auto_attach"] is True
    assert captured["prepare_kwargs"]["agent_name"] == "worker-created"

    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.agents.core.load_session_manifest",
        lambda path: SimpleNamespace(path=path, payload={}),
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.agents.core.parse_session_manifest_payload",
        lambda payload, source: SimpleNamespace(
            tool="codex",
            mode="headless",
            gateway_mode="managed",
            backend="codex_headless",
        ),
    )

    completion = build_local_prepared_completion(
        prepared_result=result, agent_name="worker-created"
    )
    assert completion.payload["status"] == "Managed agent created"
    assert completion.payload["lifecycle_state"] == "stopped"
    assert completion.payload["stop_reason"] == "created"
    assert completion.payload["has_started"] is False
    assert completion.payload["native_surface"] is None
    assert completion.payload["home_path"] == str(home_path)
    assert completion.payload["next_step"] == (
        f"houmao-mgr agents single --agent-id {prepared_stub.agent_id} start"
    )
    assert "attach_command" not in completion.payload
    assert "terminal_handoff" not in completion.payload


def test_render_local_launch_completion_omits_tmux_auto_attach_for_stopped_results(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Prepared `create`/`rebuild` results must never auto-attach to tmux."""

    prepared_stub = SimpleNamespace(
        agent_id="agent-stopped-1",
        agent_name="worker-stopped",
        agent_identity="worker-stopped",
        tool="codex",
        mode="tui",
        backend="codex_app_server_tui",
        gateway_mode="managed",
        role_name="researcher",
        brain_manifest_path=tmp_path / "brain.yaml",
        home_path=tmp_path / "home",
        manifest_path=tmp_path / "manifest.json",
        session_root=tmp_path,
        agent_def_dir=tmp_path / "agents",
        tmux_session_name="HOUMAO-worker-stopped",
        registry_generation_id="gen-1",
        lifecycle_state="stopped",
        stop_reason="created",
        has_started=False,
        gateway_desired_config_path=None,
        agent_identity_warnings=(),
        startup_warnings=(),
    )
    result = LocalManagedAgentPreparedResult(
        prepared=prepared_stub,
        memory=SimpleNamespace(
            memory_root=tmp_path / "mem",
            memo_file=tmp_path / "mem" / "houmao-memo.md",
            pages_dir=tmp_path / "mem" / "pages",
        ),
        runtime_root=tmp_path / "runtime",
        mailbox_root=tmp_path / "mailbox",
        runtime_root_detail="default",
        mailbox_root_detail="default",
        overlay_root=tmp_path / "overlay",
        overlay_root_detail="discovered",
        project_overlay_bootstrapped=False,
        overlay_bootstrap_detail="existing",
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.agents.core.load_session_manifest",
        lambda path: SimpleNamespace(path=path, payload={}),
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.agents.core.parse_session_manifest_payload",
        lambda payload, source: SimpleNamespace(
            tool="codex",
            mode="tui",
            gateway_mode="managed",
            backend="codex_app_server_tui",
            native_surface=None,
            tmux=None,
        ),
    )
    completion = build_local_prepared_completion(
        prepared_result=result, agent_name="worker-stopped"
    )

    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.agents.core._caller_has_interactive_terminal",
        lambda: True,
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.agents.core.attach_tmux_session_shared",
        lambda **kwargs: pytest.fail("stopped create/rebuild result must never auto-attach"),
    )
    emitted: list[dict[str, object]] = []
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.agents.core.emit",
        lambda payload, **kwargs: emitted.append(dict(payload)),
    )

    render_local_launch_completion(completion=completion)

    assert len(emitted) == 1
    payload = emitted[0]
    assert payload["status"] == "Managed agent created"
    assert payload["lifecycle_state"] == "stopped"
    assert payload["stop_reason"] == "created"
    assert payload["has_started"] is False
    assert payload["native_surface"] is None
    assert payload["next_step"] == "houmao-mgr agents single --agent-id agent-stopped-1 start"
    assert "attach_command" not in payload
    assert "terminal_handoff" not in payload


@pytest.mark.usefixtures("stub_brain_preflight")
def test_rebuild_managed_agent_locally_reprojects_stopped_home_in_place(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """`rebuild_managed_agent_locally` validates stopped state and delegates `BuildRequest(reuse_home=True)`."""

    runtime_root = (tmp_path / "runtime").resolve()
    jobs_root = (tmp_path / "jobs").resolve()
    mailbox_root = (tmp_path / "mailbox").resolve()
    overlay_root = (tmp_path / "overlay").resolve()
    working_directory = (tmp_path / "workdir").resolve()
    source_agent_def_dir = (tmp_path / "agents").resolve()
    session_root = runtime_root / "codex_headless" / "session-1"
    session_manifest_path = session_root / "manifest.json"
    home_path = runtime_root / "homes" / "home-123"
    build_manifest_path = (tmp_path / "brain.yaml").resolve()

    for path in (
        runtime_root,
        jobs_root,
        mailbox_root,
        overlay_root,
        working_directory,
        source_agent_def_dir,
        session_root,
        home_path,
    ):
        path.mkdir(parents=True, exist_ok=True)
    session_manifest_path.write_text("{}\n", encoding="utf-8")

    _install_basic_launch_patches(
        monkeypatch,
        runtime_root=runtime_root,
        jobs_root=jobs_root,
        mailbox_root=mailbox_root,
        overlay_root=overlay_root,
        source_agent_def_dir=source_agent_def_dir,
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.agents.core.resolve_native_launch_target",
        lambda **kwargs: SimpleNamespace(
            agent_def_dir=source_agent_def_dir,
            preset=SimpleNamespace(
                tool_params={},
                tool="codex",
                skills=("notes", "mailbox"),
                setup="updated-default",
                auth="updated-auth",
                launch_overrides=None,
                operator_prompt_mode="unattended",
                launch_env_records={"PROJECT_CONTEXT": "current"},
                mailboxes=None,
                extra={"theme": "fresh"},
            ),
            preset_path=source_agent_def_dir / "presets" / "researcher-codex-default.yaml",
            role_name="researcher",
            role_prompt="You are the updated researcher.",
            tool="codex",
        ),
    )

    stopped_record = SimpleNamespace(
        agent_id="agent-123",
        agent_name="worker-a",
        mode="headless",
        lifecycle=SimpleNamespace(state="stopped", relaunchable=True),
        identity=SimpleNamespace(backend="codex_headless", tool="codex"),
        runtime=SimpleNamespace(manifest_path=str(session_manifest_path)),
        terminal=SimpleNamespace(last_session_name="HOUMAO-worker-a"),
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.agents.core.load_managed_agent_record_by_agent_id",
        lambda agent_id: stopped_record if agent_id == "agent-123" else None,
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.agents.core.load_session_manifest",
        lambda path: SimpleNamespace(path=path, payload={}),
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.agents.core.parse_session_manifest_payload",
        lambda payload, source: SimpleNamespace(
            mode="headless",
            working_directory=str(working_directory),
            gateway_mode="managed",
            brain_manifest_path=str(build_manifest_path),
            launch_plan=SimpleNamespace(
                working_directory=str(working_directory),
                mode="headless",
                hermes_profile=None,
            ),
        ),
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.agents.core.load_brain_manifest",
        lambda path: {
            "runtime": {
                "runtime_root": str(runtime_root),
                "home_id": "home-123",
                "home_path": str(home_path),
            }
        },
    )
    captured: dict[str, object] = {}
    rebuilt_stub = SimpleNamespace(
        agent_id="agent-123",
        agent_name="worker-a",
        agent_identity="worker-a",
        tool="codex",
        mode="headless",
        backend="codex_headless",
        gateway_mode="managed",
        role_name="researcher",
        brain_manifest_path=build_manifest_path,
        home_path=home_path,
        manifest_path=session_manifest_path,
        session_root=session_root,
        agent_def_dir=source_agent_def_dir,
        tmux_session_name="HOUMAO-worker-a",
        registry_generation_id="gen-2",
        lifecycle_state="stopped",
        stop_reason="rebuilt",
        has_started=True,
        agent_identity_warnings=(),
        startup_warnings=(),
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.agents.core.rebuild_stopped_session",
        lambda **kwargs: (captured.update(kwargs), rebuilt_stub)[1],
    )

    result = rebuild_managed_agent_locally(
        agent_id="agent-123",
        agents="researcher",
        agent_name=None,
        auth=None,
        session_name=None,
        mode=None,
        provider="codex",
        working_directory=None,
        source_agent_def_dir=source_agent_def_dir,
        headless_display_style="plain",
        headless_display_detail="concise",
    )

    assert result.prepared is rebuilt_stub
    build_req = captured["brain_build_request"]
    assert build_req.home_id == "home-123"
    assert build_req.reuse_home is True
    assert build_req.agent_id == "agent-123"
    assert build_req.setup == "updated-default"
    assert build_req.skills == ("notes", "mailbox")
    assert build_req.auth == "updated-auth"
    assert build_req.persistent_env_records == {"PROJECT_CONTEXT": "current"}
    assert captured["agent_id"] == "agent-123"
    assert captured["working_directory"] == working_directory


@pytest.mark.parametrize(
    ("lifecycle_state", "expected_error"),
    [
        ("active", "Cannot rebuild active managed agent"),
        ("retired", "in lifecycle state `retired`"),
    ],
)
def test_rebuild_managed_agent_locally_rejects_non_stopped_agents(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    lifecycle_state: str,
    expected_error: str,
) -> None:
    """`rebuild_managed_agent_locally` refuses active or retired agents before touching disk."""

    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.agents.core.load_managed_agent_record_by_agent_id",
        lambda agent_id: SimpleNamespace(
            agent_id="agent-123",
            agent_name="worker-a",
            lifecycle=SimpleNamespace(state=lifecycle_state, relaunchable=True),
            identity=SimpleNamespace(backend="codex_headless", tool="codex"),
            runtime=SimpleNamespace(manifest_path=str(tmp_path / "manifest.json")),
        ),
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.agents.core.rebuild_stopped_session",
        lambda **kwargs: pytest.fail("rebuild_stopped_session must not run on non-stopped agent"),
    )

    with pytest.raises(click.ClickException, match=expected_error):
        rebuild_managed_agent_locally(
            agent_id="agent-123",
            agents="researcher",
            agent_name=None,
            auth=None,
            session_name=None,
            mode=None,
            provider="codex",
            working_directory=None,
            source_agent_def_dir=tmp_path,
        )


def test_rebuild_managed_agent_locally_rejects_gateway_mode_switch(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """`rebuild_managed_agent_locally` refuses changing gateway_mode (bare <-> managed)."""

    runtime_root = (tmp_path / "runtime").resolve()
    jobs_root = (tmp_path / "jobs").resolve()
    mailbox_root = (tmp_path / "mailbox").resolve()
    overlay_root = (tmp_path / "overlay").resolve()
    working_directory = (tmp_path / "workdir").resolve()
    source_agent_def_dir = (tmp_path / "agents").resolve()
    session_manifest_path = (runtime_root / "codex_headless" / "s1" / "manifest.json").resolve()
    for path in (
        runtime_root,
        jobs_root,
        mailbox_root,
        overlay_root,
        working_directory,
        source_agent_def_dir,
        session_manifest_path.parent,
    ):
        path.mkdir(parents=True, exist_ok=True)
    session_manifest_path.write_text("{}\n", encoding="utf-8")

    _install_basic_launch_patches(
        monkeypatch,
        runtime_root=runtime_root,
        jobs_root=jobs_root,
        mailbox_root=mailbox_root,
        overlay_root=overlay_root,
        source_agent_def_dir=source_agent_def_dir,
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.agents.core.load_managed_agent_record_by_agent_id",
        lambda agent_id: SimpleNamespace(
            agent_id="agent-123",
            agent_name="worker-a",
            mode="headless",
            lifecycle=SimpleNamespace(state="stopped", relaunchable=True),
            identity=SimpleNamespace(backend="codex_headless", tool="codex"),
            runtime=SimpleNamespace(manifest_path=str(session_manifest_path)),
        ),
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.agents.core.load_session_manifest",
        lambda path: SimpleNamespace(path=path, payload={}),
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.agents.core.parse_session_manifest_payload",
        lambda payload, source: SimpleNamespace(
            working_directory=str(working_directory),
            gateway_mode="managed",
            brain_manifest_path=str(tmp_path / "brain.yaml"),
            launch_plan=SimpleNamespace(mode="headless", hermes_profile=None),
        ),
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.agents.core.load_brain_manifest",
        lambda path: {
            "runtime": {
                "runtime_root": str(runtime_root),
                "home_id": "home-123",
                "home_path": str(runtime_root / "homes" / "home-123"),
            }
        },
    )

    with pytest.raises(click.ClickException, match="Cannot change gateway_mode"):
        rebuild_managed_agent_locally(
            agent_id="agent-123",
            agents="researcher",
            agent_name=None,
            auth=None,
            session_name=None,
            mode=None,
            provider="codex",
            working_directory=None,
            source_agent_def_dir=source_agent_def_dir,
            gateway_mode="bare",
        )


@pytest.mark.usefixtures("stub_brain_preflight")
def test_rebuild_managed_agent_locally_preserves_managed_memory_despite_profile_memo_seed(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """`rebuild_managed_agent_locally` preserves modified memo/pages even if profile has a memo seed."""

    runtime_root = (tmp_path / "runtime").resolve()
    jobs_root = (tmp_path / "jobs").resolve()
    mailbox_root = (tmp_path / "mailbox").resolve()
    overlay_root = (tmp_path / "overlay").resolve()
    working_directory = (tmp_path / "workdir").resolve()
    source_agent_def_dir = (tmp_path / "agents").resolve()
    session_root = runtime_root / "codex_headless" / "session-1"
    session_manifest_path = session_root / "manifest.json"
    home_path = runtime_root / "homes" / "home-123"
    build_manifest_path = (tmp_path / "brain.yaml").resolve()
    seed_root = (tmp_path / "seed-dir").resolve()

    for path in (
        runtime_root,
        jobs_root,
        mailbox_root,
        overlay_root,
        working_directory,
        source_agent_def_dir,
        session_root,
        home_path,
        seed_root,
    ):
        path.mkdir(parents=True, exist_ok=True)
    session_manifest_path.write_text("{}\n", encoding="utf-8")
    (seed_root / "houmao-memo.md").write_text("seed memo should not overwrite\n", encoding="utf-8")

    # Pre-seed existing agent memory and pages that must survive rebuild untouched.
    memory_root = overlay_root / "memory" / "agents" / "agent-123"
    pages_dir = memory_root / "pages"
    pages_dir.mkdir(parents=True, exist_ok=True)
    memo_file = memory_root / "houmao-memo.md"
    page_file = pages_dir / "notes.md"
    memo_file.write_text("operator runtime memo\n", encoding="utf-8")
    page_file.write_text("operator page notes\n", encoding="utf-8")

    _install_basic_launch_patches(
        monkeypatch,
        runtime_root=runtime_root,
        jobs_root=jobs_root,
        mailbox_root=mailbox_root,
        overlay_root=overlay_root,
        source_agent_def_dir=source_agent_def_dir,
    )
    stopped_record = SimpleNamespace(
        agent_id="agent-123",
        agent_name="worker-a",
        mode="headless",
        lifecycle=SimpleNamespace(state="stopped", relaunchable=True),
        identity=SimpleNamespace(backend="codex_headless", tool="codex"),
        runtime=SimpleNamespace(manifest_path=str(session_manifest_path)),
        terminal=SimpleNamespace(last_session_name="HOUMAO-worker-a"),
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.agents.core.load_managed_agent_record_by_agent_id",
        lambda agent_id: stopped_record if agent_id == "agent-123" else None,
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.agents.core.load_session_manifest",
        lambda path: SimpleNamespace(path=path, payload={}),
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.agents.core.parse_session_manifest_payload",
        lambda payload, source: SimpleNamespace(
            mode="headless",
            working_directory=str(working_directory),
            gateway_mode="managed",
            brain_manifest_path=str(build_manifest_path),
            launch_plan=SimpleNamespace(
                working_directory=str(working_directory),
                mode="headless",
                hermes_profile=None,
            ),
        ),
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.agents.core.load_brain_manifest",
        lambda path: {
            "runtime": {
                "runtime_root": str(runtime_root),
                "home_id": "home-123",
                "home_path": str(home_path),
            }
        },
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.agents.core.apply_launch_profile_memo_seed",
        lambda **kwargs: pytest.fail("rebuild must not apply profile memo seed"),
    )
    captured: dict[str, object] = {}
    rebuilt_stub = SimpleNamespace(
        agent_id="agent-123",
        agent_name="worker-a",
        agent_identity="worker-a",
        tool="codex",
        mode="headless",
        backend="codex_headless",
        gateway_mode="managed",
        role_name="researcher",
        brain_manifest_path=build_manifest_path,
        home_path=home_path,
        manifest_path=session_manifest_path,
        session_root=session_root,
        agent_def_dir=source_agent_def_dir,
        tmux_session_name="HOUMAO-worker-a",
        registry_generation_id="gen-2",
        lifecycle_state="stopped",
        stop_reason="rebuilt",
        has_started=True,
        gateway_desired_config_path=None,
        agent_identity_warnings=(),
        startup_warnings=(),
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.agents.core.rebuild_stopped_session",
        lambda **kwargs: (captured.update(kwargs), rebuilt_stub)[1],
    )

    memo_seed = ResolvedLaunchProfileMemoSeed(
        source_kind="directory",
        content_ref=ManagedContentRef(
            content_kind="memo_seed",
            storage_kind="tree",
            relative_path="memo-seeds/launch-profiles/alice/seed",
        ),
        source_path=seed_root,
    )
    result = rebuild_managed_agent_locally(
        agent_id="agent-123",
        agents="researcher",
        agent_name=None,
        auth=None,
        session_name=None,
        mode=None,
        provider="codex",
        working_directory=None,
        source_agent_def_dir=source_agent_def_dir,
        headless_display_style="plain",
        headless_display_detail="concise",
        launch_profile_memo_seed=memo_seed,
        gateway_plugin_config_overrides={"team": {"poll_timeout_seconds": 5}},
    )

    assert result.memo_seed_application is None
    assert memo_file.read_text(encoding="utf-8") == "operator runtime memo\n"
    assert page_file.read_text(encoding="utf-8") == "operator page notes\n"
    assert captured["gateway_plugin_config_overrides"] == {"team": {"poll_timeout_seconds": 5}}


@pytest.mark.parametrize(
    ("tool_params", "claude_version", "error"),
    [
        ({"include_partial_messages": True}, "0.1.0", "include_partial_messages.*unsupported"),
        ({"output_format": "stream-json"}, "0.1.0", "output_format.*reserved"),
        ({"session_id": None}, "0.1.0", "session_id.*reserved.*relaunch"),
        (
            {"permission_mode": "plan"},
            "2.1.296",
            "permission_mode=bypassPermissions.*direct.*as_is",
        ),
    ],
)
def test_invalid_merged_tool_params_leave_runtime_intact(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    tool_params: dict[str, object],
    claude_version: str,
    error: str,
) -> None:
    """Reject reserved values and unsupported backend settings before runtime mutation."""

    source = tmp_path / "source"
    runtime = tmp_path / "runtime"
    _install_basic_launch_patches(
        monkeypatch,
        runtime_root=runtime,
        jobs_root=tmp_path / "jobs",
        mailbox_root=tmp_path / "mail",
        overlay_root=tmp_path / "overlay",
        source_agent_def_dir=source,
    )
    from houmao.srv_ctrl.commands.agents import core
    from houmao.agents.launch_policy.models import ToolVersion

    monkeypatch.setattr(
        "houmao.agents.launch_policy.engine.detect_tool_version",
        lambda **kwargs: ToolVersion.parse(claude_version),
    )

    claude = source / "tools" / "claude"
    setup = claude / "setups" / "default"
    setup.mkdir(parents=True)
    auth_env = claude / "auth" / "work" / "env"
    auth_env.mkdir(parents=True)
    (auth_env / "vars.env").touch()
    shutil.copyfile(
        Path(__file__).resolve().parents[3] / "fixtures/plain-agent-def/tools/claude/adapter.yaml",
        claude / "adapter.yaml",
    )
    (setup / "tool-params.yaml").write_text("include_partial_messages: false\n", encoding="utf-8")
    resolve_target = core.resolve_native_launch_target

    def claude_target(**kwargs: object) -> SimpleNamespace:
        target = resolve_target(**kwargs)
        target.tool = target.preset.tool = "claude"
        return target

    monkeypatch.setattr(core, "resolve_native_launch_target", claude_target)
    previous = runtime / "previous"
    previous.mkdir(parents=True)
    (previous / "manifest.json").write_text("predecessor manifest", encoding="utf-8")
    monkeypatch.setattr(core, "load_managed_agent_record_by_agent_id", lambda _: None)

    def unexpected_mutation(*args: object, **kwargs: object) -> None:
        pytest.fail("Invalid tool parameters reached runtime mutation")

    monkeypatch.setattr(core, "build_brain_home", unexpected_mutation)
    with pytest.raises(click.ClickException, match=error):
        launch_managed_agent_locally(
            agents="researcher",
            agent_name="worker-a",
            agent_id=None,
            agent_id_mode="name-hash",
            auth=None,
            session_name=None,
            mode="tui",
            provider="claude_code",
            working_directory=tmp_path,
            source_agent_def_dir=source,
            headless_display_style="plain",
            headless_display_detail="concise",
            direct_tool_params=tool_params,
        )
    assert (previous / "manifest.json").read_text(encoding="utf-8") == "predecessor manifest"
    assert list(runtime.iterdir()) == [previous]


@pytest.mark.parametrize(
    ("content", "error"),
    [
        ('api_key = "synthetic-private";', r"Kimi TOML configuration.*config\.toml"),
        (
            'default_model = "selected"\n[models.selected]\n'
            'support_efforts = ["quick", 5]\n[providers.api]\napi_key = "synthetic-private"',
            "selected.*support_efforts",
        ),
    ],
)
def test_invalid_kimi_config_leaves_runtime_intact(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, content: str, error: str
) -> None:
    """Validate private Kimi TOML before building a managed home."""

    from houmao.srv_ctrl.commands.agents import core

    source = tmp_path / "source"
    runtime = tmp_path / "runtime"
    _install_basic_launch_patches(
        monkeypatch,
        runtime_root=runtime,
        jobs_root=tmp_path / "jobs",
        mailbox_root=tmp_path / "mail",
        overlay_root=tmp_path / "overlay",
        source_agent_def_dir=source,
    )
    tool_root = source / "tools/kimi"
    (tool_root / "setups/default").mkdir(parents=True)
    auth = tool_root / "auth/work"
    (auth / "files").mkdir(parents=True)
    (auth / "env").mkdir()
    (auth / "env/vars.env").touch()
    (auth / "files/config.toml").write_text(content, encoding="utf-8")
    shutil.copyfile(
        Path(core.__file__).resolve().parents[3]
        / "project/assets/starter_agents/tools/kimi/adapter.yaml",
        tool_root / "adapter.yaml",
    )
    resolve_target = core.resolve_native_launch_target

    def kimi_target(**kwargs: object) -> SimpleNamespace:
        """Reuse the test launch target with Kimi as the selected tool."""

        target = resolve_target(**kwargs)
        target.tool = target.preset.tool = "kimi"
        return target

    monkeypatch.setattr(core, "resolve_native_launch_target", kimi_target)
    previous = runtime / "previous"
    previous.mkdir(parents=True)
    monkeypatch.setattr(core, "load_managed_agent_record_by_agent_id", lambda _: None)
    builder = Mock()
    monkeypatch.setattr(core, "build_brain_home", builder)

    with pytest.raises(click.ClickException, match=error) as raised:
        launch_managed_agent_locally(
            agents="researcher",
            agent_name="worker-a",
            agent_id=None,
            agent_id_mode="name-hash",
            auth=None,
            session_name=None,
            mode="tui",
            provider="kimi",
            working_directory=tmp_path,
            source_agent_def_dir=source,
            headless_display_style="plain",
            headless_display_detail="concise",
            direct_model_config=ModelConfig(reasoning=ModelReasoningConfig(level=2)),
        )
    builder.assert_not_called()
    assert "synthetic-private" not in str(raised.value)
    assert list(runtime.iterdir()) == [previous]


@pytest.mark.parametrize(
    ("mode", "expected_backend"),
    [("service", "codex_app_server"), ("tui", "codex_app_server_tui")],
)
def test_codex_service_below_minimum_leaves_runtime_intact(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, mode: str, expected_backend: str
) -> None:
    """Native Codex app-server preflight runs before home construction in as-is mode."""

    from houmao.srv_ctrl.commands.agents import core

    source = tmp_path / "source"
    runtime = tmp_path / "runtime"
    _install_basic_launch_patches(
        monkeypatch,
        runtime_root=runtime,
        jobs_root=tmp_path / "jobs",
        mailbox_root=tmp_path / "mail",
        overlay_root=tmp_path / "overlay",
        source_agent_def_dir=source,
    )
    previous = runtime / "previous"
    previous.mkdir(parents=True)
    (previous / "manifest.json").write_text("predecessor manifest", encoding="utf-8")
    executable = tmp_path / "codex"
    executable.write_text("#!/bin/sh\nprintf 'codex-cli 0.168.0\\n'\n", encoding="utf-8")
    executable.chmod(0o700)
    monkeypatch.setattr(core, "load_managed_agent_record_by_agent_id", lambda _: None)
    monkeypatch.setattr(
        core,
        "validate_brain_inputs",
        lambda *args, **kwargs: SimpleNamespace(
            adapter=SimpleNamespace(launch_executable=str(executable))
        ),
    )
    monkeypatch.setattr(
        core,
        "build_brain_home",
        lambda *args, **kwargs: pytest.fail(
            "Below-minimum Codex backend reached home construction"
        ),
    )

    with pytest.raises(click.ClickException, match=rf"{expected_backend}.*>=0\.170\.0.*0\.168\.0"):
        launch_managed_agent_locally(
            agents="researcher",
            agent_name="worker-a",
            agent_id=None,
            agent_id_mode="name-hash",
            auth=None,
            session_name=None,
            mode=mode,
            provider="codex",
            operator_prompt_mode="as_is",
            working_directory=tmp_path,
            source_agent_def_dir=source,
            source_env={},
            headless_display_style="plain",
            headless_display_detail="concise",
        )
    assert (previous / "manifest.json").read_text(encoding="utf-8") == "predecessor manifest"


@pytest.mark.parametrize(
    ("mode", "error"),
    [("service", "needs owner preparation"), ("web", "does not support")],
)
def test_hermes_launch_preflight_preserves_existing_runtime(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, mode: str, error: str
) -> None:
    """Refuse unsupported modes and missing owner preparation before touching disk."""

    from houmao.srv_ctrl.commands.agents import core

    source = tmp_path / "source"
    runtime = tmp_path / "runtime"
    workdir = tmp_path / "workspace"
    workdir.mkdir()
    _install_basic_launch_patches(
        monkeypatch,
        runtime_root=runtime,
        jobs_root=tmp_path / "jobs",
        mailbox_root=tmp_path / "mail",
        overlay_root=tmp_path / "overlay",
        source_agent_def_dir=source,
    )
    resolve_target = core.resolve_native_launch_target

    def hermes_target(**kwargs: object) -> SimpleNamespace:
        """Select Hermes while relying on the normal launch-mode validation."""

        target = resolve_target(**kwargs)
        target.tool = target.preset.tool = "hermes"
        return target

    monkeypatch.setattr(core, "resolve_native_launch_target", hermes_target)
    monkeypatch.delenv("HOUMAO_HERMES_INSTALLATION_ROOT", raising=False)
    predecessor = runtime / "existing"
    predecessor.mkdir(parents=True)
    manifest = predecessor / "manifest.json"
    manifest.write_text("existing manifest", encoding="utf-8")
    probes = [Mock() for _ in range(2)]
    for name, probe in zip(
        ("build_brain_home", "start_runtime_session"),
        probes,
        strict=True,
    ):
        monkeypatch.setattr(core, name, probe)
    with pytest.raises(click.ClickException, match=error) as raised:
        launch_managed_agent_locally(
            agents="researcher",
            agent_name="worker-a",
            agent_id=None,
            agent_id_mode="name-hash",
            auth=None,
            session_name=None,
            mode=mode,
            provider="hermes",
            working_directory=workdir,
            source_agent_def_dir=source,
            source_env={"PATH": str(tmp_path / "missing-path")},
            headless_display_style=None,
            headless_display_detail=None,
        )
    if mode == "service":
        assert "HOUMAO_HERMES_INSTALLATION_ROOT" in str(raised.value)
    assert manifest.read_text(encoding="utf-8") == "existing manifest"
    assert list(runtime.iterdir()) == [predecessor]
    for probe in probes:
        probe.assert_not_called()
