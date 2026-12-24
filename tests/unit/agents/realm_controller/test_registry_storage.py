from __future__ import annotations

import json
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Callable, Literal

import pytest
from pydantic import ValidationError

from houmao.agents.realm_controller.agent_identity import derive_agent_id_from_name
from houmao.agents.realm_controller.errors import SessionManifestError
from houmao.agents.realm_controller.registry_models import (
    ExternalManagedAgentRegistryRecordV1,
    LiveAgentRegistryRecordV2,
    ManagedAgentRegistryRecordV3,
    RegistryIdentityV1,
    RegistryLifecycleV1,
    RegistryLivenessV1,
    RegistryRuntimeV1,
    RegistryMailboxesV1,
    RegistryMailboxSlotV1,
    RegistryTerminalV1,
    RegistryTerminalV2,
)
from houmao.agents.realm_controller.registry_storage import (
    DEFAULT_REGISTRY_LEASE_TTL,
    EXTERNAL_MANAGED_AGENT_REGISTRY_SCHEMA,
    LIVE_AGENT_REGISTRY_SCHEMA,
    TMUX_BACKED_REGISTRY_SENTINEL_LEASE_TTL,
    cleanup_stale_live_agent_records,
    external_record_path_for_agent_id,
    list_external_managed_agent_records,
    load_external_managed_agent_record_by_agent_id,
    new_external_agent_id,
    new_registry_generation_id,
    publish_external_managed_agent_record,
    publish_live_agent_record,
    remove_external_managed_agent_record,
    resolve_external_managed_agent_records_by_name,
    resolve_cleanup_managed_agent_record_by_agent_id,
    resolve_global_registry_root,
    resolve_live_agent_record,
    resolve_live_agent_records_by_terminal_session_name,
    resolve_known_managed_agent_records,
    resolve_managed_agent_records_by_name,
    resolve_relaunchable_managed_agent_record_by_agent_id,
)
from houmao.agents.realm_controller.schema_validation import load_schema
from houmao.execution.tmux import (
    TmuxCommandResult,
    TmuxServer,
    current_tmux_socket_path,
    tmux_server_scope,
)
from houmao.owned_paths import HOUMAO_GLOBAL_REGISTRY_DIR_ENV_VAR
from houmao.server.models import HoumaoManagedAgentIdentity


def _sample_record(
    *,
    agent_name: str = "HOUMAO-gpu",
    generation_id: str = "generation-1",
    now: datetime | None = None,
    lease_ttl: timedelta = DEFAULT_REGISTRY_LEASE_TTL,
) -> ManagedAgentRegistryRecordV3:
    return _sample_lifecycle_record(
        agent_name=agent_name, generation_id=generation_id, now=now, lease_ttl=lease_ttl
    )


def _sample_lifecycle_record(
    *,
    agent_name: str = "HOUMAO-gpu",
    generation_id: str = "generation-1",
    now: datetime | None = None,
    lease_ttl: timedelta = DEFAULT_REGISTRY_LEASE_TTL,
    lifecycle_state: Literal["active", "stopped", "retired"] = "active",
    relaunchable: bool = True,
    stop_reason: str | None = "operator_stop",
) -> ManagedAgentRegistryRecordV3:
    published_at = now or datetime.now(UTC)
    current_session_name = agent_name if lifecycle_state == "active" else None
    return ManagedAgentRegistryRecordV3(
        agent_name=agent_name,
        agent_id=derive_agent_id_from_name(agent_name),
        generation_id=generation_id,
        lifecycle=RegistryLifecycleV1(
            state=lifecycle_state,
            relaunchable=relaunchable,
            state_updated_at=published_at.isoformat(timespec="seconds"),
            stopped_at=(
                published_at.isoformat(timespec="seconds")
                if lifecycle_state in {"stopped", "retired"}
                else None
            ),
            stop_reason=stop_reason if lifecycle_state in {"stopped", "retired"} else None,
        ),
        mode="headless",
        identity=RegistryIdentityV1(backend="claude_headless", tool="claude"),
        runtime=RegistryRuntimeV1(
            manifest_path="/tmp/runtime/session/manifest.json",
            session_root="/tmp/runtime/session",
            agent_def_dir="/tmp/agents",
        ),
        terminal=RegistryTerminalV2(
            current_session_name=current_session_name,
            last_session_name=agent_name,
        ),
        liveness=(
            RegistryLivenessV1(
                published_at=published_at.isoformat(timespec="seconds"),
                lease_expires_at=(published_at + lease_ttl).isoformat(timespec="seconds"),
            )
            if lifecycle_state == "active"
            else None
        ),
        gateway=None,
        mailboxes=RegistryMailboxesV1(
            offline=RegistryMailboxSlotV1(revision="offline-empty", binding=None),
            online=RegistryMailboxSlotV1(revision="online-empty", binding=None),
        ),
        canonical_mail_identity=None,
    )


def _sample_external_record(
    *,
    local_name: str = "remote-worker",
    external_agent_id: str | None = None,
    generation_id: str = "external-generation-1",
    now: datetime | None = None,
) -> ExternalManagedAgentRegistryRecordV1:
    timestamp = (now or datetime.now(UTC)).isoformat(timespec="seconds")
    return ExternalManagedAgentRegistryRecordV1(
        local_name=local_name,
        external_agent_id=external_agent_id or new_external_agent_id(),
        generation_id=generation_id,
        pair_api_base_url="http://127.0.0.1:9899",
        remote_agent_ref="remote-agent",
        gateway_expected=True,
        created_at_utc=timestamp,
        updated_at_utc=timestamp,
        verified_at_utc=timestamp,
        cached_identity=HoumaoManagedAgentIdentity(
            tracked_agent_id="remote-agent",
            transport="headless",
            tool="codex",
            agent_name="remote-worker-upstream",
            agent_id="remote-agent-id",
            lifecycle_state="active",
        ),
    )


