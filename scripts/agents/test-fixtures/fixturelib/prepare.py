"""Render isolated homes and prepare projects through maintained Houmao commands."""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager, redirect_stderr, redirect_stdout
import io
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import tempfile
import threading
from typing import Any, Literal

import click
import tomli_w
import yaml
from pydantic import BaseModel

from houmao.agents.hermes_configuration import (
    HERMES_API_KEY_ENV,
    hermes_runtime_environment,
    prepare_hermes_home,
    resolve_hermes_executable,
)
from houmao.agents.kimi_launch_env import KIMI_PRIVATE_ENV_NAMES, reject_kimi_config_env
from houmao.execution.tmux import tmux_server_scope

from fixturelib.auth import (
    allocate_run,
    private_directory,
    private_write,
    validate_external_path,
    validate_native_bundle,
    write_json,
)
from fixturelib.config import (
    FixtureError,
    HOME_VARIABLE,
    REPO_ROOT,
    ResolvedConfig,
    fixture_hermes_reasoning_effort,
    read_env_file,
)
from fixturelib.hermes_owner import initialize_owner, owner_environment, selected_owner_root

_COMMAND_LOCK = threading.RLock()
_FIXTURE_TMUX_SOCKET_ENV = "HOUMAO_FIXTURE_TMUX_SOCKET"
FixtureTmuxMode = Literal["houmao-default", "new"]
_PROVIDER_PREFIXES = (
    "ANTHROPIC_",
    "CLAUDE_CODE_",
    "OPENAI_",
    "KIMI_",
    "DEEPSEEK_",
    "QWEN_",
    "DSH_",
    "HERMES_",
    "OPENROUTER_",
)
_CLEAR_BINDINGS = (
    "ANTHROPIC_API_KEY",
    "ANTHROPIC_AUTH_TOKEN",
    "CLAUDE_CODE_OAUTH_TOKEN",
    "ANTHROPIC_BASE_URL",
    "ANTHROPIC_MODEL",
    "ANTHROPIC_DEFAULT_MODEL",
    "ANTHROPIC_DEFAULT_OPUS_MODEL",
    "ANTHROPIC_DEFAULT_SONNET_MODEL",
    "ANTHROPIC_DEFAULT_HAIKU_MODEL",
    "ANTHROPIC_SMALL_FAST_MODEL",
    "CLAUDE_CODE_SUBAGENT_MODEL",
    "OPENAI_API_KEY",
    "OPENAI_BASE_URL",
    "OPENAI_ORG_ID",
)


def isolated_environment(
    selected: Mapping[str, str],
    *,
    run_dir: Path,
    tmux_socket_path: str | None = None,
    process_env: Mapping[str, str] | None = None,
) -> dict[str, str]:
    """Build a selected-provider environment, including tmux-clearing empty bindings."""

    original = os.environ if process_env is None else process_env
    result = {
        key: value
        for key, value in original.items()
        if not key.startswith((*_PROVIDER_PREFIXES, "HOUMAO_"))
        and key not in {"TMUX", "TMUX_PANE", "TMUX_TMPDIR"}
    }
    result.update(dict.fromkeys(_CLEAR_BINDINGS, ""))
    result.update(
        {
            "HOUMAO_GLOBAL_REGISTRY_DIR": str(run_dir / "registry"),
            "HOUMAO_GLOBAL_RUNTIME_DIR": str(run_dir / "runtime"),
            "HOUMAO_PROJECT_OVERLAY_DIR": str(run_dir / "workdir/.houmao"),
            "HOUMAO_CLI_PRINT_STYLE": "json",
        }
    )
    result.update(selected)
    tmux_shim = run_dir / "bin/tmux"
    if tmux_socket_path is not None:
        if tmux_socket_path != fixture_tmux_socket_path(run_dir) or not tmux_shim.is_file():
            raise FixtureError("Fixture private tmux socket or command shim is unavailable")
        result[_FIXTURE_TMUX_SOCKET_ENV] = tmux_socket_path
        result["PATH"] = str(tmux_shim.parent) + os.pathsep + result.get("PATH", os.defpath)
    return result


