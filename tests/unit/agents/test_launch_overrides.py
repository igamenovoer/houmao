"""Unit tests for launch-overrides resolution across managed backends."""

from __future__ import annotations

import pytest

from houmao.agents.launch_overrides import (
    LaunchArgsSection,
    LaunchDefaults,
    LaunchOverrides,
    resolve_launch_behavior,
)


def test_codex_app_server_tui_accepts_typed_permissions_and_aliases_without_raw_args() -> None:
    """Allow typed Codex permissions and lifted aliases while keeping raw args empty."""

    resolved = resolve_launch_behavior(
        tool="codex",
        backend="codex_app_server_tui",
        adapter_defaults=LaunchDefaults(),
        recipe_overrides=None,
        direct_overrides=LaunchOverrides(LaunchArgsSection("append", ("--yolo",))),
        tool_param_layers=(
            ("adapter", {}),
            ("preset", {}),
            ("direct", {"approval_policy": "never", "sandbox_mode": "danger-full-access"}),
        ),
        unattended=True,
    )

    assert resolved.args_before_policy == ()
    assert resolved.translated_args == ()
    assert resolved.tool_params == {
        "approval_policy": "never",
        "sandbox_mode": "danger-full-access",
    }
    payload = resolved.to_payload(
        adapter_defaults=LaunchDefaults(),
        recipe_overrides=None,
        direct_overrides=LaunchOverrides(LaunchArgsSection("append", ("--yolo",))),
        construction_provenance=None,
        backend="codex_app_server_tui",
    )
    backend_resolution = payload["backend_resolution"]
    assert isinstance(backend_resolution, dict)
    assert backend_resolution["backend"] == "codex_app_server_tui"
    assert "--remote" in backend_resolution["protocol_reserved_args"]
    assert "--listen" in backend_resolution["protocol_reserved_args"]
    assert "resume" in backend_resolution["protocol_reserved_args"]


@pytest.mark.parametrize(
    ("raw_args", "expected_reserved"),
    [
        (("app-server",), "app-server"),
        (("--listen", "unix://"), "--listen"),
        (("--listen=ws://127.0.0.1:9000",), "--listen"),
        (("--stdio",), "--stdio"),
        (("--remote", "unix://"), "--remote"),
        (("--remote=unix://",), "--remote"),
        (("--remote-auth-token-env", "TOKEN"), "--remote-auth-token-env"),
        (("resume", "thread-1"), "resume"),
        (("--last",), "--last"),
    ],
)
def test_codex_app_server_tui_rejects_reserved_protocol_and_session_args(
    raw_args: tuple[str, ...],
    expected_reserved: str,
) -> None:
    """Reject protocol transport and session identity args even when shadowed by replace."""

    with pytest.raises(
        ValueError, match=rf"backend-reserved.*codex_app_server_tui.*{expected_reserved}"
    ):
        resolve_launch_behavior(
            tool="codex",
            backend="codex_app_server_tui",
            adapter_defaults=LaunchDefaults(),
            recipe_overrides=LaunchOverrides(LaunchArgsSection("append", raw_args)),
            direct_overrides=LaunchOverrides(LaunchArgsSection("replace", ())),
            tool_param_layers=(("preset", {}), ("direct", {})),
        )


def test_codex_app_server_tui_rejects_raw_launch_args_and_reserved_role_config() -> None:
    """Reject unowned raw CLI flags and reserved developer_instructions overrides."""

    with pytest.raises(
        ValueError,
        match=r"backend='codex_app_server_tui' uses owned native configuration and rejects raw launch arguments",
    ):
        resolve_launch_behavior(
            tool="codex",
            backend="codex_app_server_tui",
            adapter_defaults=LaunchDefaults(),
            recipe_overrides=None,
            direct_overrides=LaunchOverrides(LaunchArgsSection("append", ("--model", "gpt-5.4"))),
        )

    with pytest.raises(
        ValueError,
        match=r"reserved Codex config setting `developer_instructions` for backend='codex_app_server_tui'",
    ):
        resolve_launch_behavior(
            tool="codex",
            backend="codex_app_server_tui",
            adapter_defaults=LaunchDefaults(args=("-c", 'developer_instructions="role"')),
            recipe_overrides=None,
            direct_overrides=None,
        )
