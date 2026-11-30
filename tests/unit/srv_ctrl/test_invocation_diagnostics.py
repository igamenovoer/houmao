"""Exercise manager help and output selection at the console entrypoint."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from houmao.agents.realm_controller.errors import GatewayHttpError
from houmao.gateway.plugins.recovery import recovery_fields
from houmao.srv_ctrl.commands.agents import access, core, turn
from houmao.srv_ctrl.commands.main import main
from houmao.srv_ctrl.commands.output import PRINT_STYLE_ENV_VAR

_REQUEST_PATH = ["agents", "single", "access", "request"]
_SELECTED_REQUEST = ["agents", "single", "--agent-id", "private-target", "access", "request"]
_MANUAL_PATH = ["manual", "start", "first-agent"]


def test_nested_help_works_from_an_empty_directory(tmp_path: Path) -> None:
    """The installed entrypoint opens help without a target or initialized project."""

    help_result = subprocess.run(
        ["houmao-mgr", *_REQUEST_PATH, "--help"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )
    assert help_result.returncode == 0, help_result.stderr
    assert not help_result.stderr
    assert "houmao-mgr agents single access request" in help_result.stdout
    assert "{GET|POST|PUT|PATCH|DELETE}" in help_result.stdout
    assert "PATH" in help_result.stdout
    assert "--source-agent-id" in help_result.stdout
    assert "Options for houmao-mgr agents single" in help_result.stdout
    assert "Choose one of --agent-id or --agent-name." in " ".join(help_result.stdout.split())
    assert not list(tmp_path.iterdir())

    execution = subprocess.run(
        ["houmao-mgr", "--print-plain", *_REQUEST_PATH, "GET", "/v1/status"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )
    assert execution.returncode != 0
    assert not execution.stdout
    assert "Exactly one of `--agent-id` or `--agent-name` is required." in execution.stderr
    assert not list(tmp_path.iterdir())


def test_nested_help_avoids_selector_and_gateway_resolution(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Help never invokes the selector, signer, or gateway callbacks."""

    def unexpected_call(*_args: object, **_kwargs: object) -> None:
        """Fail if help enters an operational callback."""

        pytest.fail("Nested help must not resolve runtime settings")

    monkeypatch.setattr(core, "resolve_managed_agent_selector", unexpected_call)
    monkeypatch.setattr(access, "_verified_endpoint", unexpected_call)
    monkeypatch.setattr(access, "_peer_signer_path", unexpected_call)
    assert main([*_REQUEST_PATH, "--help"]) == 0
    result = capsys.readouterr()
    assert result.out.startswith("Usage:")
    assert not result.err


