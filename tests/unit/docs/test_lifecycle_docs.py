"""Documentation and system-skill guards for simplified managed-agent lifecycle."""

from __future__ import annotations

from pathlib import Path
import tomllib


REPO_ROOT = Path(__file__).resolve().parents[3]


def _read(relative_path: str) -> str:
    """Read one repository document as UTF-8 text."""

    return (REPO_ROOT / relative_path).read_text(encoding="utf-8")


def test_primary_lifecycle_docs_cover_home_and_process_verbs() -> None:
    """Core CLI, launch-profile, and session-lifecycle docs use the minimal verb model."""

    cli_ref = _read("docs/reference/cli/houmao-mgr.md")
    launch_profiles = _read("docs/getting-started/launch-profiles.md")
    session_lifecycle = _read("docs/reference/run-phase/session-lifecycle.md")
    recovery = _read("docs/reference/run-phase/degraded-stale-recovery.md")

    for text in (cli_ref, launch_profiles, session_lifecycle):
        assert "project agents create" in text
        assert "project agents launch" in text
        assert "project agents rebuild" in text
        assert "agents self restart" in text
        assert "--reuse-home" not in text
        assert "--force keep-stale" not in text
        assert "--force clean" not in text
        assert "cleanup session" not in text
        assert "--purge-registry" not in text
        assert "relaunching" not in text

    assert "agents single --agent-name reviewer start --chat-session-mode tool_last_or_new" in (
        cli_ref
    )
    assert "agents single --agent-id <id> restart --chat-session-mode tool_last_or_new" in cli_ref
    assert "--chat-session-id" in cli_ref
    assert "remove --purge" in cli_ref
    assert "remove --force --purge" in cli_ref
    assert "cleanup logs" in cli_ref
    assert "cleanup mailbox" in cli_ref
    assert "degraded-stale-recovery.md" in cli_ref

    assert "agents single --agent-id <id> stop" in recovery
    assert "agents single --agent-id <id> restart" in recovery
    assert "agents single --agent-id <id> remove --force --purge" in recovery
    assert "cleanup session" not in recovery
    assert "--purge-registry" not in recovery


def test_manual_and_system_skills_use_simplified_lifecycle_verbs() -> None:
    """Packaged manuals and public system skills match the simplified lifecycle model."""

    lifecycle_manual = _read("src/houmao/srv_ctrl/assets/manual/operate/lifecycle.md")
    gateway_manual = _read("src/houmao/srv_ctrl/assets/manual/communicate/gateway.md")

    for token in (
        "project agents create",
        "project agents launch",
        "project agents rebuild",
        "agents single ... start",
        "agents single ... stop",
        "agents single ... restart",
        "agents self restart",
        "remove --dry-run",
        "cleanup logs",
        "cleanup mailbox",
    ):
        assert token in lifecycle_manual
    assert "relaunch" not in lifecycle_manual.lower()
    assert "cleanup session" not in lifecycle_manual
    assert "--purge-registry" not in lifecycle_manual
    assert "agents single --agent-id ID restart" in gateway_manual
    assert "relaunch" not in gateway_manual.lower()

    manifest = tomllib.loads(_read("src/houmao/agents/assets/system_skills/manifest.toml"))
    instance_routine = next(
        entry
        for entry in manifest["shared_routines"]
        if entry["logical_id"] == "houmao-agent-instance"
    )
    commands = set(instance_routine["commands"])
    assert "relaunch" not in commands
    assert {"create", "launch", "rebuild", "start", "stop", "restart", "remove", "cleanup"} <= (
        commands
    )
    instance_root = (
        REPO_ROOT
        / "src/houmao/agents/assets/system_skills/public"
        / "houmao-shared-routines/subskills/houmao-agent-instance"
    )
    assert not (instance_root / "commands/relaunch.md").exists()
    for cmd in ("create", "launch", "rebuild", "start", "stop", "restart", "remove", "cleanup"):
        assert (instance_root / "commands" / f"{cmd}.md").is_file()