class _SchemaInvalidDumpRecord(ManagedAgentRegistryRecordV3):
    """Test-only model that emits a schema-invalid payload on dump."""

    def model_dump(self, *args: object, **kwargs: object) -> dict[str, object]:
        payload = super().model_dump(*args, **kwargs)
        payload["runtime"] = {}
        return payload


def test_default_registry_root_uses_platformdirs_config_anchor(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    fake_user_config_path = tmp_path / "config" / "houmao"
    monkeypatch.delenv(HOUMAO_GLOBAL_REGISTRY_DIR_ENV_VAR, raising=False)
    monkeypatch.setattr(
        "houmao.owned_paths.platformdirs.user_config_path",
        lambda **kwargs: fake_user_config_path,
    )

    assert resolve_global_registry_root() == (fake_user_config_path / "registry").resolve()


def test_registry_root_honors_absolute_env_override(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    override_root = tmp_path / "custom-registry"
    monkeypatch.setenv(HOUMAO_GLOBAL_REGISTRY_DIR_ENV_VAR, str(override_root))

    assert resolve_global_registry_root() == override_root.resolve()


def test_registry_publish_and_resolve_accepts_friendly_name(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv(HOUMAO_GLOBAL_REGISTRY_DIR_ENV_VAR, str(tmp_path / "registry"))
    record = _sample_record(agent_name="gpu")

    published = publish_live_agent_record(record)
    resolved = resolve_live_agent_record("gpu")

    assert published.agent_id == derive_agent_id_from_name("gpu")
    assert resolved is not None
    assert resolved.agent_name == "gpu"
    assert resolved.generation_id == "generation-1"


def test_registry_rejects_unsupported_legacy_projection(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    registry_root = tmp_path / "registry"
    monkeypatch.setenv(HOUMAO_GLOBAL_REGISTRY_DIR_ENV_VAR, str(registry_root))
    legacy_record = _sample_record(agent_name="gpu")
    record_path = registry_root / "live_agents" / legacy_record.agent_id / "record.json"
    record_path.parent.mkdir(parents=True)
    legacy_payload = legacy_record.model_dump(mode="json")
    legacy_payload["schema_version"] = 2
    record_path.write_text(
        json.dumps(legacy_payload, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )

    resolved = resolve_live_agent_record("gpu")

    assert resolved is None


def test_registry_resolves_exact_terminal_session_matches(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv(HOUMAO_GLOBAL_REGISTRY_DIR_ENV_VAR, str(tmp_path / "registry"))
    publish_live_agent_record(_sample_record(agent_name="gpu-a"))
    publish_live_agent_record(_sample_record(agent_name="gpu-b"))

    resolved = resolve_live_agent_records_by_terminal_session_name("gpu-a")

    assert len(resolved) == 1
    assert resolved[0].agent_name == "gpu-a"
    assert resolved[0].terminal.session_name == "gpu-a"


def test_registry_terminal_session_lookup_skips_expired_records(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv(HOUMAO_GLOBAL_REGISTRY_DIR_ENV_VAR, str(tmp_path / "registry"))
    now = datetime(2026, 3, 13, 12, 0, tzinfo=UTC)
    published_at = now - timedelta(days=2)
    publish_live_agent_record(
        _sample_record(
            agent_name="gpu",
            now=published_at,
        ),
        now=published_at,
    )

    resolved = resolve_live_agent_records_by_terminal_session_name("gpu", now=now)

    assert resolved == ()


def test_tmux_sentinel_record_resolves_after_former_lease_boundaries(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    registry_root = tmp_path / "registry"
    monkeypatch.setenv(HOUMAO_GLOBAL_REGISTRY_DIR_ENV_VAR, str(registry_root))
    now = datetime(2026, 5, 1, 12, 0, tzinfo=UTC)
    published_at = now - timedelta(days=31)
    publish_live_agent_record(
        _sample_record(
            agent_name="gpu",
            now=published_at,
            lease_ttl=TMUX_BACKED_REGISTRY_SENTINEL_LEASE_TTL,
        ),
        now=published_at,
    )

    by_name = resolve_live_agent_record("gpu", now=now)
    by_session = resolve_live_agent_records_by_terminal_session_name("gpu", now=now)

    assert by_name is not None
    assert by_name.agent_name == "gpu"
    assert len(by_session) == 1
    assert by_session[0].agent_name == "gpu"


def test_stopped_registry_record_is_relaunchable_and_not_live(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv(HOUMAO_GLOBAL_REGISTRY_DIR_ENV_VAR, str(tmp_path / "registry"))
    record = _sample_lifecycle_record(agent_name="gpu", lifecycle_state="stopped")

    published = publish_live_agent_record(record)

    assert published.lifecycle.state == "stopped"
    assert resolve_live_agent_record("gpu") is None
    all_matches = resolve_managed_agent_records_by_name("gpu")
    assert len(all_matches) == 1
    assert all_matches[0].lifecycle.state == "stopped"
    relaunchable = resolve_relaunchable_managed_agent_record_by_agent_id(published.agent_id)
    assert relaunchable is not None
    assert relaunchable.lifecycle.state == "stopped"
    assert relaunchable.terminal.current_session_name is None
    assert relaunchable.terminal.last_session_name == "gpu"
    cleanup_record = resolve_cleanup_managed_agent_record_by_agent_id(published.agent_id)
    assert cleanup_record is not None
    assert cleanup_record.runtime.session_root == "/tmp/runtime/session"


def test_known_registry_resolution_includes_stopped_record_by_id(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv(HOUMAO_GLOBAL_REGISTRY_DIR_ENV_VAR, str(tmp_path / "registry"))
    record = _sample_lifecycle_record(agent_name="gpu", lifecycle_state="stopped")
    published = publish_live_agent_record(record)

    matches = resolve_known_managed_agent_records(published.agent_id)

    assert len(matches) == 1
    assert matches[0].agent_id == published.agent_id
    assert matches[0].lifecycle.state == "stopped"
    assert resolve_live_agent_record(published.agent_id) is None


def test_known_registry_resolution_reports_name_ambiguity(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv(HOUMAO_GLOBAL_REGISTRY_DIR_ENV_VAR, str(tmp_path / "registry"))
    first = _sample_lifecycle_record(
        agent_name="gpu",
        lifecycle_state="stopped",
        generation_id="generation-a",
    ).model_copy(update={"agent_id": "abc123"})
    second = _sample_lifecycle_record(
        agent_name="gpu",
        lifecycle_state="stopped",
        generation_id="generation-b",
    ).model_copy(update={"agent_id": "def456"})
    publish_live_agent_record(first)
    publish_live_agent_record(second)

    matches = resolve_known_managed_agent_records("gpu")

    assert {match.agent_id for match in matches} == {"abc123", "def456"}


def test_retired_registry_record_is_durable_but_not_relaunchable(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv(HOUMAO_GLOBAL_REGISTRY_DIR_ENV_VAR, str(tmp_path / "registry"))
    record = _sample_lifecycle_record(
        agent_name="gpu",
        lifecycle_state="retired",
        relaunchable=False,
    )

    published = publish_live_agent_record(record)

    assert published.lifecycle.state == "retired"
    assert resolve_live_agent_record("gpu") is None
    all_matches = resolve_managed_agent_records_by_name("gpu")
    assert len(all_matches) == 1
    assert all_matches[0].lifecycle.state == "retired"
    assert resolve_relaunchable_managed_agent_record_by_agent_id(published.agent_id) is None
    cleanup_record = resolve_cleanup_managed_agent_record_by_agent_id(published.agent_id)
    assert cleanup_record is not None
    assert cleanup_record.lifecycle.state == "retired"


def test_registry_rejects_fresh_duplicate_generation(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv(HOUMAO_GLOBAL_REGISTRY_DIR_ENV_VAR, str(tmp_path / "registry"))
    publish_live_agent_record(_sample_record(generation_id="generation-1"))

    with pytest.raises(SessionManifestError, match="ownership conflict"):
        publish_live_agent_record(_sample_record(generation_id="generation-2"))


def test_registry_rejects_fresh_lifecycle_duplicate_generation(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv(HOUMAO_GLOBAL_REGISTRY_DIR_ENV_VAR, str(tmp_path / "registry"))
    publish_live_agent_record(_sample_lifecycle_record(generation_id="generation-1"))

    with pytest.raises(SessionManifestError, match="ownership conflict"):
        publish_live_agent_record(_sample_lifecycle_record(generation_id="generation-2"))


def test_registry_allows_new_active_generation_after_stopped_record(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv(HOUMAO_GLOBAL_REGISTRY_DIR_ENV_VAR, str(tmp_path / "registry"))
    publish_live_agent_record(
        _sample_lifecycle_record(
            agent_name="gpu",
            generation_id="generation-1",
            lifecycle_state="stopped",
        )
    )

    published = publish_live_agent_record(
        _sample_lifecycle_record(
            agent_name="gpu",
            generation_id="generation-2",
            lifecycle_state="active",
        )
    )

    assert published.lifecycle.state == "active"
    assert published.generation_id == "generation-2"
    assert published.terminal.current_session_name == "gpu"


def test_resolve_live_agent_record_returns_none_for_malformed_record(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    registry_root = tmp_path / "registry"
    monkeypatch.setenv(HOUMAO_GLOBAL_REGISTRY_DIR_ENV_VAR, str(registry_root))
    record_dir = registry_root / "live_agents" / derive_agent_id_from_name("HOUMAO-gpu")
    record_dir.mkdir(parents=True)
    (record_dir / "record.json").write_text("{not-json}\n", encoding="utf-8")

    assert resolve_live_agent_record("gpu") is None


def test_registry_rejects_naive_timestamps() -> None:
    with pytest.raises(ValidationError, match="timezone-aware ISO-8601 timestamp"):
        LiveAgentRegistryRecordV2(
            agent_name="HOUMAO-gpu",
            agent_id=derive_agent_id_from_name("HOUMAO-gpu"),
            generation_id="generation-1",
            published_at="2026-03-13T12:00:00",
            lease_expires_at="2026-03-14T12:00:00",
            identity=RegistryIdentityV1(backend="claude_headless", tool="claude"),
            runtime=RegistryRuntimeV1(
                manifest_path="/tmp/runtime/session/manifest.json",
                session_root="/tmp/runtime/session",
                agent_def_dir="/tmp/agents",
            ),
            terminal=RegistryTerminalV1(session_name="HOUMAO-gpu"),
        )


@pytest.mark.parametrize(
    ("record", "match"),
    [
        (
            lambda: _sample_lifecycle_record(lifecycle_state="retired", relaunchable=True),
            "retired lifecycle records must not remain relaunchable",
        ),
        (
            lambda: ManagedAgentRegistryRecordV3(
                **{
                    **_sample_lifecycle_record(lifecycle_state="stopped").model_dump(),
                    "lifecycle": {
                        "state": "stopped",
                        "relaunchable": True,
                        "state_updated_at": "2026-03-13T12:00:00+00:00",
                        "stopped_at": None,
                        "stop_reason": "operator_stop",
                    },
                }
            ),
            "stopped_at is required",
        ),
    ],
)
def test_registry_rejects_invalid_lifecycle_shapes(
    record: Callable[[], object],
    match: str,
) -> None:
    with pytest.raises(ValidationError, match=match):
        record()


def test_registry_schema_is_packaged_and_covers_optional_gateway_and_mailbox_groups() -> None:
    schema = load_schema(LIVE_AGENT_REGISTRY_SCHEMA)

    gateway = schema["properties"]["gateway"]
    mailboxes = schema["properties"]["mailboxes"]
    assert gateway["anyOf"][1]["type"] == "null"
    assert mailboxes["$ref"] == "#/$defs/RegistryMailboxesV1"
    slots = schema["$defs"]["RegistryMailboxesV1"]
    assert slots["required"] == ["offline", "online"]
    binding = schema["$defs"]["RegistryMailboxBindingV1"]
    assert "agent_id" in binding["required"]
    assert "binding_id" in binding["required"]
    assert "credential_ref" not in binding["properties"]


def test_cleanup_removes_expired_or_malformed_live_agent_dirs(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    registry_root = tmp_path / "registry"
    monkeypatch.setenv(HOUMAO_GLOBAL_REGISTRY_DIR_ENV_VAR, str(registry_root))
    monkeypatch.setattr(
        "houmao.agents.realm_controller.registry_storage.tmux_session_exists",
        lambda *, session_name: True,
    )
    live_agents_dir = registry_root / "live_agents"
    live_agents_dir.mkdir(parents=True)

    fresh_now = datetime(2026, 3, 13, 12, 0, tzinfo=UTC)
    expired_record = _sample_record(
        agent_name="HOUMAO-old",
        generation_id=new_registry_generation_id(),
        now=fresh_now - timedelta(days=2),
    )
    expired_dir = live_agents_dir / expired_record.agent_id
    expired_dir.mkdir()
    (expired_dir / "record.json").write_text(
        json.dumps(expired_record.model_dump(mode="json"), indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )

    malformed_dir = live_agents_dir / "malformed"
    malformed_dir.mkdir()
    (malformed_dir / "record.json").write_text("{not-json}\n", encoding="utf-8")

    fresh_record = _sample_record(
        agent_name="HOUMAO-fresh",
        generation_id=new_registry_generation_id(),
        now=fresh_now,
    )
    fresh_dir = live_agents_dir / fresh_record.agent_id
    fresh_dir.mkdir()
    (fresh_dir / "record.json").write_text(
        json.dumps(fresh_record.model_dump(mode="json"), indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )

    result = cleanup_stale_live_agent_records(
        now=fresh_now,
        grace_period=timedelta(seconds=0),
    )

    assert sorted(result.removed_agent_ids) == sorted([expired_record.agent_id, "malformed"])
    assert result.preserved_agent_ids == (fresh_record.agent_id,)
    assert result.failed_agent_ids == ()
    assert not expired_dir.exists()
    assert not malformed_dir.exists()
    assert fresh_dir.exists()


def test_publish_cleans_up_temp_file_when_atomic_replace_fails(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv(HOUMAO_GLOBAL_REGISTRY_DIR_ENV_VAR, str(tmp_path / "registry"))

    def _fail_replace(self: Path, target: Path) -> Path:
        del target
        raise OSError(f"replace failed for {self}")

    monkeypatch.setattr(Path, "replace", _fail_replace)

    with pytest.raises(OSError, match="replace failed"):
        publish_live_agent_record(_sample_record())

    live_agents_dir = tmp_path / "registry" / "live_agents"
    assert list(live_agents_dir.rglob("*.tmp")) == []


def test_publish_rejects_schema_invalid_initial_write_before_creating_record(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    registry_root = tmp_path / "registry"
    monkeypatch.setenv(HOUMAO_GLOBAL_REGISTRY_DIR_ENV_VAR, str(registry_root))
    invalid_record = _SchemaInvalidDumpRecord(**_sample_record().model_dump())

    with pytest.raises(SessionManifestError, match="schema validation failed before publish"):
        publish_live_agent_record(invalid_record)

    assert list(registry_root.rglob("record.json")) == []
    assert list(registry_root.rglob("*.tmp")) == []


def test_publish_rejects_schema_invalid_refresh_before_replacing_existing_record(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    registry_root = tmp_path / "registry"
    monkeypatch.setenv(HOUMAO_GLOBAL_REGISTRY_DIR_ENV_VAR, str(registry_root))
    publish_live_agent_record(_sample_record())

    record_path = (
        registry_root / "live_agents" / derive_agent_id_from_name("HOUMAO-gpu") / "record.json"
    )
    original_text = record_path.read_text(encoding="utf-8")
    invalid_refresh = _SchemaInvalidDumpRecord(**_sample_record().model_dump())

    with pytest.raises(SessionManifestError, match="schema validation failed before publish"):
        publish_live_agent_record(invalid_refresh)

    assert record_path.read_text(encoding="utf-8") == original_text
    assert list(record_path.parent.glob("*.tmp")) == []


def test_cleanup_reports_failed_removals_and_continues(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    registry_root = tmp_path / "registry"
    monkeypatch.setenv(HOUMAO_GLOBAL_REGISTRY_DIR_ENV_VAR, str(registry_root))
    monkeypatch.setattr(
        "houmao.agents.realm_controller.registry_storage.tmux_session_exists",
        lambda *, session_name: True,
    )
    live_agents_dir = registry_root / "live_agents"
    live_agents_dir.mkdir(parents=True)

    now = datetime(2026, 3, 13, 12, 0, tzinfo=UTC)
    expired_record = _sample_record(
        agent_name="HOUMAO-old",
        generation_id=new_registry_generation_id(),
        now=now - timedelta(days=2),
    )
    removable_dir = live_agents_dir / expired_record.agent_id
    removable_dir.mkdir()
    (removable_dir / "record.json").write_text(
        json.dumps(expired_record.model_dump(mode="json"), indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )

    failed_dir = live_agents_dir / "stale-failure"
    failed_dir.mkdir()
    (failed_dir / "record.json").write_text("{not-json}\n", encoding="utf-8")

    fresh_record = _sample_record(
        agent_name="HOUMAO-fresh",
        generation_id=new_registry_generation_id(),
        now=now,
    )
    fresh_dir = live_agents_dir / fresh_record.agent_id
    fresh_dir.mkdir()
    (fresh_dir / "record.json").write_text(
        json.dumps(fresh_record.model_dump(mode="json"), indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )

    def _fake_remove_tree_or_path(
        path: Path, *, allowed_roots: tuple[Path, ...] | None = None
    ) -> None:
        del allowed_roots
        if Path(path).name == "stale-failure":
            raise OSError("directory busy")
        if Path(path).is_symlink() or Path(path).is_file():
            Path(path).unlink()
        else:
            for child in sorted(Path(path).iterdir()):
                if child.is_dir() and not child.is_symlink():
                    _fake_remove_tree_or_path(child)
                else:
                    child.unlink()
            Path(path).rmdir()

    monkeypatch.setattr(
        "houmao.agents.realm_controller.registry_storage.remove_tree_or_path",
        _fake_remove_tree_or_path,
    )

    result = cleanup_stale_live_agent_records(
        now=now,
        grace_period=timedelta(seconds=0),
    )

    assert result.removed_agent_ids == (expired_record.agent_id,)
    assert result.preserved_agent_ids == (fresh_record.agent_id,)
    assert result.failed_agent_ids == ("stale-failure",)
    assert not removable_dir.exists()
    assert fresh_dir.exists()
    assert failed_dir.exists()


def test_cleanup_dry_run_reports_candidates_without_deleting(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    registry_root = tmp_path / "registry"
    monkeypatch.setenv(HOUMAO_GLOBAL_REGISTRY_DIR_ENV_VAR, str(registry_root))
    live_agents_dir = registry_root / "live_agents"
    live_agents_dir.mkdir(parents=True)

    now = datetime(2026, 3, 13, 12, 0, tzinfo=UTC)
    expired_record = _sample_record(
        agent_name="HOUMAO-old",
        generation_id=new_registry_generation_id(),
        now=now - timedelta(days=2),
    )
    expired_dir = live_agents_dir / expired_record.agent_id
    expired_dir.mkdir()
    (expired_dir / "record.json").write_text(
        json.dumps(expired_record.model_dump(mode="json"), indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )

    result = cleanup_stale_live_agent_records(
        now=now,
        grace_period=timedelta(seconds=0),
        dry_run=True,
    )

    assert result.removed_agent_ids == ()
    assert result.planned_agent_ids == (expired_record.agent_id,)
    assert expired_dir.exists()
    assert result.actions == (result.actions[0],)
    assert result.actions[0].outcome == "planned"


def test_cleanup_default_tmux_probe_marks_fresh_record_stale(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    registry_root = tmp_path / "registry"
    monkeypatch.setenv(HOUMAO_GLOBAL_REGISTRY_DIR_ENV_VAR, str(registry_root))
    live_agents_dir = registry_root / "live_agents"
    live_agents_dir.mkdir(parents=True)

    now = datetime(2026, 3, 13, 12, 0, tzinfo=UTC)
    fresh_record = _sample_record(
        agent_name="HOUMAO-fresh",
        generation_id=new_registry_generation_id(),
        now=now,
    )
    fresh_record.terminal.socket_path = str(tmp_path / "owner.sock")
    fresh_dir = live_agents_dir / fresh_record.agent_id
    fresh_dir.mkdir()
    (fresh_dir / "record.json").write_text(
        json.dumps(fresh_record.model_dump(mode="json"), indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(
        "houmao.agents.realm_controller.registry_storage.tmux_session_exists",
        lambda *, session_name: False,
    )

    result = cleanup_stale_live_agent_records(
        now=now,
        grace_period=timedelta(seconds=0),
        dry_run=True,
    )

    assert result.planned_agent_ids == (fresh_record.agent_id,)
    assert result.preserved_agent_ids == ()
    assert result.actions[0].reason == "local tmux liveness probe found no owning session"


def test_cleanup_default_tmux_probe_marks_sentinel_record_stale_when_tmux_dead(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    registry_root = tmp_path / "registry"
    monkeypatch.setenv(HOUMAO_GLOBAL_REGISTRY_DIR_ENV_VAR, str(registry_root))
    live_agents_dir = registry_root / "live_agents"
    live_agents_dir.mkdir(parents=True)

    now = datetime(2026, 5, 1, 12, 0, tzinfo=UTC)
    published_at = now - timedelta(days=31)
    sentinel_record = _sample_record(
        agent_name="HOUMAO-sentinel",
        generation_id=new_registry_generation_id(),
        now=published_at,
        lease_ttl=TMUX_BACKED_REGISTRY_SENTINEL_LEASE_TTL,
    )
    sentinel_record.terminal.socket_path = str(tmp_path / "owner.sock")
    sentinel_dir = live_agents_dir / sentinel_record.agent_id
    sentinel_dir.mkdir()
    (sentinel_dir / "record.json").write_text(
        json.dumps(sentinel_record.model_dump(mode="json"), indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(
        "houmao.agents.realm_controller.registry_storage.tmux_session_exists",
        lambda *, session_name: False,
    )

    result = cleanup_stale_live_agent_records(
        now=now,
        grace_period=timedelta(seconds=0),
        dry_run=True,
    )

    assert result.planned_agent_ids == (sentinel_record.agent_id,)
    assert result.preserved_agent_ids == ()
    assert result.actions[0].reason == "local tmux liveness probe found no owning session"


def test_cleanup_default_tmux_probe_preserves_live_fresh_record(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    registry_root = tmp_path / "registry"
    monkeypatch.setenv(HOUMAO_GLOBAL_REGISTRY_DIR_ENV_VAR, str(registry_root))
    live_agents_dir = registry_root / "live_agents"
    live_agents_dir.mkdir(parents=True)

    now = datetime(2026, 3, 13, 12, 0, tzinfo=UTC)
    fresh_record = _sample_record(
        agent_name="HOUMAO-fresh",
        generation_id=new_registry_generation_id(),
        now=now,
    )
    fresh_record.terminal.socket_path = str(tmp_path / "owner.sock")
    fresh_dir = live_agents_dir / fresh_record.agent_id
    fresh_dir.mkdir()
    (fresh_dir / "record.json").write_text(
        json.dumps(fresh_record.model_dump(mode="json"), indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(
        "houmao.agents.realm_controller.registry_storage.tmux_session_exists",
        lambda *, session_name: True,
    )

    result = cleanup_stale_live_agent_records(
        now=now,
        grace_period=timedelta(seconds=0),
        dry_run=True,
    )

    assert result.planned_agent_ids == ()
    assert result.preserved_agent_ids == (fresh_record.agent_id,)
    assert result.actions[0].reason == "local tmux liveness probe confirmed the owning session"


def test_cleanup_no_tmux_check_preserves_fresh_record_without_local_probe(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    registry_root = tmp_path / "registry"
    monkeypatch.setenv(HOUMAO_GLOBAL_REGISTRY_DIR_ENV_VAR, str(registry_root))
    live_agents_dir = registry_root / "live_agents"
    live_agents_dir.mkdir(parents=True)

    now = datetime(2026, 3, 13, 12, 0, tzinfo=UTC)
    fresh_record = _sample_record(
        agent_name="HOUMAO-fresh",
        generation_id=new_registry_generation_id(),
        now=now,
    )
    fresh_dir = live_agents_dir / fresh_record.agent_id
    fresh_dir.mkdir()
    (fresh_dir / "record.json").write_text(
        json.dumps(fresh_record.model_dump(mode="json"), indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )

    def _unexpected_tmux_probe(*, session_name: str) -> bool:
        del session_name
        raise AssertionError("tmux probe should be skipped when --no-tmux-check is used")

    monkeypatch.setattr(
        "houmao.agents.realm_controller.registry_storage.tmux_session_exists",
        _unexpected_tmux_probe,
    )

    result = cleanup_stale_live_agent_records(
        now=now,
        grace_period=timedelta(seconds=0),
        dry_run=True,
        probe_local_tmux=False,
    )

    assert result.planned_agent_ids == ()
    assert result.preserved_agent_ids == (fresh_record.agent_id,)
    assert result.actions[0].reason == "lease remains fresh and local tmux checking was disabled"


def test_registry_publish_replaces_symlinked_entry_without_touching_source(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    registry_root = tmp_path / "registry"
    monkeypatch.setenv(HOUMAO_GLOBAL_REGISTRY_DIR_ENV_VAR, str(registry_root))
    record = _sample_record()
    external_entry = (tmp_path / "external-entry").resolve()
    external_entry.mkdir(parents=True, exist_ok=True)
    (external_entry / "record.json").write_text('{"external": true}\n', encoding="utf-8")
    entry_path = registry_root / "live_agents" / record.agent_id
    entry_path.parent.mkdir(parents=True, exist_ok=True)
    entry_path.symlink_to(external_entry, target_is_directory=True)

    publish_live_agent_record(record)

    assert entry_path.is_dir()
    assert not entry_path.is_symlink()
    assert (
        json.loads((entry_path / "record.json").read_text(encoding="utf-8"))["agent_id"]
        == record.agent_id
    )
    assert json.loads((external_entry / "record.json").read_text(encoding="utf-8")) == {
        "external": True
    }


def test_registry_cleanup_unlinks_symlinked_entry_without_touching_source(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    registry_root = tmp_path / "registry"
    monkeypatch.setenv(HOUMAO_GLOBAL_REGISTRY_DIR_ENV_VAR, str(registry_root))
    external_entry = (tmp_path / "external-entry").resolve()
    external_entry.mkdir(parents=True, exist_ok=True)
    (external_entry / "record.json").write_text('{"external": true}\n', encoding="utf-8")
    symlink_entry = registry_root / "live_agents" / "stale-link"
    symlink_entry.parent.mkdir(parents=True, exist_ok=True)
    symlink_entry.symlink_to(external_entry, target_is_directory=True)

    result = cleanup_stale_live_agent_records(dry_run=False)

    assert result.removed_agent_ids == ("stale-link",)
    assert not symlink_entry.exists()
    assert (external_entry / "record.json").is_file()


def test_external_registry_publish_list_resolve_and_remove(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    registry_root = tmp_path / "registry"
    monkeypatch.setenv(HOUMAO_GLOBAL_REGISTRY_DIR_ENV_VAR, str(registry_root))
    record = _sample_external_record(local_name="remote-a")

    published = publish_external_managed_agent_record(record)
    loaded = load_external_managed_agent_record_by_agent_id(record.external_agent_id)
    matches = resolve_external_managed_agent_records_by_name("remote-a")

    assert published.external_agent_id == record.external_agent_id
    assert loaded == published
    assert list_external_managed_agent_records() == (published,)
    assert matches == (published,)

    removed = remove_external_managed_agent_record(
        record.external_agent_id,
        generation_id=record.generation_id,
    )

    assert removed is True
    assert load_external_managed_agent_record_by_agent_id(record.external_agent_id) is None


def test_external_registry_schema_rejects_invalid_publish_dump(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    registry_root = tmp_path / "registry"
    monkeypatch.setenv(HOUMAO_GLOBAL_REGISTRY_DIR_ENV_VAR, str(registry_root))
    schema = load_schema(EXTERNAL_MANAGED_AGENT_REGISTRY_SCHEMA)
    record = _sample_external_record()
    payload = record.model_dump(mode="json")
    payload["cached_identity"] = {}

    assert "cached_identity" in schema["required"]
    with pytest.raises(ValidationError):
        ExternalManagedAgentRegistryRecordV1.model_validate(payload)


def test_external_registry_replaces_symlinked_entry_without_touching_source(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    registry_root = tmp_path / "registry"
    monkeypatch.setenv(HOUMAO_GLOBAL_REGISTRY_DIR_ENV_VAR, str(registry_root))
    record = _sample_external_record()
    external_entry = (tmp_path / "external-entry").resolve()
    external_entry.mkdir(parents=True, exist_ok=True)
    (external_entry / "record.json").write_text('{"external": true}\n', encoding="utf-8")
    entry_path = registry_root / "external_agents" / record.external_agent_id
    entry_path.parent.mkdir(parents=True, exist_ok=True)
    entry_path.symlink_to(external_entry, target_is_directory=True)

    publish_external_managed_agent_record(record)

    assert entry_path.is_dir()
    assert not entry_path.is_symlink()
    assert (
        json.loads((entry_path / "record.json").read_text(encoding="utf-8"))["external_agent_id"]
        == record.external_agent_id
    )
    assert json.loads((external_entry / "record.json").read_text(encoding="utf-8")) == {
        "external": True
    }


def test_external_registry_read_skips_symlinked_record(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    registry_root = tmp_path / "registry"
    monkeypatch.setenv(HOUMAO_GLOBAL_REGISTRY_DIR_ENV_VAR, str(registry_root))
    record = _sample_external_record()
    record_path = external_record_path_for_agent_id(record.external_agent_id)
    record_path.parent.mkdir(parents=True, exist_ok=True)
    external_record_path = tmp_path / "external-record.json"
    external_record_path.write_text(
        json.dumps(record.model_dump(mode="json"), indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    record_path.symlink_to(external_record_path)

    assert load_external_managed_agent_record_by_agent_id(record.external_agent_id) is None
    assert list_external_managed_agent_records() == ()


def test_stale_local_cleanup_preserves_external_registry_records(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    registry_root = tmp_path / "registry"
    monkeypatch.setenv(HOUMAO_GLOBAL_REGISTRY_DIR_ENV_VAR, str(registry_root))
    record = publish_external_managed_agent_record(_sample_external_record())

    result = cleanup_stale_live_agent_records(dry_run=False)

    assert record.external_agent_id not in result.removed_agent_ids
    assert load_external_managed_agent_record_by_agent_id(record.external_agent_id) == record


@pytest.mark.parametrize(
    ("returncode", "stderr"),
    [(0, ""), (23, ""), (1, "Permission denied")],
)
def test_cleanup_does_not_infer_absence_from_failed_owner_probe(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, returncode: int, stderr: str
) -> None:
    """Keep a fresh record when the selected owner is live or could not be checked."""

    monkeypatch.setenv(HOUMAO_GLOBAL_REGISTRY_DIR_ENV_VAR, str(tmp_path / "registry"))
    record = _sample_record()
    record.terminal.socket_path = "/owner/private.sock"
    published = publish_live_agent_record(record)
    probes: list[tuple[str, str | None]] = []

    def _list_sessions(
        self: TmuxServer, args: Sequence[str], *, sensitive: bool = False, no_start: bool = False
    ) -> TmuxCommandResult:
        assert tuple(args) == ("list-sessions", "-F", "#{session_name}")
        probes.append((self.socket_path, current_tmux_socket_path()))
        stdout = f"{published.terminal.current_session_name}\n" if returncode == 0 else ""
        return TmuxCommandResult(tuple(args), returncode, stdout, stderr)

    monkeypatch.setattr(TmuxServer, "command", _list_sessions)
    with tmux_server_scope("/enclosing/current.sock"):
        result = cleanup_stale_live_agent_records()
        assert current_tmux_socket_path() == "/enclosing/current.sock"
    assert result.removed_agent_ids == ()
    assert result.preserved_agent_ids == (published.agent_id,)
    if returncode:
        assert "owner tmux inspection was unavailable" in result.actions[0].reason
        assert "recorded execution owner" in result.actions[0].reason
    else:
        assert result.actions[0].reason == "local tmux liveness probe confirmed the owning session"
    assert resolve_live_agent_record(published.agent_id) == published
    assert probes == [("/owner/private.sock", "/owner/private.sock")]
    assert current_tmux_socket_path() is None


def test_registry_cleanup_preserves_fresh_record_without_owner_liveness_authority(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A foreign owner cannot justify liveness removal."""

    monkeypatch.setenv(HOUMAO_GLOBAL_REGISTRY_DIR_ENV_VAR, str(tmp_path / "registry"))
    record = _sample_lifecycle_record(lifecycle_state="active")
    record.terminal.socket_path = str(tmp_path / "peer.sock")
    published = publish_live_agent_record(record)

    def _owner_unavailable(*args: object) -> str:
        raise ValueError("Recorded execution owner did not match")

    def _unexpected_probe(*args: object, **kwargs: object) -> bool:
        pytest.fail("Cleanup cannot probe a record without liveness authority")

    monkeypatch.setattr(
        "houmao.agents.realm_controller.registry_storage.require_owner_tmux_socket",
        _owner_unavailable,
    )
    monkeypatch.setattr(
        "houmao.agents.realm_controller.registry_storage.tmux_session_exists",
        _unexpected_probe,
    )
    result = cleanup_stale_live_agent_records()

    assert result.removed_agent_ids == ()
    assert result.preserved_agent_ids == (published.agent_id,)
    assert "unavailable" in result.actions[0].reason
    assert published.agent_id == result.actions[0].agent_id
    assert (result.actions[0].path / "record.json").is_file()


def test_lifecycle_lock_is_stable_and_nonblocking(tmp_path: Path) -> None:
    """Removal can call stop, but a parallel start or rebuild must fail promptly."""

    from concurrent.futures import ThreadPoolExecutor
    from houmao.agents.realm_controller.registry_storage import managed_lifecycle_lock

    env = {HOUMAO_GLOBAL_REGISTRY_DIR_ENV_VAR: str(tmp_path)}

    def contender() -> None:
        """Simulate another owner attempting to enter the same critical section."""
        with managed_lifecycle_lock("selected", env=env):
            pass

    with ThreadPoolExecutor() as pool:
        with managed_lifecycle_lock("selected", env=env):
            contender()
            with pytest.raises(SessionManifestError, match="busy"):
                pool.submit(contender).result(timeout=2)
            with managed_lifecycle_lock("other", env=env):
                pass
        pool.submit(contender).result(timeout=2)


@pytest.mark.parametrize("purge", [False, True])
def test_pending_web_removal_fences_refresh_and_other_owners(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, purge: bool
) -> None:
    """Only a matching, owner-private receipt can complete deletion of a Web manifest."""

    from houmao.agents.realm_controller import registry_storage as storage
    from houmao.srv_ctrl.commands.runtime_cleanup import _build_retired_registry_record_for_cleanup

    monkeypatch.setenv(HOUMAO_GLOBAL_REGISTRY_DIR_ENV_VAR, str(tmp_path / "registry"))
    root = tmp_path / "sessions" / "kimi_web" / "run"
    root.mkdir(parents=True)
    manifest = root / "manifest.json"
    record = _sample_lifecycle_record(lifecycle_state="stopped")
    record = record.model_copy(
        update={
            "identity": RegistryIdentityV1(tool="kimi", backend="kimi_web"),
            "mode": "web",
            "runtime": record.runtime.model_copy(
                update={"manifest_path": str(manifest), "session_root": str(root)}
            ),
        }
    )
    manifest.write_text(
        json.dumps(
            {
                "mode": "web",
                "backend": "kimi_web",
                "agent_id": record.agent_id,
                "registry_generation_id": record.generation_id,
                "backend_state": {},
            }
        )
    )
    record = storage.publish_managed_agent_record(record)
    retired = None if purge else _build_retired_registry_record_for_cleanup(record)
    storage.prepare_managed_removal(record, root, purge=purge)
    receipt = storage._pending_removal_path(record.agent_id)
    assert receipt.stat().st_mode & 0o077 == 0
    with pytest.raises(SessionManifestError, match="pending"):
        with storage.managed_lifecycle_lock(record.agent_id):
            pytest.fail("A new lifecycle operation acquired a reserved agent")
    with storage._managed_agent_record_lock(record.agent_id, env=None):
        with pytest.raises(SessionManifestError, match="busy"):
            storage.finish_committed_removal(record.agent_id, purge=purge)
    with pytest.raises(SessionManifestError, match="pending"):
        storage.publish_managed_agent_record(record)
    with pytest.raises(SessionManifestError, match="pending"):
        storage.remove_managed_agent_record(record.agent_id)
    with pytest.raises(SessionManifestError, match="verified"):
        storage.finalize_managed_removal(record, root, retired=retired)
    manifest.unlink()
    root.rmdir()
    receipt.chmod(0o644)
    with pytest.raises(SessionManifestError, match="Unsafe"):
        storage.finalize_managed_removal(record, root, retired=retired)
    receipt.chmod(0o600)
    changed = record.model_copy(update={"agent_name": "other"})
    target = storage.record_path_for_agent_id(record.agent_id)
    target.write_text(changed.model_dump_json())
    with pytest.raises(SessionManifestError, match="changed"):
        storage.finalize_managed_removal(record, root, retired=retired)
    assert storage.load_managed_agent_record_by_agent_id(record.agent_id) == changed
    target.write_text(record.model_dump_json())
    storage.finalize_managed_removal(record, root, retired=retired)
    assert storage.load_managed_agent_record_by_agent_id(record.agent_id) == retired
    assert not receipt.exists()
    with pytest.raises(SessionManifestError, match="stale manifest"):
        storage.publish_managed_agent_record(record)