def test_invalid_request_body_reports_usage_before_gateway_resolution(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Reject a malformed mutation body without reaching the selected gateway."""

    def unexpected_endpoint(*_args: object, **_kwargs: object) -> None:
        """Fail if usage validation enters a gateway callback."""

        pytest.fail("Invalid request body must not resolve its gateway")

    monkeypatch.setattr(access, "_verified_endpoint", unexpected_endpoint)
    body = tmp_path / "private-body.json"
    body.write_text('["private-input"]', encoding="utf-8")
    assert main([*_SELECTED_REQUEST, "POST", "/v1/status", "--body", str(body)]) == 2
    result = capsys.readouterr()
    assert not result.out
    assert "private-" not in result.err
    assert json.loads(result.err)["error"]["parameters"] == ["--body"]


@pytest.mark.parametrize(
    ("code", "retryable", "outcome", "action"),
    [
        ("message_handle_stale", False, "not_sent", "refresh_handle"),
        ("invalid_args", True, "not_sent", "stop"),
        ("provider_unavailable", True, "not_sent", "retry_same"),
        ("provider_unavailable", True, "unknown", "reconcile"),
    ],
)
def test_signed_plugin_request_uses_safe_recovery(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    code: str,
    retryable: bool,
    outcome: str,
    action: str,
) -> None:
    """Keep the gateway's recovery decision and redact remote and input text."""

    gateway = recovery_fields(code, retryable, outcome)
    assert gateway["recovery"]["action"] == action

    def request(method: str, path: str, **_kwargs: object) -> object:
        """Refuse a signed request with fixture diagnostics."""

        raise GatewayHttpError(
            method=method,
            url=path,
            status_code=409,
            detail=json.dumps({**gateway, "unexpected": "private-diagnostic"}),
        )

    monkeypatch.setattr(access, "_source_access", lambda _: object())
    monkeypatch.setattr(access, "_peer_signer_path", lambda _: object())
    monkeypatch.setattr(
        access,
        "_verified_endpoint",
        lambda *_: SimpleNamespace(signed_client=lambda _: SimpleNamespace(request_json=request)),
    )
    assert (
        main(
            [
                "--print-json",
                *_SELECTED_REQUEST,
                "POST",
                "/v1/plugins/cccc/chat/private-path",
            ]
        )
        == 1
    )
    result = capsys.readouterr()
    assert not result.out and "private-" not in result.err
    assert json.loads(result.err) == gateway


def test_print_style_precedence_on_success(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Equivalent flag positions select JSON and later flags override the environment."""

    monkeypatch.setenv(PRINT_STYLE_ENV_VAR, "fancy")
    assert main(["--print-json", *_MANUAL_PATH]) == 0
    leading = capsys.readouterr()
    assert main([*_MANUAL_PATH, "--print-json"]) == 0
    assert capsys.readouterr() == leading
    assert not leading.err
    assert json.loads(leading.out)["path"] == _MANUAL_PATH

    monkeypatch.setenv(PRINT_STYLE_ENV_VAR, "json")
    assert main(["--print-fancy", *_MANUAL_PATH, "--print-plain"]) == 0
    plain = capsys.readouterr()
    assert plain.out.startswith("# Launch a First Agent\n")
    assert not plain.err
    assert main(["--print-json", *_MANUAL_PATH, "--print-fancy"]) == 0
    fancy = capsys.readouterr()
    assert "Launch a First Agent" in fancy.out
    assert "# Launch a First Agent" not in fancy.out
    assert not fancy.err


def test_print_flag_spelling_as_option_or_positional_data(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The same token can be an option value or a literal after the terminator."""

    monkeypatch.delenv(PRINT_STYLE_ENV_VAR, raising=False)
    monkeypatch.setattr(core, "resolve_current_session_managed_agent_target", object)
    monkeypatch.setattr(
        core, "prompt_managed_agent", lambda target, **kwargs: {"text": kwargs["prompt"]}
    )
    assert main(["agents", "self", "prompt", "--prompt", "--print-json"]) == 0
    result = capsys.readouterr()
    assert result.out.split() == ["text", "--print-json"]
    assert not result.err

    monkeypatch.setattr(turn, "resolve_managed_agent_target", lambda **_: object())
    monkeypatch.setattr(turn, "headless_turn_status", lambda target, turn_id: {"id": turn_id})
    assert (
        main(
            [
                "agents",
                "single",
                "--agent-id",
                "selected",
                "turn",
                "status",
                "--",
                "--print-json",
            ]
        )
        == 0
    )
    result = capsys.readouterr()
    assert result.out.split() == ["id", "--print-json"]
    assert not result.err


@pytest.mark.parametrize(
    ("args", "environment", "path", "reason", "parameters"),
    [
        (
            ["--print-json", "agents", "self", "gateway", "private-command"],
            "plain",
            ["agents", "self", "gateway"],
            "unknown_command",
            [],
        ),
        (
            ["agents", "self", "gateway", "status", "--unknown=private-value", "--print-json"],
            "fancy",
            ["agents", "self", "gateway", "status"],
            "unknown_option",
            [],
        ),
        (
            ["admin", "cleanup", "registry", "--dry-run=private-value", "--print-json"],
            "plain",
            ["admin", "cleanup", "registry"],
            "invalid_option",
            ["--dry-run"],
        ),
        (
            [*_SELECTED_REQUEST, "private-method", "/private-path"],
            "json",
            _REQUEST_PATH,
            "invalid_parameter",
            ["METHOD"],
        ),
        (
            [*_SELECTED_REQUEST, "GET"],
            "json",
            _REQUEST_PATH,
            "missing_parameter",
            ["PATH"],
        ),
        (
            [
                "agents",
                "single",
                "--agent-id",
                "private-id",
                "--agent-name",
                "private-name",
                "access",
                "request",
                "GET",
                "/private-path",
            ],
            "json",
            _REQUEST_PATH,
            "invalid_selector",
            ["--agent-id", "--agent-name"],
        ),
    ],
)
def test_json_usage_error_redacts_values_and_links_to_offline_help(
    args: list[str],
    environment: str,
    path: list[str],
    reason: str,
    parameters: list[str],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Usage errors emit one stderr object with a copyable maintained help path."""

    monkeypatch.setenv(PRINT_STYLE_ENV_VAR, environment)
    assert main(args) == 2
    result = capsys.readouterr()
    assert not result.out
    assert "private-" not in result.err
    error = json.loads(result.err)["error"]
    assert error["code"] == "usage_error"
    assert error["reason"] == reason
    assert error["parameters"] == parameters
    assert error["command_path"] == ["houmao-mgr", *path]
    assert error["help_command"] == " ".join(("houmao-mgr", *path, "--help"))
    assert main(error["help_command"].split()[1:]) == 0
    assert capsys.readouterr().out.startswith("Usage:")


@pytest.mark.parametrize("style", ["--print-plain", "--print-fancy"])
def test_human_usage_error_overrides_json_environment(
    style: str, capsys: pytest.CaptureFixture[str]
) -> None:
    """Human diagnostics preserve the Click banner and explanation on stderr."""

    assert main(["--print-json", "agents", "self", "gateway", "status", "--invalid", style]) == 2
    result = capsys.readouterr()
    assert not result.out
    assert result.err.startswith("Usage:")
    assert "Error: No such option" in result.err
    assert "--invalid" in result.err
