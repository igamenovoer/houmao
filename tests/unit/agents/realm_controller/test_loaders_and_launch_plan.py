from __future__ import annotations

import json
import logging
from pathlib import Path
import tomllib
from typing import Any, Literal

import pytest

from houmao.agents.kimi_workspace_trust import kimi_workdir_key

from houmao.agents.launch_policy.models import (
    LaunchPolicyStrategy,
    MinimalInputContract,
    NativeSystemPromptContract,
    NativeSystemPromptMethod,
    SupportedVersionSpec,
)
from houmao.agents.mailbox_runtime_models import (
    FilesystemMailboxResolvedConfig,
    MailboxesResolvedConfig,
    MailboxSlotConfig,
)
from houmao.agents.realm_controller.boundary_models import LaunchPlanPayloadV1
from houmao.agents.realm_controller.launch_plan import (
    LaunchPlanRequest,
    build_codex_app_server_tui_attach_command,
    build_launch_plan,
    codex_app_server_control_socket_path,
    codex_app_server_tui_attach_command_for_plan,
    configured_cao_parsing_mode,
    configured_cao_shadow_policy,
    plan_role_injection,
    preflight_launch_permissions,
    resolve_cao_parsing_mode,
    tool_supports_cao_shadow_parser,
)
from houmao.agents.realm_controller.errors import LaunchPlanError
from houmao.agents.realm_controller.loaders import (
    load_role_package,
    parse_allowlisted_env,
)
from houmao.agents.realm_controller.runtime import _launch_plan_with_transient_env_overrides
from houmao.agents.realm_controller.errors import SessionManifestError
from houmao.agents.realm_controller.models import BackendKind
from houmao.agents.realm_controller.run_modes import (
    CODEX_LEGACY_TUI_TRACKING_ENV_VAR,
    CODEX_LEGACY_TUI_TRACKING_WARNING,
)


@pytest.mark.parametrize(
    ("tool", "backend", "version", "home_variable", "required", "conflict"),
    [
        (
            "claude",
            "local_interactive",
            "2.1.296",
            "CLAUDE_CONFIG_DIR",
            "bypassPermissions",
            "plan",
        ),
        ("claude", "claude_headless", "2.1.296", "CLAUDE_CONFIG_DIR", "bypassPermissions", "plan"),
        ("codex", "local_interactive", "0.170.0", "CODEX_HOME", "danger-full-access", "read-only"),
        ("codex", "codex_headless", "0.170.0", "CODEX_HOME", "danger-full-access", "read-only"),
        ("codex", "codex_app_server", "0.170.0", "CODEX_HOME", "danger-full-access", "read-only"),
        (
            "codex",
            "codex_app_server_tui",
            "0.170.0",
            "CODEX_HOME",
            "danger-full-access",
            "read-only",
        ),
        ("kimi", "local_interactive", "2.1.1", "KIMI_CODE_HOME", "auto", "manual"),
        ("kimi", "kimi_headless", "2.1.1", "KIMI_CODE_HOME", "auto", "manual"),
        ("kimi", "kimi_acp", "2.6.0", "KIMI_CODE_HOME", "auto", "manual"),
        ("kimi", "kimi_web", "2.7.2", "KIMI_CODE_HOME", "auto", "manual"),
    ],
)
def test_provider_start_requires_qualified_unattended_permissions(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    tool: str,
    backend: BackendKind,
    version: str,
    home_variable: str,
    required: str,
    conflict: str,
) -> None:
    """Omissions and matches converge while a conflicting new start leaves the home intact."""

    _stub_tool_version(monkeypatch, version)
    if tool == "codex" and backend == "local_interactive":
        monkeypatch.setenv(CODEX_LEGACY_TUI_TRACKING_ENV_VAR, "1")
    else:
        monkeypatch.delenv(CODEX_LEGACY_TUI_TRACKING_ENV_VAR, raising=False)
    executable = tmp_path / tool
    _write(executable, "#!/bin/sh\nexit 1\n")
    executable.chmod(0o700)
    env_file = tmp_path / "vars.env"
    _write(env_file, "ANTHROPIC_API_KEY=synthetic-test-only\n")
    _write(tmp_path / "roles/r/system-prompt.md", "Qualified launch\n")
    home = tmp_path / "provider-home"
    if tool == "kimi":
        _write(
            home / "config.toml",
            'default_model = "test-model"\n'
            '[providers.test]\ntype = "moonshot"\n'
            '[models.test-model]\nprovider = "test"\nmodel = "test-model"\n',
        )
    manifest = _manifest(
        tool=tool,
        executable=str(executable),
        home_env_var=home_variable,
        home_path=home,
        env_file=env_file,
        allowlisted_env_vars=["ANTHROPIC_API_KEY"] if tool == "claude" else [],
    )
    manifest.pop("launch_policy")
    request = LaunchPlanRequest(
        brain_manifest=manifest,
        role_package=load_role_package(tmp_path, "r"),
        backend=backend,
        working_directory=tmp_path,
    )
    field = "sandbox_mode" if tool == "codex" else "permission_mode"
    effective = {field: required}
    if tool == "codex":
        effective["approval_policy"] = "never"
    initial = build_launch_plan(request)
    assert initial.launch_policy_provenance is not None
    assert initial.launch_policy_provenance.detected_tool_version == version
    assert initial.metadata["launch_permissions"]["effective"] == effective
    contract = manifest["runtime"]["launch_contract"]
    contract["tool_params"] = {"layers": {"direct": {field: required}}}
    relaunch = build_launch_plan(request)
    assert relaunch.metadata["launch_permissions"] == initial.metadata["launch_permissions"]
    assert relaunch.args == initial.args
    if tool == "claude":
        assert "--dangerously-skip-permissions" in relaunch.args
    if tool == "codex" and backend not in {"codex_app_server", "codex_app_server_tui"}:
        assert '--config=approval_policy="never"' in relaunch.args
        assert '--config=sandbox_mode="danger-full-access"' in relaunch.args
    if backend == "codex_app_server_tui":
        assert relaunch.args == ["app-server", "--listen", "unix://"]
    if tool == "kimi" and backend == "local_interactive":
        assert relaunch.args.count("--auto") == 1
    if backend == "kimi_headless":
        assert "--auto" not in relaunch.args

    before = {
        path.relative_to(home): path.read_bytes() for path in home.rglob("*") if path.is_file()
    }
    contract["tool_params"] = {"layers": {"direct": {field: conflict}}}
    with pytest.raises(LaunchPlanError, match=rf"{field}={required}.*direct.*{conflict}.*as_is"):
        build_launch_plan(request)
    after = {
        path.relative_to(home): path.read_bytes() for path in home.rglob("*") if path.is_file()
    }
    assert after == before


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _strategy_with_system_prompt_method(
    *, method: NativeSystemPromptMethod
) -> LaunchPolicyStrategy:
    return LaunchPolicyStrategy(
        strategy_id="test-strategy",
        operator_prompt_mode="unattended",
        backends=("raw_launch",),
        supported_versions=SupportedVersionSpec.parse(">=0"),
        minimal_inputs=MinimalInputContract(
            credential_forms=("test",),
            requires_user_prepared_state=False,
            notes=(),
        ),
        system_prompt=NativeSystemPromptContract(
            method=method,
            owned_surface="test",
            precedence_conflicts=(),
            required_engine_env={},
        ),
        evidence=(),
        owned_paths=(),
        actions=(),
    )


def _stub_tool_version(monkeypatch: pytest.MonkeyPatch, version: str = "2.1.1") -> None:
    """Stub provider version detection for launch-plan tests."""

    def _fake_version(
        command: list[str],
        *,
        check: bool,
        capture_output: bool,
        text: bool,
    ) -> object:
        del check, capture_output, text
        return type("_Completed", (), {"stdout": version, "stderr": "", "args": command})()

    monkeypatch.setattr("houmao.agents.launch_policy.engine.subprocess.run", _fake_version)


def _manifest(
    *,
    tool: str,
    executable: str,
    home_env_var: str,
    home_path: Path,
    env_file: Path,
    allowlisted_env_vars: list[str],
    launch_args: list[str] | None = None,
    launch_policy: dict[str, Any] | None = None,
    runtime_extra: dict[str, Any] | None = None,
    recipe_overrides: dict[str, Any] | None = None,
    direct_overrides: dict[str, Any] | None = None,
    tool_params: dict[str, Any] | None = None,
    env_records: dict[str, str] | None = None,
) -> dict[str, Any]:
    adapter_path = "/tmp/tool-adapter.yaml"
    home_path.mkdir(parents=True, exist_ok=True)
    if tool == "codex":
        (home_path / "auth.json").write_text('{"session_id":"test-session"}\n', encoding="utf-8")
    runtime: dict[str, Any] = {
        "runtime_root": str(home_path.parent),
        "home_id": "test-home",
        "home_path": str(home_path),
        "launch_helper": str(home_path / "launch.sh"),
        "launch_executable": executable,
        "launch_home_selector": {
            "env_var": home_env_var,
            "value": str(home_path),
        },
        "launch_contract": {
            "adapter_defaults": {
                "args": list(launch_args or []),
            },
            "requested_overrides": {
                "preset": recipe_overrides,
                "direct": direct_overrides,
            },
            "construction_provenance": {
                "adapter_path": adapter_path,
                "preset_path": None,
                "preset_overrides_present": recipe_overrides is not None,
                "direct_overrides_present": direct_overrides is not None,
            },
        },
    }
    if tool_params is not None:
        runtime["launch_contract"]["tool_params"] = {"effective": tool_params}
    if env_records is not None:
        runtime["launch_contract"]["env_records"] = dict(env_records)
    if runtime_extra is not None:
        runtime.update(runtime_extra)

    manifest: dict[str, Any] = {
        "schema_version": 3,
        "inputs": {
            "tool": tool,
            "skills": [],
            "setup": "default",
            "auth": "default",
            "adapter_path": adapter_path,
            "preset_path": None,
        },
        "runtime": runtime,
        "credentials": {
            "auth_path": str(home_path.parent / "auth"),
            "projected_files": [],
            "env_contract": {
                "source_file": str(env_file),
                "allowlisted_env_vars": allowlisted_env_vars,
            },
        },
    }
    manifest["launch_policy"] = (
        launch_policy if launch_policy is not None else {"operator_prompt_mode": "as_is"}
    )
    return manifest


def test_load_role_package_reads_prompt(tmp_path: Path) -> None:
    agent_def_dir = tmp_path / "repo"
    role_path = agent_def_dir / "roles/test-role/system-prompt.md"
    _write(role_path, "You are role test.\n")

    role = load_role_package(agent_def_dir, "test-role")

    assert role.role_name == "test-role"
    assert role.path == role_path
    assert "You are role test" in role.system_prompt


def test_load_role_package_allows_empty_prompt(tmp_path: Path) -> None:
    agent_def_dir = tmp_path / "repo"
    role_path = agent_def_dir / "roles/test-role/system-prompt.md"
    _write(role_path, "")

    role = load_role_package(agent_def_dir, "test-role")

    assert role.path == role_path
    assert role.system_prompt == ""