def fixture_tmux_socket_path(run_dir: Path) -> str:
    """Return the socket path used by runs prepared with the legacy shim."""

    return f"/tmp/tmux-{os.getuid()}/houmao-fixture-{run_dir.name}"


@contextmanager
def command_environment(env: Mapping[str, str]) -> Iterator[None]:
    """Serialize temporary process env changes around in-process CLI operations."""

    with _COMMAND_LOCK:
        original = dict(os.environ)
        original_umask = os.umask(0o077)
        try:
            os.environ.clear()
            os.environ.update(env)
            with tmux_server_scope(env.get(_FIXTURE_TMUX_SOCKET_ENV)):
                yield
        finally:
            os.environ.clear()
            os.environ.update(original)
            os.umask(original_umask)


def manager_call(project: Path, args: list[str], *, env: Mapping[str, str]) -> dict[str, Any]:
    """Invoke maintained commands in-process, keeping key values out of OS arguments."""

    return manager_root_call(["project", "--project-dir", str(project), *args], env=env)


def manager_root_call(args: list[str], *, env: Mapping[str, str]) -> dict[str, Any]:
    """Invoke current commands without exposing secret-bearing arguments to a process."""

    from houmao.srv_ctrl.commands.invocation import discover_invocation
    from houmao.srv_ctrl.commands.main import cli, main

    command_args = ["--print-json", *args]
    output, errors = io.StringIO(), io.StringIO()
    with command_environment(env):
        with redirect_stdout(output), redirect_stderr(errors):
            code = main(command_args)
        if code == 0:
            invocation = discover_invocation(cli, command_args)
            if invocation.explicit_help:
                return {
                    "help": output.getvalue(),
                    "command_path": [ctx.info_name for ctx in invocation.contexts if ctx.info_name],
                }
    payload: dict[str, Any] = {}
    decoder = json.JSONDecoder()
    remaining = output.getvalue().strip()
    try:
        while remaining:
            item, end = decoder.raw_decode(remaining)
            if not isinstance(item, dict):
                raise ValueError("Expected an object")
            payload.update(item)
            remaining = remaining[end:].strip()
    except ValueError as exc:
        if code == 0:
            raise FixtureError("Managed project command did not return structured output") from exc
    if code != 0:
        diagnostic = errors.getvalue()
        if isinstance(detail := payload.get("gateway_auto_attach_error"), str):
            diagnostic += detail + "\n"
        raise _manager_failure(
            _manager_operation_label(args),
            code,
            diagnostic,
            env=env,
            payload=payload,
            private_values=_manager_private_arguments(args),
        )
    if not payload:
        raise FixtureError("Managed project command returned an empty result")
    return payload


def manager_selected_call(
    operation: Literal["prompt", "stop"],
    action: Callable[[], object],
    *,
    env: Mapping[str, str],
    private_values: Sequence[str] = (),
) -> dict[str, Any]:
    """Invoke a manager operation using its already verified target and private diagnostics."""

    from houmao.agents.realm_controller.errors import BrainLaunchRuntimeError
    from houmao.srv_ctrl.commands.main import _render_uncaught_exception

    errors = io.StringIO()
    failure: click.ClickException
    with command_environment(env), redirect_stdout(io.StringIO()), redirect_stderr(errors):
        try:
            result = action()
            if not isinstance(result, BaseModel):
                raise click.ClickException("Managed operation did not return a typed result.")
            return result.model_dump(mode="json")
        except click.ClickException as exc:
            failure = exc
        except BrainLaunchRuntimeError as exc:
            failure = click.ClickException(str(exc))
        except Exception as exc:
            failure = _render_uncaught_exception(exc)
        failure.show()
    raise _manager_failure(
        f"agents/single/{operation}",
        failure.exit_code,
        errors.getvalue(),
        env=env,
        payload={},
        private_values=private_values,
    ) from None


def _manager_operation_label(args: Sequence[str]) -> str:
    """Return a fixed operation label without reflecting raw arguments."""

    if len(args) >= 5 and args[:3] == ["agents", "single", "--agent-id"]:
        if args[4] in {"prompt", "stop", "interrupt", "state", "gateway"}:
            return f"agents/single/{args[4]}"
    if args[:2] == ["project", "--project-dir"]:
        if args[3:5] == ["agents", "launch"]:
            return "project/agents/launch"
        return "project"
    return "manager"


