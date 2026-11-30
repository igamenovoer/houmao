from __future__ import annotations

import json
from pathlib import Path
import shutil
from types import SimpleNamespace

import click
from click.testing import CliRunner
import pytest
import yaml

from houmao.agents.launch_profile_memo_seeds import LaunchProfileMemoSeedApplication
from houmao.agents.realm_controller.gateway_models import (
    GatewayStatusV1,
    GatewayTuiTrackingTimingOverridesV1,
)
from houmao.agents.realm_controller.native_surface import (
    TerminalNativeSurfaceV1,
    WebNativeSurfaceV1,
)
from houmao.project.catalog import ProjectCatalog
from houmao.project.overlay import (
    PROJECT_OVERLAY_DISCOVERY_MODE_ENV_VAR,
    PROJECT_OVERLAY_DIR_ENV_VAR,
    bootstrap_project_overlay,
    bootstrap_project_overlay_at_root,
    ensure_project_agent_compatibility_tree,
    require_project_overlay,
)
from houmao.server.models import (
    HoumaoManagedAgentActionResponse,
    HoumaoManagedAgentIdentity,
    HoumaoManagedAgentListResponse,
)
from houmao.srv_ctrl.commands import main as command_main
from houmao.srv_ctrl.commands import project as project_commands
from houmao.srv_ctrl.commands import project_easy
from houmao.srv_ctrl.commands import project_mailbox
from houmao.srv_ctrl.commands.agents.core import emit_local_launch_completion
from houmao.srv_ctrl.commands.main import cli


def _make_skill_dir(root: Path, name: str) -> Path:
    """Create one reusable skill directory fixture."""

    skill_root = (root / name).resolve()
    skill_root.mkdir(parents=True, exist_ok=True)
    (skill_root / "SKILL.md").write_text(
        f"# {name}\n\nReusable instructions for `{name}`.\n",
        encoding="utf-8",
    )
    return skill_root


def _clone_setup_dir(repo_root: Path, *, tool: str, source: str, target: str) -> Path:
    """Clone one project-local setup directory for test coverage."""

    source_root = repo_root / ".houmao" / "agents" / "tools" / tool / "setups" / source
    target_root = repo_root / ".houmao" / "agents" / "tools" / tool / "setups" / target
    if source_root.is_dir():
        shutil.copytree(source_root, target_root)
        return target_root

    target_root.mkdir(parents=True, exist_ok=True)
    (target_root / "config.toml").write_text('model = "gpt-5.4"\n', encoding="utf-8")
    return target_root


def _make_claude_config_dir(root: Path, name: str, *, token_suffix: str) -> Path:
    """Create one Claude config-root fixture with vendor login state."""

    config_parent = (root / name).resolve()
    config_dir = (config_parent / ".claude").resolve()
    config_dir.mkdir(parents=True, exist_ok=True)
    (config_dir / ".credentials.json").write_text(
        json.dumps({"claudeAiOauth": {"accessToken": f"vendor-{token_suffix}"}}) + "\n",
        encoding="utf-8",
    )
    (config_parent / ".claude.json").write_text(
        json.dumps({"hasCompletedOnboarding": True, "numStartups": len(token_suffix)}) + "\n",
        encoding="utf-8",
    )
    return config_dir


def _seed_legacy_easy_specialist_overlay(repo_root: Path) -> Path:
    """Populate one overlay with legacy easy-specialist metadata and compatibility-first skills."""

    overlay = require_project_overlay(repo_root)
    ensure_project_agent_compatibility_tree(overlay)

    role_root = overlay.agents_root / "roles" / "researcher"
    role_root.mkdir(parents=True, exist_ok=True)
    (role_root / "system-prompt.md").write_text("Legacy prompt\n", encoding="utf-8")
    preset_path = overlay.agents_root / "presets" / "researcher-codex-default.yaml"
    preset_path.write_text(
        "\n".join(
            [
                "role: researcher",
                "tool: codex",
                "setup: default",
                "skills: [notes]",
                "auth: legacy-creds",
                "launch:",
                "  prompt_mode: unattended",
                "",
            ]
        ),
        encoding="utf-8",
    )
    auth_root = overlay.agents_root / "tools" / "codex" / "auth" / "legacy-creds"
    (auth_root / "env").mkdir(parents=True, exist_ok=True)
    (auth_root / "files").mkdir(parents=True, exist_ok=True)
    (auth_root / "env" / "vars.env").write_text("OPENAI_API_KEY=sk-openai\n", encoding="utf-8")
    (auth_root / "files" / "auth.json").write_text('{"logged_in": true}\n', encoding="utf-8")
    skill_root = overlay.agents_root / "skills" / "notes"
    skill_root.mkdir(parents=True, exist_ok=True)
    (skill_root / "SKILL.md").write_text("# notes\n\nLegacy notes.\n", encoding="utf-8")
    overlay.specialists_root.mkdir(parents=True, exist_ok=True)
    specialist_path = overlay.specialists_root / "researcher.toml"
    specialist_path.write_text(
        "\n".join(
            [
                "schema_version = 1",
                'name = "researcher"',
                'tool = "codex"',
                'provider = "codex"',
                'credential_name = "legacy-creds"',
                'role_name = "researcher"',
                'system_prompt_path = "agents/roles/researcher/system-prompt.md"',
                'preset_path = "agents/presets/researcher-codex-default.yaml"',
                'auth_path = "agents/tools/codex/auth/legacy-creds"',
                'skills = ["notes"]',
                "",
            ]
        ),
        encoding="utf-8",
    )
    return specialist_path


def _project_auth_root(repo_root: Path, *, tool: str, name: str) -> Path:
    """Resolve one projected auth root from its operator-facing display name."""

    overlay = require_project_overlay(repo_root)
    profile = ProjectCatalog.from_overlay(overlay).load_auth_profile(tool=tool, name=name)
    return profile.resolved_projection_path(overlay)


def _native_agent_args(repo_root: Path, *args: str) -> list[str]:
    """Build one explicit native-agent internals argv for the project projection root."""

    return [
        "internals",
        "native-agent",
        *args,
        "--native-agent-root",
        str((repo_root / ".houmao" / "agents").resolve()),
    ]


def _create_codex_specialist(
    runner: CliRunner,
    *,
    name: str,
    credential: str,
    auth_json_path: Path,
) -> None:
    """Create one Codex-backed specialist for project command tests."""

    result = runner.invoke(
        cli,
        [
            "project",
            "specialist",
            "create",
            "--name",
            name,
            "--system-prompt",
            f"You are specialist {name}.",
            "--tool",
            "codex",
            "--credential",
            credential,
            "--api-key",
            "sk-openai",
            "--codex-auth-json",
            str(auth_json_path),
        ],
    )
    assert result.exit_code == 0, result.output


