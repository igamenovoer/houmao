"""Unit tests for runtime CLI output and argument wiring."""

from __future__ import annotations

from houmao.agents.mailbox_runtime_models import MailboxesResolvedConfig

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from houmao.agents.realm_controller import cli
from houmao.agents.realm_controller.models import SessionControlResult
from houmao.project.overlay import (
    PROJECT_OVERLAY_DIR_ENV_VAR,
    bootstrap_project_overlay,
    bootstrap_project_overlay_at_root,
)


def _isolate_agent_def_resolution(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Point ambient agent-def resolution at a fresh project overlay."""

    overlay_root = (tmp_path / "overlay").resolve()
    bootstrap_project_overlay_at_root(overlay_root)
    monkeypatch.delenv("HOUMAO_AGENT_DEF_DIR", raising=False)
    monkeypatch.setenv(PROJECT_OVERLAY_DIR_ENV_VAR, str(overlay_root))


def test_start_session_rejects_retired_raw_cao_backend(
    monkeypatch: pytest.MonkeyPatch,
    capsys,
    tmp_path: Path,
) -> None:
    _isolate_agent_def_resolution(monkeypatch, tmp_path)

    exit_code = cli.main(
        [
            "start-session",
            "--brain-manifest",
            "tmp/brain.yaml",
            "--role",
            "gpu-kernel-coder",
            "--backend",
            "cao_rest",
            "--agent-identity",
            "gpu",
        ]
    )

    assert exit_code == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "Standalone CAO/old-server runtime workflows are retired" in captured.err


def test_start_session_rejects_retired_raw_cao_backend_before_runtime_start(
    monkeypatch: pytest.MonkeyPatch,
    capsys,
    tmp_path: Path,
) -> None:
    _isolate_agent_def_resolution(monkeypatch, tmp_path)
    captured_calls: list[dict[str, object]] = []

    def _fake_start_runtime_session(**kwargs: object) -> object:
        captured_calls.append(kwargs)
        raise AssertionError("start_runtime_session should not run for retired cao_rest")

    monkeypatch.setattr(
        "houmao.agents.realm_controller.cli.start_runtime_session",
        _fake_start_runtime_session,
    )

    exit_code = cli.main(
        [
            "start-session",
            "--brain-manifest",
            "tmp/brain.yaml",
            "--role",
            "gpu-kernel-coder",
            "--backend",
            "cao_rest",
            "--cao-parsing-mode",
            "shadow_only",
        ]
    )

    assert exit_code == 2
    assert captured_calls == []
    assert "retired" in capsys.readouterr().err


def test_start_session_rejects_retired_houmao_server_backend_with_guidance(
    monkeypatch: pytest.MonkeyPatch,
    capsys,
    tmp_path: Path,
) -> None:
    _isolate_agent_def_resolution(monkeypatch, tmp_path)

    exit_code = cli.main(
        [
            "start-session",
            "--brain-manifest",
            "tmp/brain.yaml",
            "--role",
            "gpu-kernel-coder",
            "--backend",
            "houmao_server_rest",
        ]
    )

    assert exit_code == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "retired" in captured.err


def test_start_session_forwards_mailbox_overrides(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    _isolate_agent_def_resolution(monkeypatch, tmp_path)
    manifest_path = tmp_path / "session.json"
    manifest_path.write_text("{}", encoding="utf-8")
    captured_kwargs: dict[str, object] = {}

    def _fake_start_runtime_session(**kwargs: object) -> object:
        captured_kwargs.update(kwargs)
        return SimpleNamespace(
            manifest_path=manifest_path,
            launch_plan=SimpleNamespace(
                backend="codex_headless", tool="codex", mailboxes=MailboxesResolvedConfig()
            ),
            agent_identity=None,
            gateway_mode="managed",
            agent_identity_warnings=(),
            startup_warnings=(),
            parsing_mode=None,
        )

    monkeypatch.setattr(
        "houmao.agents.realm_controller.cli.start_runtime_session",
        _fake_start_runtime_session,
    )

    mailbox_root = tmp_path / "shared-mail"
    exit_code = cli.main(
        [
            "start-session",
            "--brain-manifest",
            "tmp/brain.yaml",
            "--role",
            "gpu-kernel-coder",
            "--mailbox-transport",
            "filesystem",
            "--mailbox-root",
            str(mailbox_root),
            "--mailbox-principal-id",
            "HOUMAO-research",
            "--mailbox-address",
            "HOUMAO-research@agents.localhost",
        ]
    )

    assert exit_code == 0
    assert captured_kwargs["mailbox_transport"] == "filesystem"
    assert captured_kwargs["mailbox_root"] == mailbox_root.resolve()
    assert captured_kwargs["mailbox_principal_id"] == "HOUMAO-research"
    assert captured_kwargs["mailbox_address"] == "HOUMAO-research@agents.localhost"


def test_stop_session_forwards_force_cleanup(
    monkeypatch,
    capsys,
    tmp_path: Path,
) -> None:
    captured: dict[str, object] = {}

    class _FakeController:
        def stop(self, *, force_cleanup: bool = False) -> SessionControlResult:
            captured["force_cleanup"] = force_cleanup
            return SessionControlResult(
                status="ok",
                action="terminate",
                detail="cleaned",
            )

    monkeypatch.setattr(
        "houmao.agents.realm_controller.cli.resolve_agent_identity",
        lambda **kwargs: SimpleNamespace(
            session_manifest_path=tmp_path / "session.json",
            agent_def_dir=(tmp_path / "resolved-agent-def").resolve(),
            warnings=(),
        ),
    )
    monkeypatch.setattr(
        "houmao.agents.realm_controller.cli.resume_runtime_session",
        lambda **kwargs: _FakeController(),
    )

    exit_code = cli.main(
        [
            "stop-session",
            "--agent-identity",
            "HOUMAO-gpu",
            "--force-cleanup",
        ]
    )

    assert exit_code == 0
    assert captured["force_cleanup"] is True
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "ok"


def test_stop_session_forwards_cao_parsing_mode_override(
    monkeypatch,
    tmp_path: Path,
) -> None:
    captured_kwargs: dict[str, object] = {}

    class _FakeController:
        def stop(self, *, force_cleanup: bool = False) -> SessionControlResult:
            del force_cleanup
            return SessionControlResult(
                status="ok",
                action="terminate",
                detail="stopped",
            )

    monkeypatch.setattr(
        "houmao.agents.realm_controller.cli.resolve_agent_identity",
        lambda **kwargs: SimpleNamespace(
            session_manifest_path=tmp_path / "session.json",
            agent_def_dir=(tmp_path / "resolved-agent-def").resolve(),
            warnings=(),
        ),
    )

    def _fake_resume_runtime_session(**kwargs: object) -> _FakeController:
        captured_kwargs.update(kwargs)
        return _FakeController()

    monkeypatch.setattr(
        "houmao.agents.realm_controller.cli.resume_runtime_session",
        _fake_resume_runtime_session,
    )

    exit_code = cli.main(
        [
            "stop-session",
            "--agent-identity",
            "HOUMAO-gpu",
            "--cao-parsing-mode",
            "cao_only",
        ]
    )

    assert exit_code == 0
    assert captured_kwargs["cao_parsing_mode"] == "cao_only"


@pytest.mark.parametrize(
    ("leaf", "replacement"),
    [
        ("mail", "email"),
        ("send-prompt", "control prompt"),
        ("gateway-send-prompt", "control prompt"),
        ("send-keys", "gateway send-keys"),
        ("gateway-interrupt", "control interrupt"),
    ],
)
def test_retired_runtime_control_corrects_before_resolution(
    monkeypatch, capsys, leaf, replacement
) -> None:
    """Print the supported scoped action before resolving any live target or private text."""

    def reject(*args, **kwargs):
        pytest.fail("Retired runtime control reached the owner")

    monkeypatch.setattr(cli, "resolve_agent_identity", reject)
    monkeypatch.setattr(cli, "resume_runtime_session", reject)
    assert cli.main([leaf, "--agent-identity", "unknown", "--prompt", "private input"]) == 2
    message = capsys.readouterr().err
    assert f"{replacement} --help" in message and "private input" not in message


def test_start_session_prefers_cli_agent_def_dir_over_env(
    monkeypatch,
    tmp_path: Path,
) -> None:
    captured_kwargs: dict[str, object] = {}
    manifest_path = tmp_path / "session.json"
    manifest_path.write_text("{}", encoding="utf-8")

    monkeypatch.setenv("HOUMAO_AGENT_DEF_DIR", str(tmp_path / "env-agent-def"))

    def _fake_start_runtime_session(**kwargs: object) -> object:
        captured_kwargs.update(kwargs)
        return SimpleNamespace(
            manifest_path=manifest_path,
            launch_plan=SimpleNamespace(
                backend="codex_headless", tool="codex", mailboxes=MailboxesResolvedConfig()
            ),
            agent_identity=None,
            gateway_mode="managed",
            agent_identity_warnings=(),
            startup_warnings=(),
            parsing_mode=None,
        )

    monkeypatch.setattr(
        "houmao.agents.realm_controller.cli.start_runtime_session",
        _fake_start_runtime_session,
    )

    exit_code = cli.main(
        [
            "start-session",
            "--agent-def-dir",
            str(tmp_path / "cli-agent-def"),
            "--brain-manifest",
            "tmp/brain.yaml",
            "--role",
            "gpu-kernel-coder",
        ]
    )

    assert exit_code == 0
    assert captured_kwargs["agent_def_dir"] == (tmp_path / "cli-agent-def").resolve()


def test_start_session_uses_env_agent_def_dir_when_cli_flag_missing(
    monkeypatch,
    tmp_path: Path,
) -> None:
    captured_kwargs: dict[str, object] = {}
    manifest_path = tmp_path / "session.json"
    manifest_path.write_text("{}", encoding="utf-8")

    env_agent_def_dir = tmp_path / "env-agent-def"
    monkeypatch.setenv("HOUMAO_AGENT_DEF_DIR", str(env_agent_def_dir))

    def _fake_start_runtime_session(**kwargs: object) -> object:
        captured_kwargs.update(kwargs)
        return SimpleNamespace(
            manifest_path=manifest_path,
            launch_plan=SimpleNamespace(
                backend="codex_headless", tool="codex", mailboxes=MailboxesResolvedConfig()
            ),
            agent_identity=None,
            gateway_mode="managed",
            agent_identity_warnings=(),
            startup_warnings=(),
            parsing_mode=None,
        )

    monkeypatch.setattr(
        "houmao.agents.realm_controller.cli.start_runtime_session",
        _fake_start_runtime_session,
    )

    exit_code = cli.main(
        [
            "start-session",
            "--brain-manifest",
            "tmp/brain.yaml",
            "--role",
            "gpu-kernel-coder",
        ]
    )

    assert exit_code == 0
    assert captured_kwargs["agent_def_dir"] == env_agent_def_dir.resolve()


def test_start_session_requires_project_when_cli_and_env_missing(
    monkeypatch,
    tmp_path: Path,
) -> None:
    captured_kwargs: dict[str, object] = {}
    manifest_path = tmp_path / "session.json"
    manifest_path.write_text("{}", encoding="utf-8")

    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("HOUMAO_AGENT_DEF_DIR", raising=False)

    def _fake_start_runtime_session(**kwargs: object) -> object:
        captured_kwargs.update(kwargs)
        return SimpleNamespace(
            manifest_path=manifest_path,
            launch_plan=SimpleNamespace(
                backend="codex_headless", tool="codex", mailboxes=MailboxesResolvedConfig()
            ),
            agent_identity=None,
            gateway_mode="managed",
            agent_identity_warnings=(),
            startup_warnings=(),
            parsing_mode=None,
        )

    monkeypatch.setattr(
        "houmao.agents.realm_controller.cli.start_runtime_session",
        _fake_start_runtime_session,
    )

    exit_code = cli.main(
        [
            "start-session",
            "--brain-manifest",
            "tmp/brain.yaml",
            "--role",
            "gpu-kernel-coder",
        ]
    )

    assert exit_code == 2
    assert captured_kwargs == {}
    assert not (tmp_path / ".houmao").exists()


def test_start_session_uses_discovered_project_overlay_when_present(
    monkeypatch,
    tmp_path: Path,
) -> None:
    captured_kwargs: dict[str, object] = {}
    repo_root = (tmp_path / "repo").resolve()
    nested_dir = repo_root / "nested"
    manifest_path = repo_root / "session.json"
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    nested_dir.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text("{}", encoding="utf-8")
    bootstrap_project_overlay(repo_root)
    monkeypatch.chdir(nested_dir)
    monkeypatch.delenv("HOUMAO_AGENT_DEF_DIR", raising=False)

    def _fake_start_runtime_session(**kwargs: object) -> object:
        captured_kwargs.update(kwargs)
        return SimpleNamespace(
            manifest_path=manifest_path,
            launch_plan=SimpleNamespace(
                backend="codex_headless", tool="codex", mailboxes=MailboxesResolvedConfig()
            ),
            agent_identity=None,
            gateway_mode="managed",
            agent_identity_warnings=(),
            startup_warnings=(),
            parsing_mode=None,
        )

    monkeypatch.setattr(
        "houmao.agents.realm_controller.cli.start_runtime_session",
        _fake_start_runtime_session,
    )

    exit_code = cli.main(
        [
            "start-session",
            "--brain-manifest",
            "tmp/brain.yaml",
            "--role",
            "gpu-kernel-coder",
        ]
    )

    assert exit_code == 0
    assert captured_kwargs["agent_def_dir"] == (repo_root / ".houmao" / "agents").resolve()
    assert (repo_root / ".houmao" / "agents").is_dir()


def test_start_session_uses_overlay_env_before_discovered_project(
    monkeypatch,
    tmp_path: Path,
) -> None:
    captured_kwargs: dict[str, object] = {}
    repo_root = (tmp_path / "repo").resolve()
    overlay_root = (tmp_path / "ci-overlay").resolve()
    nested_dir = repo_root / "nested"
    manifest_path = tmp_path / "session.json"
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    nested_dir.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text("{}", encoding="utf-8")
    bootstrap_project_overlay(repo_root)
    bootstrap_project_overlay_at_root(overlay_root)
    monkeypatch.chdir(nested_dir)
    monkeypatch.delenv("HOUMAO_AGENT_DEF_DIR", raising=False)
    monkeypatch.setenv(PROJECT_OVERLAY_DIR_ENV_VAR, str(overlay_root))

    def _fake_start_runtime_session(**kwargs: object) -> object:
        captured_kwargs.update(kwargs)
        return SimpleNamespace(
            manifest_path=manifest_path,
            launch_plan=SimpleNamespace(
                backend="codex_headless", tool="codex", mailboxes=MailboxesResolvedConfig()
            ),
            agent_identity=None,
            gateway_mode="managed",
            agent_identity_warnings=(),
            startup_warnings=(),
            parsing_mode=None,
        )

    monkeypatch.setattr(
        "houmao.agents.realm_controller.cli.start_runtime_session",
        _fake_start_runtime_session,
    )

    exit_code = cli.main(
        [
            "start-session",
            "--brain-manifest",
            "tmp/brain.yaml",
            "--role",
            "gpu-kernel-coder",
        ]
    )

    assert exit_code == 0
    assert captured_kwargs["agent_def_dir"] == (overlay_root / "agents").resolve()
    assert (overlay_root / "agents").is_dir()


def test_cleanup_registry_outputs_summary(monkeypatch, capsys, tmp_path: Path) -> None:
    monkeypatch.setattr(
        "houmao.agents.realm_controller.cli.cleanup_stale_live_agent_records",
        lambda **kwargs: SimpleNamespace(
            registry_root=(tmp_path / "registry").resolve(),
            removed_agent_ids=("dead",),
            preserved_agent_ids=("live",),
            failed_agent_ids=("stuck",),
        ),
    )

    exit_code = cli.main(["cleanup-registry", "--grace-seconds", "0"])

    assert exit_code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["grace_seconds"] == 0
    assert payload["removed_agent_ids"] == ["dead"]
    assert payload["preserved_agent_ids"] == ["live"]
    assert payload["failed_agent_ids"] == ["stuck"]


def test_stop_session_name_based_forwards_explicit_agent_def_dir_override(
    monkeypatch,
    capsys,
    tmp_path: Path,
) -> None:
    override_agent_def_dir = tmp_path / "override-agent-def"
    captured_resolve_kwargs: dict[str, object] = {}
    captured_resume_kwargs: dict[str, object] = {}

    class _FakeController:
        def stop(self, *, force_cleanup: bool = False) -> SessionControlResult:
            del force_cleanup
            return SessionControlResult(
                status="ok",
                action="terminate",
                detail="cleaned",
            )

    def _fake_resolve_agent_identity(**kwargs: object) -> object:
        captured_resolve_kwargs.update(kwargs)
        return SimpleNamespace(
            session_manifest_path=tmp_path / "session.json",
            agent_def_dir=override_agent_def_dir.resolve(),
            warnings=(),
        )

    monkeypatch.setattr(
        "houmao.agents.realm_controller.cli.resolve_agent_identity",
        _fake_resolve_agent_identity,
    )
    monkeypatch.setattr(
        "houmao.agents.realm_controller.cli.resume_runtime_session",
        lambda **kwargs: captured_resume_kwargs.update(kwargs) or _FakeController(),
    )

    exit_code = cli.main(
        [
            "stop-session",
            "--agent-identity",
            "HOUMAO-gpu",
            "--agent-def-dir",
            str(override_agent_def_dir),
        ]
    )

    assert exit_code == 0
    assert captured_resolve_kwargs["explicit_agent_def_dir"] == override_agent_def_dir.resolve()
    assert captured_resume_kwargs["agent_def_dir"] == override_agent_def_dir.resolve()
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "ok"


def test_stop_session_prints_controller_operation_warnings(
    monkeypatch,
    capsys,
    tmp_path: Path,
) -> None:
    class _FakeController:
        def stop(self, *, force_cleanup: bool = False) -> SessionControlResult:
            del force_cleanup
            return SessionControlResult(
                status="ok",
                action="terminate",
                detail="cleaned",
            )

        def consume_operation_warnings(self) -> tuple[str, ...]:
            return ("registry cleanup warning",)

    monkeypatch.setattr(
        "houmao.agents.realm_controller.cli.resolve_agent_identity",
        lambda **kwargs: SimpleNamespace(
            session_manifest_path=tmp_path / "session.json",
            agent_def_dir=(tmp_path / "resolved-agent-def").resolve(),
            warnings=(),
        ),
    )
    monkeypatch.setattr(
        "houmao.agents.realm_controller.cli.resume_runtime_session",
        lambda **kwargs: _FakeController(),
    )

    exit_code = cli.main(
        [
            "stop-session",
            "--agent-identity",
            "HOUMAO-gpu",
        ]
    )

    assert exit_code == 0
    captured = capsys.readouterr()
    assert "warning: registry cleanup warning" in captured.err


def test_start_session_projects_safe_dual_mail_identity(
    monkeypatch, tmp_path: Path, capsys
) -> None:
    """Start diagnostics expose both identities without protected backend-resolution material."""

    import json
    from houmao.agents.mailbox_runtime_models import (
        FilesystemMailboxResolvedConfig,
        MailboxSlotConfig,
        StalwartMailboxResolvedConfig,
    )

    _isolate_agent_def_resolution(monkeypatch, tmp_path)
    offline = FilesystemMailboxResolvedConfig(
        transport="filesystem",
        agent_id="owner",
        principal_id="owner",
        binding_id="offline-id",
        bindings_version="offline-revision",
        address="alice@houmao.localhost",
        filesystem_root=tmp_path / "private-store",
    )
    online = StalwartMailboxResolvedConfig(
        transport="stalwart",
        agent_id="owner",
        principal_id="owner",
        binding_id="online-id",
        bindings_version="online-revision",
        address="alice@example.test",
        jmap_url="https://provider.example.test/jmap",
        management_url="https://provider.example.test/private-admin",
        login_identity="private-login",
        credential_ref="private-credential-ref",
        credential_file=tmp_path / "private-token",
    )
    mailboxes = MailboxesResolvedConfig(
        offline=MailboxSlotConfig(revision="offline-revision", binding=offline),
        online=MailboxSlotConfig(revision="online-revision", binding=online),
    )
    controller = SimpleNamespace(
        manifest_path=tmp_path / "manifest.json",
        agent_id="owner",
        agent_identity=None,
        gateway_mode="managed",
        agent_identity_warnings=(),
        startup_warnings=(),
        parsing_mode=None,
        launch_plan=SimpleNamespace(backend="codex_headless", tool="codex", mailboxes=mailboxes),
    )
    monkeypatch.setattr(
        "houmao.agents.realm_controller.cli.start_runtime_session", lambda **kwargs: controller
    )
    assert (
        cli.main(
            ["start-session", "--brain-manifest", str(tmp_path / "brain.yaml"), "--role", "worker"]
        )
        == 0
    )
    output = capsys.readouterr().out
    payload = json.loads(output)
    assert "mailbox" not in payload
    assert payload["mailboxes"]["offline"]["binding"]["binding_id"] == "offline-id"
    assert payload["mailboxes"]["online"]["binding"]["binding_id"] == "online-id"
    assert payload["canonical_mail_identity"] == {
        "channel": "online",
        "address": "alice@example.test",
    }
    for private in (
        "credential_ref",
        "credential_file",
        "login_identity",
        "management_url",
        "private-token",
        "private-store",
    ):
        assert private not in output