def _manager_private_arguments(args: Sequence[str]) -> list[str]:
    """Collect explicit input values that could be repeated in private manager stderr."""

    private_options = {"--api-key", "--auth-token", "--oauth-token", "--prompt"}
    values = []
    for index, argument in enumerate(args):
        option, separator, value = argument.partition("=")
        if option in private_options:
            if separator:
                values.append(value)
            elif index + 1 < len(args):
                values.append(args[index + 1])
    return values


def _manager_failure(
    operation: str,
    exit_code: int,
    diagnostic: str,
    *,
    env: Mapping[str, str],
    payload: dict[str, Any],
    private_values: Sequence[str],
) -> ManagedCommandError:
    """Capture one private diagnostic and return only its safe public reference."""

    values = set(private_values)
    for key, value in env.items():
        if any(marker in key.upper() for marker in ("KEY", "TOKEN", "SECRET", "PASSWORD")):
            values.add(value)
    values.discard("")
    for value in sorted(values, key=len, reverse=True):
        diagnostic = diagnostic.replace(value, "[REDACTED]")
    destination = None
    if runtime := env.get("HOUMAO_GLOBAL_RUNTIME_DIR"):
        destination = _save_manager_diagnostic(Path(runtime).parent, diagnostic)
    return ManagedCommandError(
        f"Managed project operation failed: {operation}",
        payload,
        manager_exit_code=exit_code,
        diagnostic_path=destination,
    )


def _save_manager_diagnostic(root: Path, diagnostic: str) -> Path | None:
    """Allocate a new private diagnostic under diagnostics/ without tightening root."""

    path = None
    try:
        try:
            root_info = root.lstat()
        except FileNotFoundError:
            private_directory(root)
        else:
            if (
                stat.S_ISLNK(root_info.st_mode)
                or not stat.S_ISDIR(root_info.st_mode)
                or root_info.st_uid != os.getuid()
            ):
                raise FixtureError("Private directory must be user-owned and not a symlink")
        diagnostics_dir = root / "diagnostics"
        private_directory(diagnostics_dir)
        descriptor, name = tempfile.mkstemp(
            prefix="manager-error-", suffix=".txt", dir=diagnostics_dir
        )
        path = Path(name)
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            stream.write(diagnostic)
        return path
    except (FixtureError, OSError, UnicodeError):
        if path is not None:
            try:
                path.unlink()
            except OSError:
                pass
        return None


class ManagedCommandError(FixtureError):
    """Retain private diagnostic references and any partial manager result."""

    def __init__(
        self,
        message: str,
        payload: dict[str, Any],
        *,
        manager_exit_code: int | None = None,
        diagnostic_path: Path | None = None,
    ) -> None:
        super().__init__(message)
        self.m_payload: dict[str, Any] = payload
        self.m_manager_exit_code: int | None = manager_exit_code
        self.m_diagnostic_path: Path | None = diagnostic_path

    @property
    def payload(self) -> dict[str, Any]:
        """Return command output for identity-scoped cleanup."""

        return self.m_payload

    def diagnostic_reference(self) -> dict[str, int | str]:
        """Return fields that can be reported without showing the diagnostic text."""

        fields: dict[str, int | str] = {}
        if self.m_manager_exit_code is not None:
            fields["manager_exit_code"] = self.m_manager_exit_code
        if self.m_diagnostic_path is not None:
            fields["diagnostic_path"] = str(self.m_diagnostic_path)
        return fields

    def with_message(self, message: str) -> ManagedCommandError:
        """Keep the original manager evidence when reporting a higher-level failure."""

        return ManagedCommandError(
            message,
            self.m_payload,
            manager_exit_code=self.m_manager_exit_code,
            diagnostic_path=self.m_diagnostic_path,
        )