def test_plan_role_injection_native_vs_bootstrap() -> None:
    codex = plan_role_injection(
        backend="codex_headless",
        role_name="r",
        role_prompt="prompt",
    )
    claude = plan_role_injection(
        backend="claude_headless",
        role_name="r",
        role_prompt="prompt",
    )
    kimi = plan_role_injection(backend="kimi_headless", role_name="r", role_prompt="prompt")
    claude_local = plan_role_injection(
        backend="local_interactive",
        tool="claude",
        role_name="r",
        role_prompt="prompt",
    )
    kimi_local = plan_role_injection(
        backend="local_interactive",
        tool="kimi",
        role_name="r",
        role_prompt="prompt",
    )

    assert codex.method == "native_developer_instructions"
    assert claude.method == "native_append_system_prompt"
    assert kimi.method == "native_home_system_prompt"
    assert kimi.bootstrap_message is None
    assert claude_local.method == "native_append_system_prompt"
    assert kimi_local.method == "native_home_system_prompt"
    assert kimi_local.bootstrap_message is None


def test_plan_role_injection_empty_prompt_skips_bootstrap_message() -> None:
    claude = plan_role_injection(
        backend="claude_headless",
        role_name="r",
        role_prompt="",
    )
    kimi = plan_role_injection(
        backend="kimi_headless",
        role_name="r",
        role_prompt="",
    )
    claude_local = plan_role_injection(
        backend="local_interactive",
        tool="claude",
        role_name="r",
        role_prompt="",
    )

    assert claude.bootstrap_message == ""
    assert kimi.bootstrap_message is None
    assert claude_local.bootstrap_message == ""


def test_plan_role_injection_strategy_prefers_native_prompt_support() -> None:
    plan = plan_role_injection(
        backend="codex_headless",
        tool="codex",
        role_name="r",
        role_prompt="prompt",
        strategy=_strategy_with_system_prompt_method(
            method="native_developer_instructions",
        ),
    )

    assert plan.method == "native_developer_instructions"
    assert plan.bootstrap_message is None


def test_plan_role_injection_strategy_requires_matching_native_method() -> None:
    native_home_plan = plan_role_injection(
        backend="local_interactive",
        tool="kimi",
        role_name="r",
        role_prompt="prompt",
        strategy=_strategy_with_system_prompt_method(
            method="native_home_system_prompt",
        ),
    )

    assert native_home_plan.method == "native_home_system_prompt"
    assert native_home_plan.bootstrap_message is None

    with pytest.raises(LaunchPlanError, match="no applicable native system-prompt method"):
        plan_role_injection(
            backend="local_interactive",
            tool="future-tool",
            role_name="r",
            role_prompt="prompt",
            strategy=_strategy_with_system_prompt_method(
                method="native_home_system_prompt",
            ),
        )


def test_build_launch_plan_uses_allowlisted_env_and_redacts_values(
    tmp_path: Path,
) -> None:
    env_file = tmp_path / "vars.env"
    env_file.write_text(
        "OPENAI_API_KEY=sk-secret\nOPENAI_BASE_URL=https://api.example\nEXTRA=nope\n",
        encoding="utf-8",
    )
    role_prompt_path = tmp_path / "repo/roles/test-role/system-prompt.md"
    _write(role_prompt_path, "Test role prompt")

    manifest = _manifest(
        tool="codex",
        executable="codex",
        home_env_var="CODEX_HOME",
        home_path=tmp_path / "home",
        env_file=env_file,
        allowlisted_env_vars=["OPENAI_API_KEY", "OPENAI_BASE_URL"],
    )

    role = load_role_package(tmp_path / "repo", "test-role")
    plan = build_launch_plan(
        LaunchPlanRequest(
            brain_manifest=manifest,
            role_package=role,
            backend="codex_headless",
            working_directory=tmp_path,
        )
    )

    assert plan.env["OPENAI_API_KEY"] == "sk-secret"
    assert "EXTRA" not in plan.env

    redacted = plan.redacted_payload()
    assert redacted["env_var_names"] == ["OPENAI_API_KEY", "OPENAI_BASE_URL"]
    assert "sk-secret" not in str(redacted)


@pytest.mark.parametrize("policy", ["unattended", "as_is"])
@pytest.mark.parametrize("version", ["0.170.0", "0.173.0"])
def test_build_codex_service_launch_owns_stdio_and_private_config(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, policy: str, version: str
) -> None:
    """Bind the selected binary and move role and model to the native thread contract."""

    _stub_tool_version(monkeypatch, version)
    executable = tmp_path / "bin/codex-selected"
    _write(executable, "#!/bin/sh\n")
    executable.chmod(0o700)
    selected = executable.with_name("codex")
    selected.symlink_to(executable)
    env_file = tmp_path / "vars.env"
    _write(env_file, "OPENAI_API_KEY=sk-test-private\nCODEX_HOME=/ignore\n")
    _write(tmp_path / "roles/test-role/system-prompt.md", "native role")
    home = tmp_path / "home"
    _write(
        home / "config.toml",
        'model = "Qwen/Qwen3.8-27B-FP8"\nmodel_reasoning_effort = "low"\n'
        'model_provider = "selected"\n[model_providers.selected]\nname = "Selected"\n'
        'base_url = "http://127.0.0.1:14888/v1"\nenv_key = "OPENAI_API_KEY"\n'
        'requires_openai_auth = false\nwire_api = "responses"\n',
    )
    manifest = _manifest(
        tool="codex",
        executable=str(selected),
        home_env_var="CODEX_HOME",
        home_path=home,
        env_file=env_file,
        allowlisted_env_vars=["OPENAI_API_KEY", "CODEX_HOME"],
        launch_policy={"operator_prompt_mode": policy},
    )
    (home / "auth.json").unlink()
    plan = build_launch_plan(
        LaunchPlanRequest(
            brain_manifest=manifest,
            role_package=load_role_package(tmp_path, "test-role"),
            backend="codex_app_server",
            working_directory=tmp_path,
        )
    )

    assert plan.mode == "service"
    assert plan.native_surface_kind is None
    assert plan.executable == str(executable)
    assert plan.args == ["app-server", "--listen", "stdio://"]
    assert plan.env["CODEX_HOME"] == str(home)
    assert plan.env["OPENAI_API_KEY"] == "sk-test-private"
    assert "sk-test-private" not in str(plan.redacted_payload())
    assert plan.role_injection.method == "native_developer_instructions"
    assert plan.role_injection.prompt == "native role"
    metadata = plan.metadata["codex_app_server"]
    assert metadata["detected_version"] == version
    assert metadata["operator_prompt_mode"] == policy
    assert metadata["thread_config"]["model"] == "Qwen/Qwen3.8-27B-FP8"
    assert metadata["thread_config"]["model_reasoning_effort"] == "low"
    assert metadata["thread_config"]["model_providers.selected.wire_api"] == "responses"
    home_config = tomllib.loads((home / "config.toml").read_text())
    assert ("projects" in home_config) is (policy == "unattended")


@pytest.mark.parametrize(
    ("raw_args", "error"),
    [
        ([], r"codex_app_server.*requires version >=0\.170\.0.*headless and tui"),
        (["--listen", "ws://127.0.0.1:9000"], "backend-reserved.*--listen"),
        (["daemon"], "rejects raw launch arguments"),
    ],
)
def test_codex_service_rejects_other_builds_and_transport_overrides(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, raw_args: list[str], error: str
) -> None:
    """Fail before starting a worker or mutating the home."""

    _stub_tool_version(monkeypatch, "0.169.0")
    _write(tmp_path / "roles/r/system-prompt.md", "role")
    env_file = tmp_path / "vars.env"
    _write(env_file, "")
    executable = tmp_path / "codex"
    _write(executable, "#!/bin/sh\n")
    executable.chmod(0o700)
    home = tmp_path / "home"
    manifest = _manifest(
        tool="codex",
        executable=str(executable),
        home_env_var="CODEX_HOME",
        home_path=home,
        env_file=env_file,
        allowlisted_env_vars=[],
        launch_args=raw_args,
    )
    with pytest.raises(LaunchPlanError, match=error):
        build_launch_plan(
            LaunchPlanRequest(
                brain_manifest=manifest,
                role_package=load_role_package(tmp_path, "r"),
                backend="codex_app_server",
                working_directory=tmp_path,
            )
        )
    assert not (home / "config.toml").exists()


def test_build_launch_plan_overlays_persistent_launch_env_records(tmp_path: Path) -> None:
    env_file = tmp_path / "vars.env"
    env_file.write_text(
        "OPENAI_API_KEY=sk-secret\nOPENAI_BASE_URL=https://auth.example\n",
        encoding="utf-8",
    )
    role_prompt_path = tmp_path / "repo/roles/test-role/system-prompt.md"
    _write(role_prompt_path, "Test role prompt")

    manifest = _manifest(
        tool="codex",
        executable="codex",
        home_env_var="CODEX_HOME",
        home_path=tmp_path / "home",
        env_file=env_file,
        allowlisted_env_vars=["OPENAI_API_KEY", "OPENAI_BASE_URL"],
        env_records={
            "FEATURE_FLAG_X": "1",
        },
    )

    role = load_role_package(tmp_path / "repo", "test-role")
    plan = build_launch_plan(
        LaunchPlanRequest(
            brain_manifest=manifest,
            role_package=role,
            backend="codex_headless",
            working_directory=tmp_path,
        )
    )

    assert plan.env["OPENAI_API_KEY"] == "sk-secret"
    assert plan.env["OPENAI_BASE_URL"] == "https://auth.example"
    assert plan.env["FEATURE_FLAG_X"] == "1"
    assert "FEATURE_FLAG_X" in plan.env_var_names
    assert "FEATURE_FLAG_X" in plan.redacted_payload()["env_var_names"]

    manifest["runtime"]["launch_contract"]["env_records"]["OPENAI_BASE_URL"] = "private-override"
    with pytest.raises(LaunchPlanError, match="OPENAI_BASE_URL.*credential") as captured:
        build_launch_plan(
            LaunchPlanRequest(
                brain_manifest=manifest,
                role_package=role,
                backend="codex_headless",
                working_directory=tmp_path,
            )
        )
    assert "private-override" not in str(captured.value)


def test_build_launch_plan_preserves_mailbox_without_env_projection(tmp_path: Path) -> None:
    env_file = tmp_path / "vars.env"
    env_file.write_text("OPENAI_API_KEY=sk-secret\n", encoding="utf-8")
    role_prompt_path = tmp_path / "repo/roles/test-role/system-prompt.md"
    _write(role_prompt_path, "Test role prompt")

    manifest = _manifest(
        tool="codex",
        executable="codex",
        home_env_var="CODEX_HOME",
        home_path=tmp_path / "home",
        env_file=env_file,
        allowlisted_env_vars=["OPENAI_API_KEY"],
    )

    role = load_role_package(tmp_path / "repo", "test-role")
    mailbox = FilesystemMailboxResolvedConfig(
        transport="filesystem",
        principal_id="agent-research",
        agent_id="agent-research",
        binding_id="registration-a",
        address="HOUMAO-research@agents.localhost",
        filesystem_root=(tmp_path / "shared-mail").resolve(),
        bindings_version="2026-03-12T05:00:00.000001Z",
    )
    plan = build_launch_plan(
        LaunchPlanRequest(
            brain_manifest=manifest,
            role_package=role,
            backend="codex_headless",
            working_directory=tmp_path,
            mailboxes=MailboxesResolvedConfig(
                offline=MailboxSlotConfig(revision=mailbox.bindings_version, binding=mailbox)
            ),
        )
    )

    assert plan.mailboxes.offline.binding == mailbox
    assert plan.env == {"OPENAI_API_KEY": "sk-secret"}
    assert all(not name.startswith("HOUMAO_MAILBOX_") for name in plan.env_var_names)
    assert (
        plan.redacted_payload()["mailboxes"]["offline"]["binding"]["principal_id"]
        == "agent-research"
    )