def _bootstrap_codex_researcher_project(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> tuple[CliRunner, Path, Path]:
    """Create one project overlay with a Codex researcher specialist."""

    runner = CliRunner()
    repo_root = (tmp_path / "repo").resolve()
    repo_root.mkdir(parents=True, exist_ok=True)
    auth_json_path = (tmp_path / "auth.json").resolve()
    auth_json_path.write_text('{"logged_in": true}\n', encoding="utf-8")
    monkeypatch.chdir(repo_root)

    assert runner.invoke(cli, ["project", "init"]).exit_code == 0
    _create_codex_specialist(
        runner,
        name="researcher",
        credential="work",
        auth_json_path=auth_json_path,
    )
    return runner, repo_root, auth_json_path


def _assert_memo_seed_payload(
    payload: dict[str, object],
    *,
    source_kind: str,
    relative_path: str,
) -> None:
    """Assert one operator-facing memo-seed payload."""

    assert payload["present"] is True
    assert payload["source_kind"] == source_kind
    assert "policy" not in payload
    content_ref = payload["content_ref"]
    assert isinstance(content_ref, dict)
    assert content_ref["content_kind"] == "memo_seed"
    assert content_ref["relative_path"] == relative_path
    assert Path(str(content_ref["path"])).as_posix().endswith(relative_path)


def test_project_help_mentions_first_class_project_groups_without_easy() -> None:
    result = CliRunner().invoke(cli, ["project", "--help"])

    assert result.exit_code == 0
    assert "init" in result.output
    assert "status" in result.output
    assert "agents" in result.output
    assert "skills" in result.output
    assert "migrate" in result.output
    assert "credentials" in result.output
    assert "specialist" in result.output
    assert "profile" in result.output
    assert "easy" not in result.output
    assert "mailbox" in result.output
    assert "agent-tools" not in result.output
    assert "project-overlay" in result.output.lower()


def test_project_module_remains_public_entrypoint() -> None:
    source = Path(project_commands.__file__).read_text(encoding="utf-8")

    assert project_commands.project_group.name == "project"
    assert project_commands.project_group.get_command(None, "agents") is not None
    assert project_commands.project_group.get_command(None, "credentials") is not None
    assert project_commands.project_group.get_command(None, "skills") is not None
    assert project_commands.project_group.get_command(None, "migrate") is not None
    assert project_commands.project_group.get_command(None, "easy") is None
    assert (
        project_commands.project_group.get_command(None, "specialist")
        is project_easy.easy_specialist_group
    )
    assert (
        project_commands.project_group.get_command(None, "profile")
        is project_easy.easy_profile_group
    )
    assert (
        project_commands.project_group.get_command(None, "agents")
        is project_easy.easy_instance_group
    )
    assert (
        project_commands.project_group.get_command(None, "mailbox")
        is project_mailbox.project_mailbox_group
    )
    assert "from .project import project_group" in Path(command_main.__file__).read_text(
        encoding="utf-8"
    )
    assert "def project_group" in source
    assert "def easy_project_group" not in source
    assert "def project_mailbox_group" not in source
    assert "def project_launch_profiles_group" not in source
    assert "def project_tools_group" not in source
    assert "def project_roles_group" not in source


def test_project_extracted_subgroup_help_surfaces() -> None:
    cases = [
        (["project", "agents", "--help"], ("launch", "list", "get", "stop")),
        (["project", "specialist", "--help"], ("create", "set", "list", "get", "remove")),
        (["project", "profile", "--help"], ("create", "set", "list", "get", "remove")),
        (["project", "skills", "--help"], ("add", "set", "list", "get", "remove")),
        (
            ["project", "mailbox", "--help"],
            ("init", "status", "register", "unregister", "accounts", "messages"),
        ),
    ]

    for args, expected_terms in cases:
        result = CliRunner().invoke(cli, [*args])

        assert result.exit_code == 0, result.output
        for expected in expected_terms:
            assert expected in result.output


def test_native_agent_tools_help_mentions_supported_tools() -> None:
    result = CliRunner().invoke(cli, ["internals", "native-agent", "tools", "--help"])

    assert result.exit_code == 0
    assert "claude" in result.output
    assert "codex" in result.output
    assert "kimi" in result.output


def test_project_credentials_help_mentions_supported_tools_and_verbs() -> None:
    group_result = CliRunner().invoke(cli, ["project", "credentials", "--help"])

    assert group_result.exit_code == 0
    assert "claude" in group_result.output
    assert "codex" in group_result.output
    assert "kimi" in group_result.output

    tool_result = CliRunner().invoke(cli, ["project", "credentials", "claude", "--help"])
    assert tool_result.exit_code == 0
    assert "list" in tool_result.output
    assert "get" in tool_result.output
    assert "add" in tool_result.output
    assert "set" in tool_result.output
    assert "login" in tool_result.output
    assert "rename" in tool_result.output
    assert "remove" in tool_result.output


def test_native_agent_tool_help_no_longer_mentions_auth() -> None:
    result = CliRunner().invoke(
        cli,
        ["internals", "native-agent", "tools", "claude", "--help"],
    )

    assert result.exit_code == 0
    assert "get" in result.output
    assert "setups" in result.output
    assert "auth" not in result.output


def test_project_skills_add_get_set_list_and_remove(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    runner = CliRunner()
    repo_root = (tmp_path / "repo").resolve()
    repo_root.mkdir(parents=True, exist_ok=True)
    notes_skill_dir = _make_skill_dir(tmp_path, "notes")
    review_skill_dir = _make_skill_dir(tmp_path, "review")
    monkeypatch.chdir(repo_root)

    assert runner.invoke(cli, ["project", "init"]).exit_code == 0

    add_result = runner.invoke(
        cli,
        [
            "project",
            "skills",
            "add",
            "--name",
            "notes",
            "--source",
            str(notes_skill_dir),
        ],
    )
    assert add_result.exit_code == 0, add_result.output
    add_payload = json.loads(add_result.output)
    assert add_payload["name"] == "notes"
    assert add_payload["mode"] == "copy"
    assert Path(add_payload["canonical_path"]).is_dir()
    assert Path(add_payload["projection_path"]).is_symlink()

    get_result = runner.invoke(cli, ["project", "skills", "get", "--name", "notes"])
    assert get_result.exit_code == 0, get_result.output
    assert json.loads(get_result.output)["mode"] == "copy"

    set_result = runner.invoke(
        cli,
        [
            "project",
            "skills",
            "set",
            "--name",
            "notes",
            "--source",
            str(review_skill_dir),
            "--mode",
            "symlink",
        ],
    )
    assert set_result.exit_code == 0, set_result.output
    set_payload = json.loads(set_result.output)
    assert set_payload["mode"] == "symlink"
    canonical_path = Path(set_payload["canonical_path"])
    assert canonical_path.is_symlink()
    assert canonical_path.readlink() == review_skill_dir.resolve()

    list_result = runner.invoke(cli, ["project", "skills", "list"])
    assert list_result.exit_code == 0, list_result.output
    assert json.loads(list_result.output)["skills"] == [set_payload]

    remove_result = runner.invoke(cli, ["project", "skills", "remove", "--name", "notes"])
    assert remove_result.exit_code == 0, remove_result.output
    remove_payload = json.loads(remove_result.output)
    assert remove_payload["removed"] is True
    assert not canonical_path.exists()
    assert not canonical_path.is_symlink()


def test_project_skills_set_copy_from_symlink_preserves_source_directory(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    runner = CliRunner()
    repo_root = (tmp_path / "repo").resolve()
    repo_root.mkdir(parents=True, exist_ok=True)
    notes_skill_dir = _make_skill_dir(tmp_path, "notes")
    monkeypatch.chdir(repo_root)

    assert runner.invoke(cli, ["project", "init"]).exit_code == 0
    add_result = runner.invoke(
        cli,
        [
            "project",
            "skills",
            "add",
            "--name",
            "notes",
            "--source",
            str(notes_skill_dir),
            "--mode",
            "symlink",
        ],
    )
    assert add_result.exit_code == 0, add_result.output

    set_result = runner.invoke(
        cli,
        [
            "project",
            "skills",
            "set",
            "--name",
            "notes",
            "--source",
            str(notes_skill_dir),
            "--mode",
            "copy",
        ],
    )
    assert set_result.exit_code == 0, set_result.output

    overlay = require_project_overlay(repo_root)
    canonical_path = overlay.content_root / "skills" / "notes"
    assert canonical_path.is_dir()
    assert not canonical_path.is_symlink()
    assert (notes_skill_dir / "SKILL.md").is_file()


def test_project_skills_remove_rejects_referenced_skill_and_specialist_get_reports_bindings(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    runner = CliRunner()
    repo_root = (tmp_path / "repo").resolve()
    repo_root.mkdir(parents=True, exist_ok=True)
    auth_json_path = tmp_path / "auth.json"
    auth_json_path.write_text('{"logged_in": true}\n', encoding="utf-8")
    notes_skill_dir = _make_skill_dir(tmp_path, "notes")
    monkeypatch.chdir(repo_root)

    assert runner.invoke(cli, ["project", "init"]).exit_code == 0
    assert (
        runner.invoke(
            cli,
            [
                "project",
                "skills",
                "add",
                "--name",
                "notes",
                "--source",
                str(notes_skill_dir),
                "--mode",
                "symlink",
            ],
        ).exit_code
        == 0
    )
    create_result = runner.invoke(
        cli,
        [
            "project",
            "specialist",
            "create",
            "--name",
            "researcher",
            "--tool",
            "codex",
            "--api-key",
            "sk-openai",
            "--codex-auth-json",
            str(auth_json_path),
            "--skill",
            "notes",
        ],
    )
    assert create_result.exit_code == 0, create_result.output

    get_result = runner.invoke(
        cli,
        ["project", "specialist", "get", "--name", "researcher"],
    )
    assert get_result.exit_code == 0, get_result.output
    specialist_payload = json.loads(get_result.output)
    assert specialist_payload["skills"] == ["notes"]
    assert specialist_payload["skill_bindings"][0]["name"] == "notes"
    assert specialist_payload["skill_bindings"][0]["mode"] == "symlink"
    assert specialist_payload["skill_bindings"][0]["canonical_path"].endswith(
        "/.houmao/content/skills/notes"
    )

    remove_result = runner.invoke(cli, ["project", "skills", "remove", "--name", "notes"])
    assert remove_result.exit_code != 0
    assert "still referenced by specialist(s): researcher" in remove_result.output


def test_project_migrate_plans_and_applies_supported_legacy_overlay(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    runner = CliRunner()
    repo_root = (tmp_path / "repo").resolve()
    repo_root.mkdir(parents=True, exist_ok=True)
    monkeypatch.chdir(repo_root)

    bootstrap_project_overlay(repo_root)
    legacy_specialist_path = _seed_legacy_easy_specialist_overlay(repo_root)

    plan_result = runner.invoke(cli, ["project", "migrate"])
    assert plan_result.exit_code == 0, plan_result.output
    plan_payload = json.loads(plan_result.output)
    assert plan_payload["migration_required"] is True
    assert plan_payload["can_apply"] is True
    step_codes = {step["code"] for step in plan_payload["steps"]}
    assert step_codes == {
        "canonicalize-project-skills",
        "import-legacy-easy-specialists",
    }

    apply_result = runner.invoke(cli, ["project", "migrate", "--apply"])
    assert apply_result.exit_code == 0, apply_result.output
    apply_payload = json.loads(apply_result.output)
    assert apply_payload["applied"] is True
    assert not legacy_specialist_path.exists()

    overlay = require_project_overlay(repo_root)
    canonical_skill_path = overlay.content_root / "skills" / "notes"
    projected_skill_path = overlay.agents_root / "skills" / "notes"
    assert canonical_skill_path.is_dir()
    assert projected_skill_path.is_symlink()
    assert projected_skill_path.readlink() == canonical_skill_path

    get_result = runner.invoke(
        cli,
        ["project", "specialist", "get", "--name", "researcher"],
    )
    assert get_result.exit_code == 0, get_result.output
    assert json.loads(get_result.output)["skills"] == ["notes"]


def test_project_migrate_replaces_symlinked_legacy_skill_without_touching_source(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    runner = CliRunner()
    repo_root = (tmp_path / "repo").resolve()
    repo_root.mkdir(parents=True, exist_ok=True)
    monkeypatch.chdir(repo_root)

    bootstrap_project_overlay(repo_root)
    _seed_legacy_easy_specialist_overlay(repo_root)
    overlay = require_project_overlay(repo_root)
    legacy_skill_path = overlay.agents_root / "skills" / "notes"
    external_skill = (tmp_path / "external-skill").resolve()
    external_skill.mkdir(parents=True, exist_ok=True)
    (external_skill / "SKILL.md").write_text("# notes\n\nExternal notes.\n", encoding="utf-8")

    shutil.rmtree(legacy_skill_path)
    legacy_skill_path.symlink_to(external_skill, target_is_directory=True)

    apply_result = runner.invoke(cli, ["project", "migrate", "--apply"])

    assert apply_result.exit_code == 0, apply_result.output
    canonical_skill_path = overlay.content_root / "skills" / "notes"
    projected_skill_path = overlay.agents_root / "skills" / "notes"
    assert canonical_skill_path.is_dir()
    assert canonical_skill_path.is_symlink()
    assert canonical_skill_path.resolve() == external_skill
    assert projected_skill_path.is_symlink()
    assert projected_skill_path.readlink() == canonical_skill_path
    assert (external_skill / "SKILL.md").read_text(
        encoding="utf-8"
    ) == "# notes\n\nExternal notes.\n"


def test_project_migrate_reports_unsupported_legacy_overlay(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    runner = CliRunner()
    repo_root = (tmp_path / "repo").resolve()
    repo_root.mkdir(parents=True, exist_ok=True)
    monkeypatch.chdir(repo_root)

    bootstrap_project_overlay(repo_root)
    overlay = require_project_overlay(repo_root)
    overlay.specialists_root.mkdir(parents=True, exist_ok=True)
    (overlay.specialists_root / "broken.toml").write_text(
        "\n".join(
            [
                'name = "broken"',
                'tool = "codex"',
                'provider = "codex"',
                'credential_name = "legacy-creds"',
                'role_name = "broken"',
                'system_prompt_path = "agents/roles/broken/system-prompt.md"',
                'preset_path = "agents/presets/missing.yaml"',
                'auth_path = "agents/tools/codex/auth/legacy-creds"',
                'skills = ["notes"]',
                "",
            ]
        ),
        encoding="utf-8",
    )

    plan_result = runner.invoke(cli, ["project", "migrate"])
    assert plan_result.exit_code == 0, plan_result.output
    plan_payload = json.loads(plan_result.output)
    assert plan_payload["migration_required"] is True
    assert plan_payload["can_apply"] is False
    assert plan_payload["unsupported_reasons"]

    apply_result = runner.invoke(cli, ["project", "migrate", "--apply"])
    assert apply_result.exit_code != 0
    assert "Automatic project migration is not supported" in apply_result.output


def test_native_agent_roles_help_mentions_verbs() -> None:
    result = CliRunner().invoke(cli, ["internals", "native-agent", "roles", "--help"])

    assert result.exit_code == 0
    assert "list" in result.output
    assert "get" in result.output
    assert "init" in result.output
    assert "set" in result.output
    assert "remove" in result.output
    assert "scaffold" not in result.output
    assert "presets" not in result.output


def test_native_agent_has_no_public_presets_group() -> None:
    result = CliRunner().invoke(cli, ["internals", "native-agent", "presets", "--help"])

    assert result.exit_code != 0
    assert "No such command" in result.output


def test_native_agent_recipes_help_mentions_verbs() -> None:
    result = CliRunner().invoke(cli, ["internals", "native-agent", "recipes", "--help"])

    assert result.exit_code == 0
    assert "list" in result.output
    assert "get" in result.output
    assert "add" in result.output
    assert "set" in result.output
    assert "remove" in result.output


def test_native_agent_launch_dossiers_help_mentions_verbs() -> None:
    result = CliRunner().invoke(cli, ["internals", "native-agent", "launch-dossiers", "--help"])

    assert result.exit_code == 0
    assert "list" in result.output
    assert "get" in result.output
    assert "add" in result.output
    assert "set" in result.output
    assert "remove" in result.output
    assert "launch dossiers" in result.output


def test_project_init_bootstraps_local_overlay_without_optional_mailbox_or_easy(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    runner = CliRunner()
    repo_root = tmp_path / "repo"
    repo_root.mkdir(parents=True, exist_ok=True)
    root_gitignore = repo_root / ".gitignore"
    root_gitignore.write_text("existing-entry\n", encoding="utf-8")
    monkeypatch.chdir(repo_root)

    result = runner.invoke(cli, ["project", "init"])

    assert result.exit_code == 0
    payload = json.loads(result.output)
    assert payload["project_root"] == str(repo_root.resolve())
    assert root_gitignore.read_text(encoding="utf-8") == "existing-entry\n"
    assert (repo_root / ".houmao" / ".gitignore").read_text(encoding="utf-8") == "*\n"
    assert (repo_root / ".houmao" / "houmao-config.toml").is_file()
    assert (repo_root / ".houmao" / "catalog.sqlite").is_file()
    assert (repo_root / ".houmao" / "content" / "prompts").is_dir()
    assert (repo_root / ".houmao" / "content" / "auth").is_dir()
    assert (repo_root / ".houmao" / "content" / "skills").is_dir()
    assert (repo_root / ".houmao" / "content" / "setups").is_dir()
    assert not (repo_root / ".houmao" / "agents").exists()
    assert not (repo_root / ".houmao" / "mailbox").exists()
    assert not (repo_root / ".houmao" / "easy").exists()


def test_project_init_uses_overlay_env_override(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    runner = CliRunner()
    repo_root = (tmp_path / "repo").resolve()
    overlay_root = (tmp_path / "ci-overlay").resolve()
    repo_root.mkdir(parents=True, exist_ok=True)
    root_gitignore = repo_root / ".gitignore"
    root_gitignore.write_text("existing-entry\n", encoding="utf-8")
    monkeypatch.chdir(repo_root)

    result = runner.invoke(
        cli,
        ["project", "init"],
        env={PROJECT_OVERLAY_DIR_ENV_VAR: str(overlay_root)},
    )

    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert payload["overlay_root"] == str(overlay_root)
    assert root_gitignore.read_text(encoding="utf-8") == "existing-entry\n"
    assert (overlay_root / ".gitignore").read_text(encoding="utf-8") == "*\n"
    assert (overlay_root / "houmao-config.toml").is_file()
    assert (overlay_root / "catalog.sqlite").is_file()
    assert (overlay_root / "content" / "prompts").is_dir()


def test_project_dir_selector_threads_through_project_subgroups(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    runner = CliRunner()
    selected_project = (tmp_path / "selected-project").resolve()
    selected_project.mkdir(parents=True, exist_ok=True)
    ambient_cwd = (tmp_path / "ambient").resolve()
    ambient_cwd.mkdir(parents=True, exist_ok=True)
    auth_json_path = (tmp_path / "auth.json").resolve()
    auth_json_path.write_text('{"logged_in": true}\n', encoding="utf-8")
    notes_skill_dir = _make_skill_dir(tmp_path, "notes")
    monkeypatch.chdir(ambient_cwd)

    init_result = runner.invoke(
        cli,
        ["project", "--project-dir", str(selected_project), "init"],
    )
    assert init_result.exit_code == 0, init_result.output
    assert (selected_project / ".houmao" / "houmao-config.toml").is_file()
    assert not (ambient_cwd / ".houmao").exists()

    status_result = runner.invoke(
        cli,
        ["project", "--project-dir", str(selected_project), "status"],
    )
    assert status_result.exit_code == 0, status_result.output
    status_payload = json.loads(status_result.output)
    assert status_payload["project_root"] == str(selected_project)
    assert status_payload["overlay_root"] == str((selected_project / ".houmao").resolve())
    assert status_payload["overlay_root_source"] == "project_dir"

    credentials_result = runner.invoke(
        cli,
        [
            "project",
            "--project-dir",
            str(selected_project),
            "credentials",
            "codex",
            "add",
            "--name",
            "work",
            "--api-key",
            "sk-openai",
            "--auth-json",
            str(auth_json_path),
        ],
    )
    assert credentials_result.exit_code == 0, credentials_result.output
    assert json.loads(credentials_result.output)["project_root"] == str(selected_project)

    skills_result = runner.invoke(
        cli,
        [
            "project",
            "--project-dir",
            str(selected_project),
            "skills",
            "add",
            "--name",
            "notes",
            "--source",
            str(notes_skill_dir),
        ],
    )
    assert skills_result.exit_code == 0, skills_result.output
    assert json.loads(skills_result.output)["canonical_path"].startswith(
        str((selected_project / ".houmao").resolve())
    )

    specialist_result = runner.invoke(
        cli,
        [
            "project",
            "--project-dir",
            str(selected_project),
            "specialist",
            "create",
            "--name",
            "researcher",
            "--tool",
            "codex",
            "--credential",
            "work",
            "--system-prompt",
            "You are a focused researcher.",
        ],
    )
    assert specialist_result.exit_code == 0, specialist_result.output

    profile_result = runner.invoke(
        cli,
        [
            "project",
            "--project-dir",
            str(selected_project),
            "profile",
            "create",
            "--name",
            "nightly",
            "--specialist",
            "researcher",
        ],
    )
    assert profile_result.exit_code == 0, profile_result.output

    agents_result = runner.invoke(
        cli,
        ["project", "--project-dir", str(selected_project), "agents", "list"],
    )
    assert agents_result.exit_code == 0, agents_result.output

    mailbox_result = runner.invoke(
        cli,
        ["project", "--project-dir", str(selected_project), "mailbox", "status"],
    )
    assert mailbox_result.exit_code == 0, mailbox_result.output


def test_project_init_rejects_relative_overlay_env(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    runner = CliRunner()
    repo_root = (tmp_path / "repo").resolve()
    repo_root.mkdir(parents=True, exist_ok=True)
    monkeypatch.chdir(repo_root)

    result = runner.invoke(
        cli,
        ["project", "init"],
        env={PROJECT_OVERLAY_DIR_ENV_VAR: "relative/overlay"},
    )

    assert result.exit_code != 0
    assert "HOUMAO_PROJECT_OVERLAY_DIR" in result.output


def test_project_init_rejects_compatibility_profiles_flag(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    runner = CliRunner()
    repo_root = tmp_path / "repo"
    repo_root.mkdir(parents=True, exist_ok=True)
    monkeypatch.chdir(repo_root)

    result = runner.invoke(cli, ["project", "init", "--with-compatibility-profiles"])

    assert result.exit_code != 0
    assert "No such option" in result.output
    assert not (repo_root / ".houmao").exists()


def test_project_init_help_hides_compatibility_profiles_flag() -> None:
    runner = CliRunner()

    result = runner.invoke(cli, ["project", "init", "--help"])

    assert result.exit_code == 0
    assert "--with-compatibility-profiles" not in result.output


def test_project_status_reports_discovered_overlay_from_nested_directory(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    runner = CliRunner()
    repo_root = (tmp_path / "repo").resolve()
    nested_dir = repo_root / "nested" / "child"
    nested_dir.mkdir(parents=True, exist_ok=True)
    bootstrap_project_overlay(repo_root)
    monkeypatch.chdir(nested_dir)

    result = runner.invoke(cli, ["project", "status"])

    assert result.exit_code == 0
    payload = json.loads(result.output)
    assert payload["discovered"] is True
    assert payload["project_root"] == str(repo_root)
    assert payload["overlay_root"] == str((repo_root / ".houmao").resolve())
    assert payload["overlay_root_source"] == "discovered"
    assert payload["overlay_discovery_mode"] == "ancestor"
    assert (
        payload["overlay_discovery_detail"]
        == "Ambient overlay discovery uses nearest-ancestor lookup within the Git boundary."
    )
    assert payload["config_path"] == str((repo_root / ".houmao" / "houmao-config.toml").resolve())
    assert payload["native_agent_projection_root"] == str(
        (repo_root / ".houmao" / "agents").resolve()
    )
    assert payload["native_agent_projection_source"] == "project_config"
    assert payload["project_mailbox_root"] == str((repo_root / ".houmao" / "mailbox").resolve())
    assert payload["project_runtime_root"] == str((repo_root / ".houmao" / "runtime").resolve())
    assert payload["project_memory_root"] == str((repo_root / ".houmao" / "memory").resolve())
    assert payload["project_specialists_root"] == str(
        (repo_root / ".houmao" / "easy" / "specialists").resolve()
    )
    assert payload["requires_project_init"] is False
    assert payload["would_bootstrap_overlay"] is False
    assert (
        payload["selected_overlay_detail"]
        == "Selected overlay root from nearest-ancestor project discovery."
    )
    assert (
        payload["overlay_bootstrap_detail"]
        == "Reused the selected project overlay without implicit bootstrap."
    )


def test_project_status_reports_env_selected_overlay(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    runner = CliRunner()
    repo_root = (tmp_path / "repo").resolve()
    overlay_root = (tmp_path / "ci-overlay").resolve()
    nested_dir = repo_root / "nested" / "child"
    nested_dir.mkdir(parents=True, exist_ok=True)
    bootstrap_project_overlay_at_root(overlay_root)
    monkeypatch.chdir(nested_dir)

    result = runner.invoke(
        cli,
        ["project", "status"],
        env={PROJECT_OVERLAY_DIR_ENV_VAR: str(overlay_root)},
    )

    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert payload["discovered"] is True
    assert payload["overlay_root"] == str(overlay_root)
    assert payload["overlay_root_source"] == "env"
    assert payload["overlay_discovery_mode"] == "ancestor"
    assert payload["config_path"] == str((overlay_root / "houmao-config.toml").resolve())
    assert payload["native_agent_projection_root"] == str((overlay_root / "agents").resolve())
    assert payload["native_agent_projection_source"] == "project_config"
    assert payload["project_mailbox_root"] == str((overlay_root / "mailbox").resolve())


def test_project_status_reports_env_selected_overlay_even_in_cwd_only_mode(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    runner = CliRunner()
    repo_root = (tmp_path / "repo").resolve()
    overlay_root = (tmp_path / "ci-overlay").resolve()
    nested_dir = repo_root / "nested" / "child"
    nested_dir.mkdir(parents=True, exist_ok=True)
    bootstrap_project_overlay(repo_root)
    bootstrap_project_overlay_at_root(overlay_root)
    monkeypatch.chdir(nested_dir)

    result = runner.invoke(
        cli,
        ["project", "status"],
        env={
            PROJECT_OVERLAY_DIR_ENV_VAR: str(overlay_root),
            PROJECT_OVERLAY_DISCOVERY_MODE_ENV_VAR: "cwd_only",
        },
    )

    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert payload["discovered"] is True
    assert payload["overlay_root"] == str(overlay_root)
    assert payload["overlay_root_source"] == "env"
    assert payload["overlay_discovery_mode"] == "cwd_only"
    assert payload["config_path"] == str((overlay_root / "houmao-config.toml").resolve())


def test_project_status_reports_missing_env_selected_overlay_clearly(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    runner = CliRunner()
    repo_root = (tmp_path / "repo").resolve()
    overlay_root = (tmp_path / "ci-overlay").resolve()
    repo_root.mkdir(parents=True, exist_ok=True)
    monkeypatch.chdir(repo_root)

    result = runner.invoke(
        cli,
        ["project", "status"],
        env={PROJECT_OVERLAY_DIR_ENV_VAR: str(overlay_root)},
    )

    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert payload["discovered"] is False
    assert payload["project_root"] is None
    assert payload["overlay_root"] == str(overlay_root)
    assert payload["overlay_root_source"] == "env"
    assert payload["overlay_discovery_mode"] == "ancestor"
    assert payload["config_path"] is None
    assert payload["native_agent_projection_root"] == str((overlay_root / "agents").resolve())
    assert payload["native_agent_projection_source"] == "project_overlay_env"
    assert payload["project_runtime_root"] == str((overlay_root / "runtime").resolve())
    assert payload["project_memory_root"] == str((overlay_root / "memory").resolve())
    assert payload["project_mailbox_root"] == str((overlay_root / "mailbox").resolve())
    assert payload["project_specialists_root"] == str(
        (overlay_root / "easy" / "specialists").resolve()
    )
    assert payload["requires_project_init"] is True
    assert payload["would_bootstrap_overlay"] is False
    assert (
        payload["selected_overlay_detail"]
        == f"Selected overlay root from `HOUMAO_PROJECT_OVERLAY_DIR`. No project overlay exists yet at `{overlay_root}` for this invocation."
    )
    assert (
        payload["overlay_bootstrap_detail"]
        == "Project status used read-only resolution. Stateful project commands require `houmao-mgr project init` or an explicitly selected existing project overlay."
    )


def test_project_status_reports_missing_root_without_creating_overlay(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    runner = CliRunner()
    repo_root = (tmp_path / "repo").resolve()
    nested_dir = (repo_root / "app").resolve()
    nested_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.chdir(nested_dir)

    result = runner.invoke(cli, ["project", "status"])

    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    expected_overlay_root = (nested_dir / ".houmao").resolve()
    assert payload["discovered"] is False
    assert payload["overlay_root"] == str(expected_overlay_root)
    assert payload["overlay_discovery_mode"] == "ancestor"
    assert payload["project_runtime_root"] == str((expected_overlay_root / "runtime").resolve())
    assert payload["project_memory_root"] == str((expected_overlay_root / "memory").resolve())
    assert payload["project_mailbox_root"] == str((expected_overlay_root / "mailbox").resolve())
    assert payload["project_specialists_root"] == str(
        (expected_overlay_root / "easy" / "specialists").resolve()
    )
    assert payload["requires_project_init"] is True
    assert payload["would_bootstrap_overlay"] is False
    assert (
        payload["selected_overlay_detail"]
        == f"Selected overlay root from the default project-aware `<cwd>/.houmao` candidate. No project overlay exists yet at `{expected_overlay_root}` for this invocation."
    )
    assert (
        payload["overlay_bootstrap_detail"]
        == "Project status used read-only resolution. Stateful project commands require `houmao-mgr project init` or an explicitly selected existing project overlay."
    )
    assert not expected_overlay_root.exists()


def test_project_status_reports_cwd_only_mode_against_cwd_overlay_candidate(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    runner = CliRunner()
    repo_root = (tmp_path / "repo").resolve()
    nested_dir = (repo_root / "app").resolve()
    nested_dir.mkdir(parents=True, exist_ok=True)
    bootstrap_project_overlay(repo_root)
    monkeypatch.chdir(nested_dir)

    result = runner.invoke(
        cli,
        ["project", "status"],
        env={PROJECT_OVERLAY_DISCOVERY_MODE_ENV_VAR: "cwd_only"},
    )

    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    expected_overlay_root = (nested_dir / ".houmao").resolve()
    assert payload["discovered"] is False
    assert payload["overlay_root"] == str(expected_overlay_root)
    assert payload["overlay_root_source"] == "default"
    assert payload["overlay_discovery_mode"] == "cwd_only"
    assert (
        payload["overlay_discovery_detail"]
        == "Ambient overlay discovery is restricted to `<cwd>/.houmao/houmao-config.toml` for this invocation."
    )
    assert (
        payload["selected_overlay_detail"]
        == f"Selected overlay root from the cwd-local project-aware `<cwd>/.houmao` candidate. No project overlay exists yet at `{expected_overlay_root}` for this invocation."
    )


def test_project_credentials_add_requires_initialized_project(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    runner = CliRunner()
    repo_root = (tmp_path / "repo").resolve()
    repo_root.mkdir(parents=True, exist_ok=True)
    monkeypatch.chdir(repo_root)

    result = runner.invoke(
        cli,
        [
            "project",
            "credentials",
            "codex",
            "add",
            "--name",
            "personal",
            "--api-key",
            "sk-openai",
        ],
    )

    assert result.exit_code != 0
    assert "houmao-mgr project init" in result.output
    assert not (repo_root / ".houmao").exists()


def test_native_agent_tool_get_requires_native_agent_root(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    runner = CliRunner()
    repo_root = (tmp_path / "repo").resolve()
    repo_root.mkdir(parents=True, exist_ok=True)
    monkeypatch.chdir(repo_root)

    result = runner.invoke(cli, ["internals", "native-agent", "tools", "codex", "get"])

    assert result.exit_code != 0
    assert "Pass `--native-agent-root`" in result.output
    assert not (repo_root / ".houmao").exists()


def test_native_agent_role_init_uses_explicit_native_agent_root(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    runner = CliRunner()
    repo_root = (tmp_path / "repo").resolve()
    repo_root.mkdir(parents=True, exist_ok=True)
    monkeypatch.chdir(repo_root)

    native_agent_root = (repo_root / ".houmao" / "agents").resolve()

    result = runner.invoke(
        cli,
        [
            "internals",
            "native-agent",
            "roles",
            "init",
            "--native-agent-root",
            str(native_agent_root),
            "--name",
            "researcher",
        ],
    )

    assert result.exit_code == 0, result.output
    assert not (repo_root / ".houmao" / "houmao-config.toml").exists()
    assert (native_agent_root / "roles" / "researcher" / "system-prompt.md").is_file()


def test_native_agent_role_list_requires_native_agent_root(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    runner = CliRunner()
    repo_root = (tmp_path / "repo").resolve()
    repo_root.mkdir(parents=True, exist_ok=True)
    monkeypatch.chdir(repo_root)

    result = runner.invoke(cli, ["internals", "native-agent", "roles", "list"])

    assert result.exit_code != 0
    assert "Pass `--native-agent-root`" in result.output
    assert not (repo_root / ".houmao").exists()


def test_project_credentials_get_and_project_tool_setups_flow(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    runner = CliRunner()
    repo_root = (tmp_path / "repo").resolve()
    repo_root.mkdir(parents=True, exist_ok=True)
    codex_auth_json = tmp_path / "codex-auth.json"
    codex_auth_json.write_text('{"logged_in": true}\n', encoding="utf-8")
    monkeypatch.chdir(repo_root)

    assert runner.invoke(cli, ["project", "init"]).exit_code == 0

    assert (
        runner.invoke(
            cli,
            [
                "project",
                "credentials",
                "claude",
                "add",
                "--name",
                "work",
                "--api-key",
                "sk-claude",
                "--base-url",
                "https://claude.example.test",
            ],
        ).exit_code
        == 0
    )
    assert (
        runner.invoke(
            cli,
            [
                "project",
                "credentials",
                "codex",
                "add",
                "--name",
                "personal",
                "--api-key",
                "sk-openai",
                "--auth-json",
                str(codex_auth_json),
            ],
        ).exit_code
        == 0
    )
    claude_get_result = runner.invoke(cli, _native_agent_args(repo_root, "tools", "claude", "get"))
    assert claude_get_result.exit_code == 0
    claude_get_payload = json.loads(claude_get_result.output)
    assert claude_get_payload["tool"] == "claude"
    assert "default" in claude_get_payload["setups"]
    assert len(claude_get_payload["auth_bundles"]) == 1
    assert claude_get_payload["auth_bundles"][0] != "work"

    add_setup_result = runner.invoke(
        cli,
        _native_agent_args(
            repo_root,
            "tools",
            "claude",
            "setups",
            "add",
            "--name",
            "research",
        ),
    )
    assert add_setup_result.exit_code == 0
    assert (
        repo_root
        / ".houmao"
        / "agents"
        / "tools"
        / "claude"
        / "setups"
        / "research"
        / "settings.json"
    ).is_file()

    get_setup_result = runner.invoke(
        cli,
        _native_agent_args(
            repo_root,
            "tools",
            "claude",
            "setups",
            "get",
            "--name",
            "research",
        ),
    )
    assert get_setup_result.exit_code == 0
    assert "settings.json" in json.loads(get_setup_result.output)["files"]

    get_auth_result = runner.invoke(
        cli,
        ["project", "credentials", "claude", "get", "--name", "work"],
    )
    assert get_auth_result.exit_code == 0
    get_auth_payload = json.loads(get_auth_result.output)
    assert get_auth_payload["env"]["ANTHROPIC_API_KEY"] == {"present": True, "redacted": True}
    assert get_auth_payload["env"]["ANTHROPIC_BASE_URL"] == {
        "present": True,
        "value": "https://claude.example.test",
    }

    remove_setup_result = runner.invoke(
        cli,
        _native_agent_args(
            repo_root,
            "tools",
            "claude",
            "setups",
            "remove",
            "--name",
            "research",
        ),
    )
    assert remove_setup_result.exit_code == 0
    assert not (
        repo_root / ".houmao" / "agents" / "tools" / "claude" / "setups" / "research"
    ).exists()


def test_native_agent_roles_init_list_get_and_recipes_flow(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    runner = CliRunner()
    repo_root = (tmp_path / "repo").resolve()
    repo_root.mkdir(parents=True, exist_ok=True)
    monkeypatch.chdir(repo_root)

    assert runner.invoke(cli, ["project", "init"]).exit_code == 0

    init_result = runner.invoke(
        cli, _native_agent_args(repo_root, "roles", "init", "--name", "researcher")
    )
    assert init_result.exit_code == 0
    assert (
        repo_root / ".houmao" / "agents" / "roles" / "researcher" / "system-prompt.md"
    ).is_file()

    list_result = runner.invoke(cli, _native_agent_args(repo_root, "roles", "list"))
    assert list_result.exit_code == 0
    listed_roles = {item["name"] for item in json.loads(list_result.output)["roles"]}
    assert "researcher" in listed_roles

    preset_add_result = runner.invoke(
        cli,
        [
            "internals",
            "native-agent",
            "recipes",
            "add",
            "--name",
            "researcher-claude-default",
            "--role",
            "researcher",
            "--tool",
            "claude",
            "--auth",
            "default",
            "--skill",
            "notes",
            "--prompt-mode",
            "unattended",
            "--native-agent-root",
            str((repo_root / ".houmao" / "agents").resolve()),
        ],
    )
    assert preset_add_result.exit_code == 0

    preset_get_result = runner.invoke(
        cli,
        [
            "internals",
            "native-agent",
            "recipes",
            "get",
            "--name",
            "researcher-claude-default",
            "--native-agent-root",
            str((repo_root / ".houmao" / "agents").resolve()),
        ],
    )
    assert preset_get_result.exit_code == 0
    preset_payload = json.loads(preset_get_result.output)
    assert preset_payload["name"] == "researcher-claude-default"
    assert preset_payload["skills"] == ["notes"]
    assert preset_payload["auth"] == "default"
    assert preset_payload["launch"] == {"prompt_mode": "unattended"}

    role_get_result = runner.invoke(
        cli, _native_agent_args(repo_root, "roles", "get", "--name", "researcher")
    )
    assert role_get_result.exit_code == 0
    role_payload = json.loads(role_get_result.output)
    assert role_payload["system_prompt_exists"] is True
    assert "system_prompt_text" not in role_payload
    assert len(role_payload["recipes"]) == 1

    role_remove_result = runner.invoke(
        cli,
        _native_agent_args(repo_root, "roles", "remove", "--name", "researcher"),
    )
    assert role_remove_result.exit_code != 0
    assert "still reference" in role_remove_result.output

    preset_remove_result = runner.invoke(
        cli,
        _native_agent_args(
            repo_root,
            "recipes",
            "remove",
            "--name",
            "researcher-claude-default",
        ),
    )
    assert preset_remove_result.exit_code == 0

    role_remove_result = runner.invoke(
        cli, _native_agent_args(repo_root, "roles", "remove", "--name", "researcher")
    )
    assert role_remove_result.exit_code == 0
    assert not (repo_root / ".houmao" / "agents" / "roles" / "researcher").exists()


def test_native_agent_roles_get_include_prompt_reports_prompt_text_and_empty_prompt(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    runner = CliRunner()
    repo_root = (tmp_path / "repo").resolve()
    repo_root.mkdir(parents=True, exist_ok=True)
    monkeypatch.chdir(repo_root)

    assert runner.invoke(cli, ["project", "init"]).exit_code == 0
    init_result = runner.invoke(
        cli,
        [
            "internals",
            "native-agent",
            "roles",
            "init",
            "--name",
            "researcher",
            "--system-prompt",
            "Investigate failures carefully.",
            "--native-agent-root",
            str((repo_root / ".houmao" / "agents").resolve()),
        ],
    )
    assert init_result.exit_code == 0, init_result.output

    default_get_result = runner.invoke(
        cli,
        _native_agent_args(repo_root, "roles", "get", "--name", "researcher"),
    )
    assert default_get_result.exit_code == 0, default_get_result.output
    default_payload = json.loads(default_get_result.output)
    assert "system_prompt_text" not in default_payload

    include_prompt_result = runner.invoke(
        cli,
        _native_agent_args(repo_root, "roles", "get", "--name", "researcher", "--include-prompt"),
    )
    assert include_prompt_result.exit_code == 0, include_prompt_result.output
    include_prompt_payload = json.loads(include_prompt_result.output)
    assert include_prompt_payload["system_prompt_exists"] is True
    assert include_prompt_payload["system_prompt_text"] == "Investigate failures carefully."

    clear_result = runner.invoke(
        cli,
        [
            "internals",
            "native-agent",
            "roles",
            "set",
            "--name",
            "researcher",
            "--clear-system-prompt",
            "--native-agent-root",
            str((repo_root / ".houmao" / "agents").resolve()),
        ],
    )
    assert clear_result.exit_code == 0, clear_result.output

    promptless_get_result = runner.invoke(
        cli,
        _native_agent_args(repo_root, "roles", "get", "--name", "researcher", "--include-prompt"),
    )
    assert promptless_get_result.exit_code == 0, promptless_get_result.output
    promptless_payload = json.loads(promptless_get_result.output)
    assert promptless_payload["system_prompt_exists"] is True
    assert promptless_payload["system_prompt_text"] == ""


def test_main_renders_native_agent_recipes_list_malformed_recipe_without_traceback(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    runner = CliRunner()
    repo_root = (tmp_path / "repo").resolve()
    repo_root.mkdir(parents=True, exist_ok=True)
    monkeypatch.chdir(repo_root)

    assert runner.invoke(cli, ["project", "init"]).exit_code == 0

    broken_path = repo_root / ".houmao" / "agents" / "presets" / "broken.yaml"
    broken_path.parent.mkdir(parents=True, exist_ok=True)
    broken_path.write_text(
        "\n".join(
            [
                "role: researcher",
                "tool: codex",
                "setup: default",
                "skills: []",
                "unknown_field: nope",
                "",
            ]
        ),
        encoding="utf-8",
    )

    exit_code = command_main.main(_native_agent_args(repo_root, "recipes", "list"))
    captured = capsys.readouterr()

    assert exit_code == 1
    assert str(broken_path) in captured.err
    assert "unsupported top-level field(s): unknown_field" in captured.err
    assert "Traceback" not in captured.err


def test_main_renders_native_agent_recipes_get_malformed_recipe_without_traceback(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    runner = CliRunner()
    repo_root = (tmp_path / "repo").resolve()
    repo_root.mkdir(parents=True, exist_ok=True)
    monkeypatch.chdir(repo_root)

    assert runner.invoke(cli, ["project", "init"]).exit_code == 0

    broken_path = repo_root / ".houmao" / "agents" / "presets" / "broken.yaml"
    broken_path.parent.mkdir(parents=True, exist_ok=True)
    broken_path.write_text(
        "\n".join(
            [
                "role: researcher",
                "tool: codex",
                "setup: default",
                "skills: []",
                "unknown_field: nope",
                "",
            ]
        ),
        encoding="utf-8",
    )

    exit_code = command_main.main(
        _native_agent_args(repo_root, "recipes", "get", "--name", "broken")
    )
    captured = capsys.readouterr()

    assert exit_code == 1
    assert str(broken_path) in captured.err
    assert "unsupported top-level field(s): unknown_field" in captured.err
    assert "Traceback" not in captured.err


def test_main_renders_native_agent_roles_get_malformed_recipe_without_traceback(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    runner = CliRunner()
    repo_root = (tmp_path / "repo").resolve()
    repo_root.mkdir(parents=True, exist_ok=True)
    monkeypatch.chdir(repo_root)

    assert runner.invoke(cli, ["project", "init"]).exit_code == 0
    assert (
        runner.invoke(
            cli,
            _native_agent_args(repo_root, "roles", "init", "--name", "researcher"),
        ).exit_code
        == 0
    )

    broken_path = repo_root / ".houmao" / "agents" / "presets" / "broken.yaml"
    broken_path.parent.mkdir(parents=True, exist_ok=True)
    broken_path.write_text(
        "\n".join(
            [
                "role: researcher",
                "tool: codex",
                "setup: default",
                "skills: []",
                "unknown_field: nope",
                "",
            ]
        ),
        encoding="utf-8",
    )

    exit_code = command_main.main(
        _native_agent_args(repo_root, "roles", "get", "--name", "researcher")
    )
    captured = capsys.readouterr()

    assert exit_code == 1
    assert str(broken_path) in captured.err
    assert "unsupported top-level field(s): unknown_field" in captured.err
    assert "Traceback" not in captured.err


def test_native_agent_recipes_set_preserves_advanced_blocks(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    runner = CliRunner()
    repo_root = (tmp_path / "repo").resolve()
    repo_root.mkdir(parents=True, exist_ok=True)
    monkeypatch.chdir(repo_root)

    assert runner.invoke(cli, ["project", "init"]).exit_code == 0

    result = runner.invoke(
        cli,
        [
            "internals",
            "native-agent",
            "roles",
            "init",
            "--name",
            "researcher",
            "--native-agent-root",
            str((repo_root / ".houmao" / "agents").resolve()),
        ],
    )
    assert result.exit_code == 0, result.output

    preset_path = repo_root / ".houmao" / "agents" / "presets" / "researcher-codex-default.yaml"
    preset_path.parent.mkdir(parents=True, exist_ok=True)
    preset_path.write_text(
        "\n".join(
            [
                "role: researcher",
                "tool: codex",
                "setup: default",
                "skills:",
                "  - notes",
                "auth: default",
                "launch:",
                "  prompt_mode: unattended",
                "  env_records:",
                '    FEATURE_FLAG_X: "1"',
                "mailboxes:",
                "  offline: null",
                "  online: null",
                "extra:",
                "  gateway:",
                "    host: 127.0.0.1",
                "    port: 43123",
                "",
            ]
        ),
        encoding="utf-8",
    )

    result = runner.invoke(
        cli,
        [
            "internals",
            "native-agent",
            "recipes",
            "set",
            "--name",
            "researcher-codex-default",
            "--auth",
            "reviewer-creds",
            "--add-skill",
            "extra-notes",
            "--native-agent-root",
            str((repo_root / ".houmao" / "agents").resolve()),
        ],
    )

    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert payload["auth"] == "reviewer-creds"
    assert payload["skills"] == ["notes", "extra-notes"]
    assert payload["launch"] == {
        "prompt_mode": "unattended",
        "env_records": {"FEATURE_FLAG_X": "1"},
    }
    assert payload["mailboxes"] == {"offline": None, "online": None}
    assert payload["extra"] == {"gateway": {"host": "127.0.0.1", "port": 43123}}


def test_native_agent_recipes_add_and_set_support_unified_model_config(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    runner = CliRunner()
    repo_root = (tmp_path / "repo").resolve()
    repo_root.mkdir(parents=True, exist_ok=True)
    monkeypatch.chdir(repo_root)

    assert runner.invoke(cli, ["project", "init"]).exit_code == 0
    assert (
        runner.invoke(
            cli,
            _native_agent_args(repo_root, "roles", "init", "--name", "researcher"),
        ).exit_code
        == 0
    )

    add_result = runner.invoke(
        cli,
        [
            "internals",
            "native-agent",
            "recipes",
            "add",
            "--name",
            "researcher-codex-default",
            "--role",
            "researcher",
            "--tool",
            "codex",
            "--model",
            "gpt-5.4",
            "--reasoning-level",
            "6",
            "--native-agent-root",
            str((repo_root / ".houmao" / "agents").resolve()),
        ],
    )

    assert add_result.exit_code == 0, add_result.output
    get_payload = json.loads(
        runner.invoke(
            cli,
            _native_agent_args(
                repo_root,
                "recipes",
                "get",
                "--name",
                "researcher-codex-default",
            ),
        ).output
    )
    assert get_payload["launch"] == {
        "prompt_mode": "unattended",
        "model": {"name": "gpt-5.4", "reasoning": {"level": 6}},
    }

    set_result = runner.invoke(
        cli,
        [
            "internals",
            "native-agent",
            "recipes",
            "set",
            "--name",
            "researcher-codex-default",
            "--clear-model",
            "--reasoning-level",
            "4",
            "--native-agent-root",
            str((repo_root / ".houmao" / "agents").resolve()),
        ],
    )

    assert set_result.exit_code == 0, set_result.output
    set_payload = json.loads(set_result.output)
    assert set_payload["launch"] == {
        "prompt_mode": "unattended",
        "model": {"reasoning": {"level": 4}},
    }

    clear_reasoning_result = runner.invoke(
        cli,
        [
            "internals",
            "native-agent",
            "recipes",
            "set",
            "--name",
            "researcher-codex-default",
            "--clear-reasoning-level",
            "--native-agent-root",
            str((repo_root / ".houmao" / "agents").resolve()),
        ],
    )

    assert clear_reasoning_result.exit_code == 0, clear_reasoning_result.output
    clear_payload = json.loads(clear_reasoning_result.output)
    assert clear_payload["launch"] == {"prompt_mode": "unattended"}


def test_native_agent_recipes_add_rejects_negative_reasoning_level(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    runner = CliRunner()
    repo_root = (tmp_path / "repo").resolve()
    repo_root.mkdir(parents=True, exist_ok=True)
    monkeypatch.chdir(repo_root)

    assert runner.invoke(cli, ["project", "init"]).exit_code == 0
    assert (
        runner.invoke(
            cli,
            [
                "internals",
                "native-agent",
                "roles",
                "init",
                "--name",
                "researcher",
                "--system-prompt",
                "Research carefully.",
                "--native-agent-root",
                str((repo_root / ".houmao" / "agents").resolve()),
            ],
        ).exit_code
        == 0
    )

    result = runner.invoke(
        cli,
        [
            "internals",
            "native-agent",
            "recipes",
            "add",
            "--name",
            "researcher-codex-default",
            "--role",
            "researcher",
            "--tool",
            "codex",
            "--reasoning-level",
            "-1",
            "--native-agent-root",
            str((repo_root / ".houmao" / "agents").resolve()),
        ],
    )

    assert result.exit_code != 0
    assert "--reasoning-level" in result.output


def test_project_specialist_create_list_get_and_remove_preserves_shared_artifacts(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    runner = CliRunner()
    repo_root = (tmp_path / "repo").resolve()
    repo_root.mkdir(parents=True, exist_ok=True)
    auth_json_path = tmp_path / "auth.json"
    auth_json_path.write_text('{"logged_in": true}\n', encoding="utf-8")
    skill_dir = _make_skill_dir(tmp_path, "notes")
    monkeypatch.chdir(repo_root)

    assert runner.invoke(cli, ["project", "init"]).exit_code == 0

    create_result = runner.invoke(
        cli,
        [
            "project",
            "specialist",
            "create",
            "--name",
            "researcher",
            "--system-prompt",
            "You are a precise repo researcher.",
            "--tool",
            "codex",
            "--api-key",
            "sk-openai",
            "--codex-auth-json",
            str(auth_json_path),
            "--with-skill",
            str(skill_dir),
        ],
    )

    assert create_result.exit_code == 0, create_result.output
    create_payload = json.loads(create_result.output)
    metadata_path = Path(create_payload["metadata_path"])
    assert metadata_path.is_file()
    assert (
        repo_root / ".houmao" / "agents" / "presets" / "researcher-codex-default.yaml"
    ).is_file()
    assert (
        _project_auth_root(repo_root, tool="codex", name="researcher-creds") / "files" / "auth.json"
    ).is_file()
    assert (repo_root / ".houmao" / "agents" / "skills" / "notes" / "SKILL.md").is_file()

    list_result = runner.invoke(cli, ["project", "specialist", "list"])
    assert list_result.exit_code == 0
    assert [item["name"] for item in json.loads(list_result.output)["specialists"]] == [
        "researcher"
    ]

    get_result = runner.invoke(cli, ["project", "specialist", "get", "--name", "researcher"])
    assert get_result.exit_code == 0
    get_payload = json.loads(get_result.output)
    assert get_payload["preset_name"] == "researcher-codex-default"
    assert get_payload["tool"] == "codex"
    assert get_payload["credential"] == "researcher-creds"
    assert get_payload["skills"] == ["notes"]
    assert get_payload["launch"] == {"prompt_mode": "unattended"}

    remove_result = runner.invoke(cli, ["project", "specialist", "remove", "--name", "researcher"])
    assert remove_result.exit_code == 0
    assert metadata_path.is_file()
    assert not (repo_root / ".houmao" / "agents" / "roles" / "researcher").exists()
    assert (repo_root / ".houmao" / "agents" / "skills" / "notes" / "SKILL.md").is_file()
    assert (
        _project_auth_root(repo_root, tool="codex", name="researcher-creds") / "files" / "auth.json"
    ).is_file()
    list_after_remove = runner.invoke(cli, ["project", "specialist", "list"])
    assert list_after_remove.exit_code == 0
    assert json.loads(list_after_remove.output)["specialists"] == []


def test_project_specialist_create_allows_promptless_specialist(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    runner = CliRunner()
    repo_root = (tmp_path / "repo").resolve()
    repo_root.mkdir(parents=True, exist_ok=True)
    auth_json_path = tmp_path / "auth.json"
    auth_json_path.write_text('{"logged_in": true}\n', encoding="utf-8")
    monkeypatch.chdir(repo_root)

    assert runner.invoke(cli, ["project", "init"]).exit_code == 0

    create_result = runner.invoke(
        cli,
        [
            "project",
            "specialist",
            "create",
            "--name",
            "reviewer",
            "--tool",
            "codex",
            "--api-key",
            "sk-openai",
            "--codex-auth-json",
            str(auth_json_path),
        ],
    )

    assert create_result.exit_code == 0, create_result.output
    create_payload = json.loads(create_result.output)
    assert create_payload["credential"] == "reviewer-creds"
    prompt_path = repo_root / ".houmao" / "agents" / "roles" / "reviewer" / "system-prompt.md"
    assert prompt_path.is_file()
    assert prompt_path.read_text(encoding="utf-8") == ""


def test_project_specialist_stores_and_clears_system_skill_policy(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    runner = CliRunner()
    repo_root = (tmp_path / "repo").resolve()
    repo_root.mkdir(parents=True, exist_ok=True)
    auth_json_path = tmp_path / "auth.json"
    auth_json_path.write_text('{"logged_in": true}\n', encoding="utf-8")
    monkeypatch.chdir(repo_root)

    assert runner.invoke(cli, ["project", "init"]).exit_code == 0

    create_result = runner.invoke(
        cli,
        [
            "project",
            "specialist",
            "create",
            "--name",
            "researcher",
            "--tool",
            "codex",
            "--api-key",
            "sk-openai",
            "--codex-auth-json",
            str(auth_json_path),
            "--system-skill-pack",
            "admin",
        ],
    )

    assert create_result.exit_code == 0, create_result.output
    create_payload = json.loads(create_result.output)
    assert create_payload["system_skills"] == {
        "mode": "extend",
        "packs": ["admin"],
    }
    preset_path = Path(create_payload["generated"]["preset"])
    preset_payload = yaml.safe_load(preset_path.read_text(encoding="utf-8"))
    assert preset_payload["launch"]["system_skills"] == {
        "mode": "extend",
        "packs": ["admin"],
    }

    get_result = runner.invoke(
        cli,
        ["project", "specialist", "get", "--name", "researcher"],
    )
    assert get_result.exit_code == 0, get_result.output
    assert json.loads(get_result.output)["system_skills"] == {
        "mode": "extend",
        "packs": ["admin"],
    }

    clear_result = runner.invoke(
        cli,
        [
            "project",
            "specialist",
            "set",
            "--name",
            "researcher",
            "--clear-system-skills",
        ],
    )
    assert clear_result.exit_code == 0, clear_result.output
    clear_payload = json.loads(clear_result.output)
    assert "system_skills" not in clear_payload
    preset_payload_after_clear = yaml.safe_load(preset_path.read_text(encoding="utf-8"))
    assert "system_skills" not in preset_payload_after_clear["launch"]


def test_project_specialist_rejects_removed_system_skill_selector(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    runner = CliRunner()
    repo_root = (tmp_path / "repo").resolve()
    repo_root.mkdir(parents=True, exist_ok=True)
    auth_json_path = tmp_path / "auth.json"
    auth_json_path.write_text('{"logged_in": true}\n', encoding="utf-8")
    monkeypatch.chdir(repo_root)

    assert runner.invoke(cli, ["project", "init"]).exit_code == 0

    create_result = runner.invoke(
        cli,
        [
            "project",
            "specialist",
            "create",
            "--name",
            "researcher",
            "--tool",
            "codex",
            "--api-key",
            "sk-openai",
            "--codex-auth-json",
            str(auth_json_path),
            "--system-skill-pack",
            "unknown",
        ],
    )

    assert create_result.exit_code != 0
    assert "Unknown system-skill pack `unknown`" in create_result.output
    get_result = runner.invoke(cli, ["project", "specialist", "get", "--name", "researcher"])
    assert get_result.exit_code != 0


def test_project_specialist_list_fails_without_bootstrapping_missing_overlay(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    runner = CliRunner()
    repo_root = (tmp_path / "repo").resolve()
    repo_root.mkdir(parents=True, exist_ok=True)
    monkeypatch.chdir(repo_root)

    result = runner.invoke(cli, ["project", "specialist", "list"])

    assert result.exit_code != 0
    assert str((repo_root / ".houmao").resolve()) in result.output
    assert "uses non-creating resolution and did not bootstrap it" in result.output
    assert not (repo_root / ".houmao").exists()


def test_project_specialist_create_can_persist_as_is_opt_out(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    runner = CliRunner()
    repo_root = (tmp_path / "repo").resolve()
    repo_root.mkdir(parents=True, exist_ok=True)
    auth_json_path = tmp_path / "auth.json"
    auth_json_path.write_text('{"logged_in": true}\n', encoding="utf-8")
    monkeypatch.chdir(repo_root)

    assert runner.invoke(cli, ["project", "init"]).exit_code == 0

    create_result = runner.invoke(
        cli,
        [
            "project",
            "specialist",
            "create",
            "--name",
            "reviewer",
            "--tool",
            "codex",
            "--api-key",
            "sk-openai",
            "--codex-auth-json",
            str(auth_json_path),
            "--no-unattended",
        ],
    )

    assert create_result.exit_code == 0, create_result.output
    create_payload = json.loads(create_result.output)
    preset_path = Path(create_payload["generated"]["preset"])
    preset_payload = json.loads(
        runner.invoke(
            cli,
            ["project", "specialist", "get", "--name", "reviewer"],
        ).output
    )

    assert yaml.safe_load(preset_path.read_text(encoding="utf-8"))["launch"] == {
        "prompt_mode": "as_is"
    }
    assert preset_payload["launch"] == {"prompt_mode": "as_is"}


def test_project_credentials_claude_add_supports_oauth_only_bundle(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    runner = CliRunner()
    repo_root = (tmp_path / "repo").resolve()
    repo_root.mkdir(parents=True, exist_ok=True)
    monkeypatch.chdir(repo_root)

    assert runner.invoke(cli, ["project", "init"]).exit_code == 0

    result = runner.invoke(
        cli,
        [
            "project",
            "credentials",
            "claude",
            "add",
            "--name",
            "oauth-only",
            "--oauth-token",
            "oauth-token-123",
            "--base-url",
            "https://claude.example.test",
        ],
    )

    assert result.exit_code == 0, result.output
    env_file = _project_auth_root(repo_root, tool="claude", name="oauth-only") / "env" / "vars.env"
    assert env_file.read_text(encoding="utf-8").splitlines() == [
        "CLAUDE_CODE_OAUTH_TOKEN=oauth-token-123",
        "ANTHROPIC_BASE_URL=https://claude.example.test",
    ]

    get_result = runner.invoke(
        cli,
        ["project", "credentials", "claude", "get", "--name", "oauth-only"],
    )
    assert get_result.exit_code == 0, get_result.output
    payload = json.loads(get_result.output)
    assert payload["env"]["CLAUDE_CODE_OAUTH_TOKEN"] == {"present": True, "redacted": True}
    assert payload["env"]["ANTHROPIC_BASE_URL"] == {
        "present": True,
        "value": "https://claude.example.test",
    }


def test_project_credentials_claude_set_refreshes_config_dir_import_without_clearing_other_values(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    runner = CliRunner()
    repo_root = (tmp_path / "repo").resolve()
    repo_root.mkdir(parents=True, exist_ok=True)
    template_path = tmp_path / "claude-state-template.json"
    template_path.write_text('{"custom": {"keep": true}}\n', encoding="utf-8")
    config_dir_a = _make_claude_config_dir(tmp_path, "vendor-a", token_suffix="alpha")
    config_dir_b = _make_claude_config_dir(tmp_path, "vendor-b", token_suffix="beta")
    monkeypatch.chdir(repo_root)

    assert runner.invoke(cli, ["project", "init"]).exit_code == 0

    add_result = runner.invoke(
        cli,
        [
            "project",
            "credentials",
            "claude",
            "add",
            "--name",
            "vendor-login",
            "--oauth-token",
            "oauth-token-123",
            "--base-url",
            "https://claude.example.test",
            "--state-template-file",
            str(template_path),
            "--config-dir",
            str(config_dir_a),
        ],
    )
    assert add_result.exit_code == 0, add_result.output

    auth_root = _project_auth_root(repo_root, tool="claude", name="vendor-login")
    files_root = auth_root / "files"
    assert json.loads((files_root / ".credentials.json").read_text(encoding="utf-8")) == {
        "claudeAiOauth": {"accessToken": "vendor-alpha"}
    }
    assert json.loads((files_root / ".claude.json").read_text(encoding="utf-8")) == {
        "hasCompletedOnboarding": True,
        "numStartups": 5,
    }
    assert json.loads((files_root / "claude_state.template.json").read_text(encoding="utf-8")) == {
        "custom": {"keep": True}
    }

    set_result = runner.invoke(
        cli,
        [
            "project",
            "credentials",
            "claude",
            "set",
            "--name",
            "vendor-login",
            "--config-dir",
            str(config_dir_b),
            "--model",
            "claude-sonnet-4-5",
        ],
    )
    assert set_result.exit_code == 0, set_result.output

    assert json.loads((files_root / ".credentials.json").read_text(encoding="utf-8")) == {
        "claudeAiOauth": {"accessToken": "vendor-beta"}
    }
    assert json.loads((files_root / ".claude.json").read_text(encoding="utf-8")) == {
        "hasCompletedOnboarding": True,
        "numStartups": 4,
    }
    assert json.loads((files_root / "claude_state.template.json").read_text(encoding="utf-8")) == {
        "custom": {"keep": True}
    }
    env_file = auth_root / "env" / "vars.env"
    assert env_file.read_text(encoding="utf-8").splitlines() == [
        "CLAUDE_CODE_OAUTH_TOKEN=oauth-token-123",
        "ANTHROPIC_BASE_URL=https://claude.example.test",
        "ANTHROPIC_MODEL=claude-sonnet-4-5",
    ]

    get_result = runner.invoke(
        cli,
        ["project", "credentials", "claude", "get", "--name", "vendor-login"],
    )
    assert get_result.exit_code == 0, get_result.output
    payload = json.loads(get_result.output)
    assert payload["env"]["CLAUDE_CODE_OAUTH_TOKEN"] == {"present": True, "redacted": True}
    assert payload["files"][".credentials.json"]["present"] is True
    assert payload["files"][".claude.json"]["present"] is True
    assert "vendor-alpha" not in get_result.output
    assert "vendor-beta" not in get_result.output

    clear_result = runner.invoke(
        cli,
        [
            "project",
            "credentials",
            "claude",
            "set",
            "--name",
            "vendor-login",
            "--clear-config-dir",
        ],
    )
    assert clear_result.exit_code == 0, clear_result.output
    assert not (files_root / ".credentials.json").exists()
    assert not (files_root / ".claude.json").exists()
    assert (files_root / "claude_state.template.json").is_file()


def test_project_credentials_rename_preserves_identity_and_updates_launch_profile_display_name(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    runner = CliRunner()
    repo_root = (tmp_path / "repo").resolve()
    repo_root.mkdir(parents=True, exist_ok=True)
    monkeypatch.chdir(repo_root)

    assert runner.invoke(cli, ["project", "init"]).exit_code == 0
    assert (
        runner.invoke(
            cli,
            _native_agent_args(repo_root, "roles", "init", "--name", "reviewer"),
        ).exit_code
        == 0
    )
    assert (
        runner.invoke(
            cli,
            [
                "internals",
                "native-agent",
                "recipes",
                "add",
                "--name",
                "reviewer-codex-default",
                "--role",
                "reviewer",
                "--tool",
                "codex",
                "--native-agent-root",
                str((repo_root / ".houmao" / "agents").resolve()),
            ],
        ).exit_code
        == 0
    )
    assert (
        runner.invoke(
            cli,
            [
                "project",
                "credentials",
                "codex",
                "add",
                "--name",
                "work",
                "--api-key",
                "sk-openai",
            ],
        ).exit_code
        == 0
    )

    initial_auth_result = runner.invoke(
        cli,
        ["project", "credentials", "codex", "get", "--name", "work"],
    )
    assert initial_auth_result.exit_code == 0, initial_auth_result.output
    initial_auth_payload = json.loads(initial_auth_result.output)
    initial_projection_path = Path(initial_auth_payload["path"])
    assert initial_projection_path.is_dir()

    add_profile_result = runner.invoke(
        cli,
        [
            "internals",
            "native-agent",
            "launch-dossiers",
            "add",
            "--name",
            "reviewer-default",
            "--recipe",
            "reviewer-codex-default",
            "--auth",
            "work",
            "--native-agent-root",
            str((repo_root / ".houmao" / "agents").resolve()),
        ],
    )
    assert add_profile_result.exit_code == 0, add_profile_result.output

    rename_result = runner.invoke(
        cli,
        [
            "project",
            "credentials",
            "codex",
            "rename",
            "--name",
            "work",
            "--to",
            "breakglass",
        ],
    )
    assert rename_result.exit_code == 0, rename_result.output
    rename_payload = json.loads(rename_result.output)
    assert rename_payload["previous_name"] == "work"
    assert rename_payload["name"] == "breakglass"
    assert rename_payload["bundle_ref"] == initial_auth_payload["bundle_ref"]
    assert Path(rename_payload["path"]) == initial_projection_path
    assert initial_projection_path.is_dir()

    old_auth_result = runner.invoke(
        cli,
        ["project", "credentials", "codex", "get", "--name", "work"],
    )
    assert old_auth_result.exit_code != 0

    renamed_auth_result = runner.invoke(
        cli,
        ["project", "credentials", "codex", "get", "--name", "breakglass"],
    )
    assert renamed_auth_result.exit_code == 0, renamed_auth_result.output
    renamed_auth_payload = json.loads(renamed_auth_result.output)
    assert renamed_auth_payload["bundle_ref"] == initial_auth_payload["bundle_ref"]
    assert Path(renamed_auth_payload["path"]) == initial_projection_path

    launch_profile_result = runner.invoke(
        cli,
        _native_agent_args(
            repo_root,
            "launch-dossiers",
            "get",
            "--name",
            "reviewer-default",
        ),
    )
    assert launch_profile_result.exit_code == 0, launch_profile_result.output
    launch_profile_payload = json.loads(launch_profile_result.output)
    assert launch_profile_payload["defaults"]["auth"] == "breakglass"


def test_project_specialist_get_derives_current_auth_display_name_after_credential_rename(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    runner = CliRunner()
    repo_root = (tmp_path / "repo").resolve()
    repo_root.mkdir(parents=True, exist_ok=True)
    auth_json_path = (tmp_path / "auth.json").resolve()
    auth_json_path.write_text('{"logged_in": true}\n', encoding="utf-8")
    monkeypatch.chdir(repo_root)

    assert runner.invoke(cli, ["project", "init"]).exit_code == 0
    create_result = runner.invoke(
        cli,
        [
            "project",
            "specialist",
            "create",
            "--name",
            "researcher",
            "--system-prompt",
            "You are a precise repo researcher.",
            "--tool",
            "codex",
            "--credential",
            "work",
            "--api-key",
            "sk-openai",
            "--codex-auth-json",
            str(auth_json_path),
        ],
    )
    assert create_result.exit_code == 0, create_result.output

    initial_auth_result = runner.invoke(
        cli,
        ["project", "credentials", "codex", "get", "--name", "work"],
    )
    assert initial_auth_result.exit_code == 0, initial_auth_result.output
    initial_auth_payload = json.loads(initial_auth_result.output)

    rename_result = runner.invoke(
        cli,
        [
            "project",
            "credentials",
            "codex",
            "rename",
            "--name",
            "work",
            "--to",
            "breakglass",
        ],
    )
    assert rename_result.exit_code == 0, rename_result.output
    rename_payload = json.loads(rename_result.output)
    assert rename_payload["bundle_ref"] == initial_auth_payload["bundle_ref"]

    specialist_result = runner.invoke(
        cli,
        ["project", "specialist", "get", "--name", "researcher"],
    )
    assert specialist_result.exit_code == 0, specialist_result.output
    specialist_payload = json.loads(specialist_result.output)
    assert specialist_payload["credential"] == "breakglass"

    recipe_result = runner.invoke(
        cli,
        _native_agent_args(repo_root, "recipes", "get", "--name", "researcher-codex-default"),
    )
    assert recipe_result.exit_code == 0, recipe_result.output
    recipe_payload = json.loads(recipe_result.output)
    assert recipe_payload["auth"] == "breakglass"


def test_project_specialist_create_supports_claude_oauth_token_lane(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    runner = CliRunner()
    repo_root = (tmp_path / "repo").resolve()
    repo_root.mkdir(parents=True, exist_ok=True)
    monkeypatch.chdir(repo_root)

    assert runner.invoke(cli, ["project", "init"]).exit_code == 0

    result = runner.invoke(
        cli,
        [
            "project",
            "specialist",
            "create",
            "--name",
            "claude-reviewer",
            "--tool",
            "claude",
            "--system-prompt",
            "You review code with Claude.",
            "--claude-oauth-token",
            "oauth-token-123",
        ],
    )

    assert result.exit_code == 0, result.output
    env_file = (
        _project_auth_root(repo_root, tool="claude", name="claude-reviewer-creds")
        / "env"
        / "vars.env"
    )
    assert env_file.read_text(encoding="utf-8").splitlines() == [
        "CLAUDE_CODE_OAUTH_TOKEN=oauth-token-123"
    ]
    specialist_payload = json.loads(
        runner.invoke(
            cli,
            ["project", "specialist", "get", "--name", "claude-reviewer"],
        ).output
    )
    assert specialist_payload["tool"] == "claude"
    assert specialist_payload["launch"] == {"prompt_mode": "unattended"}


def test_project_specialist_create_supports_claude_config_dir_lane_without_state_template(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    runner = CliRunner()
    repo_root = (tmp_path / "repo").resolve()
    repo_root.mkdir(parents=True, exist_ok=True)
    config_dir = _make_claude_config_dir(tmp_path, "vendor-specialist", token_suffix="gamma")
    monkeypatch.chdir(repo_root)

    assert runner.invoke(cli, ["project", "init"]).exit_code == 0

    result = runner.invoke(
        cli,
        [
            "project",
            "specialist",
            "create",
            "--name",
            "claude-imported",
            "--tool",
            "claude",
            "--system-prompt",
            "You use imported Claude vendor auth.",
            "--claude-config-dir",
            str(config_dir),
            "--claude-model",
            "claude-sonnet-4-5",
        ],
    )

    assert result.exit_code == 0, result.output
    auth_root = _project_auth_root(repo_root, tool="claude", name="claude-imported-creds")
    assert json.loads((auth_root / "files" / ".credentials.json").read_text(encoding="utf-8")) == {
        "claudeAiOauth": {"accessToken": "vendor-gamma"}
    }
    assert json.loads((auth_root / "files" / ".claude.json").read_text(encoding="utf-8")) == {
        "hasCompletedOnboarding": True,
        "numStartups": 5,
    }
    assert not (auth_root / "files" / "claude_state.template.json").exists()
    assert (auth_root / "env" / "vars.env").read_text(encoding="utf-8").strip() == ""

    specialist_payload = json.loads(
        runner.invoke(
            cli,
            ["project", "specialist", "get", "--name", "claude-imported"],
        ).output
    )
    assert specialist_payload["tool"] == "claude"
    assert specialist_payload["credential"] == "claude-imported-creds"
    assert specialist_payload["launch"] == {
        "prompt_mode": "unattended",
        "model": {"name": "claude-sonnet-4-5"},
    }


def test_project_specialist_create_persists_unified_model_config(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    runner = CliRunner()
    repo_root = (tmp_path / "repo").resolve()
    repo_root.mkdir(parents=True, exist_ok=True)
    auth_json_path = tmp_path / "auth.json"
    auth_json_path.write_text('{"logged_in": true}\n', encoding="utf-8")
    monkeypatch.chdir(repo_root)

    assert runner.invoke(cli, ["project", "init"]).exit_code == 0

    result = runner.invoke(
        cli,
        [
            "project",
            "specialist",
            "create",
            "--name",
            "reviewer",
            "--tool",
            "codex",
            "--system-prompt",
            "You review code precisely.",
            "--api-key",
            "sk-openai",
            "--codex-auth-json",
            str(auth_json_path),
            "--model",
            "gpt-5.4",
            "--reasoning-level",
            "6",
        ],
    )

    assert result.exit_code == 0, result.output
    preset_path = repo_root / ".houmao" / "agents" / "presets" / "reviewer-codex-default.yaml"
    assert yaml.safe_load(preset_path.read_text(encoding="utf-8"))["launch"] == {
        "prompt_mode": "unattended",
        "model": {"name": "gpt-5.4", "reasoning": {"level": 6}},
    }
    specialist_payload = json.loads(
        runner.invoke(
            cli,
            ["project", "specialist", "get", "--name", "reviewer"],
        ).output
    )
    assert specialist_payload["launch"] == {
        "prompt_mode": "unattended",
        "model": {"name": "gpt-5.4", "reasoning": {"level": 6}},
    }


def test_project_tool_params_patch_clear_and_replace(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Keep tool parameters in their authored layer across mutations."""

    monkeypatch.chdir(tmp_path)
    runner = CliRunner()

    def invoke(*args: str) -> dict:
        """Run a successful project command and return structured output."""

        result = runner.invoke(cli, ["project", *args])
        assert result.exit_code == 0, result.output
        return json.loads(result.output)

    invoke("init")
    invoke(
        "credentials",
        "dsh",
        "add",
        "--name",
        "local",
        "--adapter",
        "deepseek",
        "--api-key",
        "synthetic-provider-key",
        "--base-url",
        "https://api.example.test/v1",
    )
    setup_path = invoke("agents", "tools", "dsh", "setups", "add", "--name", "custom")["path"]
    assert (Path(setup_path) / "tool-params.yaml").is_file()
    params_file = tmp_path / "dsh-params.yaml"
    params_file.write_text("models:\n  - id: example\n    context_window: 4096\n", encoding="utf-8")
    created = invoke(
        "specialist",
        "create",
        "--name",
        "reviewer",
        "--tool",
        "dsh",
        "--credential",
        "local",
        "--tool-params",
        f"@{params_file}",
    )
    preset = Path(created["generated"]["preset"])
    invoke(
        "specialist",
        "set",
        "--name",
        "reviewer",
        "--tool-params",
        '{"models":[{"id":"example","max_output_tokens":128}]}',
    )
    expected = {"models": [{"id": "example", "context_window": 4096, "max_output_tokens": 128}]}
    assert invoke("specialist", "get", "--name", "reviewer")["tool_params"] == expected
    assert yaml.safe_load(preset.read_text(encoding="utf-8"))["tool_params"] == expected

    profile = ("profile", "create", "--name", "ci", "--specialist", "reviewer")
    invoke(*profile, "--tool-params", '{"provider":{"route":"deepseek-official"}}')
    invoke("profile", "set", "--name", "ci", "--tool-params", '{"mcp_servers":[]}')
    payload = invoke("profile", "get", "--name", "ci")
    assert payload["tool_params"] == {"provider": {"route": "deepseek-official"}, "mcp_servers": []}
    projection = tmp_path / ".houmao/agents/launch-profiles/ci.yaml"
    assert (
        yaml.safe_load(projection.read_text(encoding="utf-8"))["tool_params"]
        == payload["tool_params"]
    )
    dossiers = runner.invoke(cli, _native_agent_args(tmp_path, "launch-dossiers", "list"))
    assert dossiers.exit_code == 0, dossiers.output
    assert json.loads(dossiers.output)["launch_dossiers"] == []
    assert "houmao-mgr project profile list" in dossiers.output
    wrong_lane = runner.invoke(
        cli, _native_agent_args(tmp_path, "launch-dossiers", "get", "--name", "ci")
    )
    assert wrong_lane.exit_code == 1
    assert "houmao-mgr project profile get --name ci" in wrong_lane.output
    invoke("profile", "set", "--name", "ci", "--clear-tool-params")
    assert invoke("profile", "get", "--name", "ci")["tool_params"] == {}
    invoke(*profile, "--tool-params", '{"mcp_servers":[]}', "--yes")
    invoke(*profile, "--yes")
    assert "tool_params" not in yaml.safe_load(projection.read_text(encoding="utf-8"))
    invoke("specialist", "set", "--name", "reviewer", "--clear-tool-params")
    assert "tool_params" not in yaml.safe_load(preset.read_text(encoding="utf-8"))


@pytest.mark.parametrize("native", [False, True])
def test_recipe_and_dossier_tool_params_surfaces(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, native: bool
) -> None:
    """Store typed tool parameters through both explicit authoring command families."""

    monkeypatch.chdir(tmp_path)
    runner = CliRunner()
    assert runner.invoke(cli, ["project", "init"]).exit_code == 0
    role = runner.invoke(cli, _native_agent_args(tmp_path, "roles", "init", "--name", "reviewer"))
    assert role.exit_code == 0, role.output

    def invoke(family: str, *args: str) -> dict:
        """Run one explicit authoring command in the selected lane."""

        if native:
            command = _native_agent_args(tmp_path, family, *args)
        else:
            alias = {"recipes": "presets", "launch-dossiers": "launch-profiles"}[family]
            command = ["project", "agents", alias, *args]
        result = runner.invoke(cli, command)
        assert result.exit_code == 0, result.output
        return json.loads(result.output)

    params = '{"include_partial_messages":true}'
    invoke(
        "recipes",
        "add",
        "--name",
        "reviewer",
        "--role",
        "reviewer",
        "--tool",
        "claude",
        "--tool-params",
        params,
    )
    assert invoke("recipes", "get", "--name", "reviewer")["tool_params"] == json.loads(params)
    invoke("recipes", "set", "--name", "reviewer", "--clear-tool-params")
    assert invoke("recipes", "get", "--name", "reviewer")["tool_params"] == {}
    invoke(
        "launch-dossiers",
        "add",
        "--name",
        "ci",
        "--recipe",
        "reviewer",
        "--workdir",
        "/repos/example",
        "--tool-params",
        params,
    )
    assert invoke("launch-dossiers", "get", "--name", "ci")["tool_params"] == json.loads(params)
    patched = invoke("launch-dossiers", "set", "--name", "ci", "--clear-tool-params")
    assert patched["tool_params"] == {}
    assert patched["defaults"]["workdir"] == "/repos/example"


def test_project_specialist_create_prompts_before_replacing_existing_specialist(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    runner = CliRunner()
    repo_root = (tmp_path / "repo").resolve()
    repo_root.mkdir(parents=True, exist_ok=True)
    auth_json_path = tmp_path / "auth.json"
    auth_json_path.write_text('{"logged_in": true}\n', encoding="utf-8")
    skill_dir = _make_skill_dir(tmp_path, "notes")
    monkeypatch.chdir(repo_root)

    assert runner.invoke(cli, ["project", "init"]).exit_code == 0
    assert (
        runner.invoke(
            cli,
            [
                "project",
                "specialist",
                "create",
                "--name",
                "researcher",
                "--tool",
                "codex",
                "--system-prompt",
                "Initial prompt",
                "--api-key",
                "sk-openai",
                "--codex-auth-json",
                str(auth_json_path),
                "--with-skill",
                str(skill_dir),
                "--no-unattended",
            ],
        ).exit_code
        == 0
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.common.has_interactive_terminal",
        lambda *streams: True,
    )

    result = runner.invoke(
        cli,
        [
            "project",
            "specialist",
            "create",
            "--name",
            "researcher",
            "--tool",
            "codex",
            "--system-prompt",
            "Replacement prompt",
        ],
        input="y\n",
    )

    assert result.exit_code == 0, result.output
    prompt_path = repo_root / ".houmao" / "agents" / "roles" / "researcher" / "system-prompt.md"
    preset_path = repo_root / ".houmao" / "agents" / "presets" / "researcher-codex-default.yaml"
    assert prompt_path.read_text(encoding="utf-8") == "Replacement prompt\n"
    assert yaml.safe_load(preset_path.read_text(encoding="utf-8"))["launch"] == {
        "prompt_mode": "unattended"
    }
    assert (
        _project_auth_root(repo_root, tool="codex", name="researcher-creds") / "files" / "auth.json"
    ).is_file()
    assert (repo_root / ".houmao" / "agents" / "skills" / "notes" / "SKILL.md").is_file()


def test_project_specialist_create_noninteractive_conflict_requires_yes(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    runner = CliRunner()
    repo_root = (tmp_path / "repo").resolve()
    repo_root.mkdir(parents=True, exist_ok=True)
    auth_json_path = tmp_path / "auth.json"
    auth_json_path.write_text('{"logged_in": true}\n', encoding="utf-8")
    monkeypatch.chdir(repo_root)

    assert runner.invoke(cli, ["project", "init"]).exit_code == 0
    assert (
        runner.invoke(
            cli,
            [
                "project",
                "specialist",
                "create",
                "--name",
                "researcher",
                "--tool",
                "codex",
                "--system-prompt",
                "Initial prompt",
                "--api-key",
                "sk-openai",
                "--codex-auth-json",
                str(auth_json_path),
            ],
        ).exit_code
        == 0
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.common.has_interactive_terminal",
        lambda *streams: False,
    )

    result = runner.invoke(
        cli,
        [
            "project",
            "specialist",
            "create",
            "--name",
            "researcher",
            "--tool",
            "codex",
            "--system-prompt",
            "Replacement prompt",
        ],
    )

    assert result.exit_code != 0
    assert "Rerun with `--yes`" in result.output
    prompt_path = repo_root / ".houmao" / "agents" / "roles" / "researcher" / "system-prompt.md"
    assert prompt_path.read_text(encoding="utf-8") == "Initial prompt\n"


def test_project_specialist_create_yes_replaces_existing_specialist(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    runner = CliRunner()
    repo_root = (tmp_path / "repo").resolve()
    repo_root.mkdir(parents=True, exist_ok=True)
    auth_json_path = tmp_path / "auth.json"
    auth_json_path.write_text('{"logged_in": true}\n', encoding="utf-8")
    skill_dir = _make_skill_dir(tmp_path, "notes")
    monkeypatch.chdir(repo_root)

    assert runner.invoke(cli, ["project", "init"]).exit_code == 0
    assert (
        runner.invoke(
            cli,
            [
                "project",
                "specialist",
                "create",
                "--name",
                "researcher",
                "--tool",
                "codex",
                "--system-prompt",
                "Initial prompt",
                "--api-key",
                "sk-openai",
                "--codex-auth-json",
                str(auth_json_path),
                "--with-skill",
                str(skill_dir),
                "--no-unattended",
            ],
        ).exit_code
        == 0
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.common.has_interactive_terminal",
        lambda *streams: False,
    )

    result = runner.invoke(
        cli,
        [
            "project",
            "specialist",
            "create",
            "--name",
            "researcher",
            "--tool",
            "codex",
            "--system-prompt",
            "Replacement prompt",
            "--yes",
        ],
    )

    assert result.exit_code == 0, result.output
    prompt_path = repo_root / ".houmao" / "agents" / "roles" / "researcher" / "system-prompt.md"
    preset_path = repo_root / ".houmao" / "agents" / "presets" / "researcher-codex-default.yaml"
    assert prompt_path.read_text(encoding="utf-8") == "Replacement prompt\n"
    assert yaml.safe_load(preset_path.read_text(encoding="utf-8"))["launch"] == {
        "prompt_mode": "unattended"
    }
    assert (
        _project_auth_root(repo_root, tool="codex", name="researcher-creds") / "files" / "auth.json"
    ).is_file()
    assert (repo_root / ".houmao" / "agents" / "skills" / "notes" / "SKILL.md").is_file()


def test_project_specialist_create_with_skill_preserves_registered_symlink_source(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    runner = CliRunner()
    repo_root = (tmp_path / "repo").resolve()
    repo_root.mkdir(parents=True, exist_ok=True)
    auth_json_path = tmp_path / "auth.json"
    auth_json_path.write_text('{"logged_in": true}\n', encoding="utf-8")
    notes_skill_dir = _make_skill_dir(tmp_path, "notes")
    monkeypatch.chdir(repo_root)

    assert runner.invoke(cli, ["project", "init"]).exit_code == 0
    add_result = runner.invoke(
        cli,
        [
            "project",
            "skills",
            "add",
            "--name",
            "notes",
            "--source",
            str(notes_skill_dir),
            "--mode",
            "symlink",
        ],
    )
    assert add_result.exit_code == 0, add_result.output

    create_result = runner.invoke(
        cli,
        [
            "project",
            "specialist",
            "create",
            "--name",
            "researcher",
            "--tool",
            "codex",
            "--system-prompt",
            "Preserve source content",
            "--api-key",
            "sk-openai",
            "--codex-auth-json",
            str(auth_json_path),
            "--with-skill",
            str(notes_skill_dir),
        ],
    )

    assert create_result.exit_code == 0, create_result.output
    assert (notes_skill_dir / "SKILL.md").is_file()
    get_result = runner.invoke(
        cli,
        ["project", "specialist", "get", "--name", "researcher"],
    )
    assert get_result.exit_code == 0, get_result.output
    assert json.loads(get_result.output)["skills"] == ["notes"]


def test_project_specialist_create_persists_env_records(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    runner = CliRunner()
    repo_root = (tmp_path / "repo").resolve()
    repo_root.mkdir(parents=True, exist_ok=True)
    auth_json_path = tmp_path / "auth.json"
    auth_json_path.write_text('{"logged_in": true}\n', encoding="utf-8")
    monkeypatch.chdir(repo_root)

    assert runner.invoke(cli, ["project", "init"]).exit_code == 0

    create_result = runner.invoke(
        cli,
        [
            "project",
            "specialist",
            "create",
            "--name",
            "researcher",
            "--tool",
            "codex",
            "--api-key",
            "sk-openai",
            "--codex-auth-json",
            str(auth_json_path),
            "--env-set",
            "OPENAI_MODEL=gpt-5.4",
            "--env-set",
            "FEATURE_FLAG_X=1",
        ],
    )

    assert create_result.exit_code == 0, create_result.output
    create_payload = json.loads(create_result.output)
    preset_path = Path(create_payload["generated"]["preset"])
    preset_payload = yaml.safe_load(preset_path.read_text(encoding="utf-8"))
    specialist_payload = json.loads(
        runner.invoke(
            cli,
            ["project", "specialist", "get", "--name", "researcher"],
        ).output
    )

    assert preset_payload["launch"] == {
        "prompt_mode": "unattended",
        "env_records": {
            "OPENAI_MODEL": "gpt-5.4",
            "FEATURE_FLAG_X": "1",
        },
    }
    assert specialist_payload["launch"] == preset_payload["launch"]


def test_project_specialist_set_patches_prompt_skills_and_launch_payload(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    runner = CliRunner()
    repo_root = (tmp_path / "repo").resolve()
    repo_root.mkdir(parents=True, exist_ok=True)
    auth_json_path = tmp_path / "auth.json"
    auth_json_path.write_text('{"logged_in": true}\n', encoding="utf-8")
    notes_skill_dir = _make_skill_dir(tmp_path, "notes")
    docs_skill_dir = _make_skill_dir(tmp_path, "docs")
    monkeypatch.chdir(repo_root)

    assert runner.invoke(cli, ["project", "init"]).exit_code == 0
    create_result = runner.invoke(
        cli,
        [
            "project",
            "specialist",
            "create",
            "--name",
            "researcher",
            "--tool",
            "codex",
            "--system-prompt",
            "Initial prompt",
            "--api-key",
            "sk-openai",
            "--codex-auth-json",
            str(auth_json_path),
            "--with-skill",
            str(notes_skill_dir),
            "--model",
            "gpt-5.4",
            "--reasoning-level",
            "6",
            "--env-set",
            "FEATURE_FLAG_X=0",
        ],
    )
    assert create_result.exit_code == 0, create_result.output
    secondary_credential_result = runner.invoke(
        cli,
        [
            "project",
            "credentials",
            "codex",
            "add",
            "--name",
            "shared-codex",
            "--api-key",
            "sk-openai-secondary",
        ],
    )
    assert secondary_credential_result.exit_code == 0, secondary_credential_result.output

    set_result = runner.invoke(
        cli,
        [
            "project",
            "specialist",
            "set",
            "--name",
            "researcher",
            "--system-prompt",
            "Updated prompt",
            "--remove-skill",
            "notes",
            "--with-skill",
            str(docs_skill_dir),
            "--credential",
            "shared-codex",
            "--prompt-mode",
            "as_is",
            "--model",
            "gpt-5.5",
            "--clear-reasoning-level",
            "--env-set",
            "FEATURE_FLAG_X=1",
            "--env-set",
            "REVIEW_DEPTH=deep",
        ],
    )

    assert set_result.exit_code == 0, set_result.output
    set_payload = json.loads(set_result.output)
    assert set_payload["updated"] is True
    assert set_payload["credential"] == "shared-codex"
    assert set_payload["skills"] == ["docs"]
    assert set_payload["launch"] == {
        "prompt_mode": "as_is",
        "model": {"name": "gpt-5.5"},
        "env_records": {"FEATURE_FLAG_X": "1", "REVIEW_DEPTH": "deep"},
    }
    prompt_path = repo_root / ".houmao" / "agents" / "roles" / "researcher" / "system-prompt.md"
    preset_path = repo_root / ".houmao" / "agents" / "presets" / "researcher-codex-default.yaml"
    assert prompt_path.read_text(encoding="utf-8") == "Updated prompt\n"
    assert (
        yaml.safe_load(preset_path.read_text(encoding="utf-8"))["launch"] == set_payload["launch"]
    )
    assert (repo_root / ".houmao" / "agents" / "skills" / "docs" / "SKILL.md").is_file()
    assert (repo_root / ".houmao" / "agents" / "skills" / "notes" / "SKILL.md").is_file()


def test_project_specialist_set_with_skill_preserves_registered_symlink_source(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    runner = CliRunner()
    repo_root = (tmp_path / "repo").resolve()
    repo_root.mkdir(parents=True, exist_ok=True)
    auth_json_path = tmp_path / "auth.json"
    auth_json_path.write_text('{"logged_in": true}\n', encoding="utf-8")
    notes_skill_dir = _make_skill_dir(tmp_path, "notes")
    monkeypatch.chdir(repo_root)

    assert runner.invoke(cli, ["project", "init"]).exit_code == 0
    add_result = runner.invoke(
        cli,
        [
            "project",
            "skills",
            "add",
            "--name",
            "notes",
            "--source",
            str(notes_skill_dir),
            "--mode",
            "symlink",
        ],
    )
    assert add_result.exit_code == 0, add_result.output

    create_result = runner.invoke(
        cli,
        [
            "project",
            "specialist",
            "create",
            "--name",
            "researcher",
            "--tool",
            "codex",
            "--system-prompt",
            "Initial prompt",
            "--api-key",
            "sk-openai",
            "--codex-auth-json",
            str(auth_json_path),
        ],
    )
    assert create_result.exit_code == 0, create_result.output

    set_result = runner.invoke(
        cli,
        [
            "project",
            "specialist",
            "set",
            "--name",
            "researcher",
            "--with-skill",
            str(notes_skill_dir),
        ],
    )

    assert set_result.exit_code == 0, set_result.output
    assert (notes_skill_dir / "SKILL.md").is_file()
    assert json.loads(set_result.output)["skills"] == ["notes"]


def test_project_specialist_set_changes_setup_and_removes_old_projection_preset(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    runner = CliRunner()
    repo_root = (tmp_path / "repo").resolve()
    repo_root.mkdir(parents=True, exist_ok=True)
    auth_json_path = tmp_path / "auth.json"
    auth_json_path.write_text('{"logged_in": true}\n', encoding="utf-8")
    monkeypatch.chdir(repo_root)

    assert runner.invoke(cli, ["project", "init"]).exit_code == 0
    _clone_setup_dir(repo_root, tool="codex", source="default", target="yunwu-openai")
    create_result = runner.invoke(
        cli,
        [
            "project",
            "specialist",
            "create",
            "--name",
            "researcher",
            "--tool",
            "codex",
            "--api-key",
            "sk-openai",
            "--codex-auth-json",
            str(auth_json_path),
        ],
    )
    assert create_result.exit_code == 0, create_result.output
    old_preset_path = repo_root / ".houmao" / "agents" / "presets" / "researcher-codex-default.yaml"
    new_preset_path = (
        repo_root / ".houmao" / "agents" / "presets" / "researcher-codex-yunwu-openai.yaml"
    )
    assert old_preset_path.is_file()

    set_result = runner.invoke(
        cli,
        [
            "project",
            "specialist",
            "set",
            "--name",
            "researcher",
            "--setup",
            "yunwu-openai",
        ],
    )

    assert set_result.exit_code == 0, set_result.output
    set_payload = json.loads(set_result.output)
    assert set_payload["preset_name"] == "researcher-codex-yunwu-openai"
    assert set_payload["setup"] == "yunwu-openai"
    assert set_payload["removed_old_preset_path"] == str(old_preset_path.resolve())
    assert not old_preset_path.exists()
    assert new_preset_path.is_file()


def test_project_specialist_set_rejects_empty_and_credential_owned_env_updates(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    runner = CliRunner()
    repo_root = (tmp_path / "repo").resolve()
    repo_root.mkdir(parents=True, exist_ok=True)
    auth_json_path = tmp_path / "auth.json"
    auth_json_path.write_text('{"logged_in": true}\n', encoding="utf-8")
    monkeypatch.chdir(repo_root)

    empty_result = runner.invoke(
        cli,
        ["project", "specialist", "set", "--name", "researcher"],
    )
    assert empty_result.exit_code != 0
    assert "No specialist updates requested" in empty_result.output

    assert runner.invoke(cli, ["project", "init"]).exit_code == 0
    create_result = runner.invoke(
        cli,
        [
            "project",
            "specialist",
            "create",
            "--name",
            "researcher",
            "--tool",
            "codex",
            "--api-key",
            "sk-openai",
            "--codex-auth-json",
            str(auth_json_path),
        ],
    )
    assert create_result.exit_code == 0, create_result.output

    env_result = runner.invoke(
        cli,
        [
            "project",
            "specialist",
            "set",
            "--name",
            "researcher",
            "--env-set",
            "OPENAI_API_KEY=other",
        ],
    )
    assert env_result.exit_code != 0
    assert "belongs to credential env" in env_result.output


def test_project_specialist_set_adds_existing_skill_and_clears_optional_state(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    runner = CliRunner()
    repo_root = (tmp_path / "repo").resolve()
    repo_root.mkdir(parents=True, exist_ok=True)
    auth_json_path = tmp_path / "auth.json"
    auth_json_path.write_text('{"logged_in": true}\n', encoding="utf-8")
    notes_skill_dir = _make_skill_dir(tmp_path, "notes")
    docs_skill_dir = _make_skill_dir(tmp_path, "docs")
    monkeypatch.chdir(repo_root)

    assert runner.invoke(cli, ["project", "init"]).exit_code == 0
    researcher_result = runner.invoke(
        cli,
        [
            "project",
            "specialist",
            "create",
            "--name",
            "researcher",
            "--tool",
            "codex",
            "--system-prompt",
            "Initial prompt",
            "--api-key",
            "sk-openai",
            "--codex-auth-json",
            str(auth_json_path),
            "--with-skill",
            str(notes_skill_dir),
            "--model",
            "gpt-5.4",
            "--reasoning-level",
            "6",
            "--env-set",
            "FEATURE_FLAG_X=1",
        ],
    )
    assert researcher_result.exit_code == 0, researcher_result.output
    helper_result = runner.invoke(
        cli,
        [
            "project",
            "specialist",
            "create",
            "--name",
            "helper",
            "--tool",
            "codex",
            "--api-key",
            "sk-openai-helper",
            "--with-skill",
            str(docs_skill_dir),
        ],
    )
    assert helper_result.exit_code == 0, helper_result.output

    add_result = runner.invoke(
        cli,
        [
            "project",
            "specialist",
            "set",
            "--name",
            "researcher",
            "--add-skill",
            "docs",
        ],
    )

    assert add_result.exit_code == 0, add_result.output
    assert json.loads(add_result.output)["skills"] == ["notes", "docs"]

    clear_result = runner.invoke(
        cli,
        [
            "project",
            "specialist",
            "set",
            "--name",
            "researcher",
            "--clear-system-prompt",
            "--clear-skills",
            "--clear-prompt-mode",
            "--clear-model",
            "--clear-reasoning-level",
            "--clear-env",
        ],
    )

    assert clear_result.exit_code == 0, clear_result.output
    clear_payload = json.loads(clear_result.output)
    assert clear_payload["skills"] == []
    assert clear_payload["launch"] == {}
    prompt_path = repo_root / ".houmao" / "agents" / "roles" / "researcher" / "system-prompt.md"
    preset_path = repo_root / ".houmao" / "agents" / "presets" / "researcher-codex-default.yaml"
    preset_payload = yaml.safe_load(preset_path.read_text(encoding="utf-8"))
    assert prompt_path.read_text(encoding="utf-8") == ""
    assert preset_payload["skills"] == []
    assert "launch" not in preset_payload
    assert (repo_root / ".houmao" / "agents" / "skills" / "notes" / "SKILL.md").is_file()
    assert (repo_root / ".houmao" / "agents" / "skills" / "docs" / "SKILL.md").is_file()


def test_project_specialist_set_rejects_missing_refs_and_tool_mutation(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    runner = CliRunner()
    repo_root = (tmp_path / "repo").resolve()
    repo_root.mkdir(parents=True, exist_ok=True)
    auth_json_path = tmp_path / "auth.json"
    auth_json_path.write_text('{"logged_in": true}\n', encoding="utf-8")
    monkeypatch.chdir(repo_root)

    assert runner.invoke(cli, ["project", "init"]).exit_code == 0
    create_result = runner.invoke(
        cli,
        [
            "project",
            "specialist",
            "create",
            "--name",
            "researcher",
            "--tool",
            "codex",
            "--api-key",
            "sk-openai",
            "--codex-auth-json",
            str(auth_json_path),
        ],
    )
    assert create_result.exit_code == 0, create_result.output

    setup_result = runner.invoke(
        cli,
        [
            "project",
            "specialist",
            "set",
            "--name",
            "researcher",
            "--setup",
            "missing",
        ],
    )
    assert setup_result.exit_code != 0
    assert "Setup bundle not found" in setup_result.output

    credential_result = runner.invoke(
        cli,
        [
            "project",
            "specialist",
            "set",
            "--name",
            "researcher",
            "--credential",
            "missing",
        ],
    )
    assert credential_result.exit_code != 0
    assert "Auth profile `codex/missing` was not found" in credential_result.output

    tool_result = runner.invoke(
        cli,
        [
            "project",
            "specialist",
            "set",
            "--name",
            "researcher",
            "--tool",
            "claude",
        ],
    )
    assert tool_result.exit_code != 0
    assert "No such option" in tool_result.output
    assert "--tool" in tool_result.output


def test_project_specialist_create_persists_non_default_setup(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    runner = CliRunner()
    repo_root = (tmp_path / "repo").resolve()
    repo_root.mkdir(parents=True, exist_ok=True)
    monkeypatch.chdir(repo_root)

    assert runner.invoke(cli, ["project", "init"]).exit_code == 0
    _clone_setup_dir(repo_root, tool="codex", source="default", target="yunwu-openai")

    result = runner.invoke(
        cli,
        [
            "project",
            "specialist",
            "create",
            "--name",
            "researcher",
            "--tool",
            "codex",
            "--setup",
            "yunwu-openai",
            "--api-key",
            "sk-openai",
        ],
    )

    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    specialist_payload = json.loads(
        runner.invoke(
            cli,
            ["project", "specialist", "get", "--name", "researcher"],
        ).output
    )

    assert payload["setup"] == "yunwu-openai"
    assert payload["generated"]["preset"].endswith("/researcher-codex-yunwu-openai.yaml")
    assert specialist_payload["setup"] == "yunwu-openai"
    assert specialist_payload["generated"]["preset"].endswith("/researcher-codex-yunwu-openai.yaml")


@pytest.mark.parametrize("tool_name", ["claude", "codex", "kimi"])
def test_project_specialist_create_persists_default_setup_for_supported_tools(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    tool_name: str,
) -> None:
    runner = CliRunner()
    repo_root = (tmp_path / f"repo-{tool_name}").resolve()
    repo_root.mkdir(parents=True, exist_ok=True)
    monkeypatch.chdir(repo_root)

    assert runner.invoke(cli, ["project", "init"]).exit_code == 0

    result = runner.invoke(
        cli,
        [
            "project",
            "specialist",
            "create",
            "--name",
            "researcher",
            "--tool",
            tool_name,
            "--api-key",
            "sk-openai",
        ],
    )

    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)

    assert payload["setup"] == "default"
    assert payload["generated"]["preset"].endswith(f"/researcher-{tool_name}-default.yaml")


def test_kimi_specialist_and_profile_reserve_native_config_environment(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Use native Kimi credential inputs and reject duplicate env settings."""

    monkeypatch.chdir(tmp_path)
    runner = CliRunner()
    initialized = runner.invoke(cli, ["project", "init"])
    assert initialized.exit_code == 0, initialized.output
    config = tmp_path / "config.toml"
    config.write_text(
        'default_model = "local"\n'
        '[providers.test]\ntype = "openai"\nbase_url = "http://127.0.0.1:9999/v1"\n'
        'api_key_env = "KIMI_MODEL_API_KEY"\n'
        '[models.local]\nprovider = "test"\nmodel = "local-model"\nmax_context_size = 4096\n',
        encoding="utf-8",
    )
    specialist = ["project", "specialist", "create", "--name", "reader", "--tool", "kimi"]
    legacy = runner.invoke(cli, [*specialist, "--kimi-model-name=synthetic-legacy-alias"])
    assert legacy.exit_code != 0
    assert "--kimi-config-toml" in legacy.output
    assert "synthetic-legacy-alias" not in legacy.output
    inputs = [*specialist, "--kimi-config-toml", str(config), "--api-key", "synthetic-key"]
    rejected = runner.invoke(cli, [*inputs, "--env-set", "KIMI_DISABLE_TELEMETRY=synthetic-value"])
    assert rejected.exit_code != 0
    assert "telemetry" in rejected.output
    assert "config.toml" in rejected.output
    assert "synthetic-value" not in rejected.output

    created = runner.invoke(cli, [*inputs, "--model", "local"])
    assert created.exit_code == 0, created.output
    profile = runner.invoke(
        cli,
        [
            "project",
            "profile",
            "create",
            "--specialist",
            "reader",
            "--name",
            "reader-profile",
            "--env-set",
            "KIMI_LOOP_MAX_STEPS_PER_TURN=synthetic-value",
        ],
    )
    assert profile.exit_code != 0
    assert "loop_control.max_steps_per_turn" in profile.output
    assert "synthetic-value" not in profile.output


def test_project_agents_launch_allows_kimi_without_headless(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    runner = CliRunner()
    repo_root = (tmp_path / "repo").resolve()
    repo_root.mkdir(parents=True, exist_ok=True)
    monkeypatch.chdir(repo_root)

    assert runner.invoke(cli, ["project", "init"]).exit_code == 0
    create_result = runner.invoke(
        cli,
        [
            "project",
            "specialist",
            "create",
            "--name",
            "kimi-reviewer",
            "--tool",
            "kimi",
            "--system-prompt",
            "You are a Kimi reviewer.",
            "--api-key",
            "sk-kimi",
        ],
    )
    assert create_result.exit_code == 0, create_result.output

    captured: dict[str, object] = {}

    def _fake_launch(**kwargs: object) -> SimpleNamespace:
        captured.update(kwargs)
        return SimpleNamespace(
            agent_identity=kwargs["agent_name"],
            agent_id="agent-123",
            tmux_session_name="HOUMAO-kimi-reviewer-1",
            manifest_path=(tmp_path / "manifest.json").resolve(),
        )

    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.project_easy.launch_managed_agent_locally",
        _fake_launch,
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.project_easy.build_local_launch_completion", lambda **kwargs: None
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.project_easy.render_local_launch_completion", lambda **_: None
    )

    result = runner.invoke(
        cli,
        [
            "project",
            "agents",
            "launch",
            "--specialist",
            "kimi-reviewer",
            "--name",
            "kimi-reviewer-1",
        ],
    )

    assert result.exit_code == 0, result.output
    assert captured["provider"] == "kimi"
    assert captured["mode"] == "tui"
    assert captured["agents"] == str(
        repo_root / ".houmao" / "agents" / "presets" / "kimi-reviewer-kimi-default.yaml"
    )


def test_project_passes_explicit_kimi_web_to_managed_launch(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Resolve Web mode from the project CLI and forward the requested takeover policy."""

    runner = CliRunner()
    monkeypatch.chdir(tmp_path)
    assert runner.invoke(cli, ["project", "init"]).exit_code == 0
    created = runner.invoke(
        cli,
        [
            "project",
            "specialist",
            "create",
            "--name",
            "reviewer",
            "--tool",
            "kimi",
            "--system-prompt",
            "Review carefully.",
            "--api-key",
            "synthetic-key",
        ],
    )
    assert created.exit_code == 0, created.output

    captured: dict[str, object] = {}

    def fake_launch(**kwargs: object) -> SimpleNamespace:
        """Record the runtime arguments without starting Kimi or tmux."""

        captured.update(kwargs)
        return SimpleNamespace()

    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.project_easy.launch_managed_agent_locally", fake_launch
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.project_easy.build_local_launch_completion", lambda **kwargs: None
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.project_easy.render_local_launch_completion", lambda **_: None
    )
    result = runner.invoke(
        cli,
        [
            "project",
            "agents",
            "launch",
            "--specialist",
            "reviewer",
            "--name",
            "existing",
            "--mode",
            "web",
            "--force",
            "clean",
        ],
    )
    assert result.exit_code == 0, result.output
    assert captured["mode"] == "web"
    assert captured["provider"] == "kimi"
    assert captured["force_mode"] == "clean"


def test_project_agents_launch_preserves_explicit_kimi_headless(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    runner = CliRunner()
    repo_root = (tmp_path / "repo").resolve()
    repo_root.mkdir(parents=True, exist_ok=True)
    monkeypatch.chdir(repo_root)

    assert runner.invoke(cli, ["project", "init"]).exit_code == 0
    create_result = runner.invoke(
        cli,
        [
            "project",
            "specialist",
            "create",
            "--name",
            "kimi-reviewer",
            "--tool",
            "kimi",
            "--api-key",
            "sk-kimi",
        ],
    )
    assert create_result.exit_code == 0, create_result.output

    captured: dict[str, object] = {}
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.project_easy.launch_managed_agent_locally",
        lambda **kwargs: (
            captured.update(kwargs)
            or SimpleNamespace(
                agent_identity=kwargs["agent_name"],
                agent_id="agent-123",
                tmux_session_name="HOUMAO-kimi-reviewer-1",
                manifest_path=(tmp_path / "manifest.json").resolve(),
            )
        ),
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.project_easy.build_local_launch_completion", lambda **kwargs: None
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.project_easy.render_local_launch_completion", lambda **_: None
    )

    result = runner.invoke(
        cli,
        [
            "project",
            "agents",
            "launch",
            "--specialist",
            "kimi-reviewer",
            "--name",
            "kimi-reviewer-1",
            "--mode",
            "headless",
        ],
    )

    assert result.exit_code == 0, result.output
    assert captured["provider"] == "kimi"
    assert captured["mode"] == "headless"


def test_project_agents_launch_allows_kimi_profile_without_headless(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    runner = CliRunner()
    repo_root = (tmp_path / "repo").resolve()
    repo_root.mkdir(parents=True, exist_ok=True)
    monkeypatch.chdir(repo_root)

    assert runner.invoke(cli, ["project", "init"]).exit_code == 0
    assert (
        runner.invoke(
            cli,
            [
                "project",
                "specialist",
                "create",
                "--name",
                "kimi-reviewer",
                "--tool",
                "kimi",
                "--api-key",
                "sk-kimi",
            ],
        ).exit_code
        == 0
    )
    profile_result = runner.invoke(
        cli,
        [
            "project",
            "profile",
            "create",
            "--name",
            "kimi-profile",
            "--specialist",
            "kimi-reviewer",
            "--agent-name",
            "kimi-profile-agent",
        ],
    )
    assert profile_result.exit_code == 0, profile_result.output

    captured: dict[str, object] = {}
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.project_easy.launch_managed_agent_locally",
        lambda **kwargs: (
            captured.update(kwargs)
            or SimpleNamespace(
                agent_identity=kwargs["agent_name"],
                agent_id="agent-123",
                tmux_session_name="HOUMAO-kimi-profile-agent",
                manifest_path=(tmp_path / "manifest.json").resolve(),
            )
        ),
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.project_easy.build_local_launch_completion", lambda **kwargs: None
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.project_easy.render_local_launch_completion", lambda **_: None
    )

    result = runner.invoke(cli, ["project", "agents", "launch", "--profile", "kimi-profile"])

    assert result.exit_code == 0, result.output
    assert captured["provider"] == "kimi"
    assert captured["agent_name"] == "kimi-profile-agent"
    assert captured["mode"] == "tui"


def test_project_agents_launch_rejects_removed_yolo_flag(tmp_path: Path) -> None:
    runner = CliRunner()

    result = runner.invoke(
        cli,
        [
            "project",
            "agents",
            "launch",
            "--specialist",
            "researcher",
            "--name",
            "repo-research-1",
            "--yolo",
        ],
    )

    assert result.exit_code != 0
    assert "No such option" in result.output
    assert "--yolo" in result.output


def test_project_agents_launch_uses_stored_specialist_setup(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    runner = CliRunner()
    repo_root = (tmp_path / "repo").resolve()
    repo_root.mkdir(parents=True, exist_ok=True)
    monkeypatch.chdir(repo_root)

    assert runner.invoke(cli, ["project", "init"]).exit_code == 0
    _clone_setup_dir(repo_root, tool="codex", source="default", target="yunwu-openai")
    assert (
        runner.invoke(
            cli,
            [
                "project",
                "specialist",
                "create",
                "--name",
                "researcher",
                "--tool",
                "codex",
                "--setup",
                "yunwu-openai",
                "--api-key",
                "sk-openai",
            ],
        ).exit_code
        == 0
    )

    shutil.rmtree(repo_root / ".houmao" / "agents" / "roles" / "researcher")
    captured: dict[str, object] = {}

    def _fake_launch(**kwargs: object) -> SimpleNamespace:
        preset_path = (
            repo_root / ".houmao" / "agents" / "presets" / "researcher-codex-yunwu-openai.yaml"
        )
        assert preset_path.is_file()
        assert not (
            repo_root / ".houmao" / "agents" / "presets" / "researcher-codex-default.yaml"
        ).exists()
        captured.update(kwargs)
        manifest_path = (tmp_path / "manifest.json").resolve()
        manifest_path.write_text("{}\n", encoding="utf-8")
        return SimpleNamespace(
            agent_identity=kwargs["agent_name"],
            agent_id="agent-123",
            tmux_session_name="HOUMAO-repo-research-1",
            manifest_path=manifest_path,
        )

    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.project_easy.launch_managed_agent_locally",
        _fake_launch,
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.project_easy.build_local_launch_completion", lambda **kwargs: None
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.project_easy.render_local_launch_completion", lambda **_: None
    )

    result = runner.invoke(
        cli,
        [
            "project",
            "agents",
            "launch",
            "--specialist",
            "researcher",
            "--name",
            "repo-research-1",
            "--mode",
            "headless",
        ],
    )

    assert result.exit_code == 0, result.output
    assert captured["agents"] == str(
        repo_root / ".houmao" / "agents" / "presets" / "researcher-codex-yunwu-openai.yaml"
    )


@pytest.mark.parametrize(
    ("mode", "expected_skill_marker"),
    [
        ("copy", "Version 1 from canonical snapshot."),
        ("symlink", "Version 2 from live source."),
    ],
)
def test_project_agents_launch_uses_registered_project_skill_projection(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    mode: str,
    expected_skill_marker: str,
) -> None:
    runner = CliRunner()
    repo_root = (tmp_path / "repo").resolve()
    repo_root.mkdir(parents=True, exist_ok=True)
    monkeypatch.chdir(repo_root)

    assert runner.invoke(cli, ["project", "init"]).exit_code == 0

    skill_dir = _make_skill_dir(tmp_path, "notes")
    (skill_dir / "SKILL.md").write_text(
        "# notes\n\nVersion 1 from canonical snapshot.\n",
        encoding="utf-8",
    )
    add_command = [
        "project",
        "skills",
        "add",
        "--name",
        "notes",
        "--source",
        str(skill_dir),
    ]
    if mode == "symlink":
        add_command.extend(["--mode", "symlink"])
    add_result = runner.invoke(cli, add_command)
    assert add_result.exit_code == 0, add_result.output

    create_result = runner.invoke(
        cli,
        [
            "project",
            "specialist",
            "create",
            "--name",
            "researcher",
            "--tool",
            "codex",
            "--api-key",
            "sk-openai",
            "--skill",
            "notes",
        ],
    )
    assert create_result.exit_code == 0, create_result.output

    (skill_dir / "SKILL.md").write_text(
        "# notes\n\nVersion 2 from live source.\n",
        encoding="utf-8",
    )

    captured: dict[str, object] = {}

    def _fake_launch(**kwargs: object) -> SimpleNamespace:
        canonical_skill = repo_root / ".houmao" / "content" / "skills" / "notes"
        projected_skill = repo_root / ".houmao" / "agents" / "skills" / "notes"
        assert projected_skill.is_symlink()
        assert projected_skill.readlink() == canonical_skill
        if mode == "copy":
            assert canonical_skill.is_dir()
            assert not canonical_skill.is_symlink()
        else:
            assert canonical_skill.is_symlink()
            assert canonical_skill.readlink() == skill_dir.resolve()
        captured["projected_skill_text"] = (projected_skill / "SKILL.md").read_text(
            encoding="utf-8"
        )
        manifest_path = (tmp_path / f"{mode}-manifest.json").resolve()
        manifest_path.write_text("{}\n", encoding="utf-8")
        return SimpleNamespace(
            agent_identity=kwargs["agent_name"],
            agent_id=f"{mode}-agent-123",
            tmux_session_name=f"HOUMAO-repo-research-{mode}",
            manifest_path=manifest_path,
        )

    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.project_easy.launch_managed_agent_locally",
        _fake_launch,
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.project_easy.build_local_launch_completion", lambda **kwargs: None
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.project_easy.render_local_launch_completion", lambda **_: None
    )

    launch_result = runner.invoke(
        cli,
        [
            "project",
            "agents",
            "launch",
            "--specialist",
            "researcher",
            "--name",
            f"repo-research-{mode}",
            "--mode",
            "headless",
        ],
    )

    assert launch_result.exit_code == 0, launch_result.output
    assert expected_skill_marker in str(captured["projected_skill_text"])


def test_project_agents_launch_reloads_symlink_project_skill_after_source_edit(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    runner = CliRunner()
    repo_root = (tmp_path / "repo").resolve()
    repo_root.mkdir(parents=True, exist_ok=True)
    monkeypatch.chdir(repo_root)

    assert runner.invoke(cli, ["project", "init"]).exit_code == 0

    skill_dir = _make_skill_dir(tmp_path, "notes")
    (skill_dir / "SKILL.md").write_text("# notes\n\nLaunch version 1.\n", encoding="utf-8")
    add_result = runner.invoke(
        cli,
        [
            "project",
            "skills",
            "add",
            "--name",
            "notes",
            "--source",
            str(skill_dir),
            "--mode",
            "symlink",
        ],
    )
    assert add_result.exit_code == 0, add_result.output

    create_result = runner.invoke(
        cli,
        [
            "project",
            "specialist",
            "create",
            "--name",
            "researcher",
            "--tool",
            "codex",
            "--api-key",
            "sk-openai",
            "--skill",
            "notes",
        ],
    )
    assert create_result.exit_code == 0, create_result.output

    launched_skill_texts: list[str] = []

    def _fake_launch(**kwargs: object) -> SimpleNamespace:
        projected_skill = repo_root / ".houmao" / "agents" / "skills" / "notes"
        launched_skill_texts.append((projected_skill / "SKILL.md").read_text(encoding="utf-8"))
        manifest_path = (tmp_path / f"{kwargs['agent_name']}-manifest.json").resolve()
        manifest_path.write_text("{}\n", encoding="utf-8")
        return SimpleNamespace(
            agent_identity=kwargs["agent_name"],
            agent_id=f"{kwargs['agent_name']}-id",
            tmux_session_name=f"HOUMAO-{kwargs['agent_name']}",
            manifest_path=manifest_path,
        )

    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.project_easy.launch_managed_agent_locally",
        _fake_launch,
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.project_easy.build_local_launch_completion", lambda **kwargs: None
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.project_easy.render_local_launch_completion", lambda **_: None
    )

    first_launch = runner.invoke(
        cli,
        [
            "project",
            "agents",
            "launch",
            "--specialist",
            "researcher",
            "--name",
            "repo-research-1",
            "--mode",
            "headless",
        ],
    )
    assert first_launch.exit_code == 0, first_launch.output

    (skill_dir / "SKILL.md").write_text("# notes\n\nLaunch version 2.\n", encoding="utf-8")

    second_launch = runner.invoke(
        cli,
        [
            "project",
            "agents",
            "launch",
            "--specialist",
            "researcher",
            "--name",
            "repo-research-2",
            "--mode",
            "headless",
        ],
    )
    assert second_launch.exit_code == 0, second_launch.output
    assert launched_skill_texts == [
        "# notes\n\nLaunch version 1.\n",
        "# notes\n\nLaunch version 2.\n",
    ]


def test_project_specialist_create_rejects_credential_owned_env_names(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    runner = CliRunner()
    repo_root = (tmp_path / "repo").resolve()
    repo_root.mkdir(parents=True, exist_ok=True)
    auth_json_path = tmp_path / "auth.json"
    auth_json_path.write_text('{"logged_in": true}\n', encoding="utf-8")
    monkeypatch.chdir(repo_root)

    assert runner.invoke(cli, ["project", "init"]).exit_code == 0

    result = runner.invoke(
        cli,
        [
            "project",
            "specialist",
            "create",
            "--name",
            "researcher",
            "--tool",
            "codex",
            "--api-key",
            "sk-openai",
            "--codex-auth-json",
            str(auth_json_path),
            "--env-set",
            "OPENAI_API_KEY=other",
        ],
    )

    assert result.exit_code != 0
    assert "belongs to credential env" in result.output


def test_project_specialist_create_fails_when_default_bundle_is_missing(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    runner = CliRunner()
    repo_root = (tmp_path / "repo").resolve()
    repo_root.mkdir(parents=True, exist_ok=True)
    monkeypatch.chdir(repo_root)

    assert runner.invoke(cli, ["project", "init"]).exit_code == 0

    result = runner.invoke(
        cli,
        [
            "project",
            "specialist",
            "create",
            "--name",
            "researcher",
            "--tool",
            "codex",
            "--system-prompt",
            "You are a precise repo researcher.",
        ],
    )

    assert result.exit_code != 0
    assert "researcher-creds" in result.output


def test_native_agent_launch_dossiers_crud_round_trip(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    runner = CliRunner()
    repo_root = (tmp_path / "repo").resolve()
    repo_root.mkdir(parents=True, exist_ok=True)
    auth_json_path = (tmp_path / "auth.json").resolve()
    auth_json_path.write_text('{"logged_in": true}\n', encoding="utf-8")
    monkeypatch.chdir(repo_root)

    assert runner.invoke(cli, ["project", "init"]).exit_code == 0
    assert (
        runner.invoke(
            cli,
            [
                "project",
                "specialist",
                "create",
                "--name",
                "researcher",
                "--system-prompt",
                "You are a precise repo researcher.",
                "--tool",
                "codex",
                "--credential",
                "work",
                "--api-key",
                "sk-openai",
                "--codex-auth-json",
                str(auth_json_path),
            ],
        ).exit_code
        == 0
    )
    assert (
        runner.invoke(
            cli,
            [
                "project",
                "credentials",
                "codex",
                "add",
                "--name",
                "alice-creds",
                "--api-key",
                "sk-openai",
                "--auth-json",
                str(auth_json_path),
            ],
        ).exit_code
        == 0
    )

    add_result = runner.invoke(
        cli,
        _native_agent_args(
            repo_root,
            "launch-dossiers",
            "add",
            "--name",
            "alice",
            "--recipe",
            "researcher-codex-default",
            "--agent-name",
            "alice",
            "--agent-id",
            "agent-alice",
            "--workdir",
            "/repos/alice",
            "--auth",
            "alice-creds",
            "--model",
            "gpt-5.4-mini",
            "--reasoning-level",
            "4",
            "--prompt-mode",
            "unattended",
            "--env-set",
            "PROJECT_CONTEXT=alice",
            "--mode",
            "headless",
            "--gateway-port",
            "9011",
        ),
    )

    assert add_result.exit_code == 0, add_result.output
    add_payload = json.loads(add_result.output)
    assert add_payload["resource_kind"] == "launch dossier"
    assert add_payload["recipe"] == "researcher-codex-default"
    assert add_payload["defaults"] == {
        "agent_name": "alice",
        "agent_id": "agent-alice",
        "workdir": "/repos/alice",
        "auth": "alice-creds",
        "model": {"name": "gpt-5.4-mini", "reasoning": {"level": 4}},
        "prompt_mode": "unattended",
        "env_records": {"PROJECT_CONTEXT": "alice"},
        "posture": {
            "mode": "headless",
            "gateway_auto_attach": True,
            "gateway_host": "127.0.0.1",
            "gateway_port": 9011,
        },
    }
    assert (repo_root / ".houmao" / "agents" / "launch-profiles" / "alice.yaml").is_file()
    projection_payload = yaml.safe_load(
        (repo_root / ".houmao" / "agents" / "launch-profiles" / "alice.yaml").read_text(
            encoding="utf-8"
        )
    )
    assert projection_payload["source"] == {"kind": "recipe", "name": "researcher-codex-default"}

    get_result = runner.invoke(
        cli,
        _native_agent_args(repo_root, "launch-dossiers", "get", "--name", "alice"),
    )
    assert get_result.exit_code == 0, get_result.output
    get_payload = json.loads(get_result.output)
    assert get_payload["source"] == {
        "kind": "recipe",
        "name": "researcher-codex-default",
    }
    assert get_payload["defaults"]["auth"] == "alice-creds"

    list_result = runner.invoke(
        cli,
        _native_agent_args(
            repo_root,
            "launch-dossiers",
            "list",
            "--recipe",
            "researcher-codex-default",
            "--tool",
            "codex",
        ),
    )
    assert list_result.exit_code == 0, list_result.output
    list_payload = json.loads(list_result.output)
    assert [item["name"] for item in list_payload["launch_dossiers"]] == ["alice"]

    assert (
        runner.invoke(
            cli,
            [
                "project",
                "credentials",
                "codex",
                "add",
                "--name",
                "reviewer-creds",
                "--api-key",
                "sk-openai",
                "--auth-json",
                str(auth_json_path),
            ],
        ).exit_code
        == 0
    )

    set_result = runner.invoke(
        cli,
        _native_agent_args(
            repo_root,
            "launch-dossiers",
            "set",
            "--name",
            "alice",
            "--auth",
            "reviewer-creds",
            "--clear-model",
            "--mode",
            "tui",
        ),
    )
    assert set_result.exit_code == 0, set_result.output
    set_payload = json.loads(set_result.output)
    assert set_payload["defaults"]["auth"] == "reviewer-creds"
    assert set_payload["defaults"]["model"] == {"reasoning": {"level": 4}}
    assert set_payload["defaults"]["posture"]["mode"] == "tui"

    remove_result = runner.invoke(
        cli,
        _native_agent_args(repo_root, "launch-dossiers", "remove", "--name", "alice"),
    )
    assert remove_result.exit_code == 0, remove_result.output
    remove_payload = json.loads(remove_result.output)
    assert remove_payload["removed"] is True
    assert not (repo_root / ".houmao" / "agents" / "launch-profiles" / "alice.yaml").exists()
    assert (
        repo_root / ".houmao" / "agents" / "presets" / "researcher-codex-default.yaml"
    ).is_file()


@pytest.mark.skip(
    reason="Raw project launch-profile path retired; project profiles own memo seeds."
)
def test_project_agents_launch_profiles_set_updates_and_clears_memo_seed(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    runner, repo_root, _auth_json_path = _bootstrap_codex_researcher_project(
        monkeypatch,
        tmp_path,
    )
    memo_seed_path = (tmp_path / "launch-seed.md").resolve()
    memo_seed_path.write_text("Review the launch checklist first.\n", encoding="utf-8")

    add_result = runner.invoke(
        cli,
        [
            "project",
            "agents",
            "launch-profiles",
            "add",
            "--name",
            "alice",
            "--recipe",
            "researcher-codex-default",
            "--memo-seed-file",
            str(memo_seed_path),
        ],
    )
    assert add_result.exit_code == 0, add_result.output

    set_result = runner.invoke(
        cli,
        [
            "project",
            "agents",
            "launch-profiles",
            "set",
            "--name",
            "alice",
            "--memo-seed-text",
            "Updated launch memo.\n",
        ],
    )
    assert set_result.exit_code == 0, set_result.output
    set_payload = json.loads(set_result.output)
    _assert_memo_seed_payload(
        set_payload["defaults"]["memo_seed"],
        source_kind="memo",
        relative_path="memo-seeds/launch-profiles/alice/seed",
    )

    projection = yaml.safe_load(
        (repo_root / ".houmao" / "agents" / "launch-profiles" / "alice.yaml").read_text(
            encoding="utf-8"
        )
    )
    assert "policy" not in projection["defaults"]["memo_seed"]
    seed_path = Path(projection["defaults"]["memo_seed"]["content_ref"]["path"])
    assert seed_path.read_text(encoding="utf-8") == "Updated launch memo.\n"

    clear_result = runner.invoke(
        cli,
        [
            "project",
            "agents",
            "launch-profiles",
            "set",
            "--name",
            "alice",
            "--clear-memo-seed",
        ],
    )
    assert clear_result.exit_code == 0, clear_result.output
    clear_payload = json.loads(clear_result.output)
    assert "memo_seed" not in clear_payload["defaults"]


@pytest.mark.skip(
    reason="Raw project launch-profile path retired; project profiles own memo seeds."
)
def test_project_agents_launch_profiles_reject_conflicting_memo_seed_inputs(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    runner, _repo_root, _auth_json_path = _bootstrap_codex_researcher_project(
        monkeypatch,
        tmp_path,
    )
    memo_seed_path = (tmp_path / "launch-seed.md").resolve()
    memo_seed_path.write_text("Review the launch checklist first.\n", encoding="utf-8")

    result = runner.invoke(
        cli,
        [
            "project",
            "agents",
            "launch-profiles",
            "add",
            "--name",
            "alice",
            "--recipe",
            "researcher-codex-default",
            "--memo-seed-text",
            "memo",
            "--memo-seed-file",
            str(memo_seed_path),
        ],
    )

    assert result.exit_code != 0
    assert (
        "Provide at most one of `--memo-seed-text`, `--memo-seed-file`, or `--memo-seed-dir`."
        in result.output
    )


def test_project_profile_crud_round_trip(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    runner = CliRunner()
    repo_root = (tmp_path / "repo").resolve()
    repo_root.mkdir(parents=True, exist_ok=True)
    auth_json_path = (tmp_path / "auth.json").resolve()
    auth_json_path.write_text('{"logged_in": true}\n', encoding="utf-8")
    monkeypatch.chdir(repo_root)

    assert runner.invoke(cli, ["project", "init"]).exit_code == 0
    assert (
        runner.invoke(
            cli,
            [
                "project",
                "specialist",
                "create",
                "--name",
                "researcher",
                "--system-prompt",
                "You are a precise repo researcher.",
                "--tool",
                "codex",
                "--credential",
                "work",
                "--api-key",
                "sk-openai",
                "--codex-auth-json",
                str(auth_json_path),
            ],
        ).exit_code
        == 0
    )
    assert (
        runner.invoke(
            cli,
            [
                "project",
                "credentials",
                "codex",
                "add",
                "--name",
                "alice-creds",
                "--api-key",
                "sk-openai",
                "--auth-json",
                str(auth_json_path),
            ],
        ).exit_code
        == 0
    )
    create_result = runner.invoke(
        cli,
        [
            "project",
            "profile",
            "create",
            "--name",
            "alice",
            "--specialist",
            "researcher",
            "--agent-name",
            "alice",
            "--workdir",
            "/repos/alice",
            "--auth",
            "alice-creds",
            "--model",
            "gpt-5.4-mini",
            "--reasoning-level",
            "4",
            "--prompt-overlay-mode",
            "replace",
            "--prompt-overlay-text",
            "Operate only on Alice-owned repositories.",
            "--gateway-mail-notifier-appendix-text",
            "Escalate supervisor mail before status updates.",
            "--memo-seed-text",
            "Review Alice notes before taking action.",
        ],
    )

    assert create_result.exit_code == 0, create_result.output
    create_payload = json.loads(create_result.output)
    assert create_payload["profile_lane"] == "profile"
    assert create_payload["specialist"] == "researcher"
    assert create_payload["defaults"]["agent_name"] == "alice"
    assert create_payload["defaults"]["model"] == {
        "name": "gpt-5.4-mini",
        "reasoning": {"level": 4},
    }
    assert create_payload["defaults"]["managed_header"] == "inherit"
    assert create_payload["defaults"]["prompt_overlay"] == {
        "mode": "replace",
        "present": True,
    }
    assert create_payload["defaults"]["gateway_mail_notifier_appendix"] == {
        "present": True,
        "text": "Escalate supervisor mail before status updates.",
    }
    _assert_memo_seed_payload(
        create_payload["defaults"]["memo_seed"],
        source_kind="memo",
        relative_path="memo-seeds/launch-profiles/alice/seed",
    )

    list_result = runner.invoke(cli, ["project", "profile", "list"])
    assert list_result.exit_code == 0, list_result.output
    list_payload = json.loads(list_result.output)
    assert [item["name"] for item in list_payload["profiles"]] == ["alice"]

    get_result = runner.invoke(cli, ["project", "profile", "get", "--name", "alice"])
    assert get_result.exit_code == 0, get_result.output
    get_payload = json.loads(get_result.output)
    assert get_payload["profile_lane"] == "profile"
    assert get_payload["specialist"] == "researcher"
    assert get_payload["defaults"]["auth"] == "alice-creds"
    assert "posture" not in get_payload["defaults"]
    assert get_payload["defaults"]["gateway_mail_notifier_appendix"] == {
        "present": True,
        "text": "Escalate supervisor mail before status updates.",
    }
    _assert_memo_seed_payload(
        get_payload["defaults"]["memo_seed"],
        source_kind="memo",
        relative_path="memo-seeds/launch-profiles/alice/seed",
    )

    selected = runner.invoke(
        cli, ["project", "profile", "set", "--name", "alice", "--mode", "service"]
    )
    assert selected.exit_code == 0, selected.output
    assert json.loads(selected.output)["defaults"]["posture"]["mode"] == "service"
    cleared = runner.invoke(cli, ["project", "profile", "set", "--name", "alice", "--clear-mode"])
    assert cleared.exit_code == 0, cleared.output
    assert "posture" not in json.loads(cleared.output)["defaults"]

    remove_result = runner.invoke(cli, ["project", "profile", "remove", "--name", "alice"])
    assert remove_result.exit_code == 0, remove_result.output
    remove_payload = json.loads(remove_result.output)
    assert remove_payload["removed"] is True
    assert (
        runner.invoke(
            cli,
            ["project", "specialist", "get", "--name", "researcher"],
        ).exit_code
        == 0
    )


def test_project_profile_stores_patches_and_disables_system_skill_policy(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    runner, _repo_root, _auth_json_path = _bootstrap_codex_researcher_project(
        monkeypatch,
        tmp_path,
    )

    create_result = runner.invoke(
        cli,
        [
            "project",
            "profile",
            "create",
            "--name",
            "alice",
            "--specialist",
            "researcher",
            "--workdir",
            "/repos/alice",
            "--system-skill-pack",
            "agent",
        ],
    )
    assert create_result.exit_code == 0, create_result.output
    create_payload = json.loads(create_result.output)
    assert create_payload["defaults"]["system_skills"] == {
        "mode": "extend",
        "packs": ["agent"],
    }

    patch_result = runner.invoke(
        cli,
        [
            "project",
            "profile",
            "set",
            "--name",
            "alice",
            "--workdir",
            "/repos/alice-next",
        ],
    )
    assert patch_result.exit_code == 0, patch_result.output
    patch_payload = json.loads(patch_result.output)
    assert patch_payload["defaults"]["workdir"] == "/repos/alice-next"
    assert patch_payload["defaults"]["system_skills"] == {
        "mode": "extend",
        "packs": ["agent"],
    }

    disable_result = runner.invoke(
        cli,
        [
            "project",
            "profile",
            "set",
            "--name",
            "alice",
            "--no-system-skills",
        ],
    )
    assert disable_result.exit_code == 0, disable_result.output
    assert json.loads(disable_result.output)["defaults"]["system_skills"] == {"mode": "none"}

    invalid_result = runner.invoke(
        cli,
        [
            "project",
            "profile",
            "set",
            "--name",
            "alice",
            "--no-system-skills",
            "--system-skill-pack",
            "agent",
        ],
    )
    assert invalid_result.exit_code != 0
    assert "`--no-system-skills` cannot be combined" in invalid_result.output


def test_project_profile_rejects_removed_system_skill_selector(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    runner, repo_root, _auth_json_path = _bootstrap_codex_researcher_project(
        monkeypatch,
        tmp_path,
    )

    create_result = runner.invoke(
        cli,
        [
            "project",
            "profile",
            "create",
            "--name",
            "alice",
            "--specialist",
            "researcher",
            "--workdir",
            "/repos/alice",
            "--system-skill-pack",
            "unknown",
        ],
    )

    assert create_result.exit_code != 0
    assert "Unknown system-skill pack `unknown`" in create_result.output
    assert not (repo_root / ".houmao" / "agents" / "launch-profiles" / "alice.yaml").exists()


@pytest.mark.parametrize(
    ("command", "create_args"),
    [
        (["project", "profile"], ["create", "--specialist", "researcher"]),
        (
            ["project", "agents", "launch-profiles"],
            ["add", "--recipe", "researcher-codex-default"],
        ),
    ],
    ids=["specialist", "recipe"],
)
def test_project_launch_profile_tmux_selector_round_trip(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    command: list[str],
    create_args: list[str],
) -> None:
    """Inspect and patch each tmux mode through either profile authoring command."""

    runner, repo_root, _auth_json_path = _bootstrap_codex_researcher_project(monkeypatch, tmp_path)
    overlay = require_project_overlay(repo_root)
    catalog = ProjectCatalog.from_overlay(overlay)
    projection_path = overlay.agents_root / "launch-profiles" / "worker.yaml"
    socket_path = tmp_path / "unstarted.sock"
    profile = ["--name", "worker"]

    def run(*flags: str) -> None:
        """Apply and verify one profile command."""

        result = runner.invoke(cli, [*command, *flags])
        assert result.exit_code == 0, result.output

    def assert_posture(selector: dict[str, str] | None) -> None:
        """Verify inspection, projection, and typed catalog retrieval."""

        expected: dict[str, object] = {"gateway_auto_attach": False}
        if selector is not None:
            expected["tmux"] = selector
        result = runner.invoke(cli, [*command, "get", *profile])
        assert result.exit_code == 0, result.output
        assert json.loads(result.output)["defaults"]["posture"] == expected
        projection = yaml.safe_load(projection_path.read_text(encoding="utf-8"))
        assert projection["defaults"]["posture"] == expected
        stored = catalog.load_launch_profile("worker")
        assert stored.posture_payload == expected
        if selector is None:
            assert stored.tmux_server_selector is None
        else:
            assert stored.tmux_server_selector is not None
            assert stored.tmux_server_selector.model_dump(exclude_none=True) == selector

    run(*create_args, *profile, "--no-gateway", "--tmux-server", "houmao-default")
    assert_posture({"server": "houmao-default"})
    run("set", *profile, "--workdir", str(repo_root))
    assert_posture({"server": "houmao-default"})
    run("set", *profile, "--tmux-server", "socket", "--tmux-socket-path", str(socket_path))
    assert_posture({"server": "socket", "socket_path": str(socket_path)})
    assert not socket_path.exists()
    run("set", *profile, "--tmux-server", "new")
    assert_posture({"server": "new"})
    run("set", *profile, "--tmux-server", "user-default")
    assert_posture({"server": "user-default"})

    for flags in (
        ["--tmux-server", "socket"],
        ["--tmux-server", "socket", "--tmux-socket-path", "relative.sock"],
        ["--tmux-server", "new", "--tmux-socket-path", str(socket_path)],
        ["--tmux-socket-path", str(socket_path)],
        ["--clear-tmux-server", "--tmux-server", "new"],
        ["--clear-tmux-server", "--tmux-socket-path", str(socket_path)],
    ):
        result = runner.invoke(cli, [*command, "set", *profile, *flags])
        assert result.exit_code != 0
        assert "--tmux-socket-path" in result.output
    assert_posture({"server": "user-default"})
    run("set", *profile, "--clear-tmux-server")
    assert_posture(None)
    run("set", *profile, "--tmux-server", "new")
    run(*create_args, *profile, "--no-gateway", "--yes")
    assert_posture(None)


@pytest.mark.parametrize(
    ("selector", "invalid_field"),
    [
        ({"server": "unknown"}, "server"),
        ({"server": "socket"}, "socket_path"),
        ({"server": "socket", "socket_path": "relative.sock"}, "socket_path"),
        ({"server": "new", "socket_path": "/run/user/1000/research.sock"}, "socket_path"),
    ],
)
def test_project_catalog_rejects_invalid_tmux_selector(
    tmp_path: Path, selector: dict[str, str], invalid_field: str
) -> None:
    """Reject invalid API writes before they become a saved profile."""

    overlay = bootstrap_project_overlay(tmp_path).project_overlay
    catalog = ProjectCatalog.from_overlay(overlay)
    with pytest.raises(ValueError, match=f"defaults.posture.tmux.*{invalid_field}"):
        catalog.store_launch_profile(
            name="worker",
            profile_lane="launch_profile",
            source_kind="recipe",
            source_name="researcher-codex-default",
            managed_agent_name=None,
            managed_agent_id=None,
            workdir=None,
            auth_tool=None,
            auth_name=None,
            operator_prompt_mode=None,
            env_mapping=None,
            mailbox_mapping=None,
            posture_mapping={"tmux": selector},
            prompt_overlay_mode=None,
            prompt_overlay_text=None,
        )
    assert catalog.list_launch_profiles() == []


def test_project_profile_headless_display_defaults(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Persist, inspect, edit and clear each headless display field independently."""

    runner, repo_root, _auth_json_path = _bootstrap_codex_researcher_project(monkeypatch, tmp_path)
    projection_path = repo_root / ".houmao" / "agents" / "launch-profiles" / "worker.yaml"
    catalog = ProjectCatalog.from_overlay(require_project_overlay(repo_root))
    create_result = runner.invoke(
        cli,
        [
            "project",
            "profile",
            "create",
            "--name",
            "worker",
            "--specialist",
            "researcher",
            "--mode",
            "headless",
            "--no-gateway",
            "--headless-display-style",
            "fancy",
            "--headless-display-detail",
            "detail",
        ],
    )
    assert create_result.exit_code == 0, create_result.output

    def assert_posture(**display: str) -> None:
        """Compare catalog, inspection and YAML projections of the saved posture."""

        expected = {"mode": "headless", "gateway_auto_attach": False, **display}
        get_result = runner.invoke(cli, ["project", "profile", "get", "--name", "worker"])
        assert get_result.exit_code == 0, get_result.output
        assert json.loads(get_result.output)["defaults"]["posture"] == expected
        projection = yaml.safe_load(projection_path.read_text(encoding="utf-8"))
        assert projection["defaults"]["posture"] == expected
        assert catalog.load_launch_profile("worker").posture_payload == expected

    def update_profile(*flags: str) -> None:
        """Apply an update that supplies only display flags."""

        result = runner.invoke(cli, ["project", "profile", "set", "--name", "worker", *flags])
        assert result.exit_code == 0, result.output

    assert_posture(headless_display_style="fancy", headless_display_detail="detail")
    update_profile("--headless-display-style", "json")
    assert_posture(headless_display_style="json", headless_display_detail="detail")
    update_profile("--clear-headless-display-detail")
    assert_posture(headless_display_style="json")
    update_profile("--headless-display-detail", "concise", "--clear-headless-display-style")
    assert_posture(headless_display_detail="concise")
    update_profile("--clear-headless-display-detail")
    assert_posture()


@pytest.mark.parametrize(
    ("options", "diagnostic"),
    [
        (
            ["--headless-display-style", "plain", "--clear-headless-display-style"],
            "`--headless-display-style` cannot be combined with `--clear-headless-display-style`",
        ),
        (
            ["--headless-display-detail", "concise", "--clear-headless-display-detail"],
            "`--headless-display-detail` cannot be combined with `--clear-headless-display-detail`",
        ),
        (
            ["--headless-display-style", "unsupported"],
            "Invalid value for '--headless-display-style'",
        ),
        (
            ["--headless-display-detail", "unsupported"],
            "Invalid value for '--headless-display-detail'",
        ),
    ],
)
def test_project_profile_headless_display_rejects_invalid_update(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    options: list[str],
    diagnostic: str,
) -> None:
    """Reject invalid values and conflicting options before changing saved data."""

    runner, repo_root, _auth_json_path = _bootstrap_codex_researcher_project(monkeypatch, tmp_path)
    create_result = runner.invoke(
        cli,
        [
            "project",
            "profile",
            "create",
            "--name",
            "worker",
            "--specialist",
            "researcher",
            "--headless-display-style",
            "json",
            "--headless-display-detail",
            "detail",
        ],
    )
    assert create_result.exit_code == 0, create_result.output
    projection_path = repo_root / ".houmao" / "agents" / "launch-profiles" / "worker.yaml"
    original_projection = projection_path.read_bytes()

    result = runner.invoke(cli, ["project", "profile", "set", "--name", "worker", *options])

    assert result.exit_code != 0
    assert diagnostic in result.output
    assert projection_path.read_bytes() == original_projection
    catalog = ProjectCatalog.from_overlay(require_project_overlay(repo_root))
    assert catalog.load_launch_profile("worker").posture_payload == {
        "headless_display_style": "json",
        "headless_display_detail": "detail",
    }


def test_project_profile_set_patches_defaults_and_preserves_prompt_overlay(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    runner, repo_root, auth_json_path = _bootstrap_codex_researcher_project(
        monkeypatch,
        tmp_path,
    )

    assert (
        runner.invoke(
            cli,
            [
                "project",
                "credentials",
                "codex",
                "add",
                "--name",
                "reviewer-creds",
                "--api-key",
                "sk-openai",
                "--auth-json",
                str(auth_json_path),
            ],
        ).exit_code
        == 0
    )
    create_result = runner.invoke(
        cli,
        [
            "project",
            "profile",
            "create",
            "--name",
            "alice",
            "--specialist",
            "researcher",
            "--workdir",
            "/repos/alice",
            "--auth",
            "work",
            "--mail-transport",
            "filesystem",
            "--mail-principal-id",
            "alice",
            "--mail-address",
            "alice@agents.localhost",
            "--mail-root",
            "/mail-root",
            "--prompt-overlay-mode",
            "append",
            "--prompt-overlay-text",
            "Prefer Alice repository conventions.",
            "--gateway-mail-notifier-appendix-text",
            "Keep product mail ahead of general FYI.",
            "--memo-seed-text",
            "Read the Alice memo before you start.",
        ],
    )
    assert create_result.exit_code == 0, create_result.output

    set_result = runner.invoke(
        cli,
        [
            "project",
            "profile",
            "set",
            "--name",
            "alice",
            "--workdir",
            "/repos/alice-next",
            "--auth",
            "reviewer-creds",
        ],
    )

    assert set_result.exit_code == 0, set_result.output
    set_payload = json.loads(set_result.output)
    assert set_payload["defaults"]["workdir"] == "/repos/alice-next"
    assert set_payload["defaults"]["auth"] == "reviewer-creds"
    assert set_payload["defaults"]["mailboxes"]["offline"]["transport"] == "filesystem"
    assert set_payload["defaults"]["prompt_overlay"] == {
        "mode": "append",
        "present": True,
    }
    assert set_payload["defaults"]["gateway_mail_notifier_appendix"] == {
        "present": True,
        "text": "Keep product mail ahead of general FYI.",
    }
    _assert_memo_seed_payload(
        set_payload["defaults"]["memo_seed"],
        source_kind="memo",
        relative_path="memo-seeds/launch-profiles/alice/seed",
    )

    projection = yaml.safe_load(
        (repo_root / ".houmao" / "agents" / "launch-profiles" / "alice.yaml").read_text(
            encoding="utf-8"
        )
    )
    assert projection["defaults"]["workdir"] == "/repos/alice-next"
    assert projection["defaults"]["prompt_overlay"] == {
        "mode": "append",
        "text": "Prefer Alice repository conventions.",
    }
    assert projection["defaults"]["gateway_mail_notifier_appendix"] == {
        "text": "Keep product mail ahead of general FYI."
    }
    assert projection["defaults"]["memo_seed"]["source_kind"] == "memo"
    assert "policy" not in projection["defaults"]["memo_seed"]

    clear_appendix_result = runner.invoke(
        cli,
        [
            "project",
            "profile",
            "set",
            "--name",
            "alice",
            "--clear-gateway-mail-notifier-appendix",
        ],
    )
    assert clear_appendix_result.exit_code == 0, clear_appendix_result.output
    clear_appendix_payload = json.loads(clear_appendix_result.output)
    assert "gateway_mail_notifier_appendix" not in clear_appendix_payload["defaults"]


def test_project_profile_set_updates_and_clears_memo_seed(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    runner, repo_root, _auth_json_path = _bootstrap_codex_researcher_project(
        monkeypatch,
        tmp_path,
    )
    memo_seed_path = (tmp_path / "easy-seed.md").resolve()
    memo_seed_path.write_text("Read the project profile memo first.\n", encoding="utf-8")

    create_result = runner.invoke(
        cli,
        [
            "project",
            "profile",
            "create",
            "--name",
            "alice",
            "--specialist",
            "researcher",
            "--memo-seed-file",
            str(memo_seed_path),
        ],
    )
    assert create_result.exit_code == 0, create_result.output

    set_result = runner.invoke(
        cli,
        [
            "project",
            "profile",
            "set",
            "--name",
            "alice",
            "--memo-seed-text",
            "Updated project profile memo.\n",
        ],
    )
    assert set_result.exit_code == 0, set_result.output
    set_payload = json.loads(set_result.output)
    _assert_memo_seed_payload(
        set_payload["defaults"]["memo_seed"],
        source_kind="memo",
        relative_path="memo-seeds/launch-profiles/alice/seed",
    )

    projection = yaml.safe_load(
        (repo_root / ".houmao" / "agents" / "launch-profiles" / "alice.yaml").read_text(
            encoding="utf-8"
        )
    )
    assert "policy" not in projection["defaults"]["memo_seed"]
    seed_path = Path(projection["defaults"]["memo_seed"]["content_ref"]["path"])
    assert seed_path.read_text(encoding="utf-8") == "Updated project profile memo.\n"

    clear_result = runner.invoke(
        cli,
        [
            "project",
            "profile",
            "set",
            "--name",
            "alice",
            "--clear-memo-seed",
        ],
    )
    assert clear_result.exit_code == 0, clear_result.output
    clear_payload = json.loads(clear_result.output)
    assert "memo_seed" not in clear_payload["defaults"]


def test_project_profile_set_rejects_invalid_memo_seed_updates(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    runner, _repo_root, _auth_json_path = _bootstrap_codex_researcher_project(
        monkeypatch,
        tmp_path,
    )
    create_result = runner.invoke(
        cli,
        [
            "project",
            "profile",
            "create",
            "--name",
            "alice",
            "--specialist",
            "researcher",
        ],
    )
    assert create_result.exit_code == 0, create_result.output

    conflict_result = runner.invoke(
        cli,
        [
            "project",
            "profile",
            "set",
            "--name",
            "alice",
            "--clear-memo-seed",
            "--memo-seed-text",
            "memo",
        ],
    )

    assert conflict_result.exit_code != 0
    assert (
        "`--clear-memo-seed` cannot be combined with a memo-seed source." in conflict_result.output
    )

    removed_option_result = runner.invoke(
        cli,
        [
            "project",
            "profile",
            "set",
            "--name",
            "alice",
            "--memo-seed-policy",
            "initialize",
        ],
    )

    assert removed_option_result.exit_code != 0
    assert "No such option" in removed_option_result.output
    assert "--memo-seed-policy" in removed_option_result.output


def test_project_profile_create_yes_replaces_and_clears_omitted_defaults(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    runner, repo_root, auth_json_path = _bootstrap_codex_researcher_project(
        monkeypatch,
        tmp_path,
    )
    _create_codex_specialist(
        runner,
        name="reviewer-v2",
        credential="work-v2",
        auth_json_path=auth_json_path,
    )
    create_result = runner.invoke(
        cli,
        [
            "project",
            "profile",
            "create",
            "--name",
            "alice",
            "--specialist",
            "researcher",
            "--workdir",
            "/repos/alice",
            "--headless-display-style",
            "plain",
            "--headless-display-detail",
            "concise",
            "--system-skill-pack",
            "agent",
            "--mail-transport",
            "filesystem",
            "--mail-principal-id",
            "alice",
            "--mail-address",
            "alice@agents.localhost",
            "--mail-root",
            "/mail-root",
            "--prompt-overlay-mode",
            "replace",
            "--prompt-overlay-text",
            "Operate only on Alice-owned repositories.",
            "--relaunch-chat-session-mode",
            "exact",
            "--relaunch-chat-session-id",
            "provider-session-1",
            "--memo-seed-text",
            "Read the Alice memo before you start.",
        ],
    )
    assert create_result.exit_code == 0, create_result.output
    assert json.loads(create_result.output)["defaults"]["posture"] == {
        "headless_display_style": "plain",
        "headless_display_detail": "concise",
    }

    replace_result = runner.invoke(
        cli,
        [
            "project",
            "profile",
            "create",
            "--name",
            "alice",
            "--specialist",
            "reviewer-v2",
            "--workdir",
            "/repos/alice-v2",
            "--yes",
        ],
    )

    assert replace_result.exit_code == 0, replace_result.output
    replace_payload = json.loads(replace_result.output)
    assert replace_payload["specialist"] == "reviewer-v2"
    assert replace_payload["defaults"]["workdir"] == "/repos/alice-v2"
    assert "mailbox" not in replace_payload["defaults"]
    assert "system_skills" not in replace_payload["defaults"]
    assert "prompt_overlay" not in replace_payload["defaults"]
    assert "memo_seed" not in replace_payload["defaults"]
    assert "posture" not in replace_payload["defaults"]
    assert "relaunch" not in replace_payload

    projection = yaml.safe_load(
        (repo_root / ".houmao" / "agents" / "launch-profiles" / "alice.yaml").read_text(
            encoding="utf-8"
        )
    )
    assert projection["source"] == {"kind": "specialist", "name": "reviewer-v2"}
    assert projection["defaults"]["workdir"] == "/repos/alice-v2"
    assert "mailbox" not in projection["defaults"]
    assert "system_skills" not in projection["defaults"]
    assert "prompt_overlay" not in projection["defaults"]
    assert "memo_seed" not in projection["defaults"]
    assert "posture" not in projection["defaults"]
    assert "relaunch" not in projection


@pytest.mark.skip(
    reason="Raw project launch-profile path retired; project profiles cover skill policy."
)
def test_project_launch_profiles_store_set_and_clear_system_skill_policy(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    runner, repo_root, _auth_json_path = _bootstrap_codex_researcher_project(
        monkeypatch,
        tmp_path,
    )

    add_result = runner.invoke(
        cli,
        [
            "project",
            "agents",
            "launch-profiles",
            "add",
            "--name",
            "nightly",
            "--recipe",
            "researcher-codex-default",
            "--system-skill-pack",
            "agent",
        ],
    )
    assert add_result.exit_code == 0, add_result.output
    add_payload = json.loads(add_result.output)
    assert add_payload["defaults"]["system_skills"] == {
        "mode": "extend",
        "packs": ["agent"],
    }

    projection_path = repo_root / ".houmao" / "agents" / "launch-profiles" / "nightly.yaml"
    projection_payload = yaml.safe_load(projection_path.read_text(encoding="utf-8"))
    assert projection_payload["defaults"]["system_skills"] == {
        "mode": "extend",
        "packs": ["agent"],
    }

    set_result = runner.invoke(
        cli,
        [
            "project",
            "agents",
            "launch-profiles",
            "set",
            "--name",
            "nightly",
            "--system-skills-mode",
            "replace",
            "--system-skill-pack",
            "admin",
        ],
    )
    assert set_result.exit_code == 0, set_result.output
    set_payload = json.loads(set_result.output)
    assert set_payload["defaults"]["system_skills"] == {
        "mode": "replace",
        "packs": ["admin"],
    }

    clear_result = runner.invoke(
        cli,
        [
            "project",
            "agents",
            "launch-profiles",
            "set",
            "--name",
            "nightly",
            "--clear-system-skills",
        ],
    )
    assert clear_result.exit_code == 0, clear_result.output
    assert "system_skills" not in json.loads(clear_result.output)["defaults"]


@pytest.mark.skip(
    reason="Raw project launch-profile path retired; launch dossiers are covered separately."
)
def test_project_launch_profile_add_yes_replaces_and_clears_omitted_defaults(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    runner, repo_root, auth_json_path = _bootstrap_codex_researcher_project(
        monkeypatch,
        tmp_path,
    )
    _create_codex_specialist(
        runner,
        name="reviewer-v2",
        credential="work-v2",
        auth_json_path=auth_json_path,
    )
    add_result = runner.invoke(
        cli,
        [
            "project",
            "agents",
            "launch-profiles",
            "add",
            "--name",
            "alice",
            "--recipe",
            "researcher-codex-default",
            "--workdir",
            "/repos/alice",
            "--system-skill-pack",
            "agent",
            "--mail-transport",
            "filesystem",
            "--mail-principal-id",
            "alice",
            "--mail-address",
            "alice@agents.localhost",
            "--mail-root",
            "/mail-root",
            "--prompt-overlay-mode",
            "append",
            "--prompt-overlay-text",
            "Prefer Alice repository conventions.",
            "--relaunch-chat-session-mode",
            "exact",
            "--relaunch-chat-session-id",
            "provider-session-1",
            "--memo-seed-text",
            "Read the Alice memo before you start.",
        ],
    )
    assert add_result.exit_code == 0, add_result.output

    replace_result = runner.invoke(
        cli,
        [
            "project",
            "agents",
            "launch-profiles",
            "add",
            "--name",
            "alice",
            "--recipe",
            "reviewer-v2-codex-default",
            "--workdir",
            "/repos/alice-v2",
            "--yes",
        ],
    )

    assert replace_result.exit_code == 0, replace_result.output
    replace_payload = json.loads(replace_result.output)
    assert replace_payload["recipe"] == "reviewer-v2-codex-default"
    assert replace_payload["defaults"]["workdir"] == "/repos/alice-v2"
    assert "mailbox" not in replace_payload["defaults"]
    assert "system_skills" not in replace_payload["defaults"]
    assert "prompt_overlay" not in replace_payload["defaults"]
    assert "memo_seed" not in replace_payload["defaults"]
    assert "relaunch" not in replace_payload

    projection = yaml.safe_load(
        (repo_root / ".houmao" / "agents" / "launch-profiles" / "alice.yaml").read_text(
            encoding="utf-8"
        )
    )
    assert projection["source"] == {"kind": "recipe", "name": "reviewer-v2-codex-default"}
    assert projection["defaults"]["workdir"] == "/repos/alice-v2"
    assert "mailbox" not in projection["defaults"]
    assert "system_skills" not in projection["defaults"]
    assert "prompt_overlay" not in projection["defaults"]
    assert "memo_seed" not in projection["defaults"]
    assert "relaunch" not in projection


@pytest.mark.skip(
    reason="Raw project launch-profile path retired; launch dossiers are covered separately."
)
def test_project_launch_profile_replacement_requires_yes_noninteractive(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    runner, repo_root, _auth_json_path = _bootstrap_codex_researcher_project(
        monkeypatch,
        tmp_path,
    )
    assert (
        runner.invoke(
            cli,
            [
                "project",
                "profile",
                "create",
                "--name",
                "alice",
                "--specialist",
                "researcher",
                "--workdir",
                "/repos/alice",
            ],
        ).exit_code
        == 0
    )
    assert (
        runner.invoke(
            cli,
            [
                "project",
                "agents",
                "launch-profiles",
                "add",
                "--name",
                "nightly",
                "--recipe",
                "researcher-codex-default",
                "--workdir",
                "/repos/nightly",
            ],
        ).exit_code
        == 0
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.common.has_interactive_terminal",
        lambda *streams: False,
    )

    easy_result = runner.invoke(
        cli,
        [
            "project",
            "profile",
            "create",
            "--name",
            "alice",
            "--specialist",
            "researcher",
            "--workdir",
            "/repos/alice-v2",
        ],
    )
    explicit_result = runner.invoke(
        cli,
        [
            "project",
            "agents",
            "launch-profiles",
            "add",
            "--name",
            "nightly",
            "--recipe",
            "researcher-codex-default",
            "--workdir",
            "/repos/nightly-v2",
        ],
    )

    assert easy_result.exit_code != 0
    assert "Rerun with `--yes`" in easy_result.output
    assert explicit_result.exit_code != 0
    assert "Rerun with `--yes`" in explicit_result.output
    easy_payload = json.loads(
        runner.invoke(cli, ["project", "profile", "get", "--name", "alice"]).output
    )
    explicit_payload = json.loads(
        runner.invoke(
            cli,
            ["project", "agents", "launch-profiles", "get", "--name", "nightly"],
        ).output
    )
    assert easy_payload["defaults"]["workdir"] == "/repos/alice"
    assert explicit_payload["defaults"]["workdir"] == "/repos/nightly"
    assert (repo_root / ".houmao" / "agents" / "launch-profiles" / "alice.yaml").is_file()


@pytest.mark.skip(
    reason="Raw project launch-profile path retired; cross-lane project checks no longer apply."
)
def test_project_launch_profile_replacement_rejects_cross_lane_conflicts(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    runner, _repo_root, _auth_json_path = _bootstrap_codex_researcher_project(
        monkeypatch,
        tmp_path,
    )
    assert (
        runner.invoke(
            cli,
            [
                "project",
                "profile",
                "create",
                "--name",
                "alice",
                "--specialist",
                "researcher",
            ],
        ).exit_code
        == 0
    )
    assert (
        runner.invoke(
            cli,
            [
                "project",
                "agents",
                "launch-profiles",
                "add",
                "--name",
                "nightly",
                "--recipe",
                "researcher-codex-default",
            ],
        ).exit_code
        == 0
    )

    explicit_over_easy_result = runner.invoke(
        cli,
        [
            "project",
            "agents",
            "launch-profiles",
            "add",
            "--name",
            "alice",
            "--recipe",
            "researcher-codex-default",
            "--yes",
        ],
    )
    easy_over_explicit_result = runner.invoke(
        cli,
        [
            "project",
            "profile",
            "create",
            "--name",
            "nightly",
            "--specialist",
            "researcher",
            "--yes",
        ],
    )

    assert explicit_over_easy_result.exit_code != 0
    assert "not an available `launch-profile` definition" in explicit_over_easy_result.output
    assert easy_over_explicit_result.exit_code != 0
    assert "not an available `easy-profile` definition" in easy_over_explicit_result.output
    assert (
        json.loads(runner.invoke(cli, ["project", "profile", "get", "--name", "alice"]).output)[
            "profile_lane"
        ]
        == "easy-profile"
    )
    assert (
        json.loads(
            runner.invoke(
                cli,
                ["project", "agents", "launch-profiles", "get", "--name", "nightly"],
            ).output
        )["profile_lane"]
        == "launch-profile"
    )


@pytest.mark.skip(
    reason="Raw project launch-profile path retired; cross-lane project checks no longer apply."
)
def test_project_launch_profiles_wrong_lane_operations_redirect_to_easy_profile(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    runner, _repo_root, _auth_json_path = _bootstrap_codex_researcher_project(
        monkeypatch,
        tmp_path,
    )
    assert (
        runner.invoke(
            cli,
            [
                "project",
                "profile",
                "create",
                "--name",
                "alice",
                "--specialist",
                "researcher",
                "--workdir",
                "/repos/alice",
            ],
        ).exit_code
        == 0
    )

    get_result = runner.invoke(
        cli,
        ["project", "agents", "launch-profiles", "get", "--name", "alice"],
    )
    set_result = runner.invoke(
        cli,
        [
            "project",
            "agents",
            "launch-profiles",
            "set",
            "--name",
            "alice",
            "--workdir",
            "/repos/alice-next",
        ],
    )
    remove_result = runner.invoke(
        cli,
        ["project", "agents", "launch-profiles", "remove", "--name", "alice"],
    )

    assert get_result.exit_code != 0
    assert "belongs to the project profile lane" in get_result.output
    assert "project profile get --name alice" in get_result.output

    assert set_result.exit_code != 0
    assert "belongs to the project profile lane" in set_result.output
    assert "project profile set --name alice" in set_result.output

    assert remove_result.exit_code != 0
    assert "belongs to the project profile lane" in remove_result.output
    assert "project profile remove --name alice" in remove_result.output

    payload = json.loads(
        runner.invoke(cli, ["project", "profile", "get", "--name", "alice"]).output
    )
    assert payload["defaults"]["workdir"] == "/repos/alice"


@pytest.mark.skip(
    reason="Raw project launch-profile path retired; cross-lane project checks no longer apply."
)
def test_project_profile_wrong_lane_operations_redirect_to_explicit_profile(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    runner, _repo_root, _auth_json_path = _bootstrap_codex_researcher_project(
        monkeypatch,
        tmp_path,
    )
    assert (
        runner.invoke(
            cli,
            [
                "project",
                "agents",
                "launch-profiles",
                "add",
                "--name",
                "nightly",
                "--recipe",
                "researcher-codex-default",
                "--workdir",
                "/repos/nightly",
            ],
        ).exit_code
        == 0
    )

    get_result = runner.invoke(
        cli,
        ["project", "profile", "get", "--name", "nightly"],
    )
    set_result = runner.invoke(
        cli,
        [
            "project",
            "profile",
            "set",
            "--name",
            "nightly",
            "--workdir",
            "/repos/nightly-next",
        ],
    )
    remove_result = runner.invoke(
        cli,
        ["project", "profile", "remove", "--name", "nightly"],
    )

    assert get_result.exit_code != 0
    assert "belongs to the explicit launch-profile lane" in get_result.output
    assert "internals native-agent launch-dossiers get --name nightly" in get_result.output

    assert set_result.exit_code != 0
    assert "belongs to the explicit launch-profile lane" in set_result.output
    assert "internals native-agent launch-dossiers set --name nightly" in set_result.output

    assert remove_result.exit_code != 0
    assert "belongs to the explicit launch-profile lane" in remove_result.output
    assert "internals native-agent launch-dossiers remove --name nightly" in remove_result.output

    payload = json.loads(
        runner.invoke(
            cli,
            ["project", "agents", "launch-profiles", "get", "--name", "nightly"],
        ).output
    )
    assert payload["defaults"]["workdir"] == "/repos/nightly"


@pytest.mark.skip(
    reason="Raw project launch-profile path retired; project profile list notes changed."
)
def test_project_launch_profiles_list_adds_note_when_only_easy_profiles_exist(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    runner, _repo_root, _auth_json_path = _bootstrap_codex_researcher_project(
        monkeypatch,
        tmp_path,
    )
    assert (
        runner.invoke(
            cli,
            [
                "project",
                "profile",
                "create",
                "--name",
                "alice",
                "--specialist",
                "researcher",
            ],
        ).exit_code
        == 0
    )

    result = runner.invoke(cli, ["project", "agents", "launch-profiles", "list"])

    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert payload["launch_profiles"] == []
    assert "note" in payload
    assert "project profile list" in payload["note"]


@pytest.mark.skip(
    reason="Raw project launch-profile path retired; project profile list notes changed."
)
def test_project_profile_list_adds_note_when_only_explicit_profiles_exist(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    runner, _repo_root, _auth_json_path = _bootstrap_codex_researcher_project(
        monkeypatch,
        tmp_path,
    )
    assert (
        runner.invoke(
            cli,
            [
                "project",
                "agents",
                "launch-profiles",
                "add",
                "--name",
                "nightly",
                "--recipe",
                "researcher-codex-default",
            ],
        ).exit_code
        == 0
    )

    result = runner.invoke(cli, ["project", "profile", "list"])

    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert payload["profiles"] == []
    assert "note" in payload
    assert "internals native-agent launch-dossiers list" in payload["note"]


def test_project_profile_set_without_updates_fails_without_mutation(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    runner, _repo_root, _auth_json_path = _bootstrap_codex_researcher_project(
        monkeypatch,
        tmp_path,
    )
    create_result = runner.invoke(
        cli,
        [
            "project",
            "profile",
            "create",
            "--name",
            "alice",
            "--specialist",
            "researcher",
            "--workdir",
            "/repos/alice",
            "--prompt-overlay-mode",
            "append",
            "--prompt-overlay-text",
            "Prefer Alice repository conventions.",
        ],
    )
    assert create_result.exit_code == 0, create_result.output
    before_result = runner.invoke(cli, ["project", "profile", "get", "--name", "alice"])
    assert before_result.exit_code == 0, before_result.output

    set_result = runner.invoke(cli, ["project", "profile", "set", "--name", "alice"])
    after_result = runner.invoke(cli, ["project", "profile", "get", "--name", "alice"])

    assert set_result.exit_code != 0
    assert "No launch-profile updates were requested" in set_result.output
    assert after_result.exit_code == 0, after_result.output
    assert json.loads(after_result.output) == json.loads(before_result.output)


@pytest.mark.skip(
    reason="Raw project launch-profile path retired; project profiles cover private skills."
)
def test_project_launch_profile_skill_overlays_do_not_register_private_skills(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    runner, repo_root, _auth_json_path = _bootstrap_codex_researcher_project(
        monkeypatch,
        tmp_path,
    )
    registered_skill_dir = _make_skill_dir(tmp_path, "notes")
    private_skill_dir = _make_skill_dir(repo_root / "private-skills", "notes")

    add_skill_result = runner.invoke(
        cli,
        [
            "project",
            "skills",
            "add",
            "--name",
            "notes",
            "--source",
            str(registered_skill_dir),
        ],
    )
    assert add_skill_result.exit_code == 0, add_skill_result.output

    add_profile_result = runner.invoke(
        cli,
        [
            "project",
            "agents",
            "launch-profiles",
            "add",
            "--name",
            "alice",
            "--recipe",
            "researcher-codex-default",
            "--add-registered-skill",
            "notes",
            "--add-private-skill",
            "private-skills/notes",
        ],
    )
    assert add_profile_result.exit_code == 0, add_profile_result.output
    add_payload = json.loads(add_profile_result.output)
    assert add_payload["defaults"]["skills"] == {
        "registered": ["notes"],
        "private": [
            {
                "name": "notes",
                "path": "private-skills/notes",
                "resolved_path": str(private_skill_dir),
                "mode": "copy",
            }
        ],
    }

    projection_payload = yaml.safe_load(
        (repo_root / ".houmao" / "agents" / "launch-profiles" / "alice.yaml").read_text(
            encoding="utf-8"
        )
    )
    assert projection_payload["defaults"]["skills"] == {
        "registered": ["notes"],
        "private": [{"name": "notes", "path": "private-skills/notes", "mode": "copy"}],
    }
    skills_payload = json.loads(runner.invoke(cli, ["project", "skills", "list"]).output)
    assert [skill["name"] for skill in skills_payload["skills"]] == ["notes"]

    blocked_remove = runner.invoke(cli, ["project", "skills", "remove", "--name", "notes"])
    assert blocked_remove.exit_code != 0
    assert "still referenced by launch profile(s): alice" in blocked_remove.output

    remove_registered_result = runner.invoke(
        cli,
        [
            "project",
            "agents",
            "launch-profiles",
            "set",
            "--name",
            "alice",
            "--remove-registered-skill",
            "notes",
        ],
    )
    assert remove_registered_result.exit_code == 0, remove_registered_result.output
    removed_skill_result = runner.invoke(cli, ["project", "skills", "remove", "--name", "notes"])
    assert removed_skill_result.exit_code == 0, removed_skill_result.output
    get_profile_result = runner.invoke(
        cli,
        ["project", "agents", "launch-profiles", "get", "--name", "alice"],
    )
    assert get_profile_result.exit_code == 0, get_profile_result.output
    get_payload = json.loads(get_profile_result.output)
    assert get_payload["defaults"]["skills"] == {
        "private": [
            {
                "name": "notes",
                "path": "private-skills/notes",
                "resolved_path": str(private_skill_dir),
                "mode": "copy",
            }
        ]
    }


def test_project_profile_private_skill_symlink_can_be_added_and_removed(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    runner, repo_root, _auth_json_path = _bootstrap_codex_researcher_project(
        monkeypatch,
        tmp_path,
    )
    private_skill_dir = _make_skill_dir(repo_root / "private-skills", "docs")

    create_result = runner.invoke(
        cli,
        [
            "project",
            "profile",
            "create",
            "--name",
            "alice",
            "--specialist",
            "researcher",
            "--add-private-skill-symlink",
            "private-skills/docs",
        ],
    )
    assert create_result.exit_code == 0, create_result.output
    create_payload = json.loads(create_result.output)
    assert create_payload["defaults"]["skills"] == {
        "private": [
            {
                "name": "docs",
                "path": "private-skills/docs",
                "resolved_path": str(private_skill_dir),
                "mode": "symlink",
            }
        ]
    }

    remove_result = runner.invoke(
        cli,
        [
            "project",
            "profile",
            "set",
            "--name",
            "alice",
            "--remove-private-skill",
            "private-skills/docs",
        ],
    )
    assert remove_result.exit_code == 0, remove_result.output
    assert "skills" not in json.loads(remove_result.output)["defaults"]


@pytest.mark.skip(
    reason="Raw project launch-profile path retired; project profiles cover removed flags."
)
def test_project_launch_profile_rejects_removed_persist_options(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    runner = CliRunner()
    repo_root = (tmp_path / "repo").resolve()
    repo_root.mkdir(parents=True, exist_ok=True)
    auth_json_path = (tmp_path / "auth.json").resolve()
    auth_json_path.write_text('{"logged_in": true}\n', encoding="utf-8")
    monkeypatch.chdir(repo_root)

    assert runner.invoke(cli, ["project", "init"]).exit_code == 0
    assert (
        runner.invoke(
            cli,
            [
                "project",
                "specialist",
                "create",
                "--name",
                "researcher",
                "--system-prompt",
                "You are a precise repo researcher.",
                "--tool",
                "codex",
                "--credential",
                "work",
                "--api-key",
                "sk-openai",
                "--codex-auth-json",
                str(auth_json_path),
            ],
        ).exit_code
        == 0
    )
    assert (
        runner.invoke(
            cli,
            [
                "project",
                "credentials",
                "codex",
                "add",
                "--name",
                "alice-creds",
                "--api-key",
                "sk-openai",
                "--auth-json",
                str(auth_json_path),
            ],
        ).exit_code
        == 0
    )
    assert (
        runner.invoke(
            cli,
            [
                "project",
                "agents",
                "launch-profiles",
                "add",
                "--name",
                "alice",
                "--recipe",
                "researcher-codex-default",
            ],
        ).exit_code
        == 0
    )

    disabled_result = runner.invoke(
        cli,
        [
            "project",
            "agents",
            "launch-profiles",
            "set",
            "--name",
            "alice",
            "--no-persist-dir",
        ],
    )

    assert disabled_result.exit_code == 2
    assert "No such option" in disabled_result.output
    assert "--no-persist-dir" in disabled_result.output

    cleared_result = runner.invoke(
        cli,
        [
            "project",
            "agents",
            "launch-profiles",
            "set",
            "--name",
            "alice",
            "--clear-persist-dir",
        ],
    )

    assert cleared_result.exit_code == 2
    assert "No such option" in cleared_result.output
    assert "--clear-persist-dir" in cleared_result.output


def test_project_agents_launch_uses_profile_defaults_and_overrides(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    runner = CliRunner()
    repo_root = (tmp_path / "repo").resolve()
    profile_workdir = (tmp_path / "profile-workdir").resolve()
    runtime_workdir = (tmp_path / "runtime-workdir").resolve()
    repo_root.mkdir(parents=True, exist_ok=True)
    profile_workdir.mkdir(parents=True, exist_ok=True)
    runtime_workdir.mkdir(parents=True, exist_ok=True)
    auth_json_path = (tmp_path / "auth.json").resolve()
    auth_json_path.write_text('{"logged_in": true}\n', encoding="utf-8")
    monkeypatch.chdir(repo_root)

    assert runner.invoke(cli, ["project", "init"]).exit_code == 0
    assert (
        runner.invoke(
            cli,
            [
                "project",
                "specialist",
                "create",
                "--name",
                "researcher",
                "--system-prompt",
                "You are a precise repo researcher.",
                "--tool",
                "codex",
                "--credential",
                "work",
                "--api-key",
                "sk-openai",
                "--codex-auth-json",
                str(auth_json_path),
            ],
        ).exit_code
        == 0
    )
    assert (
        runner.invoke(
            cli,
            [
                "project",
                "credentials",
                "codex",
                "add",
                "--name",
                "alice-creds",
                "--api-key",
                "sk-openai",
                "--auth-json",
                str(auth_json_path),
            ],
        ).exit_code
        == 0
    )
    assert (
        runner.invoke(
            cli,
            [
                "project",
                "profile",
                "create",
                "--name",
                "alice",
                "--specialist",
                "researcher",
                "--agent-name",
                "alice",
                "--workdir",
                str(profile_workdir),
                "--auth",
                "alice-creds",
                "--model",
                "gpt-5.4-mini",
                "--reasoning-level",
                "4",
                "--mail-transport",
                "filesystem",
                "--mail-principal-id",
                "alice",
                "--mail-address",
                "alice@agents.localhost",
                "--mail-root",
                "/shared-mail-root",
                "--mode",
                "headless",
                "--no-gateway",
                "--prompt-overlay-mode",
                "append",
                "--prompt-overlay-text",
                "Prefer Alice repository conventions.",
                "--gateway-mail-notifier-appendix-text",
                "Keep legal notices ahead of routine reports.",
            ],
        ).exit_code
        == 0
    )

    captured: dict[str, object] = {}
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.project_easy.launch_managed_agent_locally",
        lambda **kwargs: (
            captured.update(kwargs)
            or SimpleNamespace(
                agent_identity=kwargs["agent_name"],
                agent_id="agent-123",
                tmux_session_name="HOUMAO-alice",
                manifest_path=(tmp_path / "manifest.json").resolve(),
            )
        ),
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.project_easy.build_local_launch_completion", lambda **kwargs: None
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.project_easy.render_local_launch_completion", lambda **_: None
    )

    result = runner.invoke(
        cli,
        [
            "project",
            "agents",
            "launch",
            "--profile",
            "alice",
            "--auth",
            "breakglass",
            "--workdir",
            str(runtime_workdir),
            "--model",
            "gpt-5.4-nano",
            "--reasoning-level",
            "12",
            "--mode",
            "tui",
        ],
    )

    assert result.exit_code == 0, result.output
    assert captured["agents"] == str(
        repo_root / ".houmao" / "agents" / "presets" / "researcher-codex-default.yaml"
    )
    assert captured["agent_name"] == "alice"
    assert captured["auth"] == "breakglass"
    assert captured["working_directory"] == runtime_workdir
    assert captured["provider"] == "codex"
    assert captured["mode"] == "tui"
    stored = runner.invoke(cli, ["project", "profile", "get", "--name", "alice"])
    assert stored.exit_code == 0, stored.output
    assert json.loads(stored.output)["defaults"]["posture"]["mode"] == "headless"
    assert captured["gateway_auto_attach"] is True
    assert captured["launch_profile_model_config"].name == "gpt-5.4-mini"
    assert captured["launch_profile_model_config"].reasoning.level == 4
    assert captured["direct_model_config"].name == "gpt-5.4-nano"
    assert captured["direct_model_config"].reasoning.level == 12
    assert captured["prompt_overlay_mode"] == "append"
    assert captured["prompt_overlay_text"] == "Prefer Alice repository conventions."
    assert (
        captured["launch_profile_mail_notifier_appendix_text"]
        == "Keep legal notices ahead of routine reports."
    )
    assert captured["launch_profile_provenance"] == {
        "name": "alice",
        "lane": "easy_profile",
        "source_kind": "specialist",
        "source_name": "researcher",
        "recipe_name": "researcher-codex-default",
        "prompt_overlay": {
            "mode": "append",
            "present": True,
        },
        "gateway_mail_notifier_appendix": {
            "present": True,
        },
        "memo_seed": {
            "present": False,
        },
    }
    assert captured["declared_mailboxes"].offline.transport == "filesystem"
    assert captured["declared_mailboxes"].offline.filesystem_root == "/shared-mail-root"


@pytest.mark.parametrize("prompt_mode", ["unattended", "as_is"])
def test_project_agents_launch_kimi_specialist_preserves_tui_prompt_mode(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    prompt_mode: str,
) -> None:
    runner = CliRunner()
    overlay = SimpleNamespace(project_root=tmp_path.resolve())
    preset_path = (tmp_path / "writer-kimi-default.yaml").resolve()
    preset_path.write_text("role: writer\n", encoding="utf-8")
    source_agent_def_dir = (tmp_path / "agents").resolve()
    source_agent_def_dir.mkdir(parents=True, exist_ok=True)
    specialist = SimpleNamespace(
        name="writer",
        tool="kimi",
        provider="kimi",
        launch_payload={"prompt_mode": prompt_mode},
        resolved_preset_path=lambda project_overlay: preset_path,
    )
    captured: dict[str, object] = {}

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.project_easy._ensure_project_overlay",
        lambda **_: overlay,
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.project_easy._load_specialist_or_click",
        lambda **_kwargs: specialist,
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.project_easy.materialize_project_agent_catalog_projection",
        lambda project_overlay: source_agent_def_dir,
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.project_easy.launch_managed_agent_locally",
        lambda **kwargs: (
            captured.update(kwargs)
            or SimpleNamespace(
                agent_identity=kwargs["agent_name"],
                agent_id="agent-123",
                tmux_session_name="writer-1",
                manifest_path=(tmp_path / "manifest.json").resolve(),
            )
        ),
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.project_easy.build_local_launch_completion",
        lambda **_kwargs: None,
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.project_easy.render_local_launch_completion", lambda **_: None
    )

    result = runner.invoke(
        cli,
        [
            "project",
            "agents",
            "launch",
            "--specialist",
            "writer",
            "--name",
            "writer-1",
        ],
    )

    assert result.exit_code == 0, result.output
    assert captured["provider"] == "kimi"
    assert captured["mode"] == "tui"
    assert captured["operator_prompt_mode"] == prompt_mode


@pytest.mark.parametrize("prompt_mode", ["unattended", "as_is"])
def test_project_agents_launch_kimi_profile_preserves_tui_prompt_mode(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    prompt_mode: str,
) -> None:
    runner = CliRunner()
    overlay = SimpleNamespace(project_root=tmp_path.resolve())
    preset_path = (tmp_path / "writer-kimi-default.yaml").resolve()
    preset_path.write_text("role: writer\n", encoding="utf-8")
    source_agent_def_dir = (tmp_path / "agents").resolve()
    source_agent_def_dir.mkdir(parents=True, exist_ok=True)
    specialist = SimpleNamespace(
        name="writer",
        tool="kimi",
        provider="kimi",
        resolved_preset_path=lambda project_overlay: preset_path,
    )
    resolved_profile = SimpleNamespace(
        specialist=specialist,
        source_exists=True,
        recipe_name="writer",
        prompt_overlay_text=None,
        gateway_mail_notifier_appendix_text=None,
        memo_seed=None,
        entry=SimpleNamespace(
            name="writer-profile",
            profile_lane="easy_profile",
            source_kind="specialist",
            source_name="writer",
            mailbox_payload=None,
            operator_prompt_mode=prompt_mode,
            env_payload={},
            model_name=None,
            reasoning_level=None,
            managed_header_policy="inherit",
            prompt_overlay_mode=None,
            posture_payload={},
            tmux_server_selector=None,
            managed_agent_name="writer-1",
            auth_name=None,
            workdir=None,
            managed_header_section_policy={},
        ),
    )
    captured: dict[str, object] = {}

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.project_easy._ensure_project_overlay",
        lambda **_: overlay,
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.project_easy._load_launch_profile_or_click",
        lambda **_kwargs: resolved_profile,
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.project_easy.materialize_project_agent_catalog_projection",
        lambda project_overlay: source_agent_def_dir,
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.project_easy.launch_managed_agent_locally",
        lambda **kwargs: (
            captured.update(kwargs)
            or SimpleNamespace(
                agent_identity=kwargs["agent_name"],
                agent_id="agent-123",
                tmux_session_name="writer-1",
                manifest_path=(tmp_path / "manifest.json").resolve(),
            )
        ),
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.project_easy.build_local_launch_completion",
        lambda **_kwargs: None,
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.project_easy.render_local_launch_completion", lambda **_: None
    )

    result = runner.invoke(
        cli,
        [
            "project",
            "agents",
            "launch",
            "--profile",
            "writer-profile",
        ],
    )

    assert result.exit_code == 0, result.output
    assert captured["provider"] == "kimi"
    assert captured["mode"] == "tui"
    assert captured["operator_prompt_mode"] == prompt_mode


@pytest.mark.skip(
    reason="Raw project launch-profile path retired; project profiles cover managed headers."
)
def test_project_launch_profile_set_can_clear_managed_header_policy(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    runner = CliRunner()
    repo_root = (tmp_path / "repo").resolve()
    repo_root.mkdir(parents=True, exist_ok=True)
    auth_json_path = (tmp_path / "auth.json").resolve()
    auth_json_path.write_text('{"logged_in": true}\n', encoding="utf-8")
    monkeypatch.chdir(repo_root)

    assert runner.invoke(cli, ["project", "init"]).exit_code == 0
    assert (
        runner.invoke(
            cli,
            [
                "project",
                "specialist",
                "create",
                "--name",
                "researcher",
                "--system-prompt",
                "You are a precise repo researcher.",
                "--tool",
                "codex",
                "--credential",
                "work",
                "--api-key",
                "sk-openai",
                "--codex-auth-json",
                str(auth_json_path),
            ],
        ).exit_code
        == 0
    )

    add_result = runner.invoke(
        cli,
        [
            "project",
            "agents",
            "launch-profiles",
            "add",
            "--name",
            "alice",
            "--recipe",
            "researcher-codex-default",
            "--no-managed-header",
            "--managed-header-section",
            "automation-notice=disabled",
            "--managed-header-section",
            "task-reminder=enabled",
        ],
    )
    assert add_result.exit_code == 0, add_result.output
    add_payload = json.loads(add_result.output)
    assert add_payload["defaults"]["managed_header"] == "disabled"
    assert add_payload["defaults"]["managed_header_sections"] == {
        "automation-notice": "disabled",
        "task-reminder": "enabled",
    }

    clear_one_result = runner.invoke(
        cli,
        [
            "project",
            "agents",
            "launch-profiles",
            "set",
            "--name",
            "alice",
            "--clear-managed-header-section",
            "automation-notice",
        ],
    )
    assert clear_one_result.exit_code == 0, clear_one_result.output
    assert json.loads(clear_one_result.output)["defaults"]["managed_header_sections"] == {
        "task-reminder": "enabled"
    }

    conflict_result = runner.invoke(
        cli,
        [
            "project",
            "agents",
            "launch-profiles",
            "set",
            "--name",
            "alice",
            "--managed-header-section",
            "task-reminder=disabled",
            "--clear-managed-header-section",
            "task-reminder",
        ],
    )
    assert conflict_result.exit_code != 0
    assert "`--managed-header-section` cannot be combined" in conflict_result.output

    clear_sections_result = runner.invoke(
        cli,
        [
            "project",
            "agents",
            "launch-profiles",
            "set",
            "--name",
            "alice",
            "--clear-managed-header-sections",
        ],
    )
    assert clear_sections_result.exit_code == 0, clear_sections_result.output
    assert "managed_header_sections" not in json.loads(clear_sections_result.output)["defaults"]

    set_result = runner.invoke(
        cli,
        [
            "project",
            "agents",
            "launch-profiles",
            "set",
            "--name",
            "alice",
            "--clear-managed-header",
        ],
    )
    assert set_result.exit_code == 0, set_result.output
    assert json.loads(set_result.output)["defaults"]["managed_header"] == "inherit"


def test_project_profile_set_can_store_and_clear_managed_header_sections(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    runner = CliRunner()
    repo_root = (tmp_path / "repo").resolve()
    repo_root.mkdir(parents=True, exist_ok=True)
    auth_json_path = (tmp_path / "auth.json").resolve()
    auth_json_path.write_text('{"logged_in": true}\n', encoding="utf-8")
    monkeypatch.chdir(repo_root)

    assert runner.invoke(cli, ["project", "init"]).exit_code == 0
    assert (
        runner.invoke(
            cli,
            [
                "project",
                "specialist",
                "create",
                "--name",
                "researcher",
                "--system-prompt",
                "You are a precise repo researcher.",
                "--tool",
                "codex",
                "--credential",
                "work",
                "--api-key",
                "sk-openai",
                "--codex-auth-json",
                str(auth_json_path),
            ],
        ).exit_code
        == 0
    )

    create_result = runner.invoke(
        cli,
        [
            "project",
            "profile",
            "create",
            "--name",
            "alice",
            "--specialist",
            "researcher",
            "--managed-header-section",
            "automation-notice=disabled",
            "--managed-header-section",
            "mail-ack=enabled",
        ],
    )
    assert create_result.exit_code == 0, create_result.output
    assert json.loads(create_result.output)["defaults"]["managed_header_sections"] == {
        "automation-notice": "disabled",
        "mail-ack": "enabled",
    }

    clear_one_result = runner.invoke(
        cli,
        [
            "project",
            "profile",
            "set",
            "--name",
            "alice",
            "--clear-managed-header-section",
            "automation-notice",
        ],
    )
    assert clear_one_result.exit_code == 0, clear_one_result.output
    assert json.loads(clear_one_result.output)["defaults"]["managed_header_sections"] == {
        "mail-ack": "enabled"
    }

    clear_all_result = runner.invoke(
        cli,
        [
            "project",
            "profile",
            "set",
            "--name",
            "alice",
            "--clear-managed-header-sections",
        ],
    )
    assert clear_all_result.exit_code == 0, clear_all_result.output
    assert "managed_header_sections" not in json.loads(clear_all_result.output)["defaults"]


def test_project_agents_launch_forwards_managed_header_override(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    runner = CliRunner()
    repo_root = (tmp_path / "repo").resolve()
    repo_root.mkdir(parents=True, exist_ok=True)
    auth_json_path = (tmp_path / "auth.json").resolve()
    auth_json_path.write_text('{"logged_in": true}\n', encoding="utf-8")
    monkeypatch.chdir(repo_root)

    assert runner.invoke(cli, ["project", "init"]).exit_code == 0
    assert (
        runner.invoke(
            cli,
            [
                "project",
                "specialist",
                "create",
                "--name",
                "researcher",
                "--system-prompt",
                "You are a precise repo researcher.",
                "--tool",
                "codex",
                "--credential",
                "work",
                "--api-key",
                "sk-openai",
                "--codex-auth-json",
                str(auth_json_path),
            ],
        ).exit_code
        == 0
    )
    assert (
        runner.invoke(
            cli,
            [
                "project",
                "profile",
                "create",
                "--name",
                "alice",
                "--specialist",
                "researcher",
                "--managed-header",
                "--managed-header-section",
                "mail-ack=enabled",
            ],
        ).exit_code
        == 0
    )

    captured: dict[str, object] = {}
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.project_easy.launch_managed_agent_locally",
        lambda **kwargs: (
            captured.update(kwargs)
            or SimpleNamespace(
                agent_identity="alice",
                agent_id="agent-123",
                tmux_session_name="HOUMAO-alice",
                manifest_path=(tmp_path / "manifest.json").resolve(),
            )
        ),
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.project_easy.build_local_launch_completion", lambda **kwargs: None
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.project_easy.render_local_launch_completion", lambda **_: None
    )

    result = runner.invoke(
        cli,
        [
            "project",
            "agents",
            "launch",
            "--profile",
            "alice",
            "--name",
            "alice",
            "--no-managed-header",
        ],
    )

    assert result.exit_code == 0, result.output
    assert captured["managed_header_override"] is False
    assert captured["launch_profile_managed_header_policy"] == "enabled"
    assert captured["launch_profile_managed_header_section_policy"] == {"mail-ack": "enabled"}


def test_project_agents_launch_derives_provider_and_mailbox_flags(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    runner = CliRunner()
    repo_root = (tmp_path / "repo").resolve()
    repo_root.mkdir(parents=True, exist_ok=True)
    auth_json_path = tmp_path / "auth.json"
    auth_json_path.write_text('{"logged_in": true}\n', encoding="utf-8")
    skill_dir = _make_skill_dir(tmp_path, "notes")
    monkeypatch.chdir(repo_root)

    assert runner.invoke(cli, ["project", "init"]).exit_code == 0
    assert (
        runner.invoke(
            cli,
            [
                "project",
                "specialist",
                "create",
                "--name",
                "researcher",
                "--system-prompt",
                "You are a precise repo researcher.",
                "--tool",
                "codex",
                "--credential",
                "work",
                "--api-key",
                "sk-openai",
                "--codex-auth-json",
                str(auth_json_path),
                "--with-skill",
                str(skill_dir),
            ],
        ).exit_code
        == 0
    )

    captured: dict[str, object] = {}
    emitted: dict[str, object] = {}

    def _fake_launch(**kwargs: object) -> SimpleNamespace:
        captured.update(kwargs)
        manifest_path = (tmp_path / "manifest.json").resolve()
        manifest_path.write_text("{}\n", encoding="utf-8")
        return SimpleNamespace(
            agent_identity=kwargs["agent_name"],
            agent_id="agent-123",
            tmux_session_name="HOUMAO-repo-research-1",
            manifest_path=manifest_path,
        )

    def _fake_emit(**kwargs: object) -> None:
        emitted.update(kwargs)

    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.project_easy.launch_managed_agent_locally",
        _fake_launch,
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.project_easy.build_local_launch_completion", _fake_emit
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.project_easy.render_local_launch_completion", lambda **_: None
    )

    mail_root = (tmp_path / "mail-root").resolve()
    private_mailbox_dir = (tmp_path / "private-mailbox").resolve()
    result = runner.invoke(
        cli,
        [
            "project",
            "agents",
            "launch",
            "--specialist",
            "researcher",
            "--name",
            "repo-research-1",
            "--mode",
            "headless",
            "--mail-transport",
            "filesystem",
            "--mail-root",
            str(mail_root),
            "--mail-account-dir",
            str(private_mailbox_dir),
        ],
    )

    assert result.exit_code == 0, result.output
    assert captured["agents"] == str(
        repo_root / ".houmao" / "agents" / "presets" / "researcher-codex-default.yaml"
    )
    assert captured["agent_name"] == "repo-research-1"
    assert captured["provider"] == "codex"
    assert captured["mode"] == "headless"
    assert captured["gateway_auto_attach"] is True
    assert captured["gateway_host"] == "127.0.0.1"
    assert captured["gateway_port"] == 0
    assert captured["gateway_execution_mode"] == "tmux_auxiliary_window"
    assert captured["mailbox_transport"] == "filesystem"
    assert captured["mailbox_root"] == mail_root
    assert captured["mailbox_account_dir"] == private_mailbox_dir
    assert emitted["agent_name"] == "repo-research-1"


@pytest.mark.parametrize("overlay_source", ["relative-project-dir", "overlay-env"])
def test_project_agents_launch_keeps_selected_overlay_when_workdir_points_elsewhere(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    overlay_source: str,
) -> None:
    runner = CliRunner()
    repo_root = (tmp_path / "repo").resolve()
    runtime_workdir = (tmp_path / "runtime-workdir").resolve()
    repo_root.mkdir(parents=True, exist_ok=True)
    runtime_workdir.mkdir(parents=True, exist_ok=True)
    auth_json_path = tmp_path / "auth.json"
    auth_json_path.write_text('{"logged_in": true}\n', encoding="utf-8")
    monkeypatch.chdir(repo_root)
    overlay_root = repo_root / ".houmao"
    if overlay_source == "overlay-env":
        overlay_root = repo_root / "custom-overlay"
        monkeypatch.setenv("HOUMAO_PROJECT_OVERLAY_DIR", str(overlay_root))
    else:
        monkeypatch.delenv("HOUMAO_PROJECT_OVERLAY_DIR", raising=False)

    assert runner.invoke(cli, ["project", "init"]).exit_code == 0
    assert (
        runner.invoke(
            cli,
            [
                "project",
                "specialist",
                "create",
                "--name",
                "researcher",
                "--tool",
                "codex",
                "--api-key",
                "sk-openai",
                "--codex-auth-json",
                str(auth_json_path),
            ],
        ).exit_code
        == 0
    )

    captured: dict[str, object] = {}

    def _fake_launch(**kwargs: object) -> SimpleNamespace:
        captured.update(kwargs)
        manifest_path = (tmp_path / "manifest.json").resolve()
        manifest_path.write_text("{}\n", encoding="utf-8")
        return SimpleNamespace(
            agent_identity=kwargs["agent_name"],
            agent_id="agent-123",
            tmux_session_name="HOUMAO-repo-research-1",
            manifest_path=manifest_path,
        )

    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.project_easy.launch_managed_agent_locally",
        _fake_launch,
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.project_easy.build_local_launch_completion", lambda **kwargs: None
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.project_easy.render_local_launch_completion", lambda **_: None
    )
    project_selector: list[str] = []
    if overlay_source == "relative-project-dir":
        project_selector = ["--project-dir", "repo"]
        monkeypatch.setenv("HOUMAO_PROJECT_OVERLAY_DIR", str(runtime_workdir / ".houmao"))
    monkeypatch.chdir(tmp_path)

    result = runner.invoke(
        cli,
        [
            "project",
            *project_selector,
            "agents",
            "launch",
            "--specialist",
            "researcher",
            "--name",
            "repo-research-1",
            "--mode",
            "headless",
            "--workdir",
            str(runtime_workdir),
        ],
    )

    assert result.exit_code == 0, result.output
    assert captured["working_directory"] == runtime_workdir
    assert captured["source_working_directory"] == repo_root
    assert captured["source_project_dir"] == (
        repo_root if overlay_source == "relative-project-dir" else None
    )
    assert captured["source_agent_def_dir"] == overlay_root / "agents"
    assert captured["agents"] == str(overlay_root / "agents/presets/researcher-codex-default.yaml")


def test_project_agents_launch_help_exposes_workdir() -> None:
    result = CliRunner().invoke(cli, ["project", "agents", "launch", "--help"])

    assert result.exit_code == 0, result.output
    assert "--workdir DIRECTORY" in result.output
    assert "--no-gateway" in result.output
    assert "--gateway-port INTEGER RANGE" in result.output
    assert "--gateway-background" in result.output
    assert "--gateway-tui-watch-poll-interval-seconds FLOAT RANGE" in result.output
    assert "--gateway-tui-stale-active-recovery-seconds FLOAT RANGE" in result.output
    assert "--gateway-tui-final-stable-active-recovery-seconds FLOAT RANGE" in result.output


def test_project_agents_launch_no_gateway_opt_out(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    runner = CliRunner()
    repo_root = (tmp_path / "repo").resolve()
    repo_root.mkdir(parents=True, exist_ok=True)
    auth_json_path = tmp_path / "auth.json"
    auth_json_path.write_text('{"logged_in": true}\n', encoding="utf-8")
    monkeypatch.chdir(repo_root)

    assert runner.invoke(cli, ["project", "init"]).exit_code == 0
    assert (
        runner.invoke(
            cli,
            [
                "project",
                "specialist",
                "create",
                "--name",
                "researcher",
                "--tool",
                "codex",
                "--api-key",
                "sk-openai",
                "--codex-auth-json",
                str(auth_json_path),
            ],
        ).exit_code
        == 0
    )

    captured: dict[str, object] = {}

    def _fake_launch(**kwargs: object) -> SimpleNamespace:
        captured.update(kwargs)
        manifest_path = (tmp_path / "manifest.json").resolve()
        manifest_path.write_text("{}\n", encoding="utf-8")
        return SimpleNamespace(
            agent_identity=kwargs["agent_name"],
            agent_id="agent-123",
            tmux_session_name="HOUMAO-repo-research-1",
            manifest_path=manifest_path,
        )

    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.project_easy.launch_managed_agent_locally",
        _fake_launch,
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.project_easy.build_local_launch_completion", lambda **kwargs: None
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.project_easy.render_local_launch_completion", lambda **_: None
    )

    result = runner.invoke(
        cli,
        [
            "project",
            "agents",
            "launch",
            "--specialist",
            "researcher",
            "--name",
            "repo-research-1",
            "--mode",
            "headless",
            "--no-gateway",
        ],
    )

    assert result.exit_code == 0, result.output
    assert captured["gateway_auto_attach"] is False
    assert captured["gateway_host"] is None
    assert captured["gateway_port"] is None
    assert captured["gateway_execution_mode"] is None


def test_project_agents_launch_gateway_port_override(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    runner = CliRunner()
    repo_root = (tmp_path / "repo").resolve()
    repo_root.mkdir(parents=True, exist_ok=True)
    auth_json_path = tmp_path / "auth.json"
    auth_json_path.write_text('{"logged_in": true}\n', encoding="utf-8")
    monkeypatch.chdir(repo_root)

    assert runner.invoke(cli, ["project", "init"]).exit_code == 0
    assert (
        runner.invoke(
            cli,
            [
                "project",
                "specialist",
                "create",
                "--name",
                "researcher",
                "--tool",
                "codex",
                "--api-key",
                "sk-openai",
                "--codex-auth-json",
                str(auth_json_path),
            ],
        ).exit_code
        == 0
    )

    captured: dict[str, object] = {}

    def _fake_launch(**kwargs: object) -> SimpleNamespace:
        captured.update(kwargs)
        manifest_path = (tmp_path / "manifest.json").resolve()
        manifest_path.write_text("{}\n", encoding="utf-8")
        return SimpleNamespace(
            agent_identity=kwargs["agent_name"],
            agent_id="agent-123",
            tmux_session_name="HOUMAO-repo-research-1",
            manifest_path=manifest_path,
        )

    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.project_easy.launch_managed_agent_locally",
        _fake_launch,
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.project_easy.build_local_launch_completion", lambda **kwargs: None
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.project_easy.render_local_launch_completion", lambda **_: None
    )

    result = runner.invoke(
        cli,
        [
            "project",
            "agents",
            "launch",
            "--specialist",
            "researcher",
            "--name",
            "repo-research-1",
            "--mode",
            "headless",
            "--gateway-port",
            "43123",
        ],
    )

    assert result.exit_code == 0, result.output
    assert captured["gateway_auto_attach"] is True
    assert captured["gateway_host"] == "127.0.0.1"
    assert captured["gateway_port"] == 43123
    assert captured["gateway_execution_mode"] == "tmux_auxiliary_window"


def test_project_agents_launch_gateway_background_override(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    runner = CliRunner()
    repo_root = (tmp_path / "repo").resolve()
    repo_root.mkdir(parents=True, exist_ok=True)
    auth_json_path = tmp_path / "auth.json"
    auth_json_path.write_text('{"logged_in": true}\n', encoding="utf-8")
    monkeypatch.chdir(repo_root)

    assert runner.invoke(cli, ["project", "init"]).exit_code == 0
    assert (
        runner.invoke(
            cli,
            [
                "project",
                "specialist",
                "create",
                "--name",
                "researcher",
                "--tool",
                "codex",
                "--api-key",
                "sk-openai",
                "--codex-auth-json",
                str(auth_json_path),
            ],
        ).exit_code
        == 0
    )

    captured: dict[str, object] = {}

    def _fake_launch(**kwargs: object) -> SimpleNamespace:
        captured.update(kwargs)
        manifest_path = (tmp_path / "manifest.json").resolve()
        manifest_path.write_text("{}\n", encoding="utf-8")
        return SimpleNamespace(
            agent_identity=kwargs["agent_name"],
            agent_id="agent-123",
            tmux_session_name="HOUMAO-repo-research-1",
            manifest_path=manifest_path,
        )

    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.project_easy.launch_managed_agent_locally",
        _fake_launch,
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.project_easy.build_local_launch_completion", lambda **kwargs: None
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.project_easy.render_local_launch_completion", lambda **_: None
    )

    result = runner.invoke(
        cli,
        [
            "project",
            "agents",
            "launch",
            "--specialist",
            "researcher",
            "--name",
            "repo-research-1",
            "--mode",
            "headless",
            "--gateway-background",
        ],
    )

    assert result.exit_code == 0, result.output
    assert captured["gateway_auto_attach"] is True
    assert captured["gateway_host"] == "127.0.0.1"
    assert captured["gateway_port"] == 0
    assert captured["gateway_execution_mode"] == "detached_process"


def test_project_agents_launch_gateway_background_override_forces_attach_when_easy_profile_defaults_disable_gateway(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    runner = CliRunner()
    repo_root = (tmp_path / "repo").resolve()
    repo_root.mkdir(parents=True, exist_ok=True)
    auth_json_path = tmp_path / "auth.json"
    auth_json_path.write_text('{"logged_in": true}\n', encoding="utf-8")
    monkeypatch.chdir(repo_root)

    assert runner.invoke(cli, ["project", "init"]).exit_code == 0
    assert (
        runner.invoke(
            cli,
            [
                "project",
                "specialist",
                "create",
                "--name",
                "researcher",
                "--tool",
                "codex",
                "--api-key",
                "sk-openai",
                "--codex-auth-json",
                str(auth_json_path),
            ],
        ).exit_code
        == 0
    )
    assert (
        runner.invoke(
            cli,
            [
                "project",
                "profile",
                "create",
                "--name",
                "alice",
                "--specialist",
                "researcher",
                "--no-gateway",
            ],
        ).exit_code
        == 0
    )

    captured: dict[str, object] = {}

    def _fake_launch(**kwargs: object) -> SimpleNamespace:
        captured.update(kwargs)
        manifest_path = (tmp_path / "manifest.json").resolve()
        manifest_path.write_text("{}\n", encoding="utf-8")
        return SimpleNamespace(
            agent_identity=kwargs["agent_name"],
            agent_id="agent-123",
            tmux_session_name="HOUMAO-repo-research-1",
            manifest_path=manifest_path,
        )

    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.project_easy.launch_managed_agent_locally",
        _fake_launch,
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.project_easy.build_local_launch_completion", lambda **kwargs: None
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.project_easy.render_local_launch_completion", lambda **_: None
    )

    result = runner.invoke(
        cli,
        [
            "project",
            "agents",
            "launch",
            "--profile",
            "alice",
            "--name",
            "repo-research-1",
            "--mode",
            "headless",
            "--gateway-background",
        ],
    )

    assert result.exit_code == 0, result.output
    assert captured["gateway_auto_attach"] is True
    assert captured["gateway_host"] == "127.0.0.1"
    assert captured["gateway_port"] == 0
    assert captured["gateway_execution_mode"] == "detached_process"


def test_project_agents_launch_gateway_tui_timing_overrides(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    runner = CliRunner()
    repo_root = (tmp_path / "repo").resolve()
    repo_root.mkdir(parents=True, exist_ok=True)
    auth_json_path = tmp_path / "auth.json"
    auth_json_path.write_text('{"logged_in": true}\n', encoding="utf-8")
    monkeypatch.chdir(repo_root)

    assert runner.invoke(cli, ["project", "init"]).exit_code == 0
    assert (
        runner.invoke(
            cli,
            [
                "project",
                "specialist",
                "create",
                "--name",
                "researcher",
                "--tool",
                "codex",
                "--api-key",
                "sk-openai",
                "--codex-auth-json",
                str(auth_json_path),
            ],
        ).exit_code
        == 0
    )

    captured: dict[str, object] = {}

    def _fake_launch(**kwargs: object) -> SimpleNamespace:
        captured.update(kwargs)
        manifest_path = (tmp_path / "manifest.json").resolve()
        manifest_path.write_text("{}\n", encoding="utf-8")
        return SimpleNamespace(
            agent_identity=kwargs["agent_name"],
            agent_id="agent-123",
            tmux_session_name="HOUMAO-repo-research-1",
            manifest_path=manifest_path,
        )

    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.project_easy.launch_managed_agent_locally",
        _fake_launch,
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.project_easy.build_local_launch_completion", lambda **kwargs: None
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.project_easy.render_local_launch_completion", lambda **_: None
    )

    result = runner.invoke(
        cli,
        [
            "project",
            "agents",
            "launch",
            "--specialist",
            "researcher",
            "--name",
            "repo-research-1",
            "--mode",
            "tui",
            "--gateway-tui-watch-poll-interval-seconds",
            "0.25",
            "--gateway-tui-stale-active-recovery-seconds",
            "6",
            "--gateway-tui-final-stable-active-recovery-seconds",
            "18",
        ],
    )

    assert result.exit_code == 0, result.output
    timings = captured["gateway_tui_tracking_timing_overrides"]
    assert captured["gateway_auto_attach"] is True
    assert captured["gateway_host"] == "127.0.0.1"
    assert captured["gateway_port"] == 0
    assert captured["gateway_execution_mode"] == "tmux_auxiliary_window"
    assert isinstance(timings, GatewayTuiTrackingTimingOverridesV1)
    assert timings.watch_poll_interval_seconds == 0.25
    assert timings.stale_active_recovery_seconds == 6.0
    assert timings.final_stable_active_recovery_seconds == 18.0
    assert timings.completion_stability_seconds is None


def test_project_agents_launch_rejects_no_gateway_with_tui_timing_override(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    runner = CliRunner()
    repo_root = (tmp_path / "repo").resolve()
    repo_root.mkdir(parents=True, exist_ok=True)
    auth_json_path = tmp_path / "auth.json"
    auth_json_path.write_text('{"logged_in": true}\n', encoding="utf-8")
    monkeypatch.chdir(repo_root)

    assert runner.invoke(cli, ["project", "init"]).exit_code == 0
    assert (
        runner.invoke(
            cli,
            [
                "project",
                "specialist",
                "create",
                "--name",
                "researcher",
                "--tool",
                "codex",
                "--api-key",
                "sk-openai",
                "--codex-auth-json",
                str(auth_json_path),
            ],
        ).exit_code
        == 0
    )

    launch_calls: list[dict[str, object]] = []
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.project_easy.launch_managed_agent_locally",
        lambda **kwargs: launch_calls.append(kwargs),
    )

    result = runner.invoke(
        cli,
        [
            "project",
            "agents",
            "launch",
            "--specialist",
            "researcher",
            "--name",
            "repo-research-1",
            "--mode",
            "headless",
            "--no-gateway",
            "--gateway-tui-stale-active-recovery-seconds",
            "6",
            "--gateway-tui-final-stable-active-recovery-seconds",
            "18",
        ],
    )

    assert result.exit_code != 0
    assert "cannot be combined with gateway TUI timing overrides" in result.output
    assert launch_calls == []


def test_project_agents_launch_resolves_one_off_env_set(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    runner = CliRunner()
    repo_root = (tmp_path / "repo").resolve()
    repo_root.mkdir(parents=True, exist_ok=True)
    auth_json_path = tmp_path / "auth.json"
    auth_json_path.write_text('{"logged_in": true}\n', encoding="utf-8")
    monkeypatch.chdir(repo_root)
    monkeypatch.setenv("OPENAI_BASE_URL", "https://example.invalid/v1")

    assert runner.invoke(cli, ["project", "init"]).exit_code == 0
    assert (
        runner.invoke(
            cli,
            [
                "project",
                "specialist",
                "create",
                "--name",
                "researcher",
                "--tool",
                "codex",
                "--api-key",
                "sk-openai",
                "--codex-auth-json",
                str(auth_json_path),
            ],
        ).exit_code
        == 0
    )

    captured: dict[str, object] = {}

    def _fake_launch(**kwargs: object) -> SimpleNamespace:
        captured.update(kwargs)
        manifest_path = (tmp_path / "manifest.json").resolve()
        manifest_path.write_text("{}\n", encoding="utf-8")
        return SimpleNamespace(
            agent_identity=kwargs["agent_name"],
            agent_id="agent-123",
            tmux_session_name="HOUMAO-repo-research-1",
            manifest_path=manifest_path,
        )

    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.project_easy.launch_managed_agent_locally",
        _fake_launch,
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.project_easy.build_local_launch_completion", lambda **kwargs: None
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.project_easy.render_local_launch_completion", lambda **_: None
    )

    result = runner.invoke(
        cli,
        [
            "project",
            "agents",
            "launch",
            "--specialist",
            "researcher",
            "--name",
            "repo-research-1",
            "--mode",
            "headless",
            "--env-set",
            "FEATURE_FLAG_X=1",
            "--env-set",
            "OPENAI_BASE_URL",
        ],
    )

    assert result.exit_code == 0, result.output
    assert captured["launch_env_overrides"] == {
        "FEATURE_FLAG_X": "1",
        "OPENAI_BASE_URL": "https://example.invalid/v1",
    }


def test_project_agents_launch_rejects_conflicting_gateway_flags(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    runner = CliRunner()
    repo_root = (tmp_path / "repo").resolve()
    repo_root.mkdir(parents=True, exist_ok=True)
    auth_json_path = tmp_path / "auth.json"
    auth_json_path.write_text('{"logged_in": true}\n', encoding="utf-8")
    monkeypatch.chdir(repo_root)

    assert runner.invoke(cli, ["project", "init"]).exit_code == 0
    assert (
        runner.invoke(
            cli,
            [
                "project",
                "specialist",
                "create",
                "--name",
                "researcher",
                "--tool",
                "codex",
                "--api-key",
                "sk-openai",
                "--codex-auth-json",
                str(auth_json_path),
            ],
        ).exit_code
        == 0
    )

    launch_called = False

    def _unexpected_launch(**kwargs: object) -> SimpleNamespace:
        nonlocal launch_called
        launch_called = True
        return SimpleNamespace()

    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.project_easy.launch_managed_agent_locally",
        _unexpected_launch,
    )

    result = runner.invoke(
        cli,
        [
            "project",
            "agents",
            "launch",
            "--specialist",
            "researcher",
            "--name",
            "repo-research-1",
            "--mode",
            "headless",
            "--no-gateway",
            "--gateway-port",
            "43123",
        ],
    )

    assert result.exit_code != 0
    assert "`--no-gateway` and `--gateway-port` cannot be combined" in result.output
    assert launch_called is False


def test_project_agents_launch_rejects_no_gateway_with_gateway_background(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    runner = CliRunner()
    repo_root = (tmp_path / "repo").resolve()
    repo_root.mkdir(parents=True, exist_ok=True)
    auth_json_path = (tmp_path / "auth.json").resolve()
    auth_json_path.write_text('{"logged_in": true}\n', encoding="utf-8")
    monkeypatch.chdir(repo_root)

    assert runner.invoke(cli, ["project", "init"]).exit_code == 0
    assert (
        runner.invoke(
            cli,
            [
                "project",
                "specialist",
                "create",
                "--name",
                "researcher",
                "--tool",
                "codex",
                "--api-key",
                "sk-openai",
                "--codex-auth-json",
                str(auth_json_path),
            ],
        ).exit_code
        == 0
    )

    launch_called = False

    def _unexpected_launch(**kwargs: object) -> SimpleNamespace:
        del kwargs
        nonlocal launch_called
        launch_called = True
        return SimpleNamespace()

    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.project_easy.launch_managed_agent_locally",
        _unexpected_launch,
    )

    result = runner.invoke(
        cli,
        [
            "project",
            "agents",
            "launch",
            "--specialist",
            "researcher",
            "--name",
            "repo-research-1",
            "--mode",
            "headless",
            "--no-gateway",
            "--gateway-background",
        ],
    )

    assert result.exit_code != 0
    assert "`--no-gateway` and `--gateway-background` cannot be combined" in result.output
    assert launch_called is False


def _stub_launch_result_manifest(
    monkeypatch,
    path,
    *,
    mode="headless",
    backend="claude_headless",
    tool="claude",
    surface=None,
    allow_start=True,
    gateway_mode="managed",
):
    """Model a verified manifest for the launch renderer and handoff unit tests."""

    manifest = SimpleNamespace(
        agent_id="agent-123",
        tool=tool,
        gateway_mode=gateway_mode,
        mode=mode,
        backend=backend,
        native_surface=surface,
        tmux=SimpleNamespace(socket_path="/owner/isolated.sock", server_allow_start=allow_start),
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.agents.core.load_session_manifest",
        lambda _: SimpleNamespace(path=path, payload={}),
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.agents.core.parse_session_manifest_payload",
        lambda *_args, **_kwargs: manifest,
    )


def test_emit_local_launch_completion_reports_gateway_endpoint(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    manifest_path = (tmp_path / "manifest.json").resolve()
    _stub_launch_result_manifest(monkeypatch, manifest_path)
    emitted: list[dict[str, object]] = []

    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.agents.core.emit",
        lambda payload, **kwargs: emitted.append(dict(payload)),
    )

    memory = SimpleNamespace(
        memory_root=(tmp_path / "memory" / "agents" / "agent-123").resolve(),
        memo_file=(tmp_path / "memory" / "agents" / "agent-123" / "houmao-memo.md").resolve(),
        pages_dir=(tmp_path / "memory" / "agents" / "agent-123" / "pages").resolve(),
    )
    launch_result = SimpleNamespace(
        controller=SimpleNamespace(
            agent_identity="repo-research-1",
            agent_id="agent-123",
            tmux_session_name="HOUMAO-repo-research-1",
            manifest_path=manifest_path,
            gateway_host="127.0.0.1",
            gateway_port=43123,
            gateway_auto_attach_error=None,
            gateway_status=lambda: GatewayStatusV1(
                attach_identity="agent-123",
                backend="local_interactive",
                tmux_session_name="HOUMAO-repo-research-1",
                gateway_health="healthy",
                managed_agent_connectivity="connected",
                managed_agent_recovery="idle",
                request_admission="open",
                terminal_surface_eligibility="ready",
                active_execution="idle",
                execution_mode="tmux_auxiliary_window",
                queue_depth=0,
                gateway_host="127.0.0.1",
                gateway_port=43123,
                gateway_tmux_window_id="@2",
                gateway_tmux_window_index="2",
                managed_agent_instance_epoch=1,
            ),
        ),
        memory=memory,
        runtime_root=(tmp_path / "runtime").resolve(),
        runtime_root_detail="runtime-root-detail",
        mailbox_root=(tmp_path / "mailbox").resolve(),
        mailbox_root_detail="mailbox-root-detail",
        overlay_root=(tmp_path / "overlay").resolve(),
        overlay_root_detail="overlay-root-detail",
        project_overlay_bootstrapped=False,
        overlay_bootstrap_detail="overlay-bootstrap-detail",
        memo_seed_application=None,
    )

    emit_local_launch_completion(
        launch_result=launch_result,
        agent_name="repo-research-1",
        session_name="HOUMAO-repo-research-1",
    )

    assert emitted == [
        {
            "status": "Managed agent launch complete",
            "gateway_mode": "managed",
            "agent_name": "repo-research-1",
            "agent_id": "agent-123",
            "tool": "claude",
            "mode": "headless",
            "backend": "claude_headless",
            "native_surface": None,
            "control_command": "houmao-mgr agents single --agent-id agent-123",
            "tmux_session_name": "HOUMAO-repo-research-1",
            "manifest_path": str(manifest_path),
            "runtime_root": str((tmp_path / "runtime").resolve()),
            "runtime_root_detail": "runtime-root-detail",
            "memory_root": str(memory.memory_root),
            "memo_file": str(memory.memo_file),
            "pages_dir": str(memory.pages_dir),
            "mailbox_root": str((tmp_path / "mailbox").resolve()),
            "mailbox_root_detail": "mailbox-root-detail",
            "overlay_root": str((tmp_path / "overlay").resolve()),
            "overlay_root_detail": "overlay-root-detail",
            "project_overlay_bootstrapped": False,
            "overlay_bootstrap_detail": "overlay-bootstrap-detail",
            "gateway_host": "127.0.0.1",
            "gateway_port": 43123,
            "gateway_execution_mode": "tmux_auxiliary_window",
            "gateway_tmux_window_index": "2",
        }
    ]


@pytest.mark.parametrize(
    ("mode", "backend", "tool", "surface", "interactive", "allow_start", "handoff"),
    [
        (
            "headless",
            "claude_headless",
            "claude",
            None,
            False,
            True,
            {
                "control_command": "houmao-mgr agents single --agent-id agent-123",
            },
        ),
        (
            "service",
            "dsh_acp",
            "dsh",
            None,
            True,
            True,
            {
                "control_command": "houmao-mgr agents single --agent-id agent-123",
            },
        ),
        (
            "tui",
            "local_interactive",
            "kimi",
            TerminalNativeSurfaceV1(tmux_session_name="HOUMAO-repo-research-1", pane_id="%4"),
            False,
            True,
            {
                "terminal_handoff": "skipped_non_interactive",
                "attach_command": "tmux -S /owner/isolated.sock attach-session -t HOUMAO-repo-research-1",
            },
        ),
        (
            "tui",
            "local_interactive",
            "kimi",
            TerminalNativeSurfaceV1(tmux_session_name="HOUMAO-repo-research-1", pane_id="%4"),
            True,
            False,
            {
                "terminal_handoff": "attach",
                "attach_command": "tmux -S /owner/isolated.sock -N attach-session -t HOUMAO-repo-research-1",
            },
        ),
        (
            "web",
            "dsh_web",
            "dsh",
            WebNativeSurfaceV1(origin="http://127.0.0.1:38899", native_session_id="native-session"),
            True,
            True,
            {
                "browser_origin": "http://127.0.0.1:38899",
                "native_session_id": "native-session",
            },
        ),
    ],
)
def test_emit_local_launch_completion_reports_memo_seed_status_and_native_handoff(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    mode: str,
    backend: str,
    tool: str,
    surface: TerminalNativeSurfaceV1 | WebNativeSurfaceV1 | None,
    interactive: bool,
    allow_start: bool,
    handoff: dict[str, str],
) -> None:
    manifest_path = (tmp_path / "manifest.json").resolve()
    _stub_launch_result_manifest(
        monkeypatch,
        manifest_path,
        mode=mode,
        backend=backend,
        tool=tool,
        surface=surface,
        allow_start=allow_start,
    )
    emitted: list[dict[str, object]] = []
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.agents.core._caller_has_interactive_terminal", lambda: interactive
    )

    attach_observations: list[tuple[str, str | None, bool | None]] = []

    def observe_attach(*, session_name: str) -> None:
        """Record the attach scope without opening a real terminal."""

        from houmao.execution.tmux import current_tmux_allow_start, current_tmux_socket_path

        attach_observations.append(
            (session_name, current_tmux_socket_path(), current_tmux_allow_start())
        )

    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.agents.core.attach_tmux_session_shared", observe_attach
    )

    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.agents.core.emit",
        lambda payload, **kwargs: emitted.append(dict(payload)),
    )

    memory = SimpleNamespace(
        memory_root=(tmp_path / "memory" / "agents" / "agent-123").resolve(),
        memo_file=(tmp_path / "memory" / "agents" / "agent-123" / "houmao-memo.md").resolve(),
        pages_dir=(tmp_path / "memory" / "agents" / "agent-123" / "pages").resolve(),
    )
    launch_result = SimpleNamespace(
        controller=SimpleNamespace(
            agent_identity="repo-research-1",
            agent_id="agent-123",
            tmux_session_name="HOUMAO-repo-research-1",
            manifest_path=manifest_path,
            gateway_host=None,
            gateway_port=None,
            gateway_auto_attach_error=None,
        ),
        memory=memory,
        runtime_root=(tmp_path / "runtime").resolve(),
        runtime_root_detail="runtime-root-detail",
        mailbox_root=(tmp_path / "mailbox").resolve(),
        mailbox_root_detail="mailbox-root-detail",
        overlay_root=(tmp_path / "overlay").resolve(),
        overlay_root_detail="overlay-root-detail",
        project_overlay_bootstrapped=False,
        overlay_bootstrap_detail="overlay-bootstrap-detail",
        memo_seed_application=LaunchProfileMemoSeedApplication(
            status="applied",
            source_kind="tree",
            memo_written=True,
            page_file_count=1,
            page_directory_count=1,
        ),
    )

    emit_local_launch_completion(
        launch_result=launch_result,
        agent_name="repo-research-1",
        session_name="HOUMAO-repo-research-1",
    )

    assert attach_observations == (
        [("HOUMAO-repo-research-1", "/owner/isolated.sock", allow_start)]
        if isinstance(surface, TerminalNativeSurfaceV1) and interactive
        else []
    )
    assert emitted == [
        {
            "status": "Managed agent launch complete",
            "gateway_mode": "managed",
            "agent_name": "repo-research-1",
            "agent_id": "agent-123",
            "tool": tool,
            "mode": mode,
            "backend": backend,
            "native_surface": surface.model_dump(mode="json") if surface is not None else None,
            **handoff,
            "tmux_session_name": "HOUMAO-repo-research-1",
            "manifest_path": str(manifest_path),
            "runtime_root": str((tmp_path / "runtime").resolve()),
            "runtime_root_detail": "runtime-root-detail",
            "memory_root": str(memory.memory_root),
            "memo_file": str(memory.memo_file),
            "pages_dir": str(memory.pages_dir),
            "mailbox_root": str((tmp_path / "mailbox").resolve()),
            "mailbox_root_detail": "mailbox-root-detail",
            "overlay_root": str((tmp_path / "overlay").resolve()),
            "overlay_root_detail": "overlay-root-detail",
            "project_overlay_bootstrapped": False,
            "overlay_bootstrap_detail": "overlay-bootstrap-detail",
            "memo_seed": {
                "status": "applied",
                "source_kind": "tree",
                "memo_written": True,
                "page_file_count": 1,
                "page_directory_count": 1,
            },
        }
    ]


def test_emit_local_launch_completion_reports_bare_mode(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    manifest_path = (tmp_path / "manifest.json").resolve()
    _stub_launch_result_manifest(monkeypatch, manifest_path, gateway_mode="bare")
    emitted: list[dict[str, object]] = []

    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.agents.core.emit",
        lambda payload, **kwargs: emitted.append(dict(payload)),
    )

    memory = SimpleNamespace(
        memory_root=(tmp_path / "memory" / "agents" / "agent-123").resolve(),
        memo_file=(tmp_path / "memory" / "agents" / "agent-123" / "houmao-memo.md").resolve(),
        pages_dir=(tmp_path / "memory" / "agents" / "agent-123" / "pages").resolve(),
    )
    launch_result = SimpleNamespace(
        controller=SimpleNamespace(
            agent_identity="repo-research-1",
            agent_id="agent-123",
            tmux_session_name="HOUMAO-repo-research-1",
            manifest_path=manifest_path,
            gateway_host=None,
            gateway_port=None,
        ),
        memory=memory,
        runtime_root=(tmp_path / "runtime").resolve(),
        runtime_root_detail="runtime-root-detail",
        mailbox_root=(tmp_path / "mailbox").resolve(),
        mailbox_root_detail="mailbox-root-detail",
        overlay_root=(tmp_path / "overlay").resolve(),
        overlay_root_detail="overlay-root-detail",
        project_overlay_bootstrapped=False,
        overlay_bootstrap_detail="overlay-bootstrap-detail",
        memo_seed_application=None,
    )

    emit_local_launch_completion(
        launch_result=launch_result,
        agent_name="repo-research-1",
        session_name="HOUMAO-repo-research-1",
    )
    assert emitted == [
        {
            "status": "Managed agent launch complete",
            "gateway_mode": "bare",
            "agent_name": "repo-research-1",
            "agent_id": "agent-123",
            "tool": "claude",
            "mode": "headless",
            "backend": "claude_headless",
            "native_surface": None,
            "control_command": "houmao-mgr agents single --agent-id agent-123",
            "tmux_session_name": "HOUMAO-repo-research-1",
            "manifest_path": str(manifest_path),
            "runtime_root": str((tmp_path / "runtime").resolve()),
            "runtime_root_detail": "runtime-root-detail",
            "memory_root": str(memory.memory_root),
            "memo_file": str(memory.memo_file),
            "pages_dir": str(memory.pages_dir),
            "mailbox_root": str((tmp_path / "mailbox").resolve()),
            "mailbox_root_detail": "mailbox-root-detail",
            "overlay_root": str((tmp_path / "overlay").resolve()),
            "overlay_root_detail": "overlay-root-detail",
            "project_overlay_bootstrapped": False,
            "overlay_bootstrap_detail": "overlay-bootstrap-detail",
            "gateway_detail": (
                "Bare session with same-host control. Gateway authorization, queues, and CCCC "
                "require a gatewayed launch."
            ),
        }
    ]


def test_project_agents_launch_requires_specialist_and_name(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    runner = CliRunner()
    repo_root = (tmp_path / "repo").resolve()
    repo_root.mkdir(parents=True, exist_ok=True)
    auth_json_path = (tmp_path / "auth.json").resolve()
    auth_json_path.write_text('{"logged_in": true}\n', encoding="utf-8")
    monkeypatch.chdir(repo_root)

    assert runner.invoke(cli, ["project", "init"]).exit_code == 0

    missing_specialist = runner.invoke(
        cli,
        ["project", "agents", "launch", "--name", "repo-research-1"],
    )
    assert missing_specialist.exit_code != 0
    assert "Provide exactly one of `--specialist` or `--profile`." in missing_specialist.output

    assert runner.invoke(cli, ["project", "init"]).exit_code == 0
    assert (
        runner.invoke(
            cli,
            [
                "project",
                "specialist",
                "create",
                "--name",
                "researcher",
                "--system-prompt",
                "You are a precise repo researcher.",
                "--tool",
                "codex",
                "--credential",
                "work",
                "--api-key",
                "sk-openai",
                "--codex-auth-json",
                str(auth_json_path),
            ],
        ).exit_code
        == 0
    )

    missing_name = runner.invoke(
        cli,
        ["project", "agents", "launch", "--specialist", "researcher"],
    )
    assert missing_name.exit_code != 0
    assert "`project agents launch --specialist` requires `--name`." in missing_name.output


def test_project_agents_launch_rejects_email_transport(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    runner = CliRunner()
    repo_root = (tmp_path / "repo").resolve()
    repo_root.mkdir(parents=True, exist_ok=True)
    auth_json_path = tmp_path / "auth.json"
    auth_json_path.write_text('{"logged_in": true}\n', encoding="utf-8")
    monkeypatch.chdir(repo_root)

    assert runner.invoke(cli, ["project", "init"]).exit_code == 0
    assert (
        runner.invoke(
            cli,
            [
                "project",
                "specialist",
                "create",
                "--name",
                "researcher",
                "--system-prompt",
                "You are a precise repo researcher.",
                "--tool",
                "codex",
                "--credential",
                "work",
                "--api-key",
                "sk-openai",
                "--codex-auth-json",
                str(auth_json_path),
            ],
        ).exit_code
        == 0
    )

    result = runner.invoke(
        cli,
        [
            "project",
            "agents",
            "launch",
            "--specialist",
            "researcher",
            "--name",
            "repo-research-1",
            "--mail-transport",
            "email",
        ],
    )

    assert result.exit_code != 0
    assert "not implemented yet" in result.output


def test_project_agents_launch_filesystem_accepts_default_mailbox_placement(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    runner = CliRunner()
    repo_root = (tmp_path / "repo").resolve()
    repo_root.mkdir(parents=True, exist_ok=True)
    auth_json_path = tmp_path / "auth.json"
    auth_json_path.write_text('{"logged_in": true}\n', encoding="utf-8")
    monkeypatch.chdir(repo_root)

    assert runner.invoke(cli, ["project", "init"]).exit_code == 0
    assert (
        runner.invoke(
            cli,
            [
                "project",
                "specialist",
                "create",
                "--name",
                "researcher",
                "--system-prompt",
                "You are a precise repo researcher.",
                "--tool",
                "codex",
                "--credential",
                "work",
                "--api-key",
                "sk-openai",
                "--codex-auth-json",
                str(auth_json_path),
            ],
        ).exit_code
        == 0
    )

    captured: dict[str, object] = {}
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.project_easy.launch_managed_agent_locally",
        lambda **kwargs: (
            captured.update(kwargs)
            or SimpleNamespace(
                agent_identity=kwargs["agent_name"],
                agent_id="agent-123",
                tmux_session_name="HOUMAO-repo-research-1",
                manifest_path=(tmp_path / "manifest.json").resolve(),
            )
        ),
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.project_easy.build_local_launch_completion", lambda **kwargs: None
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.project_easy.render_local_launch_completion", lambda **_: None
    )

    success = runner.invoke(
        cli,
        [
            "project",
            "agents",
            "launch",
            "--specialist",
            "researcher",
            "--name",
            "repo-research-1",
            "--mode",
            "headless",
            "--mail-transport",
            "filesystem",
        ],
    )

    assert success.exit_code == 0, success.output
    assert captured["mailbox_transport"] == "filesystem"
    assert captured["mailbox_root"] is None
    assert captured["mailbox_account_dir"] is None


def test_project_agents_launch_bare_force_forwards_keep_stale(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    runner = CliRunner()
    overlay = SimpleNamespace(project_root=tmp_path.resolve())
    preset_path = (tmp_path / "preset.yaml").resolve()
    preset_path.write_text("role: researcher\n", encoding="utf-8")
    source_agent_def_dir = (tmp_path / "agents").resolve()
    source_agent_def_dir.mkdir(parents=True, exist_ok=True)
    captured: dict[str, object] = {}

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.project_easy._ensure_project_overlay",
        lambda **_: overlay,
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.project_easy._load_specialist_or_click",
        lambda **kwargs: SimpleNamespace(
            tool="codex",
            provider="codex",
            resolved_preset_path=lambda project_overlay: preset_path,
        ),
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.project_easy.materialize_project_agent_catalog_projection",
        lambda project_overlay: source_agent_def_dir,
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.project_easy.launch_managed_agent_locally",
        lambda **kwargs: (
            captured.update(kwargs)
            or SimpleNamespace(
                agent_identity=kwargs["agent_name"],
                agent_id="agent-123",
                tmux_session_name="repo-research-1",
                manifest_path=(tmp_path / "manifest.json").resolve(),
            )
        ),
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.project_easy.build_local_launch_completion", lambda **kwargs: None
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.project_easy.render_local_launch_completion", lambda **_: None
    )

    result = runner.invoke(
        cli,
        [
            "project",
            "agents",
            "launch",
            "--specialist",
            "researcher",
            "--name",
            "repo-research-1",
            "--mode",
            "headless",
            "--force",
        ],
    )

    assert result.exit_code == 0, result.output
    assert captured["force_mode"] == "keep-stale"


def test_project_agents_launch_forwards_reuse_home(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    runner = CliRunner()
    overlay = SimpleNamespace(project_root=tmp_path.resolve())
    preset_path = (tmp_path / "preset.yaml").resolve()
    preset_path.write_text("role: researcher\n", encoding="utf-8")
    source_agent_def_dir = (tmp_path / "agents").resolve()
    source_agent_def_dir.mkdir(parents=True, exist_ok=True)
    captured: dict[str, object] = {}

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.project_easy._ensure_project_overlay",
        lambda **_: overlay,
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.project_easy._load_specialist_or_click",
        lambda **kwargs: SimpleNamespace(
            tool="codex",
            provider="codex",
            resolved_preset_path=lambda project_overlay: preset_path,
        ),
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.project_easy.materialize_project_agent_catalog_projection",
        lambda project_overlay: source_agent_def_dir,
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.project_easy.launch_managed_agent_locally",
        lambda **kwargs: (
            captured.update(kwargs)
            or SimpleNamespace(
                agent_identity=kwargs["agent_name"],
                agent_id="agent-123",
                tmux_session_name="repo-research-1",
                manifest_path=(tmp_path / "manifest.json").resolve(),
            )
        ),
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.project_easy.build_local_launch_completion", lambda **kwargs: None
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.project_easy.render_local_launch_completion", lambda **_: None
    )

    result = runner.invoke(
        cli,
        [
            "project",
            "agents",
            "launch",
            "--specialist",
            "researcher",
            "--name",
            "repo-research-1",
            "--mode",
            "headless",
            "--reuse-home",
        ],
    )

    assert result.exit_code == 0, result.output
    assert captured["reuse_home"] is True


def test_project_agents_launch_reuse_home_missing_home_failure_surfaces_clearly(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    runner = CliRunner()
    overlay = SimpleNamespace(project_root=tmp_path.resolve())
    preset_path = (tmp_path / "preset.yaml").resolve()
    preset_path.write_text("role: researcher\n", encoding="utf-8")
    source_agent_def_dir = (tmp_path / "agents").resolve()
    source_agent_def_dir.mkdir(parents=True, exist_ok=True)

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.project_easy._ensure_project_overlay",
        lambda **_: overlay,
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.project_easy._load_specialist_or_click",
        lambda **kwargs: SimpleNamespace(
            tool="codex",
            provider="codex",
            resolved_preset_path=lambda project_overlay: preset_path,
        ),
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.project_easy.materialize_project_agent_catalog_projection",
        lambda project_overlay: source_agent_def_dir,
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.project_easy.launch_managed_agent_locally",
        lambda **kwargs: (_ for _ in ()).throw(
            click.ClickException(
                "Managed launch `--reuse-home` requires one compatible stopped preserved home for "
                "managed agent `repo-research-1` (agent_id `agent-repo-research-1`), but none "
                "was found."
            )
        ),
    )

    result = runner.invoke(
        cli,
        [
            "project",
            "agents",
            "launch",
            "--specialist",
            "researcher",
            "--name",
            "repo-research-1",
            "--mode",
            "headless",
            "--reuse-home",
        ],
    )

    assert result.exit_code != 0
    assert "requires one compatible stopped preserved home" in result.output


def test_project_agents_launch_profile_forwards_clean_force_mode(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    runner = CliRunner()
    overlay = SimpleNamespace(project_root=tmp_path.resolve())
    preset_path = (tmp_path / "preset.yaml").resolve()
    preset_path.write_text("role: researcher\n", encoding="utf-8")
    source_agent_def_dir = (tmp_path / "agents").resolve()
    source_agent_def_dir.mkdir(parents=True, exist_ok=True)
    specialist = SimpleNamespace(
        tool="codex",
        provider="codex",
        resolved_preset_path=lambda project_overlay: preset_path,
    )
    resolved_profile = SimpleNamespace(
        specialist=specialist,
        source_exists=True,
        recipe_name="researcher",
        prompt_overlay_text=None,
        gateway_mail_notifier_appendix_text=None,
        memo_seed=None,
        entry=SimpleNamespace(
            name="alice",
            profile_lane="easy_profile",
            source_kind="specialist",
            source_name="researcher",
            mailbox_payload=None,
            operator_prompt_mode=None,
            env_payload={},
            model_name=None,
            reasoning_level=None,
            managed_header_policy="inherit",
            prompt_overlay_mode=None,
            posture_payload={"mode": "headless"},
            tmux_server_selector=None,
            managed_agent_name="profile-agent",
            auth_name=None,
            workdir=None,
            managed_header_section_policy={"mail-ack": "enabled"},
        ),
    )
    captured: dict[str, object] = {}

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.project_easy._ensure_project_overlay",
        lambda **_: overlay,
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.project_easy._load_launch_profile_or_click",
        lambda **kwargs: resolved_profile,
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.project_easy.materialize_project_agent_catalog_projection",
        lambda project_overlay: source_agent_def_dir,
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.project_easy.launch_managed_agent_locally",
        lambda **kwargs: (
            captured.update(kwargs)
            or SimpleNamespace(
                agent_identity=kwargs["agent_name"],
                agent_id="agent-123",
                tmux_session_name="profile-agent",
                manifest_path=(tmp_path / "manifest.json").resolve(),
            )
        ),
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.project_easy.build_local_launch_completion", lambda **kwargs: None
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.project_easy.render_local_launch_completion", lambda **_: None
    )

    result = runner.invoke(
        cli,
        [
            "project",
            "agents",
            "launch",
            "--profile",
            "alice",
            "--force",
            "clean",
            "--managed-header-section",
            "automation-notice=disabled",
        ],
    )

    assert result.exit_code == 0, result.output
    assert captured["force_mode"] == "clean"
    assert captured["managed_header_section_overrides"] == {"automation-notice": "disabled"}
    assert captured["launch_profile_managed_header_section_policy"] == {"mail-ack": "enabled"}


def test_project_agents_launch_profile_forwards_reuse_home_with_current_profile_inputs(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    runner = CliRunner()
    overlay = SimpleNamespace(project_root=tmp_path.resolve())
    preset_path = (tmp_path / "preset.yaml").resolve()
    preset_path.write_text("role: researcher\n", encoding="utf-8")
    source_agent_def_dir = (tmp_path / "agents").resolve()
    source_agent_def_dir.mkdir(parents=True, exist_ok=True)
    specialist = SimpleNamespace(
        tool="codex",
        provider="codex",
        resolved_preset_path=lambda project_overlay: preset_path,
    )
    resolved_profile = SimpleNamespace(
        specialist=specialist,
        source_exists=True,
        recipe_name="researcher",
        prompt_overlay_text="Prefer review summaries first.",
        gateway_mail_notifier_appendix_text=None,
        memo_seed=None,
        entry=SimpleNamespace(
            name="alice",
            profile_lane="easy_profile",
            source_kind="specialist",
            source_name="researcher",
            mailbox_payload=None,
            operator_prompt_mode="unattended",
            env_payload={"PROJECT_CONTEXT": "alice"},
            model_name="gpt-5.4-mini",
            reasoning_level=4,
            managed_header_policy="inherit",
            prompt_overlay_mode="append",
            posture_payload={"mode": "headless"},
            tmux_server_selector=None,
            managed_agent_name="profile-agent",
            auth_name="alice-creds",
            workdir=None,
            managed_header_section_policy={},
        ),
    )
    captured: dict[str, object] = {}

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.project_easy._ensure_project_overlay",
        lambda **_: overlay,
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.project_easy._load_launch_profile_or_click",
        lambda **kwargs: resolved_profile,
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.project_easy.materialize_project_agent_catalog_projection",
        lambda project_overlay: source_agent_def_dir,
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.project_easy.launch_managed_agent_locally",
        lambda **kwargs: (
            captured.update(kwargs)
            or SimpleNamespace(
                agent_identity=kwargs["agent_name"],
                agent_id="agent-123",
                tmux_session_name="profile-agent",
                manifest_path=(tmp_path / "manifest.json").resolve(),
            )
        ),
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.project_easy.build_local_launch_completion", lambda **kwargs: None
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.project_easy.render_local_launch_completion", lambda **_: None
    )

    result = runner.invoke(
        cli,
        [
            "project",
            "agents",
            "launch",
            "--profile",
            "alice",
            "--reuse-home",
        ],
    )

    assert result.exit_code == 0, result.output
    assert captured["reuse_home"] is True
    assert captured["agent_name"] == "profile-agent"
    assert captured["auth"] == "alice-creds"
    assert captured["operator_prompt_mode"] == "unattended"
    assert captured["persistent_env_records"] == {"PROJECT_CONTEXT": "alice"}
    assert captured["prompt_overlay_mode"] == "append"
    assert captured["prompt_overlay_text"] == "Prefer review summaries first."
    assert captured["launch_profile_model_config"].name == "gpt-5.4-mini"
    assert captured["launch_profile_model_config"].reasoning.level == 4


def test_project_agents_launch_rejects_reuse_home_clean_force_before_delegation(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    runner = CliRunner()
    overlay = SimpleNamespace(project_root=tmp_path.resolve())
    preset_path = (tmp_path / "preset.yaml").resolve()
    preset_path.write_text("role: researcher\n", encoding="utf-8")
    source_agent_def_dir = (tmp_path / "agents").resolve()
    source_agent_def_dir.mkdir(parents=True, exist_ok=True)

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.project_easy._ensure_project_overlay",
        lambda **_: overlay,
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.project_easy._load_specialist_or_click",
        lambda **kwargs: SimpleNamespace(
            tool="codex",
            provider="codex",
            resolved_preset_path=lambda project_overlay: preset_path,
        ),
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.project_easy.materialize_project_agent_catalog_projection",
        lambda project_overlay: source_agent_def_dir,
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.project_easy.launch_managed_agent_locally",
        lambda **kwargs: pytest.fail(
            "project-agent launch should not delegate `--reuse-home --force clean`"
        ),
    )

    result = runner.invoke(
        cli,
        [
            "project",
            "agents",
            "launch",
            "--specialist",
            "researcher",
            "--name",
            "repo-research-1",
            "--mode",
            "headless",
            "--reuse-home",
            "--force",
            "clean",
        ],
    )

    assert result.exit_code != 0
    assert "`--reuse-home` is incompatible with `--force clean`" in result.output


def test_project_agents_stop_checks_overlay_and_delegates(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    runner = CliRunner()
    repo_root = (tmp_path / "repo").resolve()
    repo_root.mkdir(parents=True, exist_ok=True)
    monkeypatch.chdir(repo_root)

    assert runner.invoke(cli, ["project", "init"]).exit_code == 0

    manifest_path = (tmp_path / "manifest.json").resolve()
    manifest_path.write_text("{}\n", encoding="utf-8")
    identity = HoumaoManagedAgentIdentity(
        tracked_agent_id="tracked-researcher",
        transport="headless",
        tool="codex",
        session_name=None,
        terminal_id=None,
        runtime_session_id="runtime-session-1",
        tmux_session_name=None,
        tmux_window_name=None,
        manifest_path=str(manifest_path),
        session_root=str((tmp_path / "runtime").resolve()),
        agent_name="repo-research-1",
        agent_id="agent-123",
    )
    target = SimpleNamespace(identity=identity)
    stop_calls: list[object] = []

    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.project_easy.resolve_managed_agent_target",
        lambda **kwargs: target,
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.project_easy._load_manifest_payload",
        lambda path: {
            "runtime": {"agent_def_dir": str((repo_root / ".houmao" / "agents").resolve())}
        },
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.project_easy.stop_managed_agent",
        lambda resolved_target: (
            stop_calls.append(resolved_target)
            or HoumaoManagedAgentActionResponse(
                success=True,
                tracked_agent_id=resolved_target.identity.tracked_agent_id,
                detail=f"Stopped {resolved_target.identity.agent_name}",
                manifest_path=resolved_target.identity.manifest_path,
                session_root=resolved_target.identity.session_root,
            )
        ),
    )

    result = runner.invoke(cli, ["project", "agents", "stop", "--name", "repo-research-1"])

    assert result.exit_code == 0, result.output
    assert stop_calls == [target]
    payload = json.loads(result.output)
    assert payload["success"] is True
    assert payload["tracked_agent_id"] == "tracked-researcher"
    assert payload["detail"] == "Stopped repo-research-1"
    assert payload["manifest_path"] == str(manifest_path)
    assert payload["session_root"] == str((tmp_path / "runtime").resolve())
    assert payload["selected_overlay_root"] == str((repo_root / ".houmao").resolve())
    assert (
        payload["selected_overlay_detail"]
        == "Selected overlay root from nearest-ancestor project discovery."
    )


def test_project_agents_stop_fails_without_bootstrapping_missing_overlay(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    runner = CliRunner()
    repo_root = (tmp_path / "repo").resolve()
    repo_root.mkdir(parents=True, exist_ok=True)
    monkeypatch.chdir(repo_root)

    result = runner.invoke(cli, ["project", "agents", "stop", "--name", "repo-research-1"])

    assert result.exit_code != 0
    assert str((repo_root / ".houmao").resolve()) in result.output
    assert "uses non-creating resolution and did not bootstrap it" in result.output
    assert not (repo_root / ".houmao").exists()


def test_project_agents_stop_rejects_instances_from_other_overlay(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    runner = CliRunner()
    repo_root = (tmp_path / "repo").resolve()
    repo_root.mkdir(parents=True, exist_ok=True)
    monkeypatch.chdir(repo_root)

    assert runner.invoke(cli, ["project", "init"]).exit_code == 0

    manifest_path = (tmp_path / "manifest.json").resolve()
    manifest_path.write_text("{}\n", encoding="utf-8")
    identity = HoumaoManagedAgentIdentity(
        tracked_agent_id="tracked-researcher",
        transport="headless",
        tool="codex",
        session_name=None,
        terminal_id=None,
        runtime_session_id="runtime-session-1",
        tmux_session_name=None,
        tmux_window_name=None,
        manifest_path=str(manifest_path),
        session_root=str((tmp_path / "runtime").resolve()),
        agent_name="repo-research-1",
        agent_id="agent-123",
    )
    target = SimpleNamespace(identity=identity)

    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.project_easy.resolve_managed_agent_target",
        lambda **kwargs: target,
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.project_easy._load_manifest_payload",
        lambda path: {
            "runtime": {"agent_def_dir": str((tmp_path / "other" / ".houmao" / "agents").resolve())}
        },
    )

    result = runner.invoke(cli, ["project", "agents", "stop", "--name", "repo-research-1"])

    assert result.exit_code != 0
    assert "does not belong to the selected project overlay" in result.output


def test_project_agents_list_and_get_use_runtime_state(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    runner = CliRunner()
    repo_root = (tmp_path / "repo").resolve()
    repo_root.mkdir(parents=True, exist_ok=True)
    auth_json_path = tmp_path / "auth.json"
    auth_json_path.write_text('{"logged_in": true}\n', encoding="utf-8")
    skill_dir = _make_skill_dir(tmp_path, "notes")
    monkeypatch.chdir(repo_root)

    assert runner.invoke(cli, ["project", "init"]).exit_code == 0
    assert (
        runner.invoke(
            cli,
            [
                "project",
                "specialist",
                "create",
                "--name",
                "researcher",
                "--system-prompt",
                "You are a precise repo researcher.",
                "--tool",
                "codex",
                "--credential",
                "work",
                "--api-key",
                "sk-openai",
                "--codex-auth-json",
                str(auth_json_path),
                "--with-skill",
                str(skill_dir),
            ],
        ).exit_code
        == 0
    )

    manifest_path = (tmp_path / "manifest.json").resolve()
    manifest_path.write_text("{}\n", encoding="utf-8")
    identity = HoumaoManagedAgentIdentity(
        tracked_agent_id="tracked-researcher",
        transport="headless",
        tool="codex",
        session_name=None,
        terminal_id=None,
        runtime_session_id="runtime-session-1",
        tmux_session_name=None,
        tmux_window_name=None,
        manifest_path=str(manifest_path),
        session_root=str((tmp_path / "runtime").resolve()),
        agent_name="repo-research-1",
        agent_id="agent-123",
    )
    manifest_payload = {
        "role_name": "researcher",
        "tool": "codex",
        "launch_plan": {
            "metadata": {
                "launch_overrides": {
                    "construction_provenance": {
                        "launch_profile": {
                            "name": "alice",
                            "lane": "easy_profile",
                            "source_kind": "specialist",
                            "source_name": "researcher",
                            "recipe_name": "researcher-codex-default",
                            "prompt_overlay": {
                                "mode": "append",
                                "present": True,
                            },
                        }
                    }
                }
            },
            "mailboxes": {
                "offline": {
                    "revision": "offline-revision",
                    "binding": {
                        "transport": "filesystem",
                        "channel": "offline",
                        "agent_id": "agent-123",
                        "principal_id": "agent-123",
                        "binding_id": "offline-registration",
                        "address": "research@houmao.localhost",
                        "filesystem_root": str((tmp_path / "mail-root").resolve()),
                        "bindings_version": "offline-revision",
                    },
                },
                "online": {"revision": "online-empty", "binding": None},
            },
        },
        "runtime": {
            "agent_def_dir": str((repo_root / ".houmao" / "agents").resolve()),
            "memory_root": str((tmp_path / "memory" / "agents" / "repo-research-1").resolve()),
            "memo_file": str(
                (tmp_path / "memory" / "agents" / "repo-research-1" / "houmao-memo.md").resolve()
            ),
            "pages_dir": str(
                (tmp_path / "memory" / "agents" / "repo-research-1" / "pages").resolve()
            ),
        },
    }

    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.project_common.list_managed_agents",
        lambda *, port=None: HoumaoManagedAgentListResponse(agents=[identity]),
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.project_easy.resolve_managed_agent_target",
        lambda **kwargs: SimpleNamespace(identity=identity),
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.project_common._load_manifest_payload",
        lambda path: manifest_payload,
    )
    monkeypatch.setattr(
        "houmao.srv_ctrl.commands.project_easy._load_manifest_payload",
        lambda path: manifest_payload,
    )

    list_result = runner.invoke(cli, ["project", "agents", "list"])
    assert list_result.exit_code == 0
    list_payload = json.loads(list_result.output)
    assert len(list_payload["instances"]) == 1
    assert list_payload["instances"][0]["specialist"] == "researcher"
    assert list_payload["instances"][0]["easy_profile"] == "alice"
    assert list_payload["instances"][0]["tool"] == "codex"
    assert list_payload["instances"][0]["memory_root"] == str(
        (tmp_path / "memory" / "agents" / "repo-research-1").resolve()
    )
    assert list_payload["instances"][0]["memo_file"] == str(
        (tmp_path / "memory" / "agents" / "repo-research-1" / "houmao-memo.md").resolve()
    )
    assert list_payload["instances"][0]["pages_dir"] == str(
        (tmp_path / "memory" / "agents" / "repo-research-1" / "pages").resolve()
    )
    assert list_payload["instances"][0]["mailboxes"] == {
        "offline": {
            "revision": "offline-revision",
            "binding": {
                "agent_id": "agent-123",
                "channel": "offline",
                "binding_id": "offline-registration",
                "address": "research@houmao.localhost",
                "transport": "filesystem",
                "availability": "unknown",
            },
        },
        "online": {"revision": "online-empty", "binding": None},
        "canonical_mail_identity": {"channel": "offline", "address": "research@houmao.localhost"},
    }

    get_result = runner.invoke(cli, ["project", "agents", "get", "--name", "repo-research-1"])
    assert get_result.exit_code == 0
    get_payload = json.loads(get_result.output)
    assert get_payload["specialist"] == "researcher"
    assert get_payload["easy_profile"] == "alice"
    assert get_payload["agent_id"] == "agent-123"
    assert get_payload["manifest_path"] == str(manifest_path)
    assert get_payload["memory_root"] == str(
        (tmp_path / "memory" / "agents" / "repo-research-1").resolve()
    )
    assert get_payload["memo_file"] == str(
        (tmp_path / "memory" / "agents" / "repo-research-1" / "houmao-memo.md").resolve()
    )
    assert get_payload["pages_dir"] == str(
        (tmp_path / "memory" / "agents" / "repo-research-1" / "pages").resolve()
    )
    assert get_payload["mailboxes"] == {
        "offline": {
            "revision": "offline-revision",
            "binding": {
                "agent_id": "agent-123",
                "channel": "offline",
                "binding_id": "offline-registration",
                "address": "research@houmao.localhost",
                "transport": "filesystem",
                "availability": "unknown",
            },
        },
        "online": {"revision": "online-empty", "binding": None},
        "canonical_mail_identity": {"channel": "offline", "address": "research@houmao.localhost"},
    }