def credential_values(config: ResolvedConfig) -> dict[str, str]:
    """Map only selected API values into existing tool credential channels."""

    if config.auth_method == "native-login":
        if config.native_bundle is None:
            raise FixtureError("Native login preparation requires an imported bundle")
        values = read_env_file(config.native_bundle / "env/vars.env")
        if config.client == "kimi":
            try:
                reject_kimi_config_env(values, source="Imported Kimi fixture credential")
            except ValueError as exc:
                raise FixtureError(str(exc)) from exc
        return values
    key = config.api_key.get_secret_value()
    assert config.model is not None and config.base_url is not None
    if config.client == "dsh":
        if config.dsh is None:
            raise FixtureError("DSH fixtures require an explicit adapter and protocol")
        values = {config.dsh.base_url_env: config.base_url}
        if config.auth_method == "api-key":
            values[config.dsh.api_key_env] = key
        return values
    if config.client == "codex":
        return {"OPENAI_API_KEY": key, "OPENAI_BASE_URL": config.base_url}
    if config.client == "hermes":
        return {HERMES_API_KEY_ENV: key}
    if config.client == "claude":
        result = {"ANTHROPIC_AUTH_TOKEN": key, "ANTHROPIC_BASE_URL": config.base_url}
        result.update(
            {
                name: config.model
                for name in (
                    "ANTHROPIC_MODEL",
                    "ANTHROPIC_SMALL_FAST_MODEL",
                    "CLAUDE_CODE_SUBAGENT_MODEL",
                    "ANTHROPIC_DEFAULT_OPUS_MODEL",
                    "ANTHROPIC_DEFAULT_SONNET_MODEL",
                    "ANTHROPIC_DEFAULT_HAIKU_MODEL",
                )
            }
        )
        return result
    return {}


def _render_kimi_api_config(config: ResolvedConfig, destination: Path) -> None:
    """Write private provider and model data shared by both Kimi launch surfaces."""

    assert config.model is not None and config.base_url is not None
    options = config.model_options
    native_model: dict[str, Any] = {
        "provider": "api-compatible",
        "model": config.model,
        "max_context_size": options.context_window,
        "capabilities": options.capabilities,
    }
    if options.max_output_tokens is not None:
        native_model["max_output_size"] = options.max_output_tokens
    if options.reasoning_key:
        native_model["reasoning_key"] = options.reasoning_key
    efforts = options.kimi_effort_catalog
    if efforts:
        native_model["support_efforts"] = efforts
    payload: dict[str, Any] = {
        "default_model": config.model,
        "providers": {
            "api-compatible": {
                "type": "openai",
                "base_url": config.base_url,
                "api_key": config.api_key.get_secret_value(),
            }
        },
        "models": {config.model: native_model},
    }
    if options.reasoning_effort:
        payload["thinking"] = {"enabled": True, "effort": options.reasoning_effort}
        native_model["default_effort"] = options.reasoning_effort
    private_write(destination, tomli_w.dumps(payload).encode())


def runtime_values(config: ResolvedConfig) -> dict[str, str]:
    """Return non-secret version-qualified launch settings separate from credentials."""

    result: dict[str, str] = {}
    if config.client == "claude" and config.auth_method == "api-key":
        result["CLAUDE_CODE_DISABLE_EXPERIMENTAL_BETAS"] = "1"
        result["API_TIMEOUT_MS"] = "300000"
        if config.model_options.context_window is not None:
            result["CLAUDE_CODE_MAX_CONTEXT_TOKENS"] = str(config.model_options.context_window)
        if config.model_options.reasoning_effort:
            result["CLAUDE_CODE_EFFORT_LEVEL"] = config.model_options.reasoning_effort
    if config.client == "kimi":
        result["KIMI_CODE_TRUST_WORKSPACE"] = "1"
        result["KIMI_CODE_LEGACY_FLAG"] = "0"
    return result


def _copy_files(source: Path, destination: Path) -> None:
    """Copy only regular files from an explicitly selected private/secret-free tree."""

    for path in source.rglob("*"):
        if path.is_symlink():
            raise FixtureError("Selected input tree contains unsupported symlinked files")
        if path.is_file():
            private_write(destination / path.relative_to(source), path.read_bytes())