def test_build_launch_plan_resolves_launch_policy_provenance(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    env_file = tmp_path / "vars.env"
    env_file.write_text("OPENAI_API_KEY=sk-secret\n", encoding="utf-8")
    _write(tmp_path / "repo/roles/r/system-prompt.md", "prompt")

    def _fake_version(
        command: list[str],
        *,
        check: bool,
        capture_output: bool,
        text: bool,
    ) -> object:
        del check, capture_output, text
        return type(
            "_Completed",
            (),
            {"stdout": "codex-cli 0.170.0", "stderr": "", "args": command},
        )()

    monkeypatch.setattr(
        "houmao.agents.launch_policy.engine.subprocess.run",
        _fake_version,
    )

    manifest = _manifest(
        tool="codex",
        executable="codex",
        home_env_var="CODEX_HOME",
        home_path=tmp_path / "home",
        env_file=env_file,
        allowlisted_env_vars=["OPENAI_API_KEY"],
        launch_policy={"operator_prompt_mode": "unattended"},
    )

    role = load_role_package(tmp_path / "repo", "r")
    plan = build_launch_plan(
        LaunchPlanRequest(
            brain_manifest=manifest,
            role_package=role,
            backend="codex_headless",
            working_directory=tmp_path,
        )
    )

    assert plan.launch_policy_provenance is not None
    assert plan.launch_policy_provenance.selected_strategy_id == "codex-unattended-0.170-plus"
    assert plan.redacted_payload()["launch_policy_provenance"]["selection_source"] == "registry"


def test_build_launch_plan_local_interactive_codex_as_is_preserves_startup_state(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv(CODEX_LEGACY_TUI_TRACKING_ENV_VAR, "1")
    env_file = tmp_path / "vars.env"
    env_file.write_text("OPENAI_API_KEY=sk-secret\n", encoding="utf-8")
    _write(tmp_path / "repo/roles/r/system-prompt.md", "prompt")
    home_path = tmp_path / "home"

    manifest = _manifest(
        tool="codex",
        executable="codex",
        home_env_var="CODEX_HOME",
        home_path=home_path,
        env_file=env_file,
        allowlisted_env_vars=["OPENAI_API_KEY"],
        launch_policy={"operator_prompt_mode": "as_is"},
    )

    role = load_role_package(tmp_path / "repo", "r")
    plan = build_launch_plan(
        LaunchPlanRequest(
            brain_manifest=manifest,
            role_package=role,
            backend="local_interactive",
            working_directory=tmp_path,
        )
    )

    assert plan.launch_policy_provenance is None
    assert not (home_path / "config.toml").exists()
    assert CODEX_LEGACY_TUI_TRACKING_WARNING in plan.metadata["codex_legacy_tui_tracking_warning"]


def test_build_launch_plan_local_interactive_codex_unattended_pretrusts_project(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv(CODEX_LEGACY_TUI_TRACKING_ENV_VAR, "1")
    env_file = tmp_path / "vars.env"
    env_file.write_text("OPENAI_API_KEY=sk-secret\n", encoding="utf-8")
    repo = tmp_path / "repo"
    _write(repo / "roles/r/system-prompt.md", "prompt")
    (repo / ".git").mkdir()
    workdir = repo / "src"
    workdir.mkdir()
    home_path = tmp_path / "home"

    def _fake_version(
        command: list[str],
        *,
        check: bool,
        capture_output: bool,
        text: bool,
    ) -> object:
        del check, capture_output, text
        return type(
            "_Completed",
            (),
            {"stdout": "codex-cli 0.170.0", "stderr": "", "args": command},
        )()

    monkeypatch.setattr(
        "houmao.agents.launch_policy.engine.subprocess.run",
        _fake_version,
    )

    manifest = _manifest(
        tool="codex",
        executable="codex",
        home_env_var="CODEX_HOME",
        home_path=home_path,
        env_file=env_file,
        allowlisted_env_vars=["OPENAI_API_KEY"],
        launch_policy={"operator_prompt_mode": "unattended"},
    )

    role = load_role_package(repo, "r")
    plan = build_launch_plan(
        LaunchPlanRequest(
            brain_manifest=manifest,
            role_package=role,
            backend="local_interactive",
            working_directory=workdir,
        )
    )
    payload = tomllib.loads((home_path / "config.toml").read_text(encoding="utf-8"))

    assert plan.launch_policy_provenance is not None
    assert plan.launch_policy_provenance.selected_strategy_id == "codex-unattended-0.170-plus"
    assert payload["projects"][str(repo.resolve())]["trust_level"] == "trusted"
    assert payload["notice"]["hide_full_access_warning"] is True
    assert payload["tui"]["show_tooltips"] is False
    assert CODEX_LEGACY_TUI_TRACKING_WARNING in plan.metadata["codex_legacy_tui_tracking_warning"]


def test_build_launch_plan_honors_process_env_strategy_override_without_projection(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    env_file = tmp_path / "vars.env"
    env_file.write_text("OPENAI_API_KEY=sk-secret\n", encoding="utf-8")
    _write(tmp_path / "repo/roles/r/system-prompt.md", "prompt")

    def _fake_version(
        command: list[str],
        *,
        check: bool,
        capture_output: bool,
        text: bool,
    ) -> object:
        del check, capture_output, text
        return type(
            "_Completed",
            (),
            {"stdout": "codex-cli 9.9.9", "stderr": "", "args": command},
        )()

    monkeypatch.setattr(
        "houmao.agents.launch_policy.engine.subprocess.run",
        _fake_version,
    )
    monkeypatch.setenv(
        "HOUMAO_LAUNCH_POLICY_OVERRIDE_STRATEGY",
        "codex-unattended-0.170-plus",
    )

    manifest = _manifest(
        tool="codex",
        executable="codex",
        home_env_var="CODEX_HOME",
        home_path=tmp_path / "home",
        env_file=env_file,
        allowlisted_env_vars=["OPENAI_API_KEY"],
        launch_policy={"operator_prompt_mode": "unattended"},
    )

    role = load_role_package(tmp_path / "repo", "r")
    plan = build_launch_plan(
        LaunchPlanRequest(
            brain_manifest=manifest,
            role_package=role,
            backend="codex_headless",
            working_directory=tmp_path,
        )
    )

    assert plan.launch_policy_provenance is not None
    assert plan.launch_policy_provenance.selection_source == "env_override"
    assert plan.launch_policy_provenance.override_env_var_name == (
        "HOUMAO_LAUNCH_POLICY_OVERRIDE_STRATEGY"
    )
    assert plan.env["OPENAI_API_KEY"] == "sk-secret"
    assert "HOUMAO_LAUNCH_POLICY_OVERRIDE_STRATEGY" not in plan.env
    assert "HOUMAO_LAUNCH_POLICY_OVERRIDE_STRATEGY" not in plan.env_var_names


def test_parse_allowlisted_env_selects_claude_model_selection_vars(
    tmp_path: Path,
) -> None:
    env_file = tmp_path / "vars.env"
    env_file.write_text(
        (
            "ANTHROPIC_MODEL=opus\n"
            "ANTHROPIC_SMALL_FAST_MODEL=claude-3-5-haiku-latest\n"
            "CLAUDE_CODE_SUBAGENT_MODEL=sonnet\n"
            "ANTHROPIC_DEFAULT_OPUS_MODEL=claude-opus-4-1-20250805\n"
            "UNALLOWLISTED=value\n"
        ),
        encoding="utf-8",
    )

    selected, selected_names = parse_allowlisted_env(
        env_file,
        [
            "ANTHROPIC_MODEL",
            "ANTHROPIC_SMALL_FAST_MODEL",
            "CLAUDE_CODE_SUBAGENT_MODEL",
            "ANTHROPIC_DEFAULT_OPUS_MODEL",
        ],
    )

    assert selected == {
        "ANTHROPIC_MODEL": "opus",
        "ANTHROPIC_SMALL_FAST_MODEL": "claude-3-5-haiku-latest",
        "CLAUDE_CODE_SUBAGENT_MODEL": "sonnet",
        "ANTHROPIC_DEFAULT_OPUS_MODEL": "claude-opus-4-1-20250805",
    }
    assert selected_names == [
        "ANTHROPIC_DEFAULT_OPUS_MODEL",
        "ANTHROPIC_MODEL",
        "ANTHROPIC_SMALL_FAST_MODEL",
        "CLAUDE_CODE_SUBAGENT_MODEL",
    ]


@pytest.mark.parametrize(
    ("tool", "backend", "launch_args", "expected_arg", "protocol_arg"),
    [
        ("codex", "codex_headless", ["--x"], "--x", "exec"),
        ("claude", "claude_headless", ["--x"], "--x", "-p"),
        ("kimi", "kimi_headless", ["--x"], "--x", "-p"),
    ],
)
def test_build_launch_plan_keeps_optional_args_separate_from_protocol_args(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    tool: str,
    backend: str,
    launch_args: list[str],
    expected_arg: str,
    protocol_arg: str,
) -> None:
    if tool == "kimi":
        _stub_tool_version(monkeypatch)
    env_file = tmp_path / "vars.env"
    env_file.write_text("A=1\n", encoding="utf-8")
    _write(tmp_path / "repo/roles/r/system-prompt.md", "prompt")

    manifest = _manifest(
        tool=tool,
        executable="tool",
        home_env_var="HOME_VAR",
        home_path=tmp_path / "home",
        env_file=env_file,
        allowlisted_env_vars=["A"],
        launch_args=launch_args,
    )

    role = load_role_package(tmp_path / "repo", "r")
    plan = build_launch_plan(
        LaunchPlanRequest(
            brain_manifest=manifest,
            role_package=role,
            backend=backend,  # type: ignore[arg-type]
            working_directory=tmp_path,
        )
    )

    assert expected_arg in plan.args
    protocol_args = plan.metadata["launch_overrides"]["backend_resolution"][
        "protocol_reserved_args"
    ]
    assert protocol_arg in protocol_args
    assert protocol_arg not in plan.args


def test_build_launch_plan_rejects_claude_reserved_headless_args(
    tmp_path: Path,
) -> None:
    env_file = tmp_path / "vars.env"
    env_file.write_text("A=1\n", encoding="utf-8")
    _write(tmp_path / "repo/roles/r/system-prompt.md", "prompt")

    manifest = _manifest(
        tool="claude",
        executable="claude",
        home_env_var="CLAUDE_CONFIG_DIR",
        home_path=tmp_path / "home",
        env_file=env_file,
        allowlisted_env_vars=["A"],
        launch_args=["-p", "--resume", "existing-session"],
    )

    role = load_role_package(tmp_path / "repo", "r")
    with pytest.raises(LaunchPlanError, match="backend-reserved argument"):
        build_launch_plan(
            LaunchPlanRequest(
                brain_manifest=manifest,
                role_package=role,
                backend="claude_headless",
                working_directory=tmp_path,
            )
        )


def test_build_launch_plan_rejects_codex_headless_reserved_args(
    tmp_path: Path,
) -> None:
    env_file = tmp_path / "vars.env"
    env_file.write_text("A=1\n", encoding="utf-8")
    _write(tmp_path / "repo/roles/r/system-prompt.md", "prompt")

    manifest = _manifest(
        tool="codex",
        executable="codex",
        home_env_var="CODEX_HOME",
        home_path=tmp_path / "home",
        env_file=env_file,
        allowlisted_env_vars=["A"],
        launch_args=["exec", "--json"],
    )

    role = load_role_package(tmp_path / "repo", "r")
    with pytest.raises(LaunchPlanError, match="backend-reserved argument"):
        build_launch_plan(
            LaunchPlanRequest(
                brain_manifest=manifest,
                role_package=role,
                backend="codex_headless",
                working_directory=tmp_path,
            )
        )


def test_build_launch_plan_codex_headless_sets_cli_mode_metadata(
    tmp_path: Path,
) -> None:
    env_file = tmp_path / "vars.env"
    env_file.write_text("A=1\n", encoding="utf-8")
    _write(tmp_path / "repo/roles/r/system-prompt.md", "prompt")
    manifest = _manifest(
        tool="codex",
        executable="codex",
        home_env_var="CODEX_HOME",
        home_path=tmp_path / "home",
        env_file=env_file,
        allowlisted_env_vars=["A"],
        launch_args=["--x"],
    )
    role = load_role_package(tmp_path / "repo", "r")
    plan = build_launch_plan(
        LaunchPlanRequest(
            brain_manifest=manifest,
            role_package=role,
            backend="codex_headless",
            working_directory=tmp_path,
        )
    )

    assert "app-server" not in plan.args
    assert plan.metadata["codex_headless_cli_mode"] == "exec_json_resume"
    assert plan.metadata["headless_output_format"] == "stream-json"
    assert plan.metadata["headless_display_style"] == "plain"
    assert plan.metadata["headless_display_detail"] == "concise"


@pytest.mark.parametrize("backend", ["local_interactive", "codex_headless"])
def test_build_launch_plan_adds_codex_cli_preference_overrides(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    backend: str,
) -> None:
    if backend == "local_interactive":
        monkeypatch.setenv(CODEX_LEGACY_TUI_TRACKING_ENV_VAR, "1")
    env_file = tmp_path / "vars.env"
    env_file.write_text("OPENAI_API_KEY=sk-secret\n", encoding="utf-8")
    _write(tmp_path / ".codex/config.toml", 'model_reasoning_effort = "xhigh"\n')
    _write(tmp_path / "repo/roles/r/system-prompt.md", "prompt")
    manifest = _manifest(
        tool="codex",
        executable="codex",
        home_env_var="CODEX_HOME",
        home_path=tmp_path / "home",
        env_file=env_file,
        allowlisted_env_vars=["OPENAI_API_KEY"],
        launch_args=["--x"],
    )
    manifest["runtime"]["launch_contract"]["model_selection"] = {
        "codex_cli_config_overrides": {
            "args": [
                '--config=model="gpt-5.4"',
                '--config=model_reasoning_effort="low"',
            ],
            "overrides": [],
        }
    }
    role = load_role_package(tmp_path / "repo", "r")

    plan = build_launch_plan(
        LaunchPlanRequest(
            brain_manifest=manifest,
            role_package=role,
            backend=backend,  # type: ignore[arg-type]
            working_directory=tmp_path,
        )
    )

    assert plan.args[-2:] == [
        '--config=model="gpt-5.4"',
        '--config=model_reasoning_effort="low"',
    ]
    assert plan.metadata["launch_overrides"]["backend_resolution"]["codex_cli_config_args"] == [
        '--config=model="gpt-5.4"',
        '--config=model_reasoning_effort="low"',
    ]


@pytest.mark.parametrize("backend", ["local_interactive", "claude_headless"])
def test_build_launch_plan_adds_claude_model_selection_cli_args(
    tmp_path: Path,
    backend: str,
) -> None:
    env_file = tmp_path / "vars.env"
    env_file.write_text("ANTHROPIC_API_KEY=sk-secret\n", encoding="utf-8")
    _write(tmp_path / "repo/roles/r/system-prompt.md", "prompt")
    manifest = _manifest(
        tool="claude",
        executable="claude",
        home_env_var="CLAUDE_CONFIG_DIR",
        home_path=tmp_path / "home",
        env_file=env_file,
        allowlisted_env_vars=["ANTHROPIC_API_KEY"],
        launch_args=["--x"],
    )
    manifest["runtime"]["launch_contract"]["model_selection"] = {
        "resolved": {
            "effective": {"name": "sonnet", "reasoning": {"level": 3}},
            "sources": {"name": "source_launch", "reasoning_level": "source_launch"},
        },
        "provider_cli_args": {
            "tool": "claude",
            "args": ["--model", "sonnet", "--effort", "high"],
        },
    }
    role = load_role_package(tmp_path / "repo", "r")

    plan = build_launch_plan(
        LaunchPlanRequest(
            brain_manifest=manifest,
            role_package=role,
            backend=backend,  # type: ignore[arg-type]
            working_directory=tmp_path,
        )
    )

    assert plan.args[-4:] == ["--model", "sonnet", "--effort", "high"]
    assert plan.metadata["launch_overrides"]["backend_resolution"][
        "provider_model_selection_cli_args"
    ] == ["--model", "sonnet", "--effort", "high"]


def test_build_launch_plan_local_interactive_kimi_projects_tui_model_and_env(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    _stub_tool_version(monkeypatch)
    env_file = tmp_path / "vars.env"
    env_file.write_text("\n", encoding="utf-8")
    _write(tmp_path / "repo/roles/r/system-prompt.md", "prompt")
    manifest = _manifest(
        tool="kimi",
        executable="kimi",
        home_env_var="KIMI_CODE_HOME",
        home_path=tmp_path / "home",
        env_file=env_file,
        allowlisted_env_vars=[],
        launch_args=["--temperature", "0"],
    )
    manifest["runtime"]["launch_contract"]["model_selection"] = {
        "resolved": {
            "effective": {"name": "kimi-code/kimi-for-coding"},
            "sources": {"name": "source_launch"},
        },
        "provider_cli_args": {
            "tool": "kimi",
            "args": ["--model", "kimi-code/kimi-for-coding"],
        },
    }
    role = load_role_package(tmp_path / "repo", "r")

    plan = build_launch_plan(
        LaunchPlanRequest(
            brain_manifest=manifest,
            role_package=role,
            backend="local_interactive",
            working_directory=tmp_path,
        )
    )

    assert plan.role_injection.method == "native_home_system_prompt"
    assert (tmp_path / "home/SYSTEM.md").read_text(encoding="utf-8") == (
        "${base_prompt}\n\nprompt\n"
    )
    assert plan.env["KIMI_CODE_LEGACY_FLAG"] == "0"
    assert plan.env["KIMI_CODE_NO_AUTO_UPDATE"] == "1"
    assert "KIMI_CODE_NO_AUTO_UPDATE" in plan.env_var_names
    assert plan.args == ["--temperature", "0", "--model", "kimi-code/kimi-for-coding"]
    assert "--skills-dir" not in plan.args
    assert plan.metadata["launch_overrides"]["backend_resolution"][
        "provider_model_selection_cli_args"
    ] == ["--model", "kimi-code/kimi-for-coding"]
    assert "kimi_tui_auto_mode_refresh" not in plan.metadata


@pytest.mark.parametrize(
    ("policy", "authored", "permission", "permission_args"),
    [
        ("unattended", {}, "auto", ["--auto"]),
        ("as_is", {"permission_mode": "yolo"}, "yolo", ["--yolo"]),
        ("as_is", {"permission_mode": "manual"}, "manual", []),
    ],
)
def test_build_launch_plan_local_interactive_kimi_applies_resolved_mode(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    policy: str,
    authored: dict[str, str],
    permission: str,
    permission_args: list[str],
) -> None:
    env_file = tmp_path / "vars.env"
    env_file.write_text("\n", encoding="utf-8")
    _write(tmp_path / "repo/roles/r/system-prompt.md", "prompt")
    home_path = tmp_path / "home"
    _write(
        home_path / "config.toml",
        'default_permission_mode = "manual"\nextra_skill_dirs = ["/project/skills"]\n',
    )

    _stub_tool_version(monkeypatch)

    manifest = _manifest(
        tool="kimi",
        executable="kimi",
        home_env_var="KIMI_CODE_HOME",
        home_path=home_path,
        env_file=env_file,
        allowlisted_env_vars=[],
        launch_args=["--model", "caller-model"],
        launch_policy={"operator_prompt_mode": policy},
    )
    manifest["runtime"]["launch_contract"]["tool_params"] = {
        "layers": {"direct": authored},
        "effective": authored,
    }
    manifest["runtime"]["launch_contract"]["model_selection"] = {
        "resolved": {
            "effective": {"name": "kimi-code/kimi-for-coding"},
            "sources": {"name": "source_launch"},
        },
        "provider_cli_args": {
            "tool": "kimi",
            "args": ["--model", "kimi-code/kimi-for-coding"],
        },
    }
    role = load_role_package(tmp_path / "repo", "r")

    plan = build_launch_plan(
        LaunchPlanRequest(
            brain_manifest=manifest,
            role_package=role,
            backend="local_interactive",
            working_directory=tmp_path,
        )
    )
    payload = tomllib.loads((home_path / "config.toml").read_text(encoding="utf-8"))
    assert plan.args == [*permission_args, "--model", "kimi-code/kimi-for-coding"]
    assert plan.role_injection.method == "native_home_system_prompt"
    assert plan.role_injection.bootstrap_message is None
    assert (home_path / "SYSTEM.md").read_text(encoding="utf-8") == ("${base_prompt}\n\nprompt\n")
    assert (plan.launch_policy_provenance is not None) == (policy == "unattended")
    assert plan.metadata["native_system_prompt"]["validation"] == "passed"
    assert plan.metadata["native_system_prompt"]["relative_path"] == "SYSTEM.md"
    assert plan.metadata["native_system_prompt"]["supported_versions"] == ">=2.1.1"
    assert "kimi_tui_auto_mode_refresh" not in plan.metadata
    assert plan.metadata["kimi_tui"]["permission_mode"] == permission
    assert payload["default_permission_mode"] == permission
    assert payload["extra_skill_dirs"] == ["/project/skills"]


def test_build_launch_plan_kimi_headless_unattended_uses_native_prompt_without_chat_bootstrap(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    env_file = tmp_path / "vars.env"
    env_file.write_text("\n", encoding="utf-8")
    _write(tmp_path / "repo/roles/r/system-prompt.md", "prompt")
    home_path = tmp_path / "home"
    _write(home_path / "config.toml", 'default_model = "kimi-code/default"\n')

    _stub_tool_version(monkeypatch)

    manifest = _manifest(
        tool="kimi",
        executable="kimi",
        home_env_var="KIMI_CODE_HOME",
        home_path=home_path,
        env_file=env_file,
        allowlisted_env_vars=[],
        launch_policy={"operator_prompt_mode": "unattended"},
    )
    role = load_role_package(tmp_path / "repo", "r")

    plan = build_launch_plan(
        LaunchPlanRequest(
            brain_manifest=manifest,
            role_package=role,
            backend="kimi_headless",
            working_directory=tmp_path,
        )
    )
    assert plan.role_injection.method == "native_home_system_prompt"
    assert plan.role_injection.prompt == "prompt"
    assert plan.role_injection.bootstrap_message is None
    assert (home_path / "SYSTEM.md").read_text(encoding="utf-8") == ("${base_prompt}\n\nprompt\n")
    assert plan.metadata["native_system_prompt"]["state"] == "projected"
    assert plan.env["KIMI_CODE_LEGACY_FLAG"] == "0"


@pytest.mark.parametrize("policy", ["as_is", "unattended"])
def test_kimi_headless_rejects_incompatible_permission_before_start(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, policy: str
) -> None:
    """Refuse a permission mode that native prompt execution cannot honor."""

    _stub_tool_version(monkeypatch)
    env_file = tmp_path / "vars.env"
    _write(env_file, "")
    _write(tmp_path / "repo/roles/r/system-prompt.md", "prompt")
    home_path = tmp_path / "home"
    manifest = _manifest(
        tool="kimi",
        executable="kimi",
        home_env_var="KIMI_CODE_HOME",
        home_path=home_path,
        env_file=env_file,
        allowlisted_env_vars=[],
        launch_policy={"operator_prompt_mode": policy},
    )
    manifest["runtime"]["launch_contract"]["tool_params"] = {
        "layers": {"direct": {"permission_mode": "manual"}},
        "effective": {"permission_mode": "manual"},
    }
    expected = (
        r"kimi_headless.*permission_mode=auto.*permission_mode=manual.*as_is"
        if policy == "unattended"
        else r"permission_mode=manual.*kimi_headless"
    )
    with pytest.raises(LaunchPlanError, match=expected):
        build_launch_plan(
            LaunchPlanRequest(
                brain_manifest=manifest,
                role_package=load_role_package(tmp_path / "repo", "r"),
                backend="kimi_headless",
                working_directory=tmp_path,
            )
        )
    assert not (home_path / "SYSTEM.md").exists()
    assert not (home_path / "config.toml").exists()


def test_build_launch_plan_kimi_repairs_native_prompt_drift_before_provider_start(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    env_file = tmp_path / "vars.env"
    env_file.write_text("\n", encoding="utf-8")
    _write(tmp_path / "repo/roles/r/system-prompt.md", "prompt")
    home_path = tmp_path / "home"
    _write(home_path / "config.toml", 'default_model = "kimi-code/default"\n')
    _stub_tool_version(monkeypatch)
    manifest = _manifest(
        tool="kimi",
        executable="kimi",
        home_env_var="KIMI_CODE_HOME",
        home_path=home_path,
        env_file=env_file,
        allowlisted_env_vars=[],
        launch_policy={"operator_prompt_mode": "unattended"},
    )
    role = load_role_package(tmp_path / "repo", "r")
    request = LaunchPlanRequest(
        brain_manifest=manifest,
        role_package=role,
        backend="kimi_headless",
        working_directory=tmp_path,
    )

    build_launch_plan(request)
    (home_path / "SYSTEM.md").write_text("drifted\n", encoding="utf-8")
    repaired_plan = build_launch_plan(request)

    assert (home_path / "SYSTEM.md").read_text(encoding="utf-8") == ("${base_prompt}\n\nprompt\n")
    assert repaired_plan.metadata["native_system_prompt"]["changed"] is True
    assert repaired_plan.metadata["native_system_prompt"]["validation"] == "passed"


@pytest.mark.parametrize("backend", ["local_interactive", "kimi_headless"])
def test_build_launch_plan_kimi_unattended_preseeds_workspace_trust(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    backend: str,
) -> None:
    env_file = tmp_path / "vars.env"
    env_file.write_text("\n", encoding="utf-8")
    _write(tmp_path / "repo/roles/r/system-prompt.md", "prompt")
    home_path = tmp_path / "home"
    _write(home_path / "config.toml", 'default_model = "kimi-code/default"\n')
    _stub_tool_version(monkeypatch)
    manifest = _manifest(
        tool="kimi",
        executable="kimi",
        home_env_var="KIMI_CODE_HOME",
        home_path=home_path,
        env_file=env_file,
        allowlisted_env_vars=[],
        launch_policy={"operator_prompt_mode": "unattended"},
    )
    role = load_role_package(tmp_path / "repo", "r")

    plan = build_launch_plan(
        LaunchPlanRequest(
            brain_manifest=manifest,
            role_package=role,
            backend=backend,
            working_directory=tmp_path,
        )
    )

    expected_key = kimi_workdir_key(tmp_path.resolve())
    record_path = home_path / "workspace-trust" / expected_key
    assert record_path.is_file()
    payload = json.loads(record_path.read_text(encoding="utf-8"))
    assert payload["root"] == str(tmp_path.resolve())
    assert plan.metadata["workspace_trust"]["workspace_key"] == expected_key
    assert plan.metadata["workspace_trust"]["state"] == "projected"

    # Provider-start re-planning leaves a matching record untouched.
    replayed = build_launch_plan(
        LaunchPlanRequest(
            brain_manifest=manifest,
            role_package=role,
            backend=backend,
            working_directory=tmp_path,
        )
    )
    assert replayed.metadata["workspace_trust"]["state"] == "unchanged"

    # Relaunch into a different working directory asserts a second record.
    other_workdir = tmp_path / "elsewhere"
    other_workdir.mkdir()
    moved = build_launch_plan(
        LaunchPlanRequest(
            brain_manifest=manifest,
            role_package=role,
            backend=backend,
            working_directory=other_workdir,
        )
    )
    other_key = kimi_workdir_key(other_workdir.resolve())
    assert other_key != expected_key
    assert (home_path / "workspace-trust" / other_key).is_file()
    assert moved.metadata["workspace_trust"]["workspace_key"] == other_key


@pytest.mark.parametrize("backend", ["local_interactive", "kimi_headless"])
def test_build_launch_plan_kimi_as_is_does_not_preseed_workspace_trust(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    backend: str,
) -> None:
    env_file = tmp_path / "vars.env"
    env_file.write_text("\n", encoding="utf-8")
    _write(tmp_path / "repo/roles/r/system-prompt.md", "prompt")
    home_path = tmp_path / "home"
    _write(home_path / "config.toml", 'default_model = "kimi-code/default"\n')
    _stub_tool_version(monkeypatch)
    manifest = _manifest(
        tool="kimi",
        executable="kimi",
        home_env_var="KIMI_CODE_HOME",
        home_path=home_path,
        env_file=env_file,
        allowlisted_env_vars=[],
        launch_policy={"operator_prompt_mode": "as_is"},
    )
    role = load_role_package(tmp_path / "repo", "r")

    plan = build_launch_plan(
        LaunchPlanRequest(
            brain_manifest=manifest,
            role_package=role,
            backend=backend,
            working_directory=tmp_path,
        )
    )

    assert plan.role_injection.method == "native_home_system_prompt"
    assert "workspace_trust" not in plan.metadata
    assert not (home_path / "workspace-trust").exists()


@pytest.mark.parametrize(
    ("policy", "authored_mode", "expected_mode"),
    [("as_is", None, None), ("unattended", None, "auto"), ("as_is", "manual", "manual")],
)
@pytest.mark.parametrize("version", ["2.6.0", "2.7.2"])
@pytest.mark.parametrize(
    ("backend", "mode", "surface", "args"),
    [
        ("kimi_acp", "service", None, ["acp"]),
        (
            "kimi_web",
            "web",
            "web",
            ["web", "--no-open", "--host", "127.0.0.1", "--port", "0"],
        ),
    ],
)
def test_kimi_owned_plan_projects_private_inputs(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    policy: str,
    authored_mode: str | None,
    expected_mode: str | None,
    version: str,
    backend: Literal["kimi_acp", "kimi_web"],
    mode: str,
    surface: str | None,
    args: list[str],
) -> None:
    """Map configured models to the private home and pin the selected native executable."""

    _stub_tool_version(monkeypatch, version)
    _write(tmp_path / "repos/roles/r/system-prompt.md", "role marker")
    executable = tmp_path / "bin/kimi-selected"
    _write(executable, "#!/bin/sh\n")
    executable.chmod(0o700)
    selected = executable.with_name("kimi")
    selected.symlink_to(executable)
    home = tmp_path / "home"
    _write(
        home / "config.toml",
        'default_model = "existing"\ndefault_permission_mode = "yolo"\n'
        '[[hooks]]\nevent = "SessionStart"\ncommand = "test-command"\n'
        '[providers.test]\napi_key_env = "KIMI_MODEL_API_KEY"\n'
        '[models.existing]\nprovider = "test"\nmodel = "previous"\n'
        '[models.configured-model]\nprovider = "test"\nmodel = "configured"\n',
    )
    env_file = tmp_path / "vars.env"
    _write(env_file, "KIMI_MODEL_API_KEY=private-test-value\nKIMI_CODE_HOME=/wrong\n")
    request = _manifest(
        tool="kimi",
        executable=str(selected),
        home_env_var="KIMI_CODE_HOME",
        home_path=home,
        env_file=env_file,
        allowlisted_env_vars=["KIMI_MODEL_API_KEY", "KIMI_CODE_HOME"],
        launch_policy={"operator_prompt_mode": policy},
    )
    request["runtime"]["launch_contract"]["model_selection"] = {
        "provider_cli_args": {"tool": "kimi", "args": ["--model=configured-model"]}
    }
    if authored_mode is not None:
        request["runtime"]["launch_contract"]["tool_params"] = {
            "layers": {"direct": {"permission_mode": authored_mode}},
            "effective": {"permission_mode": authored_mode},
        }

    plan = build_launch_plan(
        LaunchPlanRequest(
            brain_manifest=request,
            role_package=load_role_package(tmp_path / "repos", "r"),
            backend=backend,
            working_directory=tmp_path,
        )
    )

    assert plan.args == args
    assert plan.executable == str(executable)
    assert plan.mode == mode
    assert plan.native_surface_kind == surface
    assert plan.env["KIMI_CODE_HOME"] == str(home)
    assert plan.env["KIMI_CODE_LEGACY_FLAG"] == "0"
    assert plan.env["KIMI_MODEL_API_KEY"] == "private-test-value"
    assert "private-test-value" not in json.dumps(plan.metadata)
    assert plan.metadata[backend] == {
        "detected_version": version,
        "operator_prompt_mode": policy,
        "configured_model": "configured-model",
        "permission_mode": expected_mode,
    }
    assert (home / "SYSTEM.md").read_text() == "${base_prompt}\n\nrole marker\n"
    config = tomllib.loads((home / "config.toml").read_text())
    assert config["default_model"] == "configured-model"
    assert config["default_permission_mode"] == (expected_mode or "yolo")
    assert config["hooks"] == [{"event": "SessionStart", "command": "test-command"}]


@pytest.mark.parametrize(
    ("auth_text", "allowlist", "env_records", "variable", "destination"),
    [
        ("KIMI_MODEL_NAME=hidden\n", [], {}, "KIMI_MODEL_NAME", "default_model"),
        (
            "KIMI_CODE_OAUTH_HOST=hidden\n",
            ["KIMI_CODE_OAUTH_HOST"],
            {},
            "KIMI_CODE_OAUTH_HOST",
            "oauth.oauth_host",
        ),
        ("", [], {"KIMI_DISABLE_TELEMETRY": "hidden"}, "KIMI_DISABLE_TELEMETRY", "telemetry"),
    ],
)
def test_kimi_launch_rejects_authored_toml_settings(
    tmp_path: Path,
    auth_text: str,
    allowlist: list[str],
    env_records: dict[str, str],
    variable: str,
    destination: str,
) -> None:
    """Reject retired bindings regardless of a persisted adapter's allowlist."""

    _write(tmp_path / "repo/roles/r/system-prompt.md", "prompt")
    env_file = tmp_path / "vars.env"
    _write(env_file, auth_text)
    manifest = _manifest(
        tool="kimi",
        executable="kimi",
        home_env_var="KIMI_CODE_HOME",
        home_path=tmp_path / "home",
        env_file=env_file,
        allowlisted_env_vars=allowlist,
        env_records=env_records,
    )
    with pytest.raises(LaunchPlanError, match=variable) as error:
        build_launch_plan(
            LaunchPlanRequest(
                brain_manifest=manifest,
                role_package=load_role_package(tmp_path / "repo", "r"),
                backend="kimi_headless",
                working_directory=tmp_path,
            )
        )
    assert destination in str(error.value)
    assert "hidden" not in str(error.value)


def test_kimi_launch_privately_delivers_sampling_and_rejects_one_shot_toml_fields(
    tmp_path: Path,
) -> None:
    """Filter unused API keys and reject config-owned one-off settings."""

    _write(tmp_path / "repo/roles/r/system-prompt.md", "prompt")
    env_file = tmp_path / "vars.env"
    _write(env_file, "KIMI_MODEL_API_KEY=unused-key\nKIMI_MODEL_TEMPERATURE=0.25\n")
    home = tmp_path / "home"
    _write(home / "config.toml", '[providers.test]\napi_key = "private-inline-value"\n')
    manifest = _manifest(
        tool="kimi",
        executable="kimi",
        home_env_var="KIMI_CODE_HOME",
        home_path=home,
        env_file=env_file,
        allowlisted_env_vars=["KIMI_MODEL_API_KEY", "KIMI_MODEL_TEMPERATURE"],
    )
    plan = build_launch_plan(
        LaunchPlanRequest(
            brain_manifest=manifest,
            role_package=load_role_package(tmp_path / "repo", "r"),
            backend="kimi_headless",
            working_directory=tmp_path,
        )
    )
    assert plan.env["KIMI_MODEL_TEMPERATURE"] == "0.25"
    assert "KIMI_MODEL_TEMPERATURE" in plan.private_env_var_names
    assert "KIMI_MODEL_API_KEY" not in plan.env
    assert "KIMI_MODEL_API_KEY" not in plan.env_var_names
    assert "private-inline-value" not in json.dumps(plan.metadata)
    with pytest.raises(SessionManifestError, match=r"loop_control\.max_steps_per_turn") as error:
        _launch_plan_with_transient_env_overrides(
            plan,
            env_overrides={"KIMI_LOOP_MAX_STEPS_PER_TURN": "unpublished-value"},
        )
    assert "unpublished-value" not in str(error.value)


@pytest.mark.parametrize(
    ("raw_args", "problem"),
    [([], r"kimi_acp.*requires version >=2\.6\.0"), (["--model", "x"], "rejects raw launch")],
)
@pytest.mark.parametrize("policy", ["as_is", "unattended"])
def test_kimi_acp_refuses_unqualified_launch_before_home_projection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, raw_args: list[str], problem: str, policy: str
) -> None:
    """Reject unsupported builds and raw ACP controls before changing native home state."""

    _stub_tool_version(monkeypatch, "2.5.0")
    monkeypatch.setenv("HOUMAO_LAUNCH_POLICY_OVERRIDE_STRATEGY", "kimi-acp-unattended-2.6.0")
    _write(tmp_path / "repo/roles/r/system-prompt.md", "role")
    env_file = tmp_path / "vars.env"
    _write(env_file, "")
    executable = tmp_path / "kimi"
    _write(executable, "#!/bin/sh\n")
    executable.chmod(0o700)
    home = tmp_path / "home"
    request = _manifest(
        tool="kimi",
        executable=str(executable),
        home_env_var="KIMI_CODE_HOME",
        home_path=home,
        env_file=env_file,
        allowlisted_env_vars=[],
        launch_args=raw_args,
        launch_policy={"operator_prompt_mode": policy},
    )
    with pytest.raises(LaunchPlanError, match=problem):
        build_launch_plan(
            LaunchPlanRequest(
                brain_manifest=request,
                role_package=load_role_package(tmp_path / "repo", "r"),
                backend="kimi_acp",
                working_directory=tmp_path,
            )
        )
    assert not (home / "SYSTEM.md").exists()
    assert not (home / "config.toml").exists()


def test_build_launch_plan_replaces_conflicting_claude_adapter_model_selection_args(
    tmp_path: Path,
) -> None:
    env_file = tmp_path / "vars.env"
    env_file.write_text("ANTHROPIC_API_KEY=sk-secret\n", encoding="utf-8")
    _write(tmp_path / "repo/roles/r/system-prompt.md", "prompt")
    manifest = _manifest(
        tool="claude",
        executable="claude",
        home_env_var="CLAUDE_CONFIG_DIR",
        home_path=tmp_path / "home",
        env_file=env_file,
        allowlisted_env_vars=["ANTHROPIC_API_KEY"],
        launch_args=["--model", "opus", "--effort", "low", "--x"],
    )
    manifest["runtime"]["launch_contract"]["model_selection"] = {
        "resolved": {
            "effective": {"name": "sonnet", "reasoning": {"level": 3}},
            "sources": {"name": "source_launch", "reasoning_level": "source_launch"},
        },
        "provider_cli_args": {
            "tool": "claude",
            "args": ["--model", "sonnet", "--effort", "high"],
        },
    }
    role = load_role_package(tmp_path / "repo", "r")

    plan = build_launch_plan(
        LaunchPlanRequest(
            brain_manifest=manifest,
            role_package=role,
            backend="claude_headless",
            working_directory=tmp_path,
        )
    )

    assert plan.args == ["--x", "--model", "sonnet", "--effort", "high"]


def test_build_launch_plan_preserves_direct_claude_launch_args_over_source_defaults(
    tmp_path: Path,
) -> None:
    env_file = tmp_path / "vars.env"
    env_file.write_text("ANTHROPIC_API_KEY=sk-secret\n", encoding="utf-8")
    _write(tmp_path / "repo/roles/r/system-prompt.md", "prompt")
    manifest = _manifest(
        tool="claude",
        executable="claude",
        home_env_var="CLAUDE_CONFIG_DIR",
        home_path=tmp_path / "home",
        env_file=env_file,
        allowlisted_env_vars=["ANTHROPIC_API_KEY"],
        launch_args=["--x"],
        direct_overrides={
            "args": {
                "mode": "append",
                "values": ["--model", "opus", "--effort", "low"],
            }
        },
    )
    manifest["runtime"]["launch_contract"]["model_selection"] = {
        "resolved": {
            "effective": {"name": "sonnet", "reasoning": {"level": 3}},
            "sources": {"name": "source_launch", "reasoning_level": "source_launch"},
        },
        "provider_cli_args": {
            "tool": "claude",
            "args": ["--model", "sonnet", "--effort", "high"],
        },
    }
    role = load_role_package(tmp_path / "repo", "r")

    plan = build_launch_plan(
        LaunchPlanRequest(
            brain_manifest=manifest,
            role_package=role,
            backend="claude_headless",
            working_directory=tmp_path,
        )
    )

    assert plan.args == ["--x", "--model", "opus", "--effort", "low"]
    assert (
        "provider_model_selection_cli_args"
        not in plan.metadata["launch_overrides"]["backend_resolution"]
    )


@pytest.mark.parametrize(
    ("tool", "expected"),
    [
        ("codex", "shadow_only"),
        ("claude", "shadow_only"),
    ],
)
def test_resolve_cao_parsing_mode_uses_tool_defaults(tool: str, expected: str) -> None:
    assert (
        resolve_cao_parsing_mode(
            tool=tool,
            requested_mode=None,
            configured_mode=None,
        )
        == expected
    )


def test_resolve_cao_parsing_mode_rejects_unknown_value() -> None:
    with pytest.raises(LaunchPlanError, match="Unsupported CAO parsing mode"):
        resolve_cao_parsing_mode(
            tool="codex",
            requested_mode="hybrid",
            configured_mode=None,
        )


def test_resolve_cao_parsing_mode_accepts_explicit_cao_only_without_shadow_parser_support() -> None:
    assert (
        resolve_cao_parsing_mode(
            tool="unknown",
            requested_mode="cao_only",
            configured_mode=None,
        )
        == "cao_only"
    )


def test_resolve_cao_parsing_mode_rejects_shadow_only_without_shadow_parser_support() -> None:
    with pytest.raises(LaunchPlanError, match="no runtime shadow parser is available"):
        resolve_cao_parsing_mode(
            tool="unknown",
            requested_mode="shadow_only",
            configured_mode=None,
        )


@pytest.mark.parametrize(
    ("tool", "expected"),
    [
        ("claude", True),
        ("codex", True),
        ("unknown", False),
    ],
)
def test_tool_supports_cao_shadow_parser(tool: str, expected: bool) -> None:
    assert tool_supports_cao_shadow_parser(tool) is expected


def test_build_launch_plan_records_configured_cao_parsing_mode(tmp_path: Path) -> None:
    env_file = tmp_path / "vars.env"
    env_file.write_text("OPENAI_API_KEY=sk-secret\n", encoding="utf-8")
    _write(tmp_path / "repo/roles/r/system-prompt.md", "prompt")

    manifest = _manifest(
        tool="codex",
        executable="codex",
        home_env_var="CODEX_HOME",
        home_path=tmp_path / "home",
        env_file=env_file,
        allowlisted_env_vars=["OPENAI_API_KEY"],
        runtime_extra={"cao": {"parsing_mode": "shadow_only"}},
    )

    role = load_role_package(tmp_path / "repo", "r")
    plan = build_launch_plan(
        LaunchPlanRequest(
            brain_manifest=manifest,
            role_package=role,
            backend="cao_rest",
            working_directory=tmp_path,
        )
    )

    assert configured_cao_parsing_mode(plan) == "shadow_only"


def test_build_launch_plan_rejects_unknown_cao_parsing_mode(tmp_path: Path) -> None:
    env_file = tmp_path / "vars.env"
    env_file.write_text("OPENAI_API_KEY=sk-secret\n", encoding="utf-8")
    _write(tmp_path / "repo/roles/r/system-prompt.md", "prompt")

    manifest = _manifest(
        tool="codex",
        executable="codex",
        home_env_var="CODEX_HOME",
        home_path=tmp_path / "home",
        env_file=env_file,
        allowlisted_env_vars=["OPENAI_API_KEY"],
        runtime_extra={"cao_parsing_mode": "hybrid"},
    )

    role = load_role_package(tmp_path / "repo", "r")
    with pytest.raises(LaunchPlanError, match="Unsupported CAO parsing mode"):
        build_launch_plan(
            LaunchPlanRequest(
                brain_manifest=manifest,
                role_package=role,
                backend="cao_rest",
                working_directory=tmp_path,
            )
        )


def test_build_launch_plan_records_shadow_stall_policy_config(tmp_path: Path) -> None:
    env_file = tmp_path / "vars.env"
    env_file.write_text("OPENAI_API_KEY=sk-secret\n", encoding="utf-8")
    _write(tmp_path / "repo/roles/r/system-prompt.md", "prompt")

    manifest = _manifest(
        tool="codex",
        executable="codex",
        home_env_var="CODEX_HOME",
        home_path=tmp_path / "home",
        env_file=env_file,
        allowlisted_env_vars=["OPENAI_API_KEY"],
        runtime_extra={
            "cao": {
                "parsing_mode": "shadow_only",
                "shadow": {
                    "unknown_to_stalled_timeout_seconds": 7,
                    "completion_stability_seconds": 1.5,
                    "stalled_is_terminal": True,
                },
            }
        },
    )

    role = load_role_package(tmp_path / "repo", "r")
    plan = build_launch_plan(
        LaunchPlanRequest(
            brain_manifest=manifest,
            role_package=role,
            backend="cao_rest",
            working_directory=tmp_path,
        )
    )

    assert configured_cao_shadow_policy(plan) == {
        "unknown_to_stalled_timeout_seconds": 7.0,
        "completion_stability_seconds": 1.5,
        "stalled_is_terminal": True,
    }


def test_build_launch_plan_rejects_invalid_shadow_unknown_timeout(tmp_path: Path) -> None:
    env_file = tmp_path / "vars.env"
    env_file.write_text("OPENAI_API_KEY=sk-secret\n", encoding="utf-8")
    _write(tmp_path / "repo/roles/r/system-prompt.md", "prompt")

    manifest = _manifest(
        tool="codex",
        executable="codex",
        home_env_var="CODEX_HOME",
        home_path=tmp_path / "home",
        env_file=env_file,
        allowlisted_env_vars=["OPENAI_API_KEY"],
        runtime_extra={
            "cao": {
                "shadow": {
                    "unknown_to_stalled_timeout_seconds": 0,
                }
            }
        },
    )

    role = load_role_package(tmp_path / "repo", "r")
    with pytest.raises(LaunchPlanError, match="must be > 0"):
        build_launch_plan(
            LaunchPlanRequest(
                brain_manifest=manifest,
                role_package=role,
                backend="cao_rest",
                working_directory=tmp_path,
            )
        )


def test_build_launch_plan_rejects_invalid_shadow_terminality_type(
    tmp_path: Path,
) -> None:
    env_file = tmp_path / "vars.env"
    env_file.write_text("OPENAI_API_KEY=sk-secret\n", encoding="utf-8")
    _write(tmp_path / "repo/roles/r/system-prompt.md", "prompt")

    manifest = _manifest(
        tool="codex",
        executable="codex",
        home_env_var="CODEX_HOME",
        home_path=tmp_path / "home",
        env_file=env_file,
        allowlisted_env_vars=["OPENAI_API_KEY"],
        runtime_extra={
            "cao": {
                "shadow": {
                    "unknown_to_stalled_timeout_seconds": 5,
                    "stalled_is_terminal": "yes",
                }
            }
        },
    )

    role = load_role_package(tmp_path / "repo", "r")
    with pytest.raises(LaunchPlanError, match="Expected boolean"):
        build_launch_plan(
            LaunchPlanRequest(
                brain_manifest=manifest,
                role_package=role,
                backend="cao_rest",
                working_directory=tmp_path,
            )
        )


def test_build_launch_plan_rejects_invalid_completion_stability_timeout(tmp_path: Path) -> None:
    env_file = tmp_path / "vars.env"
    env_file.write_text("OPENAI_API_KEY=sk-secret\n", encoding="utf-8")
    _write(tmp_path / "repo/roles/r/system-prompt.md", "prompt")

    manifest = _manifest(
        tool="codex",
        executable="codex",
        home_env_var="CODEX_HOME",
        home_path=tmp_path / "home",
        env_file=env_file,
        allowlisted_env_vars=["OPENAI_API_KEY"],
        runtime_extra={
            "cao": {
                "shadow": {
                    "completion_stability_seconds": 0,
                }
            }
        },
    )

    role = load_role_package(tmp_path / "repo", "r")
    with pytest.raises(LaunchPlanError, match="must be > 0"):
        build_launch_plan(
            LaunchPlanRequest(
                brain_manifest=manifest,
                role_package=role,
                backend="cao_rest",
                working_directory=tmp_path,
            )
        )


def test_build_launch_plan_rejects_invalid_completion_stability_type(tmp_path: Path) -> None:
    env_file = tmp_path / "vars.env"
    env_file.write_text("OPENAI_API_KEY=sk-secret\n", encoding="utf-8")
    _write(tmp_path / "repo/roles/r/system-prompt.md", "prompt")

    manifest = _manifest(
        tool="codex",
        executable="codex",
        home_env_var="CODEX_HOME",
        home_path=tmp_path / "home",
        env_file=env_file,
        allowlisted_env_vars=["OPENAI_API_KEY"],
        runtime_extra={
            "cao": {
                "shadow": {
                    "completion_stability_seconds": "fast",
                }
            }
        },
    )

    role = load_role_package(tmp_path / "repo", "r")
    with pytest.raises(LaunchPlanError, match="Expected number"):
        build_launch_plan(
            LaunchPlanRequest(
                brain_manifest=manifest,
                role_package=role,
                backend="cao_rest",
                working_directory=tmp_path,
            )
        )


def test_build_launch_plan_resolves_claude_typed_launch_param(tmp_path: Path) -> None:
    env_file = tmp_path / "vars.env"
    env_file.write_text("ANTHROPIC_API_KEY=sk-secret\n", encoding="utf-8")
    _write(tmp_path / "repo/roles/r/system-prompt.md", "prompt")

    manifest = _manifest(
        tool="claude",
        executable="claude",
        home_env_var="CLAUDE_CONFIG_DIR",
        home_path=tmp_path / "home",
        env_file=env_file,
        allowlisted_env_vars=["ANTHROPIC_API_KEY"],
        tool_params={"include_partial_messages": True},
    )

    role = load_role_package(tmp_path / "repo", "r")
    plan = build_launch_plan(
        LaunchPlanRequest(
            brain_manifest=manifest,
            role_package=role,
            backend="claude_headless",
            working_directory=tmp_path,
        )
    )

    assert "--include-partial-messages" in plan.args
    assert "-p" not in plan.args
    assert plan.metadata["launch_overrides"]["backend_resolution"]["translated_args"] == [
        "--include-partial-messages"
    ]


def test_build_launch_plan_local_interactive_uses_raw_launch_surface(tmp_path: Path) -> None:
    env_file = tmp_path / "vars.env"
    env_file.write_text("ANTHROPIC_API_KEY=sk-secret\n", encoding="utf-8")
    _write(tmp_path / "repo/roles/r/system-prompt.md", "prompt")

    manifest = _manifest(
        tool="claude",
        executable="claude",
        home_env_var="CLAUDE_CONFIG_DIR",
        home_path=tmp_path / "home",
        env_file=env_file,
        allowlisted_env_vars=["ANTHROPIC_API_KEY"],
        tool_params={"include_partial_messages": False},
    )

    role = load_role_package(tmp_path / "repo", "r")
    plan = build_launch_plan(
        LaunchPlanRequest(
            brain_manifest=manifest,
            role_package=role,
            backend="local_interactive",
            working_directory=tmp_path,
        )
    )

    assert plan.role_injection.method == "native_append_system_prompt"
    assert "--include-partial-messages" not in plan.args
    assert plan.metadata["launch_overrides"]["backend_resolution"]["backend"] == "raw_launch"
    assert plan.metadata["launch_overrides"]["backend_resolution"]["protocol_reserved_args"] == []


def test_build_launch_plan_rejects_codex_partial_streaming_tool_param(tmp_path: Path) -> None:
    env_file = tmp_path / "vars.env"
    env_file.write_text("OPENAI_API_KEY=sk-secret\n", encoding="utf-8")
    _write(tmp_path / "repo/roles/r/system-prompt.md", "prompt")

    manifest = _manifest(
        tool="codex",
        executable="codex",
        home_env_var="CODEX_HOME",
        home_path=tmp_path / "home",
        env_file=env_file,
        allowlisted_env_vars=["OPENAI_API_KEY"],
        tool_params={"include_partial_messages": True},
    )

    role = load_role_package(tmp_path / "repo", "r")
    with pytest.raises(LaunchPlanError, match="Extra inputs are not permitted"):
        build_launch_plan(
            LaunchPlanRequest(
                brain_manifest=manifest,
                role_package=role,
                backend="codex_headless",
                working_directory=tmp_path,
            )
        )


def test_build_launch_plan_rejects_cao_backend_when_it_cannot_honor_overrides(
    tmp_path: Path,
) -> None:
    env_file = tmp_path / "vars.env"
    env_file.write_text("ANTHROPIC_API_KEY=sk-secret\n", encoding="utf-8")
    _write(tmp_path / "repo/roles/r/system-prompt.md", "prompt")

    manifest = _manifest(
        tool="claude",
        executable="claude",
        home_env_var="CLAUDE_CONFIG_DIR",
        home_path=tmp_path / "home",
        env_file=env_file,
        allowlisted_env_vars=["ANTHROPIC_API_KEY"],
        tool_params={"include_partial_messages": True},
    )

    role = load_role_package(tmp_path / "repo", "r")
    with pytest.raises(LaunchPlanError, match="cannot honor launch overrides"):
        build_launch_plan(
            LaunchPlanRequest(
                brain_manifest=manifest,
                role_package=role,
                backend="cao_rest",
                working_directory=tmp_path,
            )
        )


def test_build_launch_plan_rejects_schema_version_1_manifest(tmp_path: Path) -> None:
    env_file = tmp_path / "vars.env"
    env_file.write_text("OPENAI_API_KEY=sk-secret\n", encoding="utf-8")
    _write(tmp_path / "repo/roles/r/system-prompt.md", "prompt")

    manifest = _manifest(
        tool="codex",
        executable="codex",
        home_env_var="CODEX_HOME",
        home_path=tmp_path / "home",
        env_file=env_file,
        allowlisted_env_vars=["OPENAI_API_KEY"],
    )
    manifest["schema_version"] = 1

    role = load_role_package(tmp_path / "repo", "r")
    with pytest.raises(LaunchPlanError, match="Rebuild the affected brain home"):
        build_launch_plan(
            LaunchPlanRequest(
                brain_manifest=manifest,
                role_package=role,
                backend="codex_headless",
                working_directory=tmp_path,
            )
        )


@pytest.mark.parametrize("policy", ["unattended", "as_is"])
@pytest.mark.parametrize("version", ["0.170.0", "0.173.0"])
def test_build_codex_app_server_tui_launch_plan_owns_unix_socket_and_tui_attach(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    policy: str,
    version: str,
) -> None:
    """Compose a structured Codex TUI plan with private CODEX_HOME, unix:// app-server, and TUI attach metadata."""

    monkeypatch.delenv(CODEX_LEGACY_TUI_TRACKING_ENV_VAR, raising=False)
    _stub_tool_version(monkeypatch, version)
    executable = tmp_path / "bin/codex-selected"
    _write(executable, "#!/bin/sh\n")
    executable.chmod(0o700)
    repo_root = tmp_path / "untrusted-repo"
    (repo_root / ".git").mkdir(parents=True)
    nested_workdir = repo_root / "src/pkg"
    nested_workdir.mkdir(parents=True)
    home = tmp_path / "home"
    _write(
        home / "config.toml",
        'model = "gpt-5.3-codex"\n'
        'model_reasoning_effort = "low"\n'
        'model_provider = "selected"\n\n'
        "[model_providers.selected]\n"
        'base_url = "https://provider.example/v1"\n'
        'env_key = "OPENAI_API_KEY"\n'
        "requires_openai_auth = false\n"
        'wire_api = "responses"\n',
    )
    env_file = tmp_path / "vars.env"
    _write(env_file, "OPENAI_API_KEY=sk-test-private\n")
    _write(tmp_path / "roles/test-role/system-prompt.md", "native role")
    manifest = _manifest(
        tool="codex",
        executable=str(executable),
        home_env_var="CODEX_HOME",
        home_path=home,
        env_file=env_file,
        allowlisted_env_vars=["OPENAI_API_KEY", "CODEX_HOME"],
        launch_policy={"operator_prompt_mode": policy},
    )
    manifest["runtime"]["launch_contract"]["model_selection"] = {
        "codex_cli_config_overrides": {
            "args": ['--config=model="gpt-5.4"'],
            "overrides": [],
        }
    }
    (home / "auth.json").unlink()

    plan = build_launch_plan(
        LaunchPlanRequest(
            brain_manifest=manifest,
            role_package=load_role_package(tmp_path, "test-role"),
            backend="codex_app_server_tui",
            working_directory=nested_workdir,
        )
    )

    assert plan.mode == "tui"
    assert plan.backend == "codex_app_server_tui"
    assert plan.native_surface_kind == "terminal"
    assert plan.executable == str(executable.resolve())
    assert plan.args == ["app-server", "--listen", "unix://"]
    assert plan.home_env_var == "CODEX_HOME"
    assert plan.home_path == home.resolve()
    assert plan.env["CODEX_HOME"] == str(home.resolve())
    assert plan.env["OPENAI_API_KEY"] == "sk-test-private"
    redacted = plan.redacted_payload()
    assert "sk-test-private" not in str(redacted)
    validated_payload = LaunchPlanPayloadV1.model_validate(redacted)
    assert validated_payload.mode == "tui"
    assert validated_payload.native_surface_kind == "terminal"
    assert validated_payload.backend == "codex_app_server_tui"
    assert plan.role_injection.method == "native_developer_instructions"
    assert plan.role_injection.prompt == "native role"

    app_server_meta = plan.metadata["codex_app_server"]
    assert app_server_meta["detected_version"] == version
    assert app_server_meta["operator_prompt_mode"] == policy
    assert app_server_meta["multi_client"] is True
    assert app_server_meta["listen_url"] == "unix://"
    assert app_server_meta["thread_config"]["model_reasoning_effort"] == "low"
    assert app_server_meta["thread_config"]["model_providers.selected.wire_api"] == "responses"
    expected_model = "gpt-5.4" if policy == "unattended" else "gpt-5.3-codex"
    assert app_server_meta["thread_config"]["model"] == expected_model

    tui_meta = plan.metadata["codex_app_server_tui"]
    assert tui_meta["detected_version"] == version
    assert tui_meta["operator_prompt_mode"] == policy
    assert tui_meta["listen_url"] == "unix://"
    assert tui_meta["remote_url"] == "unix://"
    assert tui_meta["control_socket_path"] == str(codex_app_server_control_socket_path(home))
    assert tui_meta["tui_attach_command_template"] == [
        str(executable.resolve()),
        "resume",
        "{thread_id}",
        "--remote",
        "unix://",
    ]
    assert codex_app_server_tui_attach_command_for_plan(plan, thread_id="thread-abc") == [
        str(executable.resolve()),
        "resume",
        "thread-abc",
        "--remote",
        "unix://",
    ]

    home_config = tomllib.loads((home / "config.toml").read_text(encoding="utf-8"))
    if policy == "unattended":
        assert plan.launch_policy_provenance is not None
        assert (
            plan.launch_policy_provenance.selected_strategy_id
            == "codex-app-server-unattended-0.170-plus"
        )
        assert home_config["approval_policy"] == "never"
        assert home_config["sandbox_mode"] == "danger-full-access"
        assert home_config["notice"]["hide_full_access_warning"] is True
        assert home_config["tui"]["show_tooltips"] is False
        assert home_config["projects"][str(repo_root.resolve())]["trust_level"] == "trusted"
        assert home_config["model"] == "gpt-5.4"
        assert home_config["notice"]["model_migrations"]["gpt-5.3-codex"] == "gpt-5.4"
    else:
        assert plan.launch_policy_provenance is None
        assert "projects" not in home_config
        assert "notice" not in home_config
        assert "tui" not in home_config


@pytest.mark.parametrize(
    ("raw_args", "error"),
    [
        ([], r"codex_app_server_tui.*requires version >=0\.170\.0.*headless and service"),
        (["--remote", "unix://"], "backend-reserved.*--remote"),
        (["--listen", "stdio://"], "backend-reserved.*--listen"),
        (["resume", "thread-1"], "backend-reserved.*resume"),
        (["--model", "gpt-5.4"], "rejects raw launch arguments"),
    ],
)
def test_codex_app_server_tui_rejects_below_floor_and_reserved_or_raw_args(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    raw_args: list[str],
    error: str,
) -> None:
    """Reject below-0.170.0 binaries, reserved protocol flags, and raw args before touching home."""

    _stub_tool_version(monkeypatch, "0.169.0")
    _write(tmp_path / "roles/r/system-prompt.md", "role")
    env_file = tmp_path / "vars.env"
    _write(env_file, "")
    executable = tmp_path / "codex"
    _write(executable, "#!/bin/sh\n")
    executable.chmod(0o700)
    home = tmp_path / "home"
    manifest = _manifest(
        tool="codex",
        executable=str(executable),
        home_env_var="CODEX_HOME",
        home_path=home,
        env_file=env_file,
        allowlisted_env_vars=[],
        launch_args=raw_args,
    )
    with pytest.raises(LaunchPlanError, match=error):
        build_launch_plan(
            LaunchPlanRequest(
                brain_manifest=manifest,
                role_package=load_role_package(tmp_path, "r"),
                backend="codex_app_server_tui",
                working_directory=tmp_path,
            )
        )
    assert not (home / "config.toml").exists()


def test_codex_app_server_tui_requires_codex_home_and_validates_attach_helpers(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Require CODEX_HOME isolation and validate TUI attach command helpers."""

    _stub_tool_version(monkeypatch, "0.173.0")
    _write(tmp_path / "roles/r/system-prompt.md", "role")
    env_file = tmp_path / "vars.env"
    _write(env_file, "")
    executable = tmp_path / "codex"
    _write(executable, "#!/bin/sh\n")
    executable.chmod(0o700)
    manifest = _manifest(
        tool="codex",
        executable=str(executable),
        home_env_var="OTHER_HOME",
        home_path=tmp_path / "home",
        env_file=env_file,
        allowlisted_env_vars=[],
    )
    with pytest.raises(LaunchPlanError, match="CODEX_HOME"):
        build_launch_plan(
            LaunchPlanRequest(
                brain_manifest=manifest,
                role_package=load_role_package(tmp_path, "r"),
                backend="codex_app_server_tui",
                working_directory=tmp_path,
            )
        )

    assert build_codex_app_server_tui_attach_command(
        executable="/usr/bin/codex", thread_id="thread-42"
    ) == ["/usr/bin/codex", "resume", "thread-42", "--remote", "unix://"]
    with pytest.raises(LaunchPlanError, match="thread_id"):
        build_codex_app_server_tui_attach_command(executable="/usr/bin/codex", thread_id="  ")
    with pytest.raises(LaunchPlanError, match="executable"):
        build_codex_app_server_tui_attach_command(executable=" ", thread_id="thread-42")
    with pytest.raises(LaunchPlanError, match="remote_url"):
        build_codex_app_server_tui_attach_command(
            executable="/usr/bin/codex", thread_id="thread-42", remote_url=""
        )

    headless_manifest = _manifest(
        tool="codex",
        executable=str(executable),
        home_env_var="CODEX_HOME",
        home_path=tmp_path / "headless-home",
        env_file=env_file,
        allowlisted_env_vars=[],
    )
    headless_plan = build_launch_plan(
        LaunchPlanRequest(
            brain_manifest=headless_manifest,
            role_package=load_role_package(tmp_path, "r"),
            backend="codex_headless",
            working_directory=tmp_path,
        )
    )
    with pytest.raises(LaunchPlanError, match="codex_app_server_tui"):
        codex_app_server_tui_attach_command_for_plan(headless_plan, thread_id="thread-42")


@pytest.mark.parametrize("policy", ["unattended", "as_is"])
@pytest.mark.parametrize("env_value", [None, "", "0", "false", "no"])
def test_build_launch_plan_rejects_legacy_codex_local_interactive_without_env_gate(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    policy: str,
    env_value: str | None,
) -> None:
    """Block legacy Codex local_interactive plans and preflight when the env gate is off."""

    if env_value is None:
        monkeypatch.delenv(CODEX_LEGACY_TUI_TRACKING_ENV_VAR, raising=False)
    else:
        monkeypatch.setenv(CODEX_LEGACY_TUI_TRACKING_ENV_VAR, env_value)
    _write(tmp_path / "roles/r/system-prompt.md", "role")
    env_file = tmp_path / "vars.env"
    _write(env_file, "OPENAI_API_KEY=sk-test\n")
    home = tmp_path / "home"
    manifest = _manifest(
        tool="codex",
        executable="codex",
        home_env_var="CODEX_HOME",
        home_path=home,
        env_file=env_file,
        allowlisted_env_vars=["OPENAI_API_KEY"],
        launch_policy={"operator_prompt_mode": policy},
    )

    with pytest.raises(
        LaunchPlanError,
        match=r"codex_app_server_tui.*HOUMAO_CODEX_LEGACY_TUI_TRACKING=1",
    ):
        preflight_launch_permissions(manifest, backend="local_interactive")

    with pytest.raises(
        LaunchPlanError,
        match=r"codex_app_server_tui.*HOUMAO_CODEX_LEGACY_TUI_TRACKING=1",
    ):
        build_launch_plan(
            LaunchPlanRequest(
                brain_manifest=manifest,
                role_package=load_role_package(tmp_path, "r"),
                backend="local_interactive",
                working_directory=tmp_path,
            )
        )
    assert not (home / "config.toml").exists()


@pytest.mark.parametrize("env_value", ["1", "true", "YES", "on"])
def test_build_launch_plan_allows_legacy_codex_local_interactive_with_env_gate_and_warning(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    env_value: str,
) -> None:
    """Emit the retirement warning and enforce >=0.170.0 when legacy Codex TUI is forced."""

    monkeypatch.setenv(CODEX_LEGACY_TUI_TRACKING_ENV_VAR, env_value)
    _stub_tool_version(monkeypatch, "0.170.0")
    _write(tmp_path / "roles/r/system-prompt.md", "role")
    env_file = tmp_path / "vars.env"
    _write(env_file, "OPENAI_API_KEY=sk-test\n")
    home = tmp_path / "home"
    manifest = _manifest(
        tool="codex",
        executable="codex",
        home_env_var="CODEX_HOME",
        home_path=home,
        env_file=env_file,
        allowlisted_env_vars=["OPENAI_API_KEY"],
        launch_policy={"operator_prompt_mode": "unattended"},
    )

    preflight_launch_permissions(manifest, backend="local_interactive")
    with caplog.at_level(logging.WARNING):
        plan = build_launch_plan(
            LaunchPlanRequest(
                brain_manifest=manifest,
                role_package=load_role_package(tmp_path, "r"),
                backend="local_interactive",
                working_directory=tmp_path,
            )
        )

    assert plan.backend == "local_interactive"
    assert plan.mode == "tui"
    assert plan.launch_policy_provenance is not None
    assert plan.launch_policy_provenance.selected_strategy_id == "codex-unattended-0.170-plus"
    assert CODEX_LEGACY_TUI_TRACKING_WARNING in plan.metadata["codex_legacy_tui_tracking_warning"]
    assert any(
        CODEX_LEGACY_TUI_TRACKING_WARNING in record.getMessage() for record in caplog.records
    )

    _stub_tool_version(monkeypatch, "0.169.0")
    with pytest.raises(LaunchPlanError, match=r">=0\.170\.0"):
        build_launch_plan(
            LaunchPlanRequest(
                brain_manifest=manifest,
                role_package=load_role_package(tmp_path, "r"),
                backend="local_interactive",
                working_directory=tmp_path,
            )
        )