def _render_setup(config: ResolvedConfig, setup: Path, *, seed: Path) -> None:
    """Render selected provider routing without copying unrelated native configuration."""

    private_directory(setup)
    if config.client == "dsh":
        if config.auth_method == "native-login":
            raise FixtureError(
                "DSH fixtures require selected API credentials or an endpoint-only route"
            )
        private_write(setup / "tool-params.yaml", yaml.safe_dump(config.dsh_tool_params()).encode())
        return
    if config.client == "hermes":
        hermes_params = {"base_url": config.base_url}
        if config.model_options.reasoning_effort is not None:
            hermes_params["reasoning_effort"] = config.model_options.reasoning_effort
        private_write(setup / "tool-params.yaml", yaml.safe_dump(hermes_params).encode())
        return
    if config.auth_method == "native-login":
        default = seed / "tools" / config.client / "setups/default"
        if default.exists():
            _copy_files(default, setup)
        return
    if config.client == "codex":
        payload: dict[str, Any] = {
            "model_provider": "api-compatible",
            "model": config.model,
            "model_providers": {
                "api-compatible": {
                    "name": "Selected compatible API",
                    "base_url": config.base_url,
                    "env_key": "OPENAI_API_KEY",
                    "requires_openai_auth": False,
                    "wire_api": "responses",
                }
            },
            "tui": {"show_tooltips": False},
        }
        if config.model_options.context_window is not None:
            payload["model_context_window"] = config.model_options.context_window
        if config.model_options.reasoning_effort:
            payload["model_reasoning_effort"] = config.model_options.reasoning_effort
        private_write(setup / "config.toml", tomli_w.dumps(payload).encode())


def _render_assets(
    config: ResolvedConfig,
    run_dir: Path,
    *,
    seed: Path,
    role: str,
    prompt_file: Path,
    executable: str,
) -> tuple[Path, dict[str, str]]:
    """Produce one isolated native input tree with run-owned credential copies."""

    root = run_dir / "assets"
    tool_root = root / "tools" / config.client
    adapter_path = seed / "tools" / config.client / "adapter.yaml"
    if config.client == "hermes" and not adapter_path.is_file():
        adapter_path = (
            REPO_ROOT / "src/houmao/project/assets/starter_agents/tools/hermes/adapter.yaml"
        )
    adapter = yaml.safe_load(adapter_path.read_text(encoding="utf-8"))
    if config.client != "hermes":
        adapter["launch"]["executable"] = executable
    private_write(tool_root / "adapter.yaml", yaml.safe_dump(adapter).encode())
    private_write(root / "roles" / role / "system-prompt.md", prompt_file.read_bytes())
    private_directory(root / "skills")
    if config.client == "hermes":
        private_write(
            root / "skills/fixture-probe/SKILL.md",
            b"---\nname: fixture-probe\ndescription: Verify managed skill discovery.\n---\n"
            b"# Fixture Probe\nReturn the fixture skill marker when asked.\n",
        )
    _render_setup(config, tool_root / "setups/fixture", seed=seed)
    auth = tool_root / "auth/default"
    values = credential_values(config)
    if config.native_bundle is not None:
        _copy_files(config.native_bundle / "files", auth / "files")
    elif config.client == "kimi":
        _render_kimi_api_config(config, auth / "files/config.toml")
    allowed = adapter["auth_projection"]["env"]["allowlist"]
    if config.client == "kimi":
        allowed = [name for name in allowed if name in KIMI_PRIVATE_ENV_NAMES]
    projected = {} if config.dsh is not None else dict.fromkeys(allowed, "")
    projected.update(values)
    env_file = auth / "env/vars.env"
    private_write(
        env_file,
        "".join(f"{key}={value}\n" for key, value in projected.items()).encode(),
    )
    if config.dsh is not None:
        from houmao.agents.dsh_credentials import DshCredentialRoles, write_dsh_credential_roles

        write_dsh_credential_roles(
            env_file,
            DshCredentialRoles(
                base_url_env=config.dsh.base_url_env,
                api_key_env=config.dsh.api_key_env if config.auth_method == "api-key" else None,
            ),
        )
    private_directory(auth / "files")
    preset = {
        "role": role,
        "tool": config.client,
        "setup": "fixture",
        "auth": "default",
        "skills": [],
        "launch": {"prompt_mode": config.operator_prompt_mode},
    }
    private_write(
        root / "presets" / f"{role}-{config.client}-fixture.yaml", yaml.safe_dump(preset).encode()
    )
    return root, values


def _prepare_project(
    config: ResolvedConfig,
    run_dir: Path,
    assets: Path,
    values: dict[str, str],
    *,
    role: str,
    env: dict[str, str],
    tmux_server: FixtureTmuxMode | None,
) -> dict[str, Any]:
    """Prepare the project through existing CLI and shared credential writer behavior."""

    project = run_dir / "workdir"
    if shutil.which("git") is None:
        raise FixtureError("Managed preparation requires git for its isolated project")
    subprocess.run(["git", "init", "--quiet", str(project)], check=True, capture_output=True)
    manager_call(project, ["init"], env=env)
    from houmao.project.overlay import (
        load_project_overlay,
        materialize_project_agent_catalog_projection,
    )

    with command_environment(env):
        materialize_project_agent_catalog_projection(
            load_project_overlay(project / ".houmao/houmao-config.toml")
        )
    tool = config.client
    private_write(
        project / ".houmao/agents/tools" / tool / "adapter.yaml",
        (assets / "tools" / tool / "adapter.yaml").read_bytes(),
    )
    setup_result = manager_root_call(
        [
            "internals",
            "native-agent",
            "tools",
            tool,
            "setups",
            "add",
            "--name",
            "fixture",
            "--native-agent-root",
            str(project / ".houmao/agents"),
        ],
        env=env,
    )
    _copy_files(assets / "tools" / tool / "setups/fixture", Path(setup_result["path"]))
    auth_files = assets / "tools" / tool / "auth/default/files"
    args = ["credentials", tool, "add", "--name", "default"]
    if config.auth_method == "native-login":
        if tool == "claude":
            args.extend(["--config-dir", str(auth_files)])
        elif tool == "codex":
            args.extend(["--auth-json", str(auth_files / "auth.json")])
        else:
            args.extend(["--code-home", str(auth_files)])
    elif tool == "claude":
        args.extend(
            ["--auth-token", values["ANTHROPIC_AUTH_TOKEN"], "--base-url", str(config.base_url)]
        )
    elif tool == "dsh":
        assert config.dsh is not None
        args.extend(
            [
                "--adapter",
                config.dsh.adapter,
                "--base-url",
                str(config.base_url),
                "--base-url-env",
                config.dsh.base_url_env,
            ]
        )
        if config.auth_method == "api-key":
            args.extend(
                [
                    "--api-key",
                    values[config.dsh.api_key_env],
                    "--api-key-env",
                    config.dsh.api_key_env,
                ]
            )
    elif tool == "kimi":
        args.extend(["--config-toml", str(auth_files / "config.toml")])
    elif tool == "hermes":
        args.extend(["--api-key", values[HERMES_API_KEY_ENV]])
    else:
        args.extend(
            [
                "--api-key",
                values["OPENAI_API_KEY"],
                "--base-url",
                str(config.base_url),
            ]
        )
    credential = manager_call(project, args, env=env)
    if values and tool not in {"dsh", "hermes"}:
        # The adapter-driven writer owns supplemental selected credential inputs.
        from houmao.srv_ctrl.commands.credentials import (
            _resolve_agent_def_dir_target,
            _write_credential_bundle,
        )

        with command_environment(env):
            _write_credential_bundle(
                target=_resolve_agent_def_dir_target(project / ".houmao/agents"),
                tool=tool,
                name="default",
                env_values=values,
                file_sources={},
                require_any_input=True,
                operation="set",
                clear_env_names=set(),
                clear_file_sources=set(),
            )
    args = [
        "specialist",
        "create",
        "--name",
        "fixture-agent",
        "--tool",
        tool,
        "--setup",
        "fixture",
        "--credential",
        "default",
        "--system-prompt-file",
        str(assets / "roles" / role / "system-prompt.md"),
    ]
    if config.system_skill_policy == "none":
        args.append("--no-system-skills")
    if config.operator_prompt_mode == "as_is":
        args.append("--no-unattended")
    if config.model:
        args.extend(["--model", config.model])
    if tool == "hermes":
        args.extend(["--with-skill", str(assets / "skills/fixture-probe")])
    for key, value in runtime_values(config).items():
        args.extend(["--env-set", f"{key}={value}"])
    specialist = manager_call(project, args, env=env)
    result = {"project_dir": str(project), "specialist": specialist, "credential": credential}
    if tmux_server is not None or config.reasoning_level is not None:
        profile_args = [
            "profile",
            "create",
            "--name",
            "fixture-agent",
            "--specialist",
            "fixture-agent",
        ]
        if config.model is not None:
            profile_args.extend(["--model", config.model])
        if config.reasoning_level is not None:
            profile_args.extend(["--reasoning-level", str(config.reasoning_level)])
        if tmux_server is not None:
            profile_args.extend(["--tmux-server", tmux_server])
        manager_call(project, profile_args, env=env)
        result["project_profile"] = "fixture-agent"
    return result


def prepare_run(
    config: ResolvedConfig,
    *,
    run_root: Path | None = None,
    seed_root: Path | None = None,
    role: str = "server-api-smoke",
    prompt_file: Path | None = None,
    executable: str | None = None,
    tmux_server: FixtureTmuxMode | None = None,
    pool_key: str | None = None,
    pool_slot: str | None = None,
    hermes_owner_root: Path | None = None,
) -> dict[str, Any]:
    """Prepare private native inputs and an optional managed project before launch."""

    if not role or Path(role).name != role or role in {".", ".."}:
        raise FixtureError("Role must be one directory identifier")
    if config.client == "dsh" and config.auth_method == "native-login":
        raise FixtureError("DSH fixtures require explicitly selected API credentials")
    if config.client == "hermes" and config.auth_method != "api-key":
        raise FixtureError("Hermes fixtures require explicitly selected API credentials")
    local_tmux = config.surface == "manager" or (
        config.surface == "raw" and config.mode in {"tui", "web"}
    )
    if tmux_server is not None and not local_tmux:
        raise FixtureError("--tmux-server requires a local tmux-backed fixture")
    if local_tmux and tmux_server is None:
        tmux_server = "new" if config.client == "hermes" else "houmao-default"
    if config.client == "hermes" and tmux_server == "houmao-default":
        raise FixtureError("Hermes fixtures use an isolated tmux server")
    managed_hermes = config.client == "hermes" and config.surface == "manager"
    if hermes_owner_root is not None and not managed_hermes:
        raise FixtureError("--hermes-owner-root requires a managed Hermes fixture")
    selection = config.selection()
    seed = (seed_root or REPO_ROOT / "tests/fixtures/plain-agent-def").resolve()
    prompt = (prompt_file or seed / "roles" / role / "system-prompt.md").resolve()
    if not prompt.is_file():
        raise FixtureError("Selected role prompt file is missing")
    hermes_effort = None
    owner_root: Path | None = None
    if config.client == "hermes":
        hermes_effort = fixture_hermes_reasoning_effort(config.model_options.reasoning_effort)
        if executable not in {None, "hermes"}:
            raise FixtureError("Use the selected Hermes fixture installation's executable")
        if managed_hermes:
            owner_root = selected_owner_root(hermes_owner_root)
            resolved_executable = initialize_owner(owner_root).executable
        else:
            try:
                resolved_executable = resolve_hermes_executable()
            except ValueError as exc:
                raise FixtureError(str(exc)) from None
    else:
        resolved_executable = shutil.which(executable or config.client)
    if resolved_executable is None:
        raise FixtureError(f"Client executable is unavailable: {config.client}")
    if config.native_bundle is not None:
        validate_native_bundle(config)
    run_dir = allocate_run(config, run_root=run_root)
    project = run_dir / "workdir"
    private_directory(project)
    metadata: dict[str, Any] = {
        "schema_version": 2,
        "status": "preparing",
        "run_dir": str(run_dir),
        "configuration": config.summary(),
        "backend": selection.backend,
        "role": role,
        "executable": str(Path(resolved_executable).resolve()),
        "workdir": str(project),
        "assets_root": str(run_dir / "assets"),
        "home_path": str(run_dir / "home"),
    }
    if tmux_server is not None:
        metadata["tmux_server_mode"] = tmux_server
    if pool_key is not None:
        metadata["pool_key"] = pool_key
    if pool_slot is not None:
        metadata["pool_slot"] = pool_slot
    if owner_root is not None:
        metadata["hermes_owner_root"] = str(owner_root)
    write_json(run_dir / "run.json", metadata)
    try:
        assets, values = _render_assets(
            config,
            run_dir,
            seed=seed,
            role=role,
            prompt_file=prompt,
            executable=resolved_executable,
        )
        home = run_dir / "home"
        private_directory(home)
        if config.client == "dsh":
            private_directory(home / "skills")
        setup = assets / "tools" / config.client / "setups/fixture"
        if config.client not in {"dsh", "hermes"}:
            _copy_files(setup, home)
        _copy_files(assets / "tools" / config.client / "auth/default/files", home)
        if config.client == "codex":
            private_write(
                home / ".env", "".join(f"{key}={value}\n" for key, value in values.items()).encode()
            )
        selected_env = {**values, **runtime_values(config), HOME_VARIABLE[config.client]: str(home)}
        if config.client == "hermes":
            assert config.base_url is not None and config.model is not None
            prepare_hermes_home(
                home,
                base_url=config.base_url,
                model_name=config.model,
                role_prompt=prompt.read_text(encoding="utf-8"),
                operator_prompt_mode=config.operator_prompt_mode,
                reasoning_effort=hermes_effort,
            )
            _copy_files(assets / "skills", home / "skills")
            if owner_root is not None:
                selected_env.pop(HOME_VARIABLE[config.client])
            else:
                selected_env = hermes_runtime_environment(home, selected_env)
            if config.surface == "raw" and config.mode == "tui":
                tmp = run_dir / "tui-tmp"
                private_directory(tmp)
                selected_env["TMPDIR"] = str(tmp)
                if config.operator_prompt_mode == "unattended":
                    selected_env["HERMES_NONINTERACTIVE"] = "1"
        write_json(run_dir / "private-env.json", selected_env)
        env = isolated_environment(selected_env, run_dir=run_dir)
        if owner_root is not None:
            env.update(owner_environment(owner_root))
        if config.client == "dsh":
            from houmao.agents.dsh_configuration import DshEffectiveToolParams, prepare_dsh_home

            prepared_dsh = prepare_dsh_home(
                home,
                DshEffectiveToolParams.from_file(setup / "tool-params.yaml"),
                env,
                (assets / "roles" / role / "system-prompt.md").read_text(),
                selected_model=config.model,
                skill_roots=(home / "skills",),
                operator_prompt_mode=config.operator_prompt_mode,
                native_profile="headless" if config.mode == "headless" else "acp",
            )
            if config.mode == "headless" and config.surface == "raw":
                from fixturelib.dsh import prepare_raw_dsh_patch

                metadata["raw_dsh_patch"] = str(prepare_raw_dsh_patch(prepared_dsh))
        if config.surface != "raw":
            metadata.update(
                _prepare_project(
                    config, run_dir, assets, values, role=role, env=env, tmux_server=tmux_server
                )
            )
        metadata["status"] = "prepared"
        write_json(run_dir / "run.json", metadata)
    except BaseException:
        metadata["status"] = "preparation_failed"
        write_json(run_dir / "run.json", metadata)
        raise
    return metadata


def load_run(path: Path) -> dict[str, Any]:
    """Read a prepared run while rejecting foreign path references."""

    root = validate_external_path(path, allow_checkout_tmp=True)
    try:
        result = json.loads((root / "run.json").read_text())
    except (OSError, ValueError) as exc:
        raise FixtureError("Cannot read prepared run metadata") from exc
    if (
        not isinstance(result, dict)
        or result.get("schema_version") != 2
        or result.get("run_dir") != str(root)
    ):
        raise FixtureError("Invalid prepared run identity or schema; prepare a fresh fixture run")
    for key in ("workdir", "assets_root", "home_path", "project_dir"):
        value = result.get(key)
        if value is not None and not Path(value).resolve().is_relative_to(root):
            raise FixtureError("Prepared run references state outside its private root")
    return result
