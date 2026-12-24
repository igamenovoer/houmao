from __future__ import annotations

from dataclasses import replace

from datetime import UTC, datetime, timedelta, tzinfo
import json
import sqlite3
import shutil
import subprocess
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Callable

from fastapi import HTTPException
from fastapi.testclient import TestClient
from tests.fixtures.gateway_access import (
    FixtureProofAuth,
    enroll_fixture_admin,
    fixture_admin_key,
    gateway_fixture_client,
)
import pytest
from pydantic import ValidationError

import houmao.agents.realm_controller.gateway_service as gateway_service_module
from houmao.agents.mailbox_runtime_models import (
    FilesystemMailboxResolvedConfig,
    StalwartMailboxResolvedConfig,
)
from houmao.agents.mailbox_runtime_support import (
    install_runtime_mailbox_system_skills_for_tool,
    mailbox_env_bindings,
    resolved_mailbox_config_from_payload,
)
from houmao.agents.realm_controller.agent_identity import (
    AGENT_ID_ENV_VAR,
    AGENT_MANIFEST_PATH_ENV_VAR,
)
from houmao.agents.realm_controller.errors import (
    GatewayAttachError,
    GatewayHttpError,
    LaunchPlanError,
    RetiredJoinedSessionError,
    SessionManifestError,
)
from houmao.agents.realm_controller.gateway_access_runtime import gateway_access_for_manifest
from houmao.agents.realm_controller.gateway_client import GatewayEndpoint
from houmao.agents.realm_controller.gateway_models import (
    BlueprintGatewayDefaults,
    GatewayCurrentInstanceV1,
    GatewayChatSessionSelectorV1,
    GatewayControlInputRequestV1,
    GatewayDiagnosticLoggingConfigV1,
    GatewayExecutionModelReasoningV1,
    GatewayExecutionModelV1,
    GatewayExecutionOverrideV1,
    GatewayMailActionResponseV1,
    GatewayMailArchiveRequestV1,
    GatewayMailListRequestV1,
    GatewayMailMarkRequestV1,
    GatewayMailMessageRequestV1,
    GatewayMailMoveRequestV1,
    GatewayMailNotifierPutV1,
    GatewayMailPostRequestV1,
    GatewayMailReplyRequestV1,
    GatewayMailSendRequestV1,
    GatewayPromptControlErrorV1,
    GatewayPromptControlRequestV1,
    GatewayPromptControlResultV1,
    GatewayRequestCreateV1,
    GatewayRequestPayloadInterruptV1,
    GatewayRequestPayloadSubmitPromptV1,
    GatewayReminderCreateBatchV1,
    GatewayReminderDefinitionV1,
    GatewayReminderPutV1,
    GatewayReminderSendKeysV1,
    GatewayDesiredConfigV1,
    GatewayTuiTrackingTimingConfigV1,
    GatewayTuiTrackingTimingOverridesV1,
    resolve_gateway_tui_tracking_timing_config,
)
from houmao.agents.realm_controller.gateway_service import (
    GatewayServiceRuntime,
    create_app,
)
from houmao.agents.realm_controller.backends.dispatch_control import HeadlessDispatchControl
from houmao.gateway.plugins import PluginDispatchError, PluginEvent
from houmao.agents.realm_controller.gateway_storage import (
    AGENT_GATEWAY_HOST_ENV_VAR,
    AGENT_GATEWAY_PORT_ENV_VAR,
    AGENT_GATEWAY_PROTOCOL_VERSION_ENV_VAR,
    AGENT_GATEWAY_STATE_PATH_ENV_VAR,
    GatewayCapabilityPublication,
    GatewayMailNotifierRecord,
    GatewayPaths,
    build_gateway_manifest,
    ensure_gateway_capability,
    gateway_paths_from_manifest_path,
    gateway_paths_from_session_root,
    load_gateway_current_instance,
    load_gateway_desired_config,
    load_gateway_manifest,
    read_gateway_mail_notifier_record,
    read_gateway_notifier_audit_records,
    refresh_gateway_manifest_publication,
    write_gateway_desired_config,
    write_gateway_current_instance,
)


from houmao.agents.realm_controller.loaders import load_blueprint
from houmao.agents.realm_controller.manifest import (
    SessionManifestRequest,
    build_session_manifest_payload,
    default_manifest_path,
    load_session_manifest,
    parse_session_manifest_payload,
    write_session_manifest,
)
from houmao.agents.realm_controller.models import (
    LaunchPlan,
    RoleInjectionPlan,
    SessionControlResult,
)
from houmao.agents.realm_controller.runtime import (
    RuntimeSessionController,
    _same_session_gateway_is_alive,
    _same_session_gateway_shell_command,
    _start_gateway_process,
)


if not hasattr(gateway_service_module, "HeadlessInteractiveSession"):
    gateway_service_module.HeadlessInteractiveSession = object
from houmao.agents.realm_controller.backends.tmux_runtime import TmuxPaneRecord
from houmao.cao.models import CaoSuccessResponse, CaoTerminal
from houmao.cao.rest_client import CaoApiError
from houmao.agents.mailbox_runtime_models import MailboxesResolvedConfig, MailboxSlotConfig
from houmao.mailbox.scope import MailScope
from houmao.mailbox import MailboxPrincipal, bootstrap_filesystem_mailbox
from houmao.mailbox.filesystem import resolve_active_mailbox_local_sqlite_path
from houmao.mailbox.managed import (
    DeliveryRequest,
    StateUpdateRequest,
    deliver_message,
    update_mailbox_state,
)
from houmao.mailbox.protocol import (
    HOUMAO_NO_REPLY_POLICY_VALUE,
    HOUMAO_OPERATOR_ADDRESS,
    HOUMAO_OPERATOR_MAILBOX_REPLY_POLICY_VALUE,
    HOUMAO_REPLY_POLICY_HEADER_NAME,
    MailboxMessage,
    is_operator_origin_headers,
    operator_origin_reply_policy,
    parse_message_document,
    serialize_message_document,
)
from houmao.mailbox.stalwart import (
    materialize_stalwart_session_credential,
    StalwartError,
    build_stalwart_credential_ref,
    runtime_stalwart_credential_path,
)
from houmao.mailbox.stalwart_models import JmapMetadataPage, JmapMetadataQuery, ValidatedJmapBinding
from houmao.agents.realm_controller.agent_identity import derive_agent_id_from_name
from houmao.server.models import (
    HoumaoDegradedChatContextDiagnostic,
    HoumaoHookObservationCounters,
    HoumaoManagedAgentDetailResponse,
    HoumaoManagedAgentHeadlessDetailView,
    HoumaoManagedAgentIdentity,
    HoumaoManagedAgentLastTurnView,
    HoumaoManagedAgentStateResponse,
    HoumaoManagedAgentTurnView,
    HoumaoObservationChannel,
    HoumaoParsedSurface,
    HoumaoRecentTransition,
    HoumaoStabilityMetadata,
    HoumaoTerminalHistoryResponse,
    HoumaoTerminalSnapshotHistoryEntry,
    HoumaoTerminalSnapshotHistoryResponse,
    HoumaoTerminalStateResponse,
    HoumaoTrackedDiagnostics,
    HoumaoTrackedLastTurn,
    HoumaoTrackedSessionIdentity,
    HoumaoTrackedSurface,
    HoumaoTrackedTurn,
)

pytestmark = pytest.mark.usefixtures("gateway_fixture_access")


def test_gateway_prompt_control_models_use_schema_two_and_ready_only_by_default() -> None:
    request = GatewayPromptControlRequestV1(prompt="hello")

    assert request.schema_version == 2
    assert request.admission_policy == "ready_only"
    assert "force" not in request.model_dump(mode="json")


@pytest.mark.parametrize("admission_policy", ["ready_only", "if_no_pending", "always"])
def test_gateway_prompt_control_models_accept_each_admission_policy(
    admission_policy: str,
) -> None:
    request = GatewayPromptControlRequestV1.model_validate(
        {
            "schema_version": 2,
            "prompt": "hello",
            "admission_policy": admission_policy,
        }
    )

    assert request.admission_policy == admission_policy


@pytest.mark.parametrize(
    "payload",
    [
        {"schema_version": 1, "prompt": "hello"},
        {"schema_version": 2, "prompt": "hello", "force": True},
    ],
)
def test_gateway_prompt_control_models_reject_legacy_payloads(
    payload: dict[str, object],
) -> None:
    with pytest.raises(ValidationError):
        GatewayPromptControlRequestV1.model_validate(payload)


def test_gateway_prompt_control_result_shapes_report_policy_without_forced() -> None:
    success = GatewayPromptControlResultV1(
        admission_policy="if_no_pending",
        detail="Prompt dispatched.",
    ).model_dump(mode="json")
    refusal = GatewayPromptControlErrorV1(
        admission_policy="if_no_pending",
        error_code="pending_input",
        detail="Provider queue is occupied.",
    ).model_dump(mode="json")

    assert success["admission_policy"] == "if_no_pending"
    assert refusal["admission_policy"] == "if_no_pending"
    assert "forced" not in success
    assert "forced" not in refusal


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _wait_until(
    predicate: Callable[[], bool],
    *,
    timeout_seconds: float = 5.0,
    interval_seconds: float = 0.05,
) -> None:
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(interval_seconds)
    raise AssertionError("Timed out waiting for condition.")


def _test_binding_id(tmp_path: Path, channel: str = "offline") -> str:
    """Resolve an explicit test registration or stable online account scope."""

    if channel == "online":
        return "online-test"
    database = tmp_path / "mailbox" / "index.sqlite"
    if not database.exists():
        return "absent-test-binding"
    with sqlite3.connect(database) as connection:
        row = connection.execute(
            "SELECT registration_id FROM mailbox_registrations WHERE address = ? AND status = 'active'",
            ("HOUMAO-gpu@agents.localhost",),
        ).fetchone()
    return str(row[0]) if row else "absent-test-binding"


def _test_scope_key(tmp_path: Path, channel: str = "offline") -> str:
    """Pin notifier state to this fixture's persisted owner and binding."""

    return json.dumps(
        [derive_agent_id_from_name("HOUMAO-gpu"), channel, _test_binding_id(tmp_path, channel)],
        separators=(",", ":"),
    )


def _test_ref(tmp_path: Path, raw: str, channel: str = "offline", *, kind: str = "message") -> str:
    """Encode a fixture's raw backend message handle in its public scope."""

    return MailScope(
        derive_agent_id_from_name("HOUMAO-gpu"), channel, _test_binding_id(tmp_path, channel)
    ).encode(raw, kind=kind)


def _test_raw_ref(tmp_path: Path, reference: str, channel: str = "offline") -> str:
    """Decode public targeting when inspecting the private fixture index."""

    return MailScope(
        derive_agent_id_from_name("HOUMAO-gpu"), channel, _test_binding_id(tmp_path, channel)
    ).decode(reference)


def _sample_headless_plan(tmp_path: Path) -> LaunchPlan:
    return LaunchPlan(
        backend="claude_headless",
        tool="claude",
        executable="claude",
        args=["-p"],
        working_directory=tmp_path,
        home_env_var="CLAUDE_CONFIG_DIR",
        home_path=tmp_path / "home",
        env={},
        env_var_names=[],
        role_injection=RoleInjectionPlan(
            method="native_append_system_prompt",
            role_name="role",
            prompt="role prompt",
        ),
        metadata={},
    )


def _sample_local_interactive_plan(tmp_path: Path, *, tool: str = "codex") -> LaunchPlan:
    home_env_var = "CLAUDE_CONFIG_DIR" if tool == "claude" else "CODEX_HOME"
    return LaunchPlan(
        backend="local_interactive",
        tool=tool,
        executable=tool,
        args=[],
        working_directory=tmp_path,
        home_env_var=home_env_var,
        home_path=tmp_path / "home",
        env={},
        env_var_names=[],
        role_injection=RoleInjectionPlan(
            method="native_developer_instructions",
            role_name="role",
            prompt="role prompt",
        ),
        metadata={},
    )


def _sample_cao_plan(tmp_path: Path, *, tool: str = "codex") -> LaunchPlan:
    executable = "claude" if tool == "claude" else "codex"
    home_env_var = "CLAUDE_CONFIG_DIR" if tool == "claude" else "CODEX_HOME"
    return LaunchPlan(
        backend="cao_rest",
        tool=tool,
        executable=executable,
        args=[],
        working_directory=tmp_path,
        home_env_var=home_env_var,
        home_path=tmp_path / "home",
        env={},
        env_var_names=[],
        role_injection=RoleInjectionPlan(
            method="cao_profile",
            role_name="role",
            prompt="role prompt",
        ),
        metadata={},
    )


def _sample_cao_plan_with_mailbox(tmp_path: Path, *, tool: str = "codex") -> LaunchPlan:
    mailbox_root = tmp_path / "mailbox"
    principal_id = derive_agent_id_from_name("HOUMAO-gpu")
    address = "HOUMAO-gpu@agents.localhost"
    bootstrap_filesystem_mailbox(
        mailbox_root,
        principal=MailboxPrincipal(principal_id=principal_id, address=address),
    )
    mailbox = FilesystemMailboxResolvedConfig(
        transport="filesystem",
        principal_id=principal_id,
        address=address,
        filesystem_root=mailbox_root.resolve(),
        bindings_version="offline-test-revision",
        agent_id=derive_agent_id_from_name("HOUMAO-gpu"),
        binding_id=_test_binding_id(tmp_path),
    )
    executable = "claude" if tool == "claude" else "codex"
    home_env_var = "CLAUDE_CONFIG_DIR" if tool == "claude" else "CODEX_HOME"
    return LaunchPlan(
        backend="cao_rest",
        tool=tool,
        executable=executable,
        args=[],
        working_directory=tmp_path,
        home_env_var=home_env_var,
        home_path=tmp_path / "home",
        env=mailbox_env_bindings(mailbox),
        env_var_names=sorted(mailbox_env_bindings(mailbox).keys()),
        role_injection=RoleInjectionPlan(
            method="cao_profile",
            role_name="role",
            prompt="role prompt",
        ),
        metadata={},
        mailboxes=MailboxesResolvedConfig(
            offline=MailboxSlotConfig(revision=mailbox.bindings_version, binding=mailbox)
        ),
    )


def _sample_cao_plan_with_stalwart_mailbox(tmp_path: Path) -> LaunchPlan:
    principal_id = derive_agent_id_from_name("HOUMAO-gpu")
    address = "HOUMAO-gpu@agents.localhost"
    jmap_url = "http://stalwart.local/jmap"
    management_url = "http://stalwart.local/api"
    mailbox = StalwartMailboxResolvedConfig(
        transport="stalwart",
        principal_id=principal_id,
        address=address,
        jmap_url=jmap_url,
        management_url=management_url,
        login_identity=address,
        credential_ref=build_stalwart_credential_ref(address=address, jmap_url=jmap_url),
        bindings_version="online-test-revision",
        agent_id=derive_agent_id_from_name("HOUMAO-gpu"),
        binding_id="online-test",
        credential_file=None,
    )
    return LaunchPlan(
        backend="cao_rest",
        tool="codex",
        executable="codex",
        args=[],
        working_directory=tmp_path,
        home_env_var="CODEX_HOME",
        home_path=tmp_path / "home",
        env={},
        env_var_names=[],
        role_injection=RoleInjectionPlan(
            method="cao_profile",
            role_name="role",
            prompt="role prompt",
        ),
        metadata={},
        mailboxes=MailboxesResolvedConfig(
            online=MailboxSlotConfig(revision=mailbox.bindings_version, binding=mailbox)
        ),
    )


def _write_canonical_staged_message(
    staged_message: Path,
    request: DeliveryRequest,
    *,
    body_markdown: str = "Body\n",
) -> None:
    message = MailboxMessage(
        message_id=request.message_id,
        thread_id=request.thread_id,
        in_reply_to=request.in_reply_to,
        references=list(request.references),
        created_at_utc=request.created_at_utc,
        sender=request.sender.to_mailbox_principal(),
        to=[principal.to_mailbox_principal() for principal in request.to],
        cc=[principal.to_mailbox_principal() for principal in request.cc],
        reply_to=[principal.to_mailbox_principal() for principal in request.reply_to],
        subject=request.subject,
        body_markdown=body_markdown,
        attachments=[attachment.to_mailbox_attachment() for attachment in request.attachments],
        headers=dict(request.headers),
    )
    staged_message.write_text(serialize_message_document(message), encoding="utf-8")


class _FakeInteractiveSession:
    def __init__(self) -> None:
        self.backend = "claude_headless"
        self.terminated = False

    def send_prompt(self, prompt: str):  # type: ignore[no-untyped-def]
        del prompt
        return []

    def interrupt(self) -> SessionControlResult:
        return SessionControlResult(status="ok", action="interrupt", detail="interrupted")

    def terminate(self) -> SessionControlResult:
        self.terminated = True
        return SessionControlResult(status="ok", action="terminate", detail="stopped")

    def close(self) -> None:
        self.terminated = True


def test_load_blueprint_accepts_strict_gateway_defaults(tmp_path: Path) -> None:
    blueprint_path = tmp_path / "gpu-blueprint.yaml"
    blueprint_path.write_text(
        (
            "schema_version: 1\n"
            "name: gpu\n"
            "role: researcher\n"
            "brain_recipe: recipes/gpu.yaml\n"
            "gateway:\n"
            "  host: 127.0.0.1\n"
            "  port: 43123\n"
        ),
        encoding="utf-8",
    )

    blueprint = load_blueprint(blueprint_path)

    assert blueprint.gateway == BlueprintGatewayDefaults(host="127.0.0.1", port=43123)


def test_load_blueprint_rejects_unknown_top_level_and_nested_gateway_fields(
    tmp_path: Path,
) -> None:
    top_level_path = tmp_path / "invalid-top-level.yaml"
    top_level_path.write_text(
        (
            "schema_version: 1\n"
            "name: gpu\n"
            "role: researcher\n"
            "brain_recipe: recipes/gpu.yaml\n"
            "unexpected: true\n"
        ),
        encoding="utf-8",
    )
    with pytest.raises(LaunchPlanError, match="unexpected"):
        load_blueprint(top_level_path)

    nested_path = tmp_path / "invalid-gateway.yaml"
    nested_path.write_text(
        (
            "schema_version: 1\n"
            "name: gpu\n"
            "role: researcher\n"
            "brain_recipe: recipes/gpu.yaml\n"
            "gateway:\n"
            "  host: 127.0.0.1\n"
            "  port: 43123\n"
            "  token: nope\n"
        ),
        encoding="utf-8",
    )
    with pytest.raises(LaunchPlanError, match="token"):
        load_blueprint(nested_path)


def test_ensure_gateway_capability_bootstraps_nested_gateway_root(tmp_path: Path) -> None:
    manifest_path = default_manifest_path(
        tmp_path,
        "cao_rest",
        "cao_rest-20260312-120000Z-abcd1234",
    )
    manifest_path.parent.mkdir(parents=True, exist_ok=True)

    paths = ensure_gateway_capability(
        GatewayCapabilityPublication(
            manifest_path=manifest_path,
            backend="cao_rest",
            tool="codex",
            session_id="cao_rest-20260312-120000Z-abcd1234",
            tmux_session_name="HOUMAO-gpu",
            working_directory=tmp_path,
            backend_state={
                "api_base_url": "http://localhost:9889",
                "terminal_id": "term-123",
                "profile_name": "runtime-profile",
                "profile_path": str(tmp_path / "runtime-profile.md"),
                "parsing_mode": "shadow_only",
            },
            agent_def_dir=tmp_path / "agents",
            blueprint_gateway_defaults=BlueprintGatewayDefaults(
                host="127.0.0.1",
                port=43123,
            ),
        )
    )

    assert paths.gateway_root == manifest_path.parent / "gateway"
    assert paths.gateway_manifest_path.is_file()
    assert paths.attach_path.is_file()
    assert paths.state_path.is_file()
    assert paths.queue_path.is_file()
    assert paths.protocol_version_path.read_text(encoding="utf-8").strip() == "v1"
    attach_payload = json.loads(paths.attach_path.read_text(encoding="utf-8"))
    assert attach_payload["attach_identity"] == "cao_rest-20260312-120000Z-abcd1234"
    assert attach_payload["desired_host"] == "127.0.0.1"
    assert attach_payload["desired_port"] == 43123
    state_payload = json.loads(paths.state_path.read_text(encoding="utf-8"))
    assert state_payload["gateway_health"] == "not_attached"
    gateway_manifest = load_gateway_manifest(paths.gateway_manifest_path)
    assert gateway_manifest.attach_identity == "cao_rest-20260312-120000Z-abcd1234"
    assert gateway_manifest.desired_host == "127.0.0.1"
    assert gateway_manifest.desired_port == 43123
    assert gateway_manifest.gateway_pid is None
    assert gateway_paths_from_manifest_path(manifest_path) == paths
    with sqlite3.connect(paths.queue_path) as connection:
        row = connection.execute(
            "SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name='gateway_requests'"
        ).fetchone()
    assert row == (1,)


def test_gateway_storage_rejects_unscoped_notifier_state_without_reset(
    tmp_path: Path,
) -> None:
    queue_path = tmp_path / "gateway.sqlite"
    with sqlite3.connect(queue_path) as connection:
        connection.executescript(
            """
            CREATE TABLE gateway_requests (
                request_id TEXT PRIMARY KEY,
                request_kind TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                state TEXT NOT NULL,
                accepted_at_utc TEXT NOT NULL,
                started_at_utc TEXT,
                finished_at_utc TEXT,
                managed_agent_instance_epoch INTEGER NOT NULL,
                error_detail TEXT,
                result_json TEXT
            );
            CREATE TABLE gateway_mail_notifier (
                singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
                enabled INTEGER NOT NULL DEFAULT 0,
                interval_seconds INTEGER,
                last_poll_at_utc TEXT,
                last_notification_at_utc TEXT,
                last_notified_digest TEXT,
                last_error TEXT,
                updated_at_utc TEXT NOT NULL
            );
            CREATE TABLE gateway_notifier_audit (
                audit_id INTEGER PRIMARY KEY AUTOINCREMENT,
                poll_time_utc TEXT NOT NULL,
                unread_count INTEGER,
                unread_digest TEXT,
                unread_summary_json TEXT NOT NULL DEFAULT '[]',
                request_admission TEXT,
                active_execution TEXT,
                queue_depth INTEGER,
                outcome TEXT NOT NULL CHECK (
                    outcome IN ('empty', 'dedup_skip', 'busy_skip', 'enqueued', 'poll_error')
                ),
                enqueued_request_id TEXT,
                detail TEXT
            );
            """
        )

    with pytest.raises(ValueError, match="back up and rebootstrap"):
        read_gateway_mail_notifier_record(queue_path, scope_key=_test_scope_key(tmp_path))


def test_gateway_tui_tracking_timing_config_resolves_precedence() -> None:
    desired = GatewayTuiTrackingTimingConfigV1(
        watch_poll_interval_seconds=0.75,
        stability_threshold_seconds=2.0,
        completion_stability_seconds=2.5,
        unknown_to_stalled_timeout_seconds=15.0,
        stale_active_recovery_seconds=8.0,
        final_stable_active_recovery_seconds=18.0,
    )
    explicit = GatewayTuiTrackingTimingOverridesV1(
        completion_stability_seconds=3.5,
        stale_active_recovery_seconds=4.5,
        final_stable_active_recovery_seconds=9.5,
    )

    resolved = resolve_gateway_tui_tracking_timing_config(
        explicit=explicit,
        desired=desired,
    )

    assert resolved.watch_poll_interval_seconds == 0.75
    assert resolved.stability_threshold_seconds == 2.0
    assert resolved.completion_stability_seconds == 3.5
    assert resolved.unknown_to_stalled_timeout_seconds == 15.0
    assert resolved.stale_active_recovery_seconds == 4.5
    assert resolved.final_stable_active_recovery_seconds == 9.5
    assert resolve_gateway_tui_tracking_timing_config().watch_poll_interval_seconds == 0.5
    assert resolve_gateway_tui_tracking_timing_config().final_stable_active_recovery_seconds == 20.0


@pytest.mark.parametrize(
    "value",
    [0, -1, float("inf"), True, "1.0"],
)
def test_gateway_tui_tracking_timing_config_rejects_invalid_values(value: object) -> None:
    with pytest.raises(ValidationError):
        GatewayTuiTrackingTimingConfigV1(watch_poll_interval_seconds=value)
    with pytest.raises(ValidationError):
        GatewayTuiTrackingTimingOverridesV1(final_stable_active_recovery_seconds=value)


def test_gateway_desired_config_preserves_tui_tracking_timings(tmp_path: Path) -> None:
    manifest_path = default_manifest_path(
        tmp_path,
        "cao_rest",
        "cao_rest-20260312-120000Z-abcd1234",
    )
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    publication = GatewayCapabilityPublication(
        manifest_path=manifest_path,
        backend="cao_rest",
        tool="codex",
        session_id="cao_rest-20260312-120000Z-abcd1234",
        tmux_session_name="HOUMAO-gpu",
        working_directory=tmp_path,
        backend_state={
            "api_base_url": "http://localhost:9889",
            "terminal_id": "term-123",
            "profile_name": "runtime-profile",
            "profile_path": str(tmp_path / "runtime-profile.md"),
            "parsing_mode": "shadow_only",
        },
        agent_def_dir=tmp_path / "agents",
    )
    paths = ensure_gateway_capability(publication)
    assert (
        load_gateway_desired_config(paths.desired_config_path).desired_tui_tracking_timings is None
    )

    persisted_timings = GatewayTuiTrackingTimingConfigV1(
        watch_poll_interval_seconds=0.25,
        stability_threshold_seconds=1.5,
        completion_stability_seconds=1.75,
        unknown_to_stalled_timeout_seconds=12.0,
        stale_active_recovery_seconds=6.0,
        final_stable_active_recovery_seconds=18.0,
    )
    write_gateway_desired_config(
        paths.desired_config_path,
        GatewayDesiredConfigV1(
            desired_host="127.0.0.1",
            desired_port=43123,
            desired_execution_mode="tmux_auxiliary_window",
            desired_tui_tracking_timings=persisted_timings,
        ),
    )

    ensure_gateway_capability(publication)

    desired_config = load_gateway_desired_config(paths.desired_config_path)
    assert desired_config.desired_tui_tracking_timings == persisted_timings


def test_ensure_gateway_capability_publishes_manifest_first_discovery_env(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    manifest_path = default_manifest_path(tmp_path, "claude_headless", "claude-headless-1")
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    controller = RuntimeSessionController(
        launch_plan=_sample_headless_plan(tmp_path),
        role_name="role",
        brain_manifest_path=tmp_path / "brain.yaml",
        manifest_path=manifest_path,
        agent_def_dir=(tmp_path / "agents").resolve(),
        backend_session=_FakeInteractiveSession(),
        agent_identity="HOUMAO-gpu",
        agent_id="published-alpha",
        tmux_session_name="HOUMAO-gpu",
    )

    published_env_calls: list[tuple[str, dict[str, str]]] = []
    monkeypatch.setattr(
        "houmao.agents.realm_controller.runtime.set_tmux_session_environment_shared",
        lambda *, session_name, env_vars: published_env_calls.append(
            (session_name, dict(env_vars))
        ),
    )
    monkeypatch.setattr(
        "houmao.agents.realm_controller.runtime.resolve_live_agent_record_by_agent_id",
        lambda agent_id: None,
    )
    monkeypatch.setattr(
        "houmao.agents.realm_controller.runtime.publish_live_agent_record",
        lambda record: record,
    )

    monkeypatch.setattr(
        "houmao.agents.realm_controller.runtime.tmux_session_exists_shared", lambda **_: False
    )
    controller.persist_manifest(refresh_registry=False)
    controller.ensure_gateway_capability()

    assert ("HOUMAO-gpu",) == tuple({call[0] for call in published_env_calls})
    assert any(
        env_vars.get(AGENT_MANIFEST_PATH_ENV_VAR) == str(manifest_path.resolve())
        and env_vars.get(AGENT_ID_ENV_VAR) == "published-alpha"
        for _, env_vars in published_env_calls
    )


def test_legacy_tmux_session_stop_skips_gateway_teardown(tmp_path: Path) -> None:
    controller = RuntimeSessionController(
        launch_plan=_sample_headless_plan(tmp_path),
        role_name="role",
        brain_manifest_path=tmp_path / "brain.yaml",
        manifest_path=(tmp_path / "legacy-session.json").resolve(),
        agent_def_dir=(tmp_path / "agents").resolve(),
        backend_session=_FakeInteractiveSession(),
        agent_identity="HOUMAO-gpu",
        agent_id=derive_agent_id_from_name("HOUMAO-gpu"),
    )

    result = controller.stop()

    assert result.status == "ok"
    assert result.action == "terminate"


def _mock_bound_controller_policy(monkeypatch: pytest.MonkeyPatch) -> None:
    """Supply an initialized policy for tests focused on attach sequencing."""

    monkeypatch.setattr(
        "houmao.agents.realm_controller.runtime.tmux_session_exists_shared", lambda **_: False
    )
    store = SimpleNamespace(snapshot=lambda: None)
    access = SimpleNamespace(
        store=store,
        require_self_signing_state=lambda: None,
        target=SimpleNamespace(incarnation="fixture"),
    )
    monkeypatch.setattr(
        "houmao.agents.realm_controller.runtime.gateway_access_for_manifest", lambda _path: access
    )
    monkeypatch.setattr(
        "houmao.agents.realm_controller.runtime.load_gateway_deployment", lambda _path: None
    )


def test_attach_gateway_supports_runtime_owned_headless_backend(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    _mock_bound_controller_policy(monkeypatch)
    manifest_path = default_manifest_path(tmp_path, "claude_headless", "claude-headless-1")
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    controller = RuntimeSessionController(
        launch_plan=_sample_headless_plan(tmp_path),
        role_name="role",
        brain_manifest_path=tmp_path / "brain.yaml",
        manifest_path=manifest_path,
        agent_def_dir=(tmp_path / "agents").resolve(),
        backend_session=_FakeInteractiveSession(),
        agent_identity="HOUMAO-gpu",
        tmux_session_name="HOUMAO-gpu",
        agent_id=derive_agent_id_from_name("HOUMAO-gpu"),
    )

    monkeypatch.setattr(
        "houmao.agents.realm_controller.runtime.set_tmux_session_environment_shared",
        lambda **kwargs: None,
    )
    captured_attach: dict[str, object] = {}
    monkeypatch.setattr(
        "houmao.agents.realm_controller.runtime._start_gateway_process",
        lambda *, controller, paths, host, port, execution_mode, tui_tracking_timings: (
            captured_attach.update(
                {
                    "controller": controller,
                    "paths": paths,
                    "host": host,
                    "port": port,
                    "execution_mode": execution_mode,
                    "tui_tracking_timings": tui_tracking_timings,
                }
            )
            or 43123
        ),
    )

    controller.persist_manifest(refresh_registry=False)
    controller.ensure_gateway_capability()
    result = controller._start_gateway()

    assert result.status == "ok"
    assert result.action == "gateway_attach"
    assert result.gateway_host == "127.0.0.1"
    assert result.gateway_port == 43123
    assert captured_attach["controller"] is controller
    assert captured_attach["host"] == "127.0.0.1"
    assert captured_attach["port"] == 0
    assert captured_attach["execution_mode"] == "detached_process"
    assert isinstance(captured_attach["tui_tracking_timings"], GatewayTuiTrackingTimingConfigV1)


def test_attach_gateway_supports_runtime_owned_local_interactive_backend(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    _mock_bound_controller_policy(monkeypatch)
    manifest_path = default_manifest_path(tmp_path, "local_interactive", "local-interactive-1")
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    controller = RuntimeSessionController(
        launch_plan=_sample_local_interactive_plan(tmp_path),
        role_name="role",
        brain_manifest_path=tmp_path / "brain.yaml",
        manifest_path=manifest_path,
        agent_def_dir=(tmp_path / "agents").resolve(),
        backend_session=_FakeInteractiveSession(),
        agent_identity="HOUMAO-local",
        tmux_session_name="HOUMAO-local",
        agent_id=derive_agent_id_from_name("HOUMAO-local"),
    )

    monkeypatch.setattr(
        "houmao.agents.realm_controller.runtime.set_tmux_session_environment_shared",
        lambda **kwargs: None,
    )
    captured_attach: dict[str, object] = {}
    monkeypatch.setattr(
        "houmao.agents.realm_controller.runtime._start_gateway_process",
        lambda *, controller, paths, host, port, execution_mode, tui_tracking_timings: (
            captured_attach.update(
                {
                    "controller": controller,
                    "paths": paths,
                    "host": host,
                    "port": port,
                    "execution_mode": execution_mode,
                    "tui_tracking_timings": tui_tracking_timings,
                }
            )
            or 43123
        ),
    )

    controller.persist_manifest(refresh_registry=False)
    controller.ensure_gateway_capability()
    result = controller._start_gateway()

    assert result.status == "ok"
    assert result.action == "gateway_attach"
    assert result.gateway_host == "127.0.0.1"
    assert result.gateway_port == 43123
    assert captured_attach["controller"] is controller
    assert captured_attach["host"] == "127.0.0.1"
    assert captured_attach["port"] == 0
    assert captured_attach["execution_mode"] == "detached_process"
    assert isinstance(captured_attach["tui_tracking_timings"], GatewayTuiTrackingTimingConfigV1)


def test_gateway_service_routes_local_interactive_prompts_through_runtime_control(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    gateway_root = _seed_local_interactive_gateway_root(tmp_path)
    fake_session = _FakeGatewayHeadlessSession(
        tmux_session_name="HOUMAO-local",
        session_id=None,
        backend="local_interactive",
    )
    fake_controller = _FakeGatewayHeadlessController(fake_session)
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.HeadlessInteractiveSession",
        _FakeGatewayHeadlessSession,
    )
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.resume_runtime_session",
        lambda **_kwargs: fake_controller,
    )
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.tmux_session_exists",
        lambda *, session_name: session_name == "HOUMAO-local",
    )
    _FakeGatewayTrackingRuntime.reset()
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.SingleSessionTrackingRuntime",
        _FakeGatewayTrackingRuntime,
    )

    runtime = GatewayServiceRuntime.from_gateway_root(
        gateway_root=gateway_root,
        host="127.0.0.1",
        port=43123,
    )

    runtime.start()
    try:
        status = runtime.status()
        assert status.managed_agent_connectivity == "connected"
        assert status.terminal_surface_eligibility == "ready"
        assert status.request_admission == "open"

        accepted = runtime.create_request(
            GatewayRequestCreateV1(
                kind="submit_prompt",
                payload=GatewayRequestPayloadSubmitPromptV1(
                    prompt="hello",
                    turn_id="turn-local-123",
                ),
            )
        )
        assert accepted.request_kind == "submit_prompt"
        assert fake_session.started_event.wait(timeout=2.0)
        for _ in range(40):
            if _FakeGatewayTrackingRuntime.m_prompt_notes == ["hello"]:
                break
            time.sleep(0.05)
        assert _FakeGatewayTrackingRuntime.m_started_session_ids == ["local-interactive-1"]
        assert _FakeGatewayTrackingRuntime.m_prompt_notes == ["hello"]
    finally:
        fake_session.release_event.set()
        runtime.shutdown()

    assert fake_session.prompt_calls == [("hello", "turn-local-123")]
    assert fake_controller.persist_manifest_calls == [False]
    assert _FakeGatewayTrackingRuntime.m_stopped_session_ids == ["local-interactive-1"]


def test_gateway_service_rejects_execution_override_for_local_interactive_prompt_control(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    gateway_root = _seed_local_interactive_gateway_root(tmp_path)
    fake_session = _FakeGatewayHeadlessSession(
        tmux_session_name="HOUMAO-local",
        session_id=None,
        backend="local_interactive",
    )
    fake_controller = _FakeGatewayHeadlessController(fake_session)
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.HeadlessInteractiveSession",
        _FakeGatewayHeadlessSession,
    )
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.resume_runtime_session",
        lambda **_kwargs: fake_controller,
    )
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.tmux_session_exists",
        lambda *, session_name: session_name == "HOUMAO-local",
    )
    _FakeGatewayTrackingRuntime.reset()
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.SingleSessionTrackingRuntime",
        _FakeGatewayTrackingRuntime,
    )

    runtime = GatewayServiceRuntime.from_gateway_root(
        gateway_root=gateway_root,
        host="127.0.0.1",
        port=43123,
    )

    runtime.start()
    try:
        with pytest.raises(HTTPException) as exc_info:
            runtime.control_prompt(
                GatewayPromptControlRequestV1(
                    prompt="hello",
                    execution=GatewayExecutionOverrideV1(
                        model=GatewayExecutionModelV1(name="claude-3-7-sonnet")
                    ),
                )
            )
    finally:
        runtime.shutdown()

    assert exc_info.value.status_code == 422
    assert exc_info.value.detail["error_code"] == "invalid_execution"


def test_gateway_service_exposes_foreground_tmux_execution_metadata(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    socket_path = str(tmp_path / "owner.sock")
    monkeypatch.setenv("TMUX", f"{socket_path},137,11")
    monkeypatch.setenv("TMUX_PANE", "%9")
    gateway_root = _seed_local_interactive_gateway_root(tmp_path)
    manifest_path = default_manifest_path(tmp_path, "local_interactive", "local-interactive-1")
    paths = gateway_paths_from_manifest_path(manifest_path)
    assert paths is not None
    fake_session = _FakeGatewayHeadlessSession(
        tmux_session_name="HOUMAO-local",
        session_id=None,
        backend="local_interactive",
    )
    fake_controller = _FakeGatewayHeadlessController(fake_session)
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.HeadlessInteractiveSession",
        _FakeGatewayHeadlessSession,
    )
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.resume_runtime_session",
        lambda **_kwargs: fake_controller,
    )
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.tmux_session_exists",
        lambda *, session_name: session_name == "HOUMAO-local",
    )
    _FakeGatewayTrackingRuntime.reset()
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.SingleSessionTrackingRuntime",
        _FakeGatewayTrackingRuntime,
    )
    monkeypatch.setenv("HOUMAO_GATEWAY_EXECUTION_MODE", "tmux_auxiliary_window")
    monkeypatch.setenv("HOUMAO_GATEWAY_TMUX_WINDOW_ID", "@99")
    monkeypatch.setenv("HOUMAO_GATEWAY_TMUX_PANE_ID", "%99")

    class _ObservedServer:
        def __init__(self, socket: str) -> None:
            assert socket == socket_path

        def observe_session(self, session_name: str) -> tuple[TmuxPaneRecord, ...]:
            assert session_name == "HOUMAO-local"
            return (
                TmuxPaneRecord("%1", session_name, "@1", "0", "agent", "0", True, session_id="$11"),
                TmuxPaneRecord(
                    "%9", session_name, "@9", "2", "gateway", "0", False, session_id="$11"
                ),
            )

    monkeypatch.setattr(gateway_service_module, "TmuxServer", _ObservedServer)

    runtime = GatewayServiceRuntime.from_gateway_root(
        gateway_root=gateway_root,
        host="127.0.0.1",
        port=43123,
    )

    runtime.start()
    try:
        status = runtime.status()
        current_instance = load_gateway_current_instance(paths.current_instance_path)
        gateway_manifest = load_gateway_manifest(paths.gateway_manifest_path)
    finally:
        runtime.shutdown()

    assert status.execution_mode == "tmux_auxiliary_window"
    assert status.gateway_tmux_window_id == "@9"
    assert status.gateway_tmux_window_index == "2"
    assert status.gateway_tmux_pane_id == "%9"
    assert current_instance.execution_mode == "tmux_auxiliary_window"
    assert current_instance.tmux_window_id == "@9"
    assert current_instance.tmux_window_index == "2"
    assert current_instance.tmux_pane_id == "%9"
    assert gateway_manifest.gateway_pid == current_instance.pid
    assert gateway_manifest.gateway_host == "127.0.0.1"
    assert gateway_manifest.gateway_port == 43123
    assert gateway_manifest.gateway_execution_mode == "tmux_auxiliary_window"
    assert gateway_manifest.gateway_tmux_window_index == "2"


@pytest.mark.parametrize("mode", ["detached_process", "tmux_auxiliary_window"])
def test_gateway_startup_never_borrows_foreign_tmux_socket(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, mode: str
) -> None:
    """Detached startup skips tmux and auxiliary startup verifies the owner first."""

    monkeypatch.setenv("TMUX", f"{tmp_path / 'owner.sock'},137,11")
    gateway_root = _seed_local_interactive_gateway_root(tmp_path)
    monkeypatch.setenv("HOUMAO_GATEWAY_EXECUTION_MODE", mode)
    monkeypatch.setenv("TMUX", f"{tmp_path / 'foreign.sock'},137,11")
    monkeypatch.setenv("TMUX_PANE", "%9")
    monkeypatch.setattr(
        gateway_service_module, "TmuxServer", lambda _: pytest.fail("unexpected tmux probe")
    )
    if mode == "tmux_auxiliary_window":
        with pytest.raises(
            gateway_service_module.GatewayError, match="differs from manifest authority"
        ):
            GatewayServiceRuntime.from_gateway_root(
                gateway_root=gateway_root, host="127.0.0.1", port=43123
            )
    else:
        runtime = GatewayServiceRuntime.from_gateway_root(
            gateway_root=gateway_root, host="127.0.0.1", port=43123
        )
        assert runtime.m_tmux_window_id is None
        assert runtime.m_tmux_window_index is None
        assert runtime.m_tmux_pane_id is None


def test_refresh_gateway_manifest_publication_overwrites_stale_bookkeeping(tmp_path: Path) -> None:
    manifest_path = default_manifest_path(tmp_path, "cao_rest", "cao-rest-1")
    payload = build_session_manifest_payload(
        SessionManifestRequest(
            launch_plan=_sample_cao_plan(tmp_path),
            role_name="role",
            brain_manifest_path=tmp_path / "brain.yaml",
            agent_name="HOUMAO-gpu",
            agent_id=derive_agent_id_from_name("HOUMAO-gpu"),
            tmux_session_name="HOUMAO-gpu",
            session_id="cao-rest-1",
            agent_def_dir=(tmp_path / "agents").resolve(),
            backend_state={
                "api_base_url": "http://127.0.0.1:9889",
                "session_name": "HOUMAO-gpu",
                "terminal_id": "term-123",
                "profile_name": "runtime-profile",
                "profile_path": str(tmp_path / "runtime-profile.md"),
                "parsing_mode": "shadow_only",
            },
        )
    )
    write_session_manifest(manifest_path, payload)
    paths = ensure_gateway_capability(
        GatewayCapabilityPublication(
            manifest_path=manifest_path,
            backend="cao_rest",
            tool="codex",
            session_id="cao-rest-1",
            tmux_session_name="HOUMAO-gpu",
            working_directory=tmp_path,
            backend_state={
                "api_base_url": "http://127.0.0.1:9889",
                "terminal_id": "term-123",
                "profile_name": "runtime-profile",
                "profile_path": str(tmp_path / "runtime-profile.md"),
                "parsing_mode": "shadow_only",
            },
            agent_def_dir=tmp_path / "agents",
            blueprint_gateway_defaults=BlueprintGatewayDefaults(
                host="127.0.0.1",
                port=43123,
            ),
        )
    )
    paths.gateway_manifest_path.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "attach_identity": "stale",
                "backend": "cao_rest",
                "tmux_session_name": "stale",
                "working_directory": str(tmp_path),
                "backend_metadata": {
                    "api_base_url": "http://127.0.0.1:9999",
                    "terminal_id": "term-stale",
                    "profile_name": "stale-profile",
                    "profile_path": str(tmp_path / "stale-profile.md"),
                    "parsing_mode": "shadow_only",
                },
                "gateway_pid": 99999,
                "gateway_host": "127.0.0.1",
                "gateway_port": 49999,
                "gateway_protocol_version": "v1",
                "gateway_execution_mode": "detached_process",
            },
            indent=2,
            sort_keys=True,
        )
        + "\n",
        encoding="utf-8",
    )
    write_gateway_current_instance(
        paths.current_instance_path,
        GatewayCurrentInstanceV1(
            pid=43210,
            host="127.0.0.1",
            port=43123,
            execution_mode="detached_process",
            managed_agent_instance_epoch=1,
            managed_agent_instance_id="term-123",
        ),
    )

    refreshed = refresh_gateway_manifest_publication(paths)

    assert refreshed.attach_identity == "cao-rest-1"
    assert refreshed.tmux_session_name == "HOUMAO-gpu"
    assert refreshed.gateway_pid == 43210
    assert refreshed.gateway_port == 43123
    assert refreshed.desired_port == 43123
    persisted = load_gateway_manifest(paths.gateway_manifest_path)
    assert persisted.gateway_pid == 43210
    assert persisted.backend_metadata.terminal_id == "term-123"


def test_gateway_service_routes_local_interactive_interrupts_through_runtime_control(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    gateway_root = _seed_local_interactive_gateway_root(tmp_path)
    fake_session = _FakeGatewayHeadlessSession(
        tmux_session_name="HOUMAO-local",
        session_id=None,
        backend="local_interactive",
    )
    fake_controller = _FakeGatewayHeadlessController(fake_session)
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.HeadlessInteractiveSession",
        _FakeGatewayHeadlessSession,
    )
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.resume_runtime_session",
        lambda **_kwargs: fake_controller,
    )
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.tmux_session_exists",
        lambda *, session_name: session_name == "HOUMAO-local",
    )

    runtime = GatewayServiceRuntime.from_gateway_root(
        gateway_root=gateway_root,
        host="127.0.0.1",
        port=43123,
    )

    runtime.start()
    try:
        status = runtime.status()
        assert status.managed_agent_connectivity == "connected"
        assert status.request_admission == "open"

        accepted = runtime.create_request(
            GatewayRequestCreateV1(
                kind="interrupt",
                payload=GatewayRequestPayloadInterruptV1(),
            )
        )
        assert accepted.request_kind == "interrupt"
        assert fake_controller.interrupted_event.wait(timeout=2.0)
    finally:
        runtime.shutdown()

    assert fake_controller.interrupt_calls == 1


def test_gateway_service_routes_local_interactive_raw_send_keys_through_control_surface(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    gateway_root = _seed_local_interactive_gateway_root(tmp_path)
    fake_session = _FakeGatewayHeadlessSession(
        tmux_session_name="HOUMAO-local",
        session_id=None,
        backend="local_interactive",
    )
    fake_controller = _FakeGatewayHeadlessController(fake_session)
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.HeadlessInteractiveSession",
        _FakeGatewayHeadlessSession,
    )
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.resume_runtime_session",
        lambda **_kwargs: fake_controller,
    )
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.tmux_session_exists",
        lambda *, session_name: session_name == "HOUMAO-local",
    )
    _FakeGatewayTrackingRuntime.reset()
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.SingleSessionTrackingRuntime",
        _FakeGatewayTrackingRuntime,
    )

    runtime = GatewayServiceRuntime.from_gateway_root(
        gateway_root=gateway_root,
        host="127.0.0.1",
        port=43123,
    )
    client = gateway_fixture_client(runtime)

    runtime.start()
    try:
        response = client.post(
            "/v1/control/send-keys",
            json=GatewayControlInputRequestV1(
                sequence="hello world",
                escape_special_keys=False,
            ).model_dump(mode="json"),
        )
        assert response.status_code == 200
        assert response.json() == {
            "status": "ok",
            "action": "control_input",
            "detail": "Delivered control input to the local interactive session.",
        }
        assert fake_controller.send_input_event.wait(timeout=2.0)
        assert runtime.status().queue_depth == 0
    finally:
        runtime.shutdown()

    assert fake_controller.send_input_calls == [("hello world", False)]
    assert fake_session.prompt_calls == []
    assert _FakeGatewayTrackingRuntime.m_prompt_notes == []


def test_gateway_service_tracks_the_saved_version_and_primary_pane(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    gateway_root = _seed_local_interactive_gateway_root(tmp_path, tool="kimi")
    manifest_path = default_manifest_path(tmp_path, "local_interactive", "local-interactive-1")
    payload = load_session_manifest(manifest_path).payload
    payload["launch_plan"]["launch_policy_provenance"] = {
        "requested_operator_prompt_mode": "as_is",
        "detected_tool_version": "9.0.0",
        "selected_strategy_id": "fixture",
        "selection_source": "registry",
    }
    payload["tmux"].update(
        socket_path=str(tmp_path / "owner.sock"), primary_window_id="@42", primary_pane_id="%24"
    )
    write_session_manifest(manifest_path, payload)
    monkeypatch.setattr(
        gateway_service_module.SingleSessionTrackingRuntime, "start", lambda _: None
    )

    runtime = GatewayServiceRuntime.from_gateway_root(
        gateway_root=gateway_root,
        host="127.0.0.1",
        port=43123,
    )

    runtime._start_tui_tracking_locked()
    tracker = runtime.m_tui_tracking

    assert tracker is not None
    identity = tracker.identity
    assert identity.tracked_session_id == "local-interactive-1"
    assert identity.session_name == "local-interactive-1"
    assert identity.tool == "kimi"
    assert identity.observed_tool_version == "9.0.0"
    assert identity.tmux_session_name == "HOUMAO-local"
    assert identity.tmux_window_name == "agent"
    assert identity.terminal_aliases == []
    assert identity.agent_name == "HOUMAO-local"
    assert identity.agent_id == derive_agent_id_from_name("HOUMAO-local")
    assert identity.manifest_path == str(manifest_path)
    binding = tracker.m_primary_binding
    assert binding is not None
    assert binding.socket_path == str(tmp_path / "owner.sock")
    assert binding.primary_window_id == "@42"
    assert binding.primary_pane_id == "%24"
    assert tracker.m_tracker.parser_qualification.detector_version == "2.1.x"


def test_gateway_service_exposes_local_interactive_state_and_prompt_note_routes(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    gateway_root = _seed_local_interactive_gateway_root(tmp_path)
    fake_session = _FakeGatewayHeadlessSession(
        tmux_session_name="HOUMAO-local",
        session_id=None,
        backend="local_interactive",
    )
    fake_controller = _FakeGatewayHeadlessController(fake_session)
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.HeadlessInteractiveSession",
        _FakeGatewayHeadlessSession,
    )
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.resume_runtime_session",
        lambda **_kwargs: fake_controller,
    )
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.tmux_session_exists",
        lambda *, session_name: session_name == "HOUMAO-local",
    )
    _FakeGatewayTrackingRuntime.reset()
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.SingleSessionTrackingRuntime",
        _FakeGatewayTrackingRuntime,
    )

    runtime = GatewayServiceRuntime.from_gateway_root(
        gateway_root=gateway_root,
        host="127.0.0.1",
        port=43123,
    )
    client = gateway_fixture_client(runtime)

    runtime.start()
    try:
        assert _FakeGatewayTrackingRuntime.m_started_session_ids == ["local-interactive-1"]
        identity = _FakeGatewayTrackingRuntime.m_identities[0]
        assert identity.tracked_session_id == "local-interactive-1"
        assert identity.session_name == "local-interactive-1"
        assert identity.tmux_session_name == "HOUMAO-local"
        assert identity.tmux_window_name == "agent"
        assert identity.terminal_aliases == []
        assert identity.agent_name == "HOUMAO-local"
        assert identity.agent_id == derive_agent_id_from_name("HOUMAO-local")

        state_response = client.get("/v1/control/tui/state")
        assert state_response.status_code == 200
        assert state_response.json()["terminal_id"] == "local-interactive-1"
        assert (
            state_response.json()["tracked_session"]["tracked_session_id"] == "local-interactive-1"
        )
        assert state_response.json()["tracked_session"]["terminal_aliases"] == []
        assert state_response.json()["surface"]["pending_input"] == "no"

        history_response = client.get("/v1/control/tui/history?limit=7")
        assert history_response.status_code == 200
        assert history_response.json()["tracked_session_id"] == "local-interactive-1"
        assert history_response.json()["entries"][0]["stability"]["signature"] == "limit-7"
        assert history_response.json()["entries"][0]["surface"]["pending_input"] == "no"

        note_response = client.post(
            "/v1/control/tui/note-prompt",
            json=GatewayRequestPayloadSubmitPromptV1(
                prompt="route-note",
                turn_id="turn-route",
            ).model_dump(mode="json"),
        )
        assert note_response.status_code == 200
        assert note_response.json()["terminal_id"] == "local-interactive-1"
        assert note_response.json()["surface"]["pending_input"] == "no"
        assert (
            note_response.json()["tracked_session"]["tracked_session_id"] == "local-interactive-1"
        )
        assert _FakeGatewayTrackingRuntime.m_prompt_notes == ["route-note"]
    finally:
        runtime.shutdown()

    assert _FakeGatewayTrackingRuntime.m_stopped_session_ids == ["local-interactive-1"]


def test_gateway_service_routes_local_interactive_prompt_through_direct_control_when_ready(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    gateway_root = _seed_local_interactive_gateway_root(tmp_path)
    fake_session = _FakeGatewayHeadlessSession(
        tmux_session_name="HOUMAO-local",
        session_id=None,
        backend="local_interactive",
    )
    fake_controller = _FakeGatewayHeadlessController(fake_session)
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.HeadlessInteractiveSession",
        _FakeGatewayHeadlessSession,
    )
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.resume_runtime_session",
        lambda **_kwargs: fake_controller,
    )
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.tmux_session_exists",
        lambda *, session_name: session_name == "HOUMAO-local",
    )
    _FakeGatewayTrackingRuntime.reset()
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.SingleSessionTrackingRuntime",
        _FakeGatewayTrackingRuntime,
    )

    runtime = GatewayServiceRuntime.from_gateway_root(
        gateway_root=gateway_root,
        host="127.0.0.1",
        port=43123,
    )
    client = gateway_fixture_client(runtime)

    runtime.start()
    try:
        response = client.post(
            "/v1/control/prompt",
            json=GatewayPromptControlRequestV1(prompt="hello").model_dump(mode="json"),
        )
        assert response.status_code == 200
        assert response.json() == {
            "action": "submit_prompt",
            "admission_policy": "ready_only",
            "detail": "Prompt dispatched.",
            "sent": True,
            "status": "ok",
        }
    finally:
        runtime.shutdown()

    assert fake_session.prompt_calls == [("hello", None)]
    assert _FakeGatewayTrackingRuntime.m_prompt_notes == ["hello"]


def test_gateway_service_prompt_ready_generic_error_state_dispatches_without_reset(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    gateway_root = _seed_local_interactive_gateway_root(tmp_path)
    fake_session = _FakeGatewayHeadlessSession(
        tmux_session_name="HOUMAO-local",
        session_id=None,
        backend="local_interactive",
    )
    fake_controller = _FakeGatewayHeadlessController(fake_session)
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.HeadlessInteractiveSession",
        _FakeGatewayHeadlessSession,
    )
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.resume_runtime_session",
        lambda **_kwargs: fake_controller,
    )
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.tmux_session_exists",
        lambda *, session_name: session_name == "HOUMAO-local",
    )
    _FakeGatewayTrackingRuntime.reset()
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.SingleSessionTrackingRuntime",
        _FakeGatewayTrackingRuntime,
    )

    def _generic_error_ready_state(
        self: _FakeGatewayTrackingRuntime,
    ) -> HoumaoTerminalStateResponse:
        state = _sample_gateway_tracked_state(self.m_identity)
        return state.model_copy(update={"chat_context": "current"})

    monkeypatch.setattr(_FakeGatewayTrackingRuntime, "current_state", _generic_error_ready_state)

    runtime = GatewayServiceRuntime.from_gateway_root(
        gateway_root=gateway_root,
        host="127.0.0.1",
        port=43123,
    )
    client = gateway_fixture_client(runtime)

    runtime.start()
    try:
        response = client.post(
            "/v1/control/prompt",
            json=GatewayPromptControlRequestV1(prompt="hello").model_dump(mode="json"),
        )
        assert response.status_code == 200
    finally:
        runtime.shutdown()

    assert fake_session.prompt_calls[0][0] == "hello"
    assert _FakeGatewayTrackingRuntime.m_prompt_notes == ["hello"]


def test_gateway_service_degraded_local_interactive_prompt_dispatches_without_reset(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    gateway_root = _seed_local_interactive_gateway_root(tmp_path)
    fake_session = _FakeGatewayHeadlessSession(
        tmux_session_name="HOUMAO-local",
        session_id=None,
        backend="local_interactive",
    )
    fake_controller = _FakeGatewayHeadlessController(fake_session)
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.HeadlessInteractiveSession",
        _FakeGatewayHeadlessSession,
    )
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.resume_runtime_session",
        lambda **_kwargs: fake_controller,
    )
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.tmux_session_exists",
        lambda *, session_name: session_name == "HOUMAO-local",
    )
    _FakeGatewayTrackingRuntime.reset()
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.SingleSessionTrackingRuntime",
        _FakeGatewayTrackingRuntime,
    )

    def _degraded_ready_state(
        self: _FakeGatewayTrackingRuntime,
    ) -> HoumaoTerminalStateResponse:
        state = _sample_gateway_tracked_state(self.m_identity)
        return state.model_copy(update={"chat_context": "degraded"})

    monkeypatch.setattr(_FakeGatewayTrackingRuntime, "current_state", _degraded_ready_state)

    runtime = GatewayServiceRuntime.from_gateway_root(
        gateway_root=gateway_root,
        host="127.0.0.1",
        port=43123,
    )
    client = gateway_fixture_client(runtime)

    runtime.start()
    try:
        response = client.post(
            "/v1/control/prompt",
            json=GatewayPromptControlRequestV1(prompt="hello").model_dump(mode="json"),
        )
        assert response.status_code == 200
    finally:
        runtime.shutdown()

    assert fake_session.prompt_calls == [("hello", None)]
    assert _FakeGatewayTrackingRuntime.m_prompt_notes == ["hello"]


def test_gateway_service_explicit_new_non_codex_tui_prompt_uses_clear(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    gateway_root = _seed_local_interactive_gateway_root(tmp_path, tool="claude")
    fake_session = _FakeGatewayHeadlessSession(
        tmux_session_name="HOUMAO-local",
        session_id=None,
        backend="local_interactive",
    )
    fake_controller = _FakeGatewayHeadlessController(fake_session)
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.HeadlessInteractiveSession",
        _FakeGatewayHeadlessSession,
    )
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.resume_runtime_session",
        lambda **_kwargs: fake_controller,
    )
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.tmux_session_exists",
        lambda *, session_name: session_name == "HOUMAO-local",
    )
    _FakeGatewayTrackingRuntime.reset()
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.SingleSessionTrackingRuntime",
        _FakeGatewayTrackingRuntime,
    )

    def _degraded_until_clear(
        self: _FakeGatewayTrackingRuntime,
    ) -> HoumaoTerminalStateResponse:
        state = _sample_gateway_tracked_state(self.m_identity)
        if "/clear" in type(self).m_prompt_notes:
            return state
        return state.model_copy(update={"chat_context": "degraded"})

    monkeypatch.setattr(_FakeGatewayTrackingRuntime, "current_state", _degraded_until_clear)

    runtime = GatewayServiceRuntime.from_gateway_root(
        gateway_root=gateway_root,
        host="127.0.0.1",
        port=43123,
    )
    client = gateway_fixture_client(runtime)

    runtime.start()
    try:
        response = client.post(
            "/v1/control/prompt",
            json=GatewayPromptControlRequestV1(
                prompt="hello",
                chat_session=GatewayChatSessionSelectorV1(mode="new"),
            ).model_dump(mode="json"),
        )
        assert response.status_code == 200
    finally:
        runtime.shutdown()

    assert fake_session.prompt_calls == [("/clear", None), ("hello", None)]
    assert _FakeGatewayTrackingRuntime.m_prompt_notes == ["/clear", "hello"]


def test_gateway_service_rejects_local_interactive_prompt_when_tui_not_ready(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    gateway_root = _seed_local_interactive_gateway_root(tmp_path)
    fake_session = _FakeGatewayHeadlessSession(
        tmux_session_name="HOUMAO-local",
        session_id=None,
        backend="local_interactive",
    )
    fake_controller = _FakeGatewayHeadlessController(fake_session)
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.HeadlessInteractiveSession",
        _FakeGatewayHeadlessSession,
    )
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.resume_runtime_session",
        lambda **_kwargs: fake_controller,
    )
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.tmux_session_exists",
        lambda *, session_name: session_name == "HOUMAO-local",
    )
    _FakeGatewayTrackingRuntime.reset()
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.SingleSessionTrackingRuntime",
        _FakeGatewayTrackingRuntime,
    )

    def _busy_state(self: _FakeGatewayTrackingRuntime) -> HoumaoTerminalStateResponse:
        state = _sample_gateway_tracked_state(self.m_identity)
        return state.model_copy(
            update={
                "surface": state.surface.model_copy(
                    update={"accepting_input": "no", "editing_input": "yes", "ready_posture": "no"}
                ),
                "turn": state.turn.model_copy(update={"phase": "active"}),
                "stability": state.stability.model_copy(update={"stable": False}),
            }
        )

    monkeypatch.setattr(_FakeGatewayTrackingRuntime, "current_state", _busy_state)

    runtime = GatewayServiceRuntime.from_gateway_root(
        gateway_root=gateway_root,
        host="127.0.0.1",
        port=43123,
    )
    client = gateway_fixture_client(runtime)

    runtime.start()
    try:
        response = client.post(
            "/v1/control/prompt",
            json=GatewayPromptControlRequestV1(prompt="hello").model_dump(mode="json"),
        )
        assert response.status_code == 409
        assert response.json()["detail"]["error_code"] == "not_ready"
    finally:
        runtime.shutdown()

    assert fake_session.prompt_calls == []
    assert _FakeGatewayTrackingRuntime.m_prompt_notes == []


def test_gateway_service_always_bypasses_local_interactive_prompt_readiness_gate(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    gateway_root = _seed_local_interactive_gateway_root(tmp_path)
    fake_session = _FakeGatewayHeadlessSession(
        tmux_session_name="HOUMAO-local",
        session_id=None,
        backend="local_interactive",
    )
    fake_controller = _FakeGatewayHeadlessController(fake_session)
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.HeadlessInteractiveSession",
        _FakeGatewayHeadlessSession,
    )
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.resume_runtime_session",
        lambda **_kwargs: fake_controller,
    )
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.tmux_session_exists",
        lambda *, session_name: session_name == "HOUMAO-local",
    )
    _FakeGatewayTrackingRuntime.reset()
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.SingleSessionTrackingRuntime",
        _FakeGatewayTrackingRuntime,
    )

    def _busy_state(self: _FakeGatewayTrackingRuntime) -> HoumaoTerminalStateResponse:
        state = _sample_gateway_tracked_state(self.m_identity)
        return state.model_copy(
            update={
                "surface": state.surface.model_copy(
                    update={"accepting_input": "no", "editing_input": "yes", "ready_posture": "no"}
                ),
                "turn": state.turn.model_copy(update={"phase": "active"}),
                "stability": state.stability.model_copy(update={"stable": False}),
            }
        )

    monkeypatch.setattr(_FakeGatewayTrackingRuntime, "current_state", _busy_state)

    runtime = GatewayServiceRuntime.from_gateway_root(
        gateway_root=gateway_root,
        host="127.0.0.1",
        port=43123,
    )
    client = gateway_fixture_client(runtime)

    runtime.start()
    try:
        response = client.post(
            "/v1/control/prompt",
            json=GatewayPromptControlRequestV1(
                prompt="hello",
                admission_policy="always",
            ).model_dump(mode="json"),
        )
        assert response.status_code == 200
        assert response.json()["admission_policy"] == "always"
    finally:
        runtime.shutdown()

    assert fake_session.prompt_calls == [("hello", None)]
    assert _FakeGatewayTrackingRuntime.m_prompt_notes == ["hello"]


def test_gateway_service_always_degraded_local_interactive_prompt_dispatches_without_reset(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    gateway_root = _seed_local_interactive_gateway_root(tmp_path)
    fake_session = _FakeGatewayHeadlessSession(
        tmux_session_name="HOUMAO-local",
        session_id=None,
        backend="local_interactive",
    )
    fake_controller = _FakeGatewayHeadlessController(fake_session)
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.HeadlessInteractiveSession",
        _FakeGatewayHeadlessSession,
    )
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.resume_runtime_session",
        lambda **_kwargs: fake_controller,
    )
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.tmux_session_exists",
        lambda *, session_name: session_name == "HOUMAO-local",
    )
    _FakeGatewayTrackingRuntime.reset()
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.SingleSessionTrackingRuntime",
        _FakeGatewayTrackingRuntime,
    )

    def _busy_degraded_state(
        self: _FakeGatewayTrackingRuntime,
    ) -> HoumaoTerminalStateResponse:
        state = _sample_gateway_tracked_state(self.m_identity)
        return state.model_copy(
            update={
                "chat_context": "degraded",
                "surface": state.surface.model_copy(
                    update={"accepting_input": "no", "editing_input": "yes", "ready_posture": "no"}
                ),
                "turn": state.turn.model_copy(update={"phase": "active"}),
                "stability": state.stability.model_copy(update={"stable": False}),
            }
        )

    monkeypatch.setattr(
        _FakeGatewayTrackingRuntime,
        "current_state",
        _busy_degraded_state,
    )

    runtime = GatewayServiceRuntime.from_gateway_root(
        gateway_root=gateway_root,
        host="127.0.0.1",
        port=43123,
    )
    client = gateway_fixture_client(runtime)

    runtime.start()
    try:
        response = client.post(
            "/v1/control/prompt",
            json=GatewayPromptControlRequestV1(
                prompt="hello",
                admission_policy="always",
            ).model_dump(mode="json"),
        )
        assert response.status_code == 200
    finally:
        runtime.shutdown()

    assert fake_session.prompt_calls == [("hello", None)]
    assert _FakeGatewayTrackingRuntime.m_prompt_notes == ["hello"]


def test_gateway_service_explicit_new_tui_prompt_ignores_persistent_degraded_context(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    gateway_root = _seed_local_interactive_gateway_root(tmp_path)
    fake_session = _FakeGatewayHeadlessSession(
        tmux_session_name="HOUMAO-local",
        session_id=None,
        backend="local_interactive",
    )
    fake_controller = _FakeGatewayHeadlessController(fake_session)
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.HeadlessInteractiveSession",
        _FakeGatewayHeadlessSession,
    )
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.resume_runtime_session",
        lambda **_kwargs: fake_controller,
    )
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.tmux_session_exists",
        lambda *, session_name: session_name == "HOUMAO-local",
    )
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service._TUI_RESET_READY_WAIT_SECONDS",
        0.05,
    )
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service._TUI_RESET_READY_POLL_INTERVAL_SECONDS",
        0.01,
    )
    _FakeGatewayTrackingRuntime.reset()
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.SingleSessionTrackingRuntime",
        _FakeGatewayTrackingRuntime,
    )

    def _always_degraded(
        self: _FakeGatewayTrackingRuntime,
    ) -> HoumaoTerminalStateResponse:
        state = _sample_gateway_tracked_state(self.m_identity)
        return state.model_copy(update={"chat_context": "degraded"})

    monkeypatch.setattr(_FakeGatewayTrackingRuntime, "current_state", _always_degraded)

    runtime = GatewayServiceRuntime.from_gateway_root(
        gateway_root=gateway_root,
        host="127.0.0.1",
        port=43123,
    )
    client = gateway_fixture_client(runtime)

    runtime.start()
    try:
        response = client.post(
            "/v1/control/prompt",
            json=GatewayPromptControlRequestV1(
                prompt="hello",
                chat_session=GatewayChatSessionSelectorV1(mode="new"),
            ).model_dump(mode="json"),
        )
        assert response.status_code == 200
    finally:
        runtime.shutdown()

    assert fake_session.prompt_calls == [("/new", None), ("hello", None)]
    assert _FakeGatewayTrackingRuntime.m_prompt_notes == ["/new", "hello"]


def test_gateway_service_rejects_unsupported_backend_for_direct_prompt_control(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    gateway_root = _seed_local_interactive_gateway_root(tmp_path)
    fake_session = _FakeGatewayHeadlessSession(
        tmux_session_name="HOUMAO-local",
        session_id=None,
        backend="local_interactive",
    )
    fake_controller = _FakeGatewayHeadlessController(fake_session)
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.HeadlessInteractiveSession",
        _FakeGatewayHeadlessSession,
    )
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.resume_runtime_session",
        lambda **_kwargs: fake_controller,
    )
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.tmux_session_exists",
        lambda *, session_name: session_name == "HOUMAO-local",
    )
    _FakeGatewayTrackingRuntime.reset()
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.SingleSessionTrackingRuntime",
        _FakeGatewayTrackingRuntime,
    )

    runtime = GatewayServiceRuntime.from_gateway_root(
        gateway_root=gateway_root,
        host="127.0.0.1",
        port=43123,
    )
    client = gateway_fixture_client(runtime)

    runtime.start()
    try:
        runtime.m_attach_contract.backend = "codex_app_server"  # type: ignore[assignment]
        response = client.post(
            "/v1/control/prompt",
            json=GatewayPromptControlRequestV1(prompt="hello").model_dump(mode="json"),
        )
        assert response.status_code == 501
        assert response.json()["detail"]["error_code"] == "unsupported_backend"
    finally:
        runtime.shutdown()


def test_gateway_service_rejects_overlapping_local_headless_direct_prompt_control(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    gateway_root = _seed_headless_gateway_root(tmp_path)
    fake_session = _FakeGatewayHeadlessSession(block_prompt=True)
    fake_controller = _FakeGatewayHeadlessController(fake_session)
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.HeadlessInteractiveSession",
        _FakeGatewayHeadlessSession,
    )
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.resume_runtime_session",
        lambda **_kwargs: fake_controller,
    )
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.tmux_session_exists",
        lambda **_kwargs: True,
    )

    runtime = GatewayServiceRuntime.from_gateway_root(
        gateway_root=gateway_root,
        host="127.0.0.1",
        port=43123,
    )
    client = gateway_fixture_client(runtime)

    runtime.start()
    try:
        first_response = client.post(
            "/v1/control/prompt",
            json=GatewayPromptControlRequestV1(prompt="hello").model_dump(mode="json"),
        )
        assert first_response.status_code == 200
        assert fake_session.started_event.wait(timeout=2.0)

        second_response = client.post(
            "/v1/control/prompt",
            json=GatewayPromptControlRequestV1(prompt="again").model_dump(mode="json"),
        )
        assert second_response.status_code == 409
        assert second_response.json()["detail"]["error_code"] == "not_ready"
    finally:
        fake_session.release_event.set()
        runtime.shutdown()

    assert fake_session.prompt_calls[0][0] == "hello"


def test_gateway_service_explicit_new_headless_prompt_uses_new_session_selection(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    gateway_root = _seed_headless_gateway_root(tmp_path)
    fake_session = _FakeGatewayHeadlessSession()
    fake_controller = _FakeGatewayHeadlessController(fake_session)
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.HeadlessInteractiveSession",
        _FakeGatewayHeadlessSession,
    )
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.resume_runtime_session",
        lambda **_kwargs: fake_controller,
    )
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.tmux_session_exists",
        lambda **_kwargs: True,
    )

    runtime = GatewayServiceRuntime.from_gateway_root(
        gateway_root=gateway_root,
        host="127.0.0.1",
        port=43123,
    )
    client = gateway_fixture_client(runtime)

    runtime.start()
    try:
        response = client.post(
            "/v1/control/prompt",
            json=GatewayPromptControlRequestV1(
                prompt="hello",
                chat_session=GatewayChatSessionSelectorV1(mode="new"),
            ).model_dump(mode="json"),
        )
        assert response.status_code == 200
        assert fake_session.started_event.wait(timeout=2.0)
    finally:
        runtime.shutdown()

    assert fake_session.prompt_calls[0][0] == "hello"
    assert fake_session.session_selections
    assert fake_session.session_selections[0].mode == "new"


def test_gateway_service_routes_managed_headless_prompts_through_scoped_backing(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    gateway_root = _seed_headless_gateway_root(
        tmp_path,
        managed_api_base_url="http://127.0.0.1:9891",
        managed_agent_ref="claude-headless-1",
        include_local_authority=False,
    )
    fake_client = _FakeManagedBackingClient()
    monkeypatch.setattr(
        gateway_service_module._ServerManagedHeadlessGatewayAdapter,
        "_resolve_client",
        lambda _adapter: fake_client,
    )

    runtime = GatewayServiceRuntime.from_gateway_root(
        gateway_root=gateway_root,
        host="127.0.0.1",
        port=43123,
    )

    runtime.start()
    try:
        status = runtime.status()
        assert status.managed_agent_connectivity == "connected"
        assert status.request_admission == "open"

        accepted = runtime.create_request(
            GatewayRequestCreateV1(
                kind="submit_prompt",
                payload=GatewayRequestPayloadSubmitPromptV1(
                    prompt="hello",
                    turn_id="turn-server-123",
                    execution=GatewayExecutionOverrideV1(
                        model=GatewayExecutionModelV1(
                            name="claude-3-7-sonnet",
                            reasoning=GatewayExecutionModelReasoningV1(level=6),
                        )
                    ),
                ),
            )
        )
        assert accepted.request_kind == "submit_prompt"
        assert fake_client.started_event.wait(timeout=2.0)
    finally:
        fake_client.release_event.set()
        runtime.shutdown()

    assert fake_client.prompt_calls == ["hello"]
    assert getattr(fake_client.request_models[0], "execution") == GatewayExecutionOverrideV1(
        model=GatewayExecutionModelV1(
            name="claude-3-7-sonnet",
            reasoning=GatewayExecutionModelReasoningV1(level=6),
        )
    )


def test_gateway_service_blocks_server_managed_headless_when_prompt_admission_is_closed(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    gateway_root = _seed_headless_gateway_root(
        tmp_path,
        managed_api_base_url="http://127.0.0.1:9891",
        managed_agent_ref="claude-headless-1",
        include_local_authority=False,
    )
    fake_client = _FakeManagedBackingClient(block_prompt=True)
    monkeypatch.setattr(
        gateway_service_module._ServerManagedHeadlessGatewayAdapter,
        "_resolve_client",
        lambda _adapter: fake_client,
    )

    runtime = GatewayServiceRuntime.from_gateway_root(
        gateway_root=gateway_root,
        host="127.0.0.1",
        port=43123,
    )

    runtime.start()
    try:
        status = runtime.status()
        assert status.managed_agent_connectivity == "connected"
        assert status.terminal_surface_eligibility == "ready"
        assert status.request_admission == "open"

        runtime.create_request(
            GatewayRequestCreateV1(
                kind="submit_prompt",
                payload=GatewayRequestPayloadSubmitPromptV1(
                    prompt="hello",
                    turn_id="turn-live",
                ),
            )
        )
        assert fake_client.started_event.wait(timeout=2.0)

        status = runtime.status()
        assert status.active_execution == "running"

        with pytest.raises(HTTPException, match="already active"):
            runtime.create_request(
                GatewayRequestCreateV1(
                    kind="submit_prompt",
                    payload=GatewayRequestPayloadSubmitPromptV1(
                        prompt="second",
                        turn_id="turn-next",
                    ),
                )
            )
    finally:
        fake_client.release_event.set()
        runtime.shutdown()


def test_gateway_status_invalidates_stale_live_bindings(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    manifest_path = default_manifest_path(tmp_path, "claude_headless", "claude-headless-1")
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    controller = RuntimeSessionController(
        launch_plan=_sample_headless_plan(tmp_path),
        role_name="role",
        brain_manifest_path=tmp_path / "brain.yaml",
        manifest_path=manifest_path,
        agent_def_dir=(tmp_path / "agents").resolve(),
        backend_session=_FakeInteractiveSession(),
        agent_identity="HOUMAO-gpu",
        tmux_session_name="HOUMAO-gpu",
        agent_id=derive_agent_id_from_name("HOUMAO-gpu"),
    )

    captured_unset: dict[str, object] = {}
    monkeypatch.setattr(
        "houmao.agents.realm_controller.runtime.set_tmux_session_environment_shared",
        lambda **kwargs: None,
    )
    monkeypatch.setattr(
        "houmao.agents.realm_controller.runtime.unset_tmux_session_environment_shared",
        lambda *, session_name, variable_names: captured_unset.update(
            {"session_name": session_name, "variable_names": tuple(variable_names)}
        ),
    )

    monkeypatch.setattr(
        "houmao.agents.realm_controller.runtime.tmux_session_exists_shared", lambda **_: False
    )
    controller.persist_manifest(refresh_registry=False)
    controller.ensure_gateway_capability()
    paths = gateway_paths_from_manifest_path(manifest_path)
    assert paths is not None

    def _fake_show_tmux_environment(
        *, session_name: str, variable_name: str
    ) -> subprocess.CompletedProcess[str]:
        mapping = {
            AGENT_GATEWAY_HOST_ENV_VAR: "127.0.0.1",
            AGENT_GATEWAY_PORT_ENV_VAR: "43123",
            AGENT_GATEWAY_STATE_PATH_ENV_VAR: str(paths.state_path),
            AGENT_GATEWAY_PROTOCOL_VERSION_ENV_VAR: "v1",
        }
        value = mapping.get(variable_name)
        if value is None:
            return subprocess.CompletedProcess(
                args=[], returncode=1, stdout="", stderr="unknown variable"
            )
        return subprocess.CompletedProcess(
            args=[],
            returncode=0,
            stdout=f"{variable_name}={value}\n",
            stderr="",
        )

    monkeypatch.setattr(
        "houmao.agents.realm_controller.runtime.show_tmux_environment_shared",
        _fake_show_tmux_environment,
    )

    class _FailingGatewayClient:
        def __init__(self, *, endpoint, timeout_seconds: float = 5.0) -> None:
            del endpoint, timeout_seconds

        def health(self):  # type: ignore[no-untyped-def]
            raise GatewayHttpError(
                method="GET",
                url="http://127.0.0.1:43123/health",
                detail="connection refused",
            )

    monkeypatch.setattr(
        "houmao.agents.realm_controller.runtime.GatewayClient",
        _FailingGatewayClient,
    )

    status = controller.gateway_status()

    assert status.gateway_health == "not_attached"
    assert captured_unset["session_name"] == "HOUMAO-gpu"
    assert AGENT_GATEWAY_HOST_ENV_VAR in captured_unset["variable_names"]


def test_same_session_gateway_shell_command_delegates_pane_observation(tmp_path: Path) -> None:
    manifest_path = default_manifest_path(tmp_path, "local_interactive", "local-interactive-1")
    _seed_local_interactive_gateway_root(tmp_path)
    paths = gateway_paths_from_manifest_path(manifest_path)
    assert paths is not None

    command = _same_session_gateway_shell_command(
        paths=paths,
        host="127.0.0.1",
        port=43123,
        tui_tracking_timings=GatewayTuiTrackingTimingConfigV1(
            watch_poll_interval_seconds=0.25,
            stability_threshold_seconds=1.5,
            completion_stability_seconds=1.75,
            unknown_to_stalled_timeout_seconds=12.0,
            stale_active_recovery_seconds=6.0,
            final_stable_active_recovery_seconds=18.0,
        ),
    )

    assert "HOUMAO_GATEWAY_EXECUTION_MODE=tmux_auxiliary_window" in command
    assert "tmux display-message" not in command
    assert "HOUMAO_GATEWAY_TMUX_" not in command
    assert "--tui-watch-poll-interval-seconds 0.25" in command
    assert "--tui-stale-active-recovery-seconds 6.0" in command
    assert "--tui-final-stable-active-recovery-seconds 18.0" in command


def test_gateway_service_main_parses_tui_tracking_args(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    captured: dict[str, object] = {}

    class _FakeConfig:
        def __init__(self, *args: object, **kwargs: object) -> None:
            captured["uvicorn_config"] = (args, kwargs)

    class _FakeServer:
        def __init__(self, config: object, *, runtime: object, requested_host: object) -> None:
            captured["server_config"] = config
            captured["server_runtime"] = runtime
            captured["requested_host"] = requested_host

        def run(self) -> None:
            captured["server_run"] = True

    fake_runtime = object()

    def _fake_from_gateway_root(**kwargs: object) -> object:
        captured.update(kwargs)
        return fake_runtime

    monkeypatch.setattr(gateway_service_module.uvicorn, "Config", _FakeConfig)
    monkeypatch.setattr(gateway_service_module, "_GatewayUvicornServer", _FakeServer)
    monkeypatch.setattr(gateway_service_module, "create_app", lambda *, runtime: object())
    monkeypatch.setattr(
        gateway_service_module.GatewayServiceRuntime,
        "from_gateway_root",
        staticmethod(_fake_from_gateway_root),
    )

    exit_code = gateway_service_module.main(
        [
            "--gateway-root",
            str(tmp_path / "gateway"),
            "--host",
            "127.0.0.1",
            "--port",
            "43123",
            "--tui-watch-poll-interval-seconds",
            "0.25",
            "--tui-stability-threshold-seconds",
            "1.5",
            "--tui-completion-stability-seconds",
            "1.75",
            "--tui-unknown-to-stalled-timeout-seconds",
            "12",
            "--tui-stale-active-recovery-seconds",
            "6",
            "--tui-final-stable-active-recovery-seconds",
            "18",
        ]
    )

    timings = captured["tui_tracking_timings"]
    assert exit_code == 0
    assert captured["server_runtime"] is fake_runtime
    assert isinstance(timings, GatewayTuiTrackingTimingOverridesV1)
    assert timings.watch_poll_interval_seconds == 0.25
    assert timings.stability_threshold_seconds == 1.5
    assert timings.completion_stability_seconds == 1.75
    assert timings.unknown_to_stalled_timeout_seconds == 12.0
    assert timings.stale_active_recovery_seconds == 6.0
    assert timings.final_stable_active_recovery_seconds == 18.0


def test_same_session_gateway_liveness_ignores_current_agent_window(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    current_instance = GatewayCurrentInstanceV1(
        pid=4242,
        host="127.0.0.1",
        port=43123,
        execution_mode="tmux_auxiliary_window",
        tmux_window_id="@9",
        tmux_window_index="1",
        tmux_pane_id="%9",
        managed_agent_instance_epoch=1,
    )

    monkeypatch.setattr(
        "houmao.agents.realm_controller.runtime.TmuxServer.observe_session",
        lambda _server, session_name: (
            TmuxPaneRecord(
                pane_id="%1",
                session_name=session_name,
                window_id="@1",
                window_index="0",
                window_name="agent",
                pane_index="0",
                pane_active=True,
                pane_dead=False,
                pane_pid=1111,
            ),
            TmuxPaneRecord(
                pane_id="%9",
                session_name=session_name,
                window_id="@9",
                window_index="1",
                window_name="gateway",
                pane_index="0",
                pane_active=False,
                pane_dead=False,
                pane_pid=4242,
            ),
        ),
    )

    assert (
        _same_session_gateway_is_alive(
            session_name="HOUMAO-local",
            current_instance=current_instance,
        )
        is True
    )


def test_runtime_owned_foreground_gateway_attach_persists_tmux_execution_handle(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    _mock_bound_controller_policy(monkeypatch)
    manifest_path = default_manifest_path(tmp_path, "local_interactive", "local-interactive-1")
    _seed_local_interactive_gateway_root(tmp_path)
    paths = gateway_paths_from_manifest_path(manifest_path)
    assert paths is not None
    controller = RuntimeSessionController(
        launch_plan=_sample_local_interactive_plan(tmp_path),
        role_name="role",
        brain_manifest_path=tmp_path / "brain.yaml",
        manifest_path=manifest_path,
        agent_def_dir=(tmp_path / "agents").resolve(),
        backend_session=_FakeInteractiveSession(),
        agent_identity="HOUMAO-local",
        tmux_session_name="HOUMAO-local",
        agent_id=derive_agent_id_from_name("HOUMAO-local"),
    )

    tmux_state = {
        "handles": [("@9", "1", "%9"), ("@10", "1", "%10")],
        "alive": {"%9": True, "%10": True},
        "current": None,
        "dead": set(),
        "kill_calls": [],
    }

    def _fake_run_tmux(
        args: list[str], *, timeout_seconds: float | None = None
    ) -> subprocess.CompletedProcess[str]:
        del timeout_seconds
        if args[:1] == ["new-window"]:
            window_id, window_index, pane_id = tmux_state["handles"].pop(0)
            assert args[args.index("-t") + 1] == f"=HOUMAO-local:{window_index}"
            tmux_state["current"] = (window_id, window_index, pane_id)
            write_gateway_current_instance(
                paths.current_instance_path,
                GatewayCurrentInstanceV1(
                    pid=4242,
                    host="127.0.0.1",
                    port=43123,
                    execution_mode="tmux_auxiliary_window",
                    tmux_window_id=window_id,
                    tmux_window_index=window_index,
                    tmux_pane_id=pane_id,
                    managed_agent_instance_epoch=1,
                ),
            )
            return subprocess.CompletedProcess(
                args=args,
                returncode=0,
                stdout=f"{window_id}\t{window_index}\t{pane_id}\n",
                stderr="",
            )
        if args[:1] == ["kill-window"]:
            tmux_state["kill_calls"].append(list(args))
            target = args[-1]
            current = tmux_state["current"]
            if current is not None and current[0] == target:
                if not tmux_state["alive"].get(current[2], False):
                    return subprocess.CompletedProcess(
                        args=args,
                        returncode=1,
                        stdout="",
                        stderr="can't find window",
                    )
                tmux_state["alive"][current[2]] = False
                return subprocess.CompletedProcess(args=args, returncode=0, stdout="", stderr="")
            return subprocess.CompletedProcess(
                args=args,
                returncode=1,
                stdout="",
                stderr="can't find window",
            )
        raise AssertionError(f"Unexpected tmux call: {args}")

    def _fake_list_tmux_panes(_server: object, session_name: str):  # type: ignore[no-untyped-def]
        assert session_name == "HOUMAO-local"
        current = tmux_state["current"]
        if current is None:
            return ()
        window_id, window_index, pane_id = current
        if not tmux_state["alive"].get(pane_id, False):
            return ()
        return (
            type(
                "Pane",
                (),
                {
                    "pane_id": pane_id,
                    "session_name": session_name,
                    "window_id": window_id,
                    "window_index": window_index,
                    "window_name": "gateway",
                    "pane_index": "0",
                    "pane_active": True,
                    "pane_dead": pane_id in tmux_state["dead"],
                    "pane_pid": 4242,
                },
            )(),
        )

    class _HealthyGatewayClient:
        def __init__(self, *, endpoint, timeout_seconds: float = 5.0) -> None:
            del endpoint, timeout_seconds

        def health(self):  # type: ignore[no-untyped-def]
            return type("Health", (), {"protocol_version": "v1"})()

    monkeypatch.setattr(
        "houmao.agents.realm_controller.runtime.run_tmux_shared",
        _fake_run_tmux,
    )
    monkeypatch.setattr(
        "houmao.agents.realm_controller.runtime.TmuxServer.checked_command",
        lambda _server, args: _fake_run_tmux(args),
    )
    monkeypatch.setattr(
        "houmao.agents.realm_controller.runtime.TmuxServer.observe_session",
        _fake_list_tmux_panes,
    )
    monkeypatch.setattr(
        "houmao.agents.realm_controller.runtime.GatewayClient",
        _HealthyGatewayClient,
    )
    monkeypatch.setattr(
        "houmao.agents.realm_controller.runtime.set_tmux_session_environment_shared",
        lambda **kwargs: None,
    )
    monkeypatch.setattr(
        "houmao.agents.realm_controller.runtime.unset_tmux_session_environment_shared",
        lambda **kwargs: None,
    )

    first_attach = controller._start_gateway(execution_mode_override="tmux_auxiliary_window")
    assert first_attach.status == "ok"
    first_current_instance = load_gateway_current_instance(paths.current_instance_path)
    first_desired_config = load_gateway_desired_config(paths.desired_config_path)
    assert first_current_instance.execution_mode == "tmux_auxiliary_window"
    assert first_current_instance.tmux_window_id == "@9"
    assert first_current_instance.tmux_window_index == "1"
    assert first_current_instance.tmux_pane_id == "%9"
    assert first_desired_config.desired_execution_mode == "tmux_auxiliary_window"
    assert first_desired_config.desired_port == 43123

    tmux_state["dead"].add("%9")

    second_attach = controller._start_gateway()
    assert second_attach.status == "ok"
    second_current_instance = load_gateway_current_instance(paths.current_instance_path)
    second_desired_config = load_gateway_desired_config(paths.desired_config_path)
    assert second_current_instance.execution_mode == "tmux_auxiliary_window"
    assert second_current_instance.tmux_window_id == "@10"
    assert second_current_instance.tmux_window_index == "1"
    assert second_current_instance.tmux_pane_id == "%10"
    assert second_desired_config.desired_execution_mode == "tmux_auxiliary_window"

    # The fixture models pane ownership. No real process corresponds to its synthetic PID.
    monkeypatch.setattr(
        "houmao.agents.realm_controller.runtime.verify_gateway_process", lambda *a, **kw: True
    )
    signals = []
    monkeypatch.setattr(
        "houmao.agents.realm_controller.runtime._stop_pinned_gateway",
        lambda item: signals.append(item.pid),
    )
    monkeypatch.setattr(
        "houmao.agents.realm_controller.runtime._gateway_listener_available_for_bind",
        lambda **kw: True,
    )
    detach_result = controller._stop_gateway()
    assert detach_result.status == "ok"
    assert signals == [4242]
    assert tmux_state["kill_calls"] == [
        ["kill-window", "-t", "@9"],
        ["kill-window", "-t", "@10"],
    ]
    assert not paths.current_instance_path.exists()


def test_runtime_owned_foreground_gateway_attach_tolerates_initial_tmux_pane_delay(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    _mock_bound_controller_policy(monkeypatch)
    manifest_path = default_manifest_path(tmp_path, "local_interactive", "local-interactive-1")
    _seed_local_interactive_gateway_root(tmp_path)
    paths = gateway_paths_from_manifest_path(manifest_path)
    assert paths is not None
    controller = RuntimeSessionController(
        launch_plan=_sample_local_interactive_plan(tmp_path),
        role_name="role",
        brain_manifest_path=tmp_path / "brain.yaml",
        manifest_path=manifest_path,
        agent_def_dir=(tmp_path / "agents").resolve(),
        backend_session=_FakeInteractiveSession(),
        agent_identity="HOUMAO-local",
        tmux_session_name="HOUMAO-local",
        agent_id=derive_agent_id_from_name("HOUMAO-local"),
    )

    tmux_state = {
        "current": None,
        "list_calls": 0,
    }

    def _fake_run_tmux(
        args: list[str], *, timeout_seconds: float | None = None
    ) -> subprocess.CompletedProcess[str]:
        del timeout_seconds
        if args[:1] != ["new-window"]:
            raise AssertionError(f"Unexpected tmux call: {args}")
        tmux_state["current"] = ("@9", "1", "%9")
        write_gateway_current_instance(
            paths.current_instance_path,
            GatewayCurrentInstanceV1(
                pid=4242,
                host="127.0.0.1",
                port=43123,
                execution_mode="tmux_auxiliary_window",
                tmux_window_id="@9",
                tmux_window_index="1",
                tmux_pane_id="%9",
                managed_agent_instance_epoch=1,
            ),
        )
        return subprocess.CompletedProcess(
            args=args,
            returncode=0,
            stdout="@9\t1\t%9\n",
            stderr="",
        )

    def _fake_list_tmux_panes(_server: object, session_name: str):  # type: ignore[no-untyped-def]
        assert session_name == "HOUMAO-local"
        tmux_state["list_calls"] += 1
        if tmux_state["list_calls"] < 3:
            return ()
        window_id, window_index, pane_id = tmux_state["current"]
        return (
            type(
                "Pane",
                (),
                {
                    "pane_id": pane_id,
                    "session_name": session_name,
                    "window_id": window_id,
                    "window_index": window_index,
                    "window_name": "gateway",
                    "pane_index": "0",
                    "pane_active": True,
                    "pane_dead": False,
                    "pane_pid": 4242,
                },
            )(),
        )

    class _HealthyGatewayClient:
        def __init__(self, *, endpoint, timeout_seconds: float = 5.0) -> None:
            del endpoint, timeout_seconds

        def health(self):  # type: ignore[no-untyped-def]
            return type("Health", (), {"protocol_version": "v1"})()

    monkeypatch.setattr(
        "houmao.agents.realm_controller.runtime.run_tmux_shared",
        _fake_run_tmux,
    )
    monkeypatch.setattr(
        "houmao.agents.realm_controller.runtime.TmuxServer.observe_session",
        _fake_list_tmux_panes,
    )
    monkeypatch.setattr(
        "houmao.agents.realm_controller.runtime.GatewayClient",
        _HealthyGatewayClient,
    )
    monkeypatch.setattr(
        "houmao.agents.realm_controller.runtime.set_tmux_session_environment_shared",
        lambda **kwargs: None,
    )
    monkeypatch.setattr(
        "houmao.agents.realm_controller.runtime.unset_tmux_session_environment_shared",
        lambda **kwargs: None,
    )

    result = controller._start_gateway(execution_mode_override="tmux_auxiliary_window")

    assert result.status == "ok"
    assert load_gateway_current_instance(paths.current_instance_path).tmux_pane_id == "%9"
    assert tmux_state["list_calls"] >= 2


def test_runtime_owned_foreground_gateway_attach_accepts_current_instance_before_tmux_pane_visible(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    _mock_bound_controller_policy(monkeypatch)
    manifest_path = default_manifest_path(tmp_path, "local_interactive", "local-interactive-1")
    _seed_local_interactive_gateway_root(tmp_path)
    paths = gateway_paths_from_manifest_path(manifest_path)
    assert paths is not None
    controller = RuntimeSessionController(
        launch_plan=_sample_local_interactive_plan(tmp_path),
        role_name="role",
        brain_manifest_path=tmp_path / "brain.yaml",
        manifest_path=manifest_path,
        agent_def_dir=(tmp_path / "agents").resolve(),
        backend_session=_FakeInteractiveSession(),
        agent_identity="HOUMAO-local",
        tmux_session_name="HOUMAO-local",
        agent_id=derive_agent_id_from_name("HOUMAO-local"),
    )

    def _fake_run_tmux(
        args: list[str], *, timeout_seconds: float | None = None
    ) -> subprocess.CompletedProcess[str]:
        del timeout_seconds
        if args[:1] != ["new-window"]:
            raise AssertionError(f"Unexpected tmux call: {args}")
        write_gateway_current_instance(
            paths.current_instance_path,
            GatewayCurrentInstanceV1(
                pid=4242,
                host="127.0.0.1",
                port=43123,
                execution_mode="tmux_auxiliary_window",
                tmux_window_id="@9",
                tmux_window_index="1",
                tmux_pane_id="%9",
                managed_agent_instance_epoch=1,
            ),
        )
        return subprocess.CompletedProcess(
            args=args,
            returncode=0,
            stdout="@9\t1\t%9\n",
            stderr="",
        )

    class _HealthyGatewayClient:
        def __init__(self, *, endpoint, timeout_seconds: float = 5.0) -> None:
            del endpoint, timeout_seconds

        def health(self):  # type: ignore[no-untyped-def]
            return type("Health", (), {"protocol_version": "v1"})()

    monkeypatch.setattr(
        "houmao.agents.realm_controller.runtime.run_tmux_shared",
        _fake_run_tmux,
    )
    monkeypatch.setattr(
        "houmao.agents.realm_controller.runtime.TmuxServer.observe_session",
        lambda _server, session_name: (),
    )
    monkeypatch.setattr(
        "houmao.agents.realm_controller.runtime.GatewayClient",
        _HealthyGatewayClient,
    )
    monkeypatch.setattr(
        "houmao.agents.realm_controller.runtime.set_tmux_session_environment_shared",
        lambda **kwargs: None,
    )
    monkeypatch.setattr(
        "houmao.agents.realm_controller.runtime.unset_tmux_session_environment_shared",
        lambda **kwargs: None,
    )

    result = controller._start_gateway(execution_mode_override="tmux_auxiliary_window")

    assert result.status == "ok"
    assert load_gateway_current_instance(paths.current_instance_path).tmux_pane_id == "%9"


def test_detached_gateway_attach_timeout_includes_last_health_probe_error(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    manifest_path = default_manifest_path(tmp_path, "local_interactive", "local-interactive-1")
    _seed_local_interactive_gateway_root(tmp_path)
    paths = gateway_paths_from_manifest_path(manifest_path)
    assert paths is not None
    controller = RuntimeSessionController(
        launch_plan=_sample_local_interactive_plan(tmp_path),
        role_name="role",
        brain_manifest_path=tmp_path / "brain.yaml",
        manifest_path=manifest_path,
        agent_def_dir=(tmp_path / "agents").resolve(),
        backend_session=_FakeInteractiveSession(),
        agent_identity="HOUMAO-local",
        tmux_session_name="HOUMAO-local",
        agent_id=derive_agent_id_from_name("HOUMAO-local"),
    )

    class _FakeProcess:
        pid = 4242

        def __init__(self) -> None:
            self.m_killed = False

        def poll(self) -> int | None:
            return None

        def kill(self) -> None:
            self.m_killed = True

        def wait(self, timeout: float | None = None) -> int:
            del timeout
            return 0

    fake_process = _FakeProcess()

    class _FailingGatewayClient:
        def __init__(self, *, endpoint, timeout_seconds: float = 5.0) -> None:
            del endpoint, timeout_seconds

        def health(self):  # type: ignore[no-untyped-def]
            raise GatewayHttpError(
                method="GET",
                url="http://127.0.0.1:43123/health",
                detail="proxy refused loopback health",
            )

    monotonic_values = [0.0, 0.0, 11.0]

    def _fake_monotonic() -> float:
        if monotonic_values:
            return monotonic_values.pop(0)
        return 11.0

    monkeypatch.setattr(
        "houmao.agents.realm_controller.runtime.subprocess.Popen",
        lambda *args, **kwargs: fake_process,
    )
    monkeypatch.setattr(
        "houmao.agents.realm_controller.runtime._wait_for_gateway_endpoint",
        lambda **kwargs: GatewayEndpoint(host="127.0.0.1", port=43123),
    )
    monkeypatch.setattr(
        "houmao.agents.realm_controller.runtime.GatewayClient",
        _FailingGatewayClient,
    )
    monkeypatch.setattr("houmao.agents.realm_controller.runtime.time.monotonic", _fake_monotonic)
    monkeypatch.setattr("houmao.agents.realm_controller.runtime.time.sleep", lambda seconds: None)

    with pytest.raises(GatewayAttachError) as exc_info:
        _start_gateway_process(
            controller=controller,
            paths=paths,
            host="127.0.0.1",
            port=0,
            execution_mode="detached_process",
            tui_tracking_timings=GatewayTuiTrackingTimingConfigV1(),
        )

    detail = str(exc_info.value)
    assert "Timed out waiting for gateway health readiness on 127.0.0.1:43123." in detail
    assert "Last health probe error: proxy refused loopback health" in detail
    assert fake_process.m_killed is True


def test_same_session_gateway_detach_refuses_reserved_window_zero(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    manifest_path = default_manifest_path(tmp_path, "local_interactive", "local-interactive-1")
    _seed_local_interactive_gateway_root(tmp_path)
    controller = RuntimeSessionController(
        launch_plan=_sample_local_interactive_plan(tmp_path),
        role_name="role",
        brain_manifest_path=tmp_path / "brain.yaml",
        manifest_path=manifest_path,
        agent_def_dir=(tmp_path / "agents").resolve(),
        backend_session=_FakeInteractiveSession(),
        agent_identity="HOUMAO-local",
        tmux_session_name="HOUMAO-local",
        agent_id=derive_agent_id_from_name("HOUMAO-local"),
    )

    reserved_window_instance = type(
        "CurrentInstance",
        (),
        {
            "execution_mode": "tmux_auxiliary_window",
            "tmux_window_id": "@0",
            "tmux_window_index": "0",
            "tmux_pane_id": "%0",
        },
    )()

    def _fake_list_tmux_panes(_server: object, session_name: str):  # type: ignore[no-untyped-def]
        assert session_name == "HOUMAO-local"
        return (
            type(
                "Pane",
                (),
                {
                    "pane_id": "%0",
                    "session_name": session_name,
                    "window_id": "@0",
                    "window_index": "0",
                    "window_name": "agent",
                    "pane_index": "0",
                    "pane_active": True,
                    "pane_dead": False,
                    "pane_pid": 4242,
                },
            )(),
        )

    monkeypatch.setattr(
        "houmao.agents.realm_controller.runtime.tmux_session_exists_shared", lambda **_: False
    )
    monkeypatch.setattr(
        "houmao.agents.realm_controller.runtime.set_tmux_session_environment_shared",
        lambda **kwargs: None,
    )
    monkeypatch.setattr(
        "houmao.agents.realm_controller.runtime.load_gateway_current_instance",
        lambda _path: reserved_window_instance,
    )
    monkeypatch.setattr(
        "houmao.agents.realm_controller.runtime.TmuxServer.observe_session",
        _fake_list_tmux_panes,
    )
    monkeypatch.setattr(
        "houmao.agents.realm_controller.runtime.TmuxServer.checked_command",
        lambda *args, **kwargs: (_ for _ in ()).throw(
            AssertionError("reserved tmux window `0` must not be targeted")
        ),
    )

    result = controller._stop_gateway()

    assert result.status == "error"
    assert "reserved agent window `0`" in result.detail


def test_same_session_gateway_stale_cleanup_skips_reserved_window_zero(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    manifest_path = default_manifest_path(tmp_path, "local_interactive", "local-interactive-1")
    _seed_local_interactive_gateway_root(tmp_path)
    controller = RuntimeSessionController(
        launch_plan=_sample_local_interactive_plan(tmp_path),
        role_name="role",
        brain_manifest_path=tmp_path / "brain.yaml",
        manifest_path=manifest_path,
        agent_def_dir=(tmp_path / "agents").resolve(),
        backend_session=_FakeInteractiveSession(),
        agent_identity="HOUMAO-local",
        tmux_session_name="HOUMAO-local",
        agent_id=derive_agent_id_from_name("HOUMAO-local"),
    )

    reserved_window_instance = type(
        "CurrentInstance",
        (),
        {
            "execution_mode": "tmux_auxiliary_window",
            "tmux_window_id": "@0",
            "tmux_window_index": "0",
            "tmux_pane_id": "%0",
        },
    )()

    monkeypatch.setattr(
        "houmao.agents.realm_controller.runtime.tmux_session_exists_shared", lambda **_: False
    )
    monkeypatch.setattr(
        "houmao.agents.realm_controller.runtime.set_tmux_session_environment_shared",
        lambda **kwargs: None,
    )
    monkeypatch.setattr(
        "houmao.agents.realm_controller.runtime.unset_tmux_session_environment_shared",
        lambda **kwargs: None,
    )
    monkeypatch.setattr(
        "houmao.agents.realm_controller.runtime.load_gateway_current_instance",
        lambda _path: reserved_window_instance,
    )
    monkeypatch.setattr(
        "houmao.agents.realm_controller.runtime.TmuxServer.observe_session",
        lambda _server, session_name: (),
    )
    monkeypatch.setattr(
        "houmao.agents.realm_controller.runtime.TmuxServer.checked_command",
        lambda *args, **kwargs: (_ for _ in ()).throw(
            AssertionError("reserved tmux window `0` must not be targeted")
        ),
    )

    status = controller.gateway_status()

    assert status.gateway_health == "not_attached"


class _FakeCaoRestClient:
    def __init__(self, base_url: str, timeout_seconds: float = 15.0) -> None:
        del timeout_seconds
        self.base_url = base_url
        self.submitted_prompts: list[tuple[str, str]] = []

    def get_terminal(self, terminal_id: str) -> CaoTerminal:
        return CaoTerminal(
            id=terminal_id,
            name="developer-1",
            provider="codex",
            session_name="HOUMAO-gpu",
            agent_profile="runtime-profile",
            status="idle",
        )

    def send_terminal_input(self, terminal_id: str, message: str) -> CaoSuccessResponse:
        self.submitted_prompts.append((terminal_id, message))
        return CaoSuccessResponse(success=True)

    def exit_terminal(self, terminal_id: str) -> CaoSuccessResponse:
        self.submitted_prompts.append((terminal_id, "<interrupt>"))
        return CaoSuccessResponse(success=True)


def _seed_cao_gateway_root(
    tmp_path: Path,
    *,
    terminal_id: str = "term-123",
    mailbox_enabled: bool = False,
    tool: str = "codex",
) -> Path:
    manifest_path = default_manifest_path(tmp_path, "cao_rest", "cao-rest-1")
    plan = (
        _sample_cao_plan_with_mailbox(tmp_path, tool=tool)
        if mailbox_enabled
        else _sample_cao_plan(tmp_path, tool=tool)
    )
    payload = build_session_manifest_payload(
        SessionManifestRequest(
            launch_plan=plan,
            role_name="role",
            brain_manifest_path=tmp_path / "brain.yaml",
            agent_name="HOUMAO-gpu",
            agent_id=derive_agent_id_from_name("HOUMAO-gpu"),
            tmux_session_name="HOUMAO-gpu",
            session_id="cao-rest-1",
            agent_def_dir=(tmp_path / "agents").resolve(),
            backend_state={
                "api_base_url": "http://localhost:9889",
                "session_name": "HOUMAO-gpu",
                "terminal_id": terminal_id,
                "profile_name": "runtime-profile",
                "profile_path": str(tmp_path / "runtime-profile.md"),
                "parsing_mode": "shadow_only",
                "turn_index": 1,
            },
        )
    )
    write_session_manifest(manifest_path, payload)
    paths = ensure_gateway_capability(
        GatewayCapabilityPublication(
            manifest_path=manifest_path,
            backend="cao_rest",
            tool=tool,
            session_id="cao-rest-1",
            tmux_session_name="HOUMAO-gpu",
            working_directory=tmp_path,
            backend_state={
                "api_base_url": "http://localhost:9889",
                "terminal_id": terminal_id,
                "profile_name": "runtime-profile",
                "profile_path": str(tmp_path / "runtime-profile.md"),
                "parsing_mode": "shadow_only",
            },
            agent_def_dir=tmp_path / "agents",
        )
    )
    return paths.gateway_root


def _seed_headless_gateway_root(
    tmp_path: Path,
    *,
    managed_api_base_url: str | None = None,
    managed_agent_ref: str | None = None,
    include_local_authority: bool = True,
    tool: str = "claude",
) -> Path:
    plan = _sample_headless_plan(tmp_path)
    if tool == "dsh":
        plan = replace(
            plan,
            backend="dsh_headless",
            tool="dsh",
            executable="dsh",
            home_env_var="DSH_HOME",
            args=[],
            role_injection=replace(plan.role_injection, method="native_system_prompt_section"),
            metadata={"headless_output_format": "dsh-cli"},
        )
    runtime_session_id = f"{tool}-headless-1"
    native_session_id = f"{tool}-session-1"
    manifest_path = default_manifest_path(tmp_path, plan.backend, runtime_session_id)
    agent_def_dir = (tmp_path / "agents").resolve() if include_local_authority else None
    payload = build_session_manifest_payload(
        SessionManifestRequest(
            launch_plan=plan,
            role_name="role",
            brain_manifest_path=tmp_path / "brain.yaml",
            agent_name="HOUMAO-headless",
            agent_id=derive_agent_id_from_name("HOUMAO-headless"),
            tmux_session_name="HOUMAO-headless",
            session_id=runtime_session_id,
            agent_def_dir=agent_def_dir,
            backend_state={
                "session_id": native_session_id,
                "api_base_url": managed_api_base_url,
                "managed_agent_ref": managed_agent_ref,
            },
        )
    )
    write_session_manifest(manifest_path, payload)
    paths = ensure_gateway_capability(
        GatewayCapabilityPublication(
            manifest_path=manifest_path,
            backend=plan.backend,
            tool=tool,
            session_id=runtime_session_id,
            tmux_session_name="HOUMAO-headless",
            working_directory=tmp_path,
            backend_state={"session_id": native_session_id},
            agent_def_dir=tmp_path / "agents",
        )
    )
    return paths.gateway_root


def _seed_local_interactive_gateway_root(
    tmp_path: Path, *, tool: str = "codex", mailbox_enabled: bool = False
) -> Path:
    manifest_path = default_manifest_path(tmp_path, "local_interactive", "local-interactive-1")
    backend_state = {
        "turn_index": 2,
        "role_bootstrap_applied": True,
        "working_directory": str(tmp_path),
        "tmux_session_name": "HOUMAO-local",
    }
    payload = build_session_manifest_payload(
        SessionManifestRequest(
            launch_plan=replace(
                _sample_local_interactive_plan(tmp_path, tool=tool),
                mailboxes=_sample_cao_plan_with_mailbox(tmp_path, tool=tool).mailboxes,
            )
            if mailbox_enabled
            else _sample_local_interactive_plan(tmp_path, tool=tool),
            role_name="role",
            brain_manifest_path=tmp_path / "brain.yaml",
            agent_name="HOUMAO-local",
            agent_id=derive_agent_id_from_name("HOUMAO-gpu" if mailbox_enabled else "HOUMAO-local"),
            tmux_session_name="HOUMAO-local",
            session_id="local-interactive-1",
            agent_def_dir=(tmp_path / "agents").resolve(),
            backend_state=backend_state,
        )
    )
    write_session_manifest(manifest_path, payload)
    paths = ensure_gateway_capability(
        GatewayCapabilityPublication(
            manifest_path=manifest_path,
            backend="local_interactive",
            tool=tool,
            session_id="local-interactive-1",
            tmux_session_name="HOUMAO-local",
            working_directory=tmp_path,
            backend_state=backend_state,
            agent_def_dir=tmp_path / "agents",
        )
    )
    return paths.gateway_root


def _seed_memory_gateway_root(tmp_path: Path) -> Path:
    """Seed one gateway root whose manifest exposes memory metadata."""

    manifest_path = default_manifest_path(tmp_path, "claude_headless", "claude-headless-1")
    memory_root = (tmp_path / ".houmao" / "memory" / "agents" / "agent-memory").resolve()
    pages_dir = (memory_root / "pages").resolve()
    memo_file = (memory_root / "houmao-memo.md").resolve()
    memory_root.mkdir(parents=True, exist_ok=True)
    pages_dir.mkdir(parents=True, exist_ok=True)
    memo_file.touch()

    payload = build_session_manifest_payload(
        SessionManifestRequest(
            launch_plan=_sample_headless_plan(tmp_path),
            role_name="role",
            brain_manifest_path=tmp_path / "brain.yaml",
            agent_name="HOUMAO-workspace",
            agent_id="agent-workspace",
            tmux_session_name="HOUMAO-workspace",
            session_id="claude-headless-1",
            agent_def_dir=(tmp_path / "agents").resolve(),
            memory_root=memory_root,
            memo_file=memo_file,
            pages_dir=pages_dir,
            backend_state={"session_id": "claude-session-1"},
        )
    )
    write_session_manifest(manifest_path, payload)
    paths = ensure_gateway_capability(
        GatewayCapabilityPublication(
            manifest_path=manifest_path,
            backend="claude_headless",
            tool="claude",
            session_id="claude-headless-1",
            tmux_session_name="HOUMAO-workspace",
            working_directory=tmp_path,
            backend_state={"session_id": "claude-session-1"},
            agent_def_dir=tmp_path / "agents",
        )
    )
    return paths.gateway_root


def test_gateway_memory_routes_round_trip_memo_and_page_operations(tmp_path: Path) -> None:
    gateway_root = _seed_memory_gateway_root(tmp_path)
    runtime = GatewayServiceRuntime.from_gateway_root(
        gateway_root=gateway_root,
        host="127.0.0.1",
        port=43123,
    )
    client = gateway_fixture_client(runtime)

    summary = client.get("/v1/memory")
    assert summary.status_code == 200
    summary_payload = summary.json()
    assert summary_payload["memory_root"].endswith(".houmao/memory/agents/agent-memory")
    assert summary_payload["pages_dir"].endswith(".houmao/memory/agents/agent-memory/pages")

    memo_put = client.put("/v1/memory/memo", json={"content": "memo"})
    assert memo_put.status_code == 200
    assert memo_put.json()["content"] == "memo"
    memo_append = client.post("/v1/memory/memo/append", json={"content": "\nmore"})
    assert memo_append.status_code == 200
    assert memo_append.json()["content"] == "memo\nmore"

    write_response = client.post(
        "/v1/memory/pages/write",
        json={"path": "notes/todo.txt", "content": "one"},
    )
    assert write_response.status_code == 200
    assert write_response.json()["relative_link"] == "pages/notes/todo.txt"
    append_response = client.post(
        "/v1/memory/pages/append",
        json={"path": "notes/todo.txt", "content": "\ntwo"},
    )
    assert append_response.status_code == 200

    resolve_response = client.post(
        "/v1/memory/pages/resolve",
        json={"path": "notes/todo.txt"},
    )
    assert resolve_response.status_code == 200
    resolve_payload = resolve_response.json()
    assert resolve_payload["path"] == "notes/todo.txt"
    assert resolve_payload["relative_link"] == "pages/notes/todo.txt"
    assert resolve_payload["absolute_path"].endswith("pages/notes/todo.txt")
    assert resolve_payload["exists"] is True
    assert resolve_payload["kind"] == "file"

    read_response = client.post(
        "/v1/memory/pages/read",
        json={"path": "notes/todo.txt"},
    )
    assert read_response.status_code == 200
    assert read_response.json()["content"] == "one\ntwo"
    assert read_response.json()["relative_link"] == "pages/notes/todo.txt"

    tree_response = client.post(
        "/v1/memory/pages/tree",
        json={"path": "."},
    )
    assert tree_response.status_code == 200
    assert [entry["path"] for entry in tree_response.json()["entries"]] == [
        "notes",
        "notes/todo.txt",
    ]
    assert tree_response.json()["entries"][1]["relative_link"] == "pages/notes/todo.txt"

    delete_response = client.post(
        "/v1/memory/pages/delete",
        json={"path": "notes/todo.txt"},
    )
    assert delete_response.status_code == 200
    assert delete_response.json()["action"] == "delete_page"
    assert delete_response.json()["relative_link"] == "pages/notes/todo.txt"

    reindex_response = client.post(
        "/v1/memory/reindex",
        json={},
    )
    assert reindex_response.status_code == 404
    pages_dir = Path(summary_payload["pages_dir"])
    assert pages_dir.is_dir()


class _FakeGatewayHeadlessSession:
    def __init__(
        self,
        *,
        block_prompt: bool = False,
        tmux_session_name: str = "HOUMAO-headless",
        session_id: str | None = "claude-session-1",
        backend: str = "claude_headless",
    ) -> None:
        self.backend = backend
        self.native_invocation_active = False
        self.state = type(
            "State",
            (),
            {
                "turn_index": 0,
                "tmux_session_name": tmux_session_name,
                "session_id": session_id,
            },
        )()
        self.prompt_calls: list[tuple[str, str | None]] = []
        self.execution_models: list[object | None] = []
        self.session_selections: list[object | None] = []
        self.block_prompt = block_prompt
        self.started_event = threading.Event()
        self.release_event = threading.Event()

    def send_prompt(
        self,
        prompt: str,
        *,
        turn_artifact_dir_name: str | None = None,
        session_selection: object | None = None,
        execution_model: object | None = None,
    ) -> list[object]:
        self.prompt_calls.append((prompt, turn_artifact_dir_name))
        self.session_selections.append(session_selection)
        self.execution_models.append(execution_model)
        self.started_event.set()
        if self.block_prompt:
            self.release_event.wait(timeout=5.0)
        self.state.turn_index += 1
        return []

    def interrupt(self) -> SessionControlResult:
        return SessionControlResult(status="ok", action="interrupt", detail="interrupted")


class _FakeGatewayHeadlessController:
    def __init__(self, session: _FakeGatewayHeadlessSession) -> None:
        self.backend_session = session
        self.persist_manifest_calls: list[bool] = []
        self.interrupt_calls = 0
        self.interrupted_event = threading.Event()
        self.send_input_calls: list[tuple[str, bool]] = []
        self.send_input_event = threading.Event()
        self.send_prompt_calls: list[dict[str, object]] = []

    def persist_manifest(self, *, refresh_registry: bool = True) -> None:
        self.persist_manifest_calls.append(refresh_registry)

    def send_prompt(
        self,
        prompt: str,
        *,
        session_selection: object | None = None,
        turn_artifact_dir_name: str | None = None,
        execution_model: object | None = None,
        refresh_registry: bool = True,
    ) -> list[object]:
        self.send_prompt_calls.append(
            {
                "prompt": prompt,
                "session_selection": session_selection,
                "turn_artifact_dir_name": turn_artifact_dir_name,
                "execution_model": execution_model,
                "refresh_registry": refresh_registry,
            }
        )
        result = self.backend_session.send_prompt(
            prompt,
            turn_artifact_dir_name=turn_artifact_dir_name,
            session_selection=session_selection,
            execution_model=execution_model,
        )
        self.persist_manifest(refresh_registry=refresh_registry)
        return result

    def interrupt(self) -> SessionControlResult:
        self.interrupt_calls += 1
        self.interrupted_event.set()
        return SessionControlResult(status="ok", action="interrupt", detail="interrupted")

    def send_input_ex(
        self, sequence: str, *, escape_special_keys: bool = False
    ) -> SessionControlResult:
        self.send_input_calls.append((sequence, escape_special_keys))
        self.send_input_event.set()
        return SessionControlResult(
            status="ok",
            action="control_input",
            detail="Delivered control input to the local interactive session.",
        )


class _FakeManagedBackingClient:
    def __init__(
        self,
        *,
        block_prompt: bool = False,
    ) -> None:
        self.block_prompt = block_prompt
        self.prompt_calls: list[str] = []
        self.request_models: list[object] = []
        self.started_event = threading.Event()
        self.release_event = threading.Event()

    def inspect(self) -> HoumaoManagedAgentDetailResponse:
        """Report synthetic posture through the scoped backing seam."""

        agent_ref = "claude-headless-1"
        identity = HoumaoManagedAgentIdentity(
            tracked_agent_id=agent_ref,
            transport="headless",
            tool="claude",
            session_name=None,
            terminal_id=None,
            runtime_session_id=agent_ref,
            tmux_session_name="HOUMAO-headless",
            tmux_window_name="agent",
            manifest_path="/tmp/manifest.json",
            session_root="/tmp/runtime",
            agent_name="HOUMAO-headless",
            agent_id=agent_ref,
        )
        summary_state = HoumaoManagedAgentStateResponse(
            tracked_agent_id=agent_ref,
            identity=identity,
            availability="available",
            turn=HoumaoManagedAgentTurnView(phase="ready", active_turn_id=None),
            last_turn=HoumaoManagedAgentLastTurnView(result="none", turn_id=None, turn_index=None),
            diagnostics=[],
            mailboxes=None,
            gateway=None,
        )
        return HoumaoManagedAgentDetailResponse(
            tracked_agent_id=agent_ref,
            identity=identity,
            summary_state=summary_state,
            detail=HoumaoManagedAgentHeadlessDetailView(
                runtime_resumable=True,
                tmux_session_live=True,
                can_accept_prompt_now=True,
                interruptible=False,
                turn=summary_state.turn,
                last_turn=summary_state.last_turn,
                mailboxes=None,
                gateway=None,
                diagnostics=[],
            ),
        )

    def dispatch(self, request_model: object) -> CaoSuccessResponse:
        """Record the exact backed prompt and optionally hold completion."""

        self.request_models.append(request_model)
        prompt = getattr(request_model, "prompt", None)
        if isinstance(prompt, str):
            self.prompt_calls.append(prompt)
            self.started_event.set()
            if self.block_prompt:
                self.release_event.wait(timeout=5.0)
        return CaoSuccessResponse(success=True)


def _tracked_terminal_id(identity: HoumaoTrackedSessionIdentity) -> str:
    if identity.terminal_aliases:
        return identity.terminal_aliases[0]
    return identity.tracked_session_id


def _sample_gateway_tracked_state(
    identity: HoumaoTrackedSessionIdentity,
) -> HoumaoTerminalStateResponse:
    terminal_id = _tracked_terminal_id(identity)
    return HoumaoTerminalStateResponse(
        terminal_id=terminal_id,
        tracked_session=identity,
        diagnostics=HoumaoTrackedDiagnostics(
            availability="available",
            transport_state="tmux_up",
            process_state="tui_up",
            parse_status="parsed",
            probe_error=None,
            parse_error=None,
        ),
        probe_snapshot=None,
        parsed_surface=None,
        surface=HoumaoTrackedSurface(
            accepting_input="yes",
            editing_input="no",
            ready_posture="yes",
            pending_input="no",
        ),
        turn=HoumaoTrackedTurn(phase="ready"),
        last_turn=HoumaoTrackedLastTurn(result="none", source="none", updated_at_utc=None),
        stability=HoumaoStabilityMetadata(
            signature="local-interactive-ready",
            stable=True,
            stable_for_seconds=3.0,
            stable_since_utc="2026-03-25T18:00:00+00:00",
        ),
        recent_transitions=[],
    )


def _hook_observation_channel(
    state: str = "active",
    *,
    conflict_reasons: list[str] | None = None,
) -> HoumaoObservationChannel:
    """Return one hook observation channel payload for admission tests."""

    active = state == "active"
    return HoumaoObservationChannel(
        channel="hook",
        provider="claude",
        state=state,  # type: ignore[arg-type]
        detail=None if active else f"channel {state}",
        generation=1,
        last_event_name="Stop" if active else None,
        last_event_at_utc="2026-10-20T00:00:00+00:00" if active else None,
        last_sequence=3 if active else None,
        counters=(
            HoumaoHookObservationCounters(
                events_seen=7,
                normalized_events=6,
                unknown_events=1,
                malformed_events=0,
                orphan_terminals=0,
                orphan_generations=0,
                duplicate_events=0,
            )
            if active
            else None
        ),
        conflict_reasons=list(conflict_reasons or []),
    )


def _sample_gateway_tracked_state_variant(
    identity: HoumaoTrackedSessionIdentity,
    *,
    accepting_input: str = "yes",
    editing_input: str = "no",
    ready_posture: str = "yes",
    pending_input: str = "no",
    turn_phase: str = "ready",
    stable: bool = True,
    parsed_busy: bool = False,
    observation_channels: list[HoumaoObservationChannel] | None = None,
    work: str = "unknown",
    settled: bool = False,
    last_turn_result: str = "none",
    last_turn_source: str = "none",
) -> HoumaoTerminalStateResponse:
    """Return one tracked-state variant for admission-policy matrix tests."""

    state = _sample_gateway_tracked_state(identity)
    parsed_surface = None
    if parsed_busy:
        parsed_surface = HoumaoParsedSurface(
            parser_family="codex_shadow",
            parser_preset_id="codex",
            parser_preset_version="1.0.0",
            availability="supported",
            business_state="working",
            input_mode="none",
            ui_context="normal_prompt",
            normalized_projection_text="working",
            dialog_text="working",
            dialog_head="working",
            dialog_tail="working",
        )
    return state.model_copy(
        update={
            "parsed_surface": parsed_surface,
            "surface": state.surface.model_copy(
                update={
                    "accepting_input": accepting_input,
                    "editing_input": editing_input,
                    "ready_posture": ready_posture,
                    "pending_input": pending_input,
                }
            ),
            "turn": state.turn.model_copy(update={"phase": turn_phase}),
            "stability": state.stability.model_copy(update={"stable": stable}),
            "observation_channels": observation_channels,
            "work": work,
            "settled": settled,
            "last_turn": state.last_turn.model_copy(
                update={"result": last_turn_result, "source": last_turn_source}
            ),
        }
    )


def _sample_gateway_tracked_history(
    identity: HoumaoTrackedSessionIdentity,
    *,
    limit: int,
) -> HoumaoTerminalHistoryResponse:
    terminal_id = _tracked_terminal_id(identity)
    return HoumaoTerminalHistoryResponse(
        terminal_id=terminal_id,
        tracked_session_id=identity.tracked_session_id,
        entries=[
            HoumaoRecentTransition(
                recorded_at_utc="2026-03-25T18:00:00+00:00",
                summary=f"limit={limit}",
                changed_fields=["turn_phase"],
                diagnostics_availability="available",
                surface_pending_input="no",
                turn_phase="ready",
                last_turn_result="none",
                last_turn_source="none",
                transport_state="tmux_up",
                process_state="tui_up",
                parse_status="parsed",
                operator_status="ready",
            )
        ],
    )


def _sample_gateway_tracked_snapshot_history(
    identity: HoumaoTrackedSessionIdentity,
    *,
    limit: int,
) -> HoumaoTerminalSnapshotHistoryResponse:
    terminal_id = _tracked_terminal_id(identity)
    state = _sample_gateway_tracked_state(identity)
    return HoumaoTerminalSnapshotHistoryResponse(
        terminal_id=terminal_id,
        tracked_session_id=identity.tracked_session_id,
        entries=[
            HoumaoTerminalSnapshotHistoryEntry(
                recorded_at_utc="2026-03-25T18:00:00+00:00",
                diagnostics=state.diagnostics,
                probe_snapshot=state.probe_snapshot,
                parsed_surface=state.parsed_surface,
                surface=state.surface,
                turn=state.turn,
                last_turn=state.last_turn,
                stability=state.stability.model_copy(update={"signature": f"limit-{limit}"}),
            )
        ],
    )


class _FakeGatewayTrackingRuntime:
    m_identities: list[HoumaoTrackedSessionIdentity] = []
    m_started_session_ids: list[str] = []
    m_stopped_session_ids: list[str] = []
    m_prompt_notes: list[str] = []

    def __init__(self, *, identity: HoumaoTrackedSessionIdentity, **_: object) -> None:
        self.m_identity = identity
        type(self).m_identities.append(identity)

    @classmethod
    def reset(cls) -> None:
        cls.m_identities = []
        cls.m_started_session_ids = []
        cls.m_stopped_session_ids = []
        cls.m_prompt_notes = []

    def start(self) -> None:
        type(self).m_started_session_ids.append(self.m_identity.tracked_session_id)

    def stop(self) -> None:
        type(self).m_stopped_session_ids.append(self.m_identity.tracked_session_id)

    def current_state(self) -> HoumaoTerminalStateResponse:
        return _sample_gateway_tracked_state(self.m_identity)

    def refresh_once(self) -> HoumaoTerminalStateResponse:
        return self.current_state()

    def history(self, *, limit: int) -> HoumaoTerminalHistoryResponse:
        return _sample_gateway_tracked_history(self.m_identity, limit=limit)

    def snapshot_history(self, *, limit: int) -> HoumaoTerminalSnapshotHistoryResponse:
        return _sample_gateway_tracked_snapshot_history(self.m_identity, limit=limit)

    def note_prompt_submission(self, *, message: str) -> HoumaoTerminalStateResponse:
        type(self).m_prompt_notes.append(message)
        return _sample_gateway_tracked_state(self.m_identity)


def _local_interactive_prompt_control_harness(
    *,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    current_state: Callable[[HoumaoTrackedSessionIdentity], HoumaoTerminalStateResponse],
) -> tuple[GatewayServiceRuntime, TestClient, _FakeGatewayHeadlessSession]:
    """Build one attached local-interactive gateway prompt-control harness."""

    gateway_root = _seed_local_interactive_gateway_root(tmp_path)
    fake_session = _FakeGatewayHeadlessSession(
        tmux_session_name="HOUMAO-local",
        session_id=None,
        backend="local_interactive",
    )
    fake_controller = _FakeGatewayHeadlessController(fake_session)
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.HeadlessInteractiveSession",
        _FakeGatewayHeadlessSession,
    )
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.resume_runtime_session",
        lambda **_kwargs: fake_controller,
    )
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.tmux_session_exists",
        lambda *, session_name: session_name == "HOUMAO-local",
    )
    _FakeGatewayTrackingRuntime.reset()
    monkeypatch.setattr(
        _FakeGatewayTrackingRuntime,
        "current_state",
        lambda self: current_state(self.m_identity),
    )
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.SingleSessionTrackingRuntime",
        _FakeGatewayTrackingRuntime,
    )
    runtime = GatewayServiceRuntime.from_gateway_root(
        gateway_root=gateway_root,
        host="127.0.0.1",
        port=43123,
    )
    return runtime, gateway_fixture_client(runtime), fake_session


def test_gateway_prompt_admission_policy_matrix_and_structural_checks(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Exercise readiness and pending-input admission as orthogonal policy inputs."""

    state_options: dict[str, object] = {}

    def _current_state(identity: HoumaoTrackedSessionIdentity) -> HoumaoTerminalStateResponse:
        return _sample_gateway_tracked_state_variant(identity, **state_options)

    runtime, client, fake_session = _local_interactive_prompt_control_harness(
        monkeypatch=monkeypatch,
        tmp_path=tmp_path,
        current_state=_current_state,
    )
    cases = (
        ("ready", "ready_only", {}, 200, None),
        (
            "busy",
            "ready_only",
            {"accepting_input": "no", "ready_posture": "no", "turn_phase": "active"},
            409,
            "not_ready",
        ),
        ("editing", "ready_only", {"editing_input": "yes"}, 409, "not_ready"),
        ("unstable", "ready_only", {"stable": False}, 409, "not_ready"),
        ("parsed-busy", "ready_only", {"parsed_busy": True}, 409, "not_ready"),
        ("pending", "ready_only", {"pending_input": "yes"}, 409, "pending_input"),
        (
            "pending-unknown",
            "ready_only",
            {"pending_input": "unknown"},
            409,
            "pending_input_unknown",
        ),
        (
            "busy-no-pending",
            "if_no_pending",
            {
                "accepting_input": "no",
                "editing_input": "yes",
                "ready_posture": "no",
                "turn_phase": "active",
                "stable": False,
                "parsed_busy": True,
            },
            200,
            None,
        ),
        (
            "busy-pending",
            "if_no_pending",
            {"turn_phase": "active", "pending_input": "yes"},
            409,
            "pending_input",
        ),
        (
            "busy-pending-unknown",
            "if_no_pending",
            {"turn_phase": "active", "pending_input": "unknown"},
            409,
            "pending_input_unknown",
        ),
        (
            "always-busy-pending",
            "always",
            {
                "accepting_input": "no",
                "editing_input": "yes",
                "ready_posture": "no",
                "pending_input": "yes",
                "turn_phase": "active",
                "stable": False,
                "parsed_busy": True,
            },
            200,
            None,
        ),
    )

    runtime.start()
    try:
        successful_prompts: list[str] = []
        for prompt, admission_policy, options, status_code, error_code in cases:
            state_options.clear()
            state_options.update(options)
            response = client.post(
                "/v1/control/prompt",
                json={
                    "schema_version": 2,
                    "prompt": prompt,
                    "admission_policy": admission_policy,
                },
            )
            assert response.status_code == status_code
            if error_code is None:
                assert response.json()["admission_policy"] == admission_policy
                successful_prompts.append(prompt)
            else:
                detail = response.json()["detail"]
                assert detail["admission_policy"] == admission_policy
                assert detail["error_code"] == error_code

        state_options.clear()
        for admission_policy in ("ready_only", "if_no_pending", "always"):
            response = client.post(
                "/v1/control/prompt",
                json={
                    "schema_version": 2,
                    "prompt": f"invalid-execution-{admission_policy}",
                    "admission_policy": admission_policy,
                    "execution": {"model": {"name": "gpt-5.4"}},
                },
            )
            assert response.status_code == 422
            assert response.json()["detail"]["error_code"] == "invalid_execution"
    finally:
        runtime.shutdown()

    assert [prompt for prompt, _selection in fake_session.prompt_calls] == successful_prompts
    events = [
        json.loads(line)
        for line in runtime.m_paths.events_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    decisions = [
        event
        for event in events
        if event.get("kind") in {"control_prompt_submitted", "control_prompt_refused"}
    ]
    assert decisions
    assert all("admission_policy" in event for event in decisions)
    assert all("tracked_pending_input" in event for event in decisions)
    assert all("tracked_ready_posture" in event for event in decisions)


def test_gateway_hook_posture_admission_matrix_and_decision_records(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Gate admission on active hook posture and record hook facts per decision."""

    state_options: dict[str, object] = {}

    def _current_state(identity: HoumaoTrackedSessionIdentity) -> HoumaoTerminalStateResponse:
        return _sample_gateway_tracked_state_variant(identity, **state_options)

    runtime, client, fake_session = _local_interactive_prompt_control_harness(
        monkeypatch=monkeypatch,
        tmp_path=tmp_path,
        current_state=_current_state,
    )
    channel = _hook_observation_channel
    busy = {
        "turn_phase": "active",
        "accepting_input": "no",
        "ready_posture": "no",
    }
    cases: list[tuple[str, dict[str, object], str, int, str | None]] = [
        (
            "ready_only",
            {"observation_channels": [channel("active")], "turn_phase": "active"},
            "ready-only-hook-active",
            409,
            "not_ready",
        ),
        (
            "ready_only",
            {
                "observation_channels": [
                    channel("active", conflict_reasons=["hook_blocked_tui_ready"])
                ],
                "turn_phase": "blocked",
            },
            "ready-only-hook-blocked",
            409,
            "not_ready",
        ),
        (
            "ready_only",
            {
                "observation_channels": [channel("active")],
                "turn_phase": "ready",
                "work": "pending",
                "settled": False,
                "last_turn_result": "success",
                "last_turn_source": "hook_observation",
            },
            "ready-only-work-pending",
            200,
            None,
        ),
    ]
    for degraded_state in (
        "unavailable",
        "stale",
        "disabled_by_policy",
        "untrusted_workspace",
        "error",
    ):
        cases.append(
            (
                "ready_only",
                {
                    "observation_channels": [channel(degraded_state)],
                    "turn_phase": "ready",
                },
                f"ready-only-{degraded_state}",
                200,
                None,
            )
        )
        cases.append(
            (
                "if_no_pending",
                {
                    "observation_channels": [channel(degraded_state)],
                    **busy,
                    "pending_input": "no",
                },
                f"if-no-pending-{degraded_state}",
                200,
                None,
            )
        )
    cases.extend(
        [
            (
                "if_no_pending",
                {
                    "observation_channels": [
                        channel("active", conflict_reasons=["hook_blocked_tui_ready"])
                    ],
                    **busy,
                    "turn_phase": "blocked",
                    "pending_input": "no",
                },
                "if-no-pending-hook-blocked",
                409,
                "not_ready",
            ),
            (
                "if_no_pending",
                {
                    "observation_channels": [channel("active")],
                    **busy,
                    "pending_input": "no",
                },
                "if-no-pending-hook-active",
                200,
                None,
            ),
            (
                "if_no_pending",
                {
                    "observation_channels": [channel("active")],
                    "turn_phase": "ready",
                    "work": "pending",
                    "pending_input": "no",
                },
                "if-no-pending-work-pending",
                200,
                None,
            ),
            (
                "always",
                {
                    "observation_channels": [channel("active")],
                    **busy,
                    "pending_input": "yes",
                },
                "always-hook-active",
                200,
                None,
            ),
            (
                "always",
                {
                    "observation_channels": [channel("active")],
                    **busy,
                    "turn_phase": "blocked",
                    "pending_input": "yes",
                },
                "always-hook-blocked",
                200,
                None,
            ),
        ]
    )

    runtime.start()
    try:
        successful_prompts: list[str] = []
        for admission_policy, options, prompt, status_code, error_code in cases:
            state_options.clear()
            state_options.update(options)
            response = client.post(
                "/v1/control/prompt",
                json={
                    "schema_version": 2,
                    "prompt": prompt,
                    "admission_policy": admission_policy,
                },
            )
            assert response.status_code == status_code, (prompt, response.json())
            if error_code is None:
                assert response.json()["admission_policy"] == admission_policy
                successful_prompts.append(prompt)
            else:
                detail = response.json()["detail"]
                assert detail["admission_policy"] == admission_policy
                assert detail["error_code"] == error_code
    finally:
        runtime.shutdown()

    assert [prompt for prompt, _selection in fake_session.prompt_calls] == successful_prompts

    events = [
        json.loads(line)
        for line in runtime.m_paths.events_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    decisions = [
        event
        for event in events
        if event.get("kind") in {"control_prompt_submitted", "control_prompt_refused"}
    ]
    assert len(decisions) == len(cases)
    for decision in decisions:
        assert "hook_channel_state" in decision
        assert "hook_turn_phase" in decision
        assert "hook_blocked" in decision
        assert "hook_terminal_result" in decision
        assert "hook_conflict_reasons" in decision

    by_prompt = {case[2]: decision for case, decision in zip(cases, decisions, strict=True)}
    active_only = by_prompt["ready-only-hook-active"]
    assert active_only["hook_channel_state"] == "active"
    assert active_only["hook_turn_phase"] == "active"
    assert active_only["hook_blocked"] is False
    assert active_only["hook_terminal_result"] == "none"
    assert "Hook observation:" in active_only["detail"]

    blocked_only = by_prompt["ready-only-hook-blocked"]
    assert blocked_only["hook_turn_phase"] == "blocked"
    assert blocked_only["hook_blocked"] is True
    assert blocked_only["hook_conflict_reasons"] == ["hook_blocked_tui_ready"]
    assert "turn_phase='blocked'" in blocked_only["detail"]

    work_pending = by_prompt["ready-only-work-pending"]
    assert work_pending["hook_channel_state"] == "active"
    assert work_pending["hook_turn_phase"] == "ready"
    assert work_pending["hook_blocked"] is False
    assert work_pending["hook_terminal_result"] == "success"
    assert work_pending["hook_terminal_source"] == "hook_observation"

    for degraded_state in (
        "unavailable",
        "stale",
        "disabled_by_policy",
        "untrusted_workspace",
        "error",
    ):
        degraded = by_prompt[f"ready-only-{degraded_state}"]
        assert degraded["hook_channel_state"] == degraded_state
        assert degraded["hook_turn_phase"] is None
        assert degraded["hook_blocked"] is None
        assert degraded["hook_terminal_result"] is None
        assert degraded["hook_conflict_reasons"] == []

    blocked_no_pending = by_prompt["if-no-pending-hook-blocked"]
    assert blocked_no_pending["error_code"] == "not_ready"
    assert blocked_no_pending["hook_turn_phase"] == "blocked"
    assert blocked_no_pending["hook_blocked"] is True
    assert "Hook observation:" in blocked_no_pending["detail"]

    active_no_pending = by_prompt["if-no-pending-hook-active"]
    assert active_no_pending["hook_turn_phase"] == "active"
    assert active_no_pending["hook_blocked"] is False

    work_pending_no_pending = by_prompt["if-no-pending-work-pending"]
    assert "error_code" not in work_pending_no_pending
    assert work_pending_no_pending["hook_channel_state"] == "active"

    always_active = by_prompt["always-hook-active"]
    assert "error_code" not in always_active
    assert always_active["hook_channel_state"] == "active"
    always_blocked = by_prompt["always-hook-blocked"]
    assert "error_code" not in always_blocked
    assert always_blocked["hook_blocked"] is True


def test_gateway_degraded_hook_channel_preserves_tui_only_refusal(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Keep refusal details byte-equivalent when the hook channel is degraded."""

    state_options: dict[str, object] = {
        "turn_phase": "active",
        "accepting_input": "no",
        "ready_posture": "no",
    }

    def _current_state(identity: HoumaoTrackedSessionIdentity) -> HoumaoTerminalStateResponse:
        return _sample_gateway_tracked_state_variant(identity, **state_options)

    runtime, client, _fake_session = _local_interactive_prompt_control_harness(
        monkeypatch=monkeypatch,
        tmp_path=tmp_path,
        current_state=_current_state,
    )
    runtime.start()
    try:
        without_channel = client.post(
            "/v1/control/prompt",
            json={
                "schema_version": 2,
                "prompt": "tui-only-refusal",
                "admission_policy": "ready_only",
            },
        )
        state_options["observation_channels"] = [_hook_observation_channel("stale")]
        with_degraded_channel = client.post(
            "/v1/control/prompt",
            json={
                "schema_version": 2,
                "prompt": "degraded-refusal",
                "admission_policy": "ready_only",
            },
        )
    finally:
        runtime.shutdown()

    assert without_channel.status_code == 409
    assert with_degraded_channel.status_code == 409
    assert with_degraded_channel.json()["detail"] == without_channel.json()["detail"]


def test_gateway_status_exposes_observation_channels(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Carry the tracked hook channel projection on gateway status."""

    runtime, client, _fake_session = _local_interactive_prompt_control_harness(
        monkeypatch=monkeypatch,
        tmp_path=tmp_path,
        current_state=lambda identity: _sample_gateway_tracked_state_variant(
            identity,
            observation_channels=[
                _hook_observation_channel("active", conflict_reasons=["hook_active_tui_ready"])
            ],
        ),
    )
    runtime.start()
    try:
        response = client.get("/v1/status")
    finally:
        runtime.shutdown()

    assert response.status_code == 200
    body = response.json()
    assert body["observation_channels"][0]["channel"] == "hook"
    assert body["observation_channels"][0]["provider"] == "claude"
    assert body["observation_channels"][0]["state"] == "active"
    assert body["observation_channels"][0]["generation"] == 1
    assert body["observation_channels"][0]["counters"]["events_seen"] == 7
    assert body["observation_channels"][0]["conflict_reasons"] == ["hook_active_tui_ready"]


def test_gateway_if_no_pending_is_observational_across_provider_repaint(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Allow pre-repaint submissions, then react to the next replayed queue state."""

    pending_input = "no"

    def _current_state(identity: HoumaoTrackedSessionIdentity) -> HoumaoTerminalStateResponse:
        return _sample_gateway_tracked_state_variant(
            identity,
            accepting_input="no",
            editing_input="no",
            ready_posture="no",
            pending_input=pending_input,
            turn_phase="active",
        )

    runtime, client, fake_session = _local_interactive_prompt_control_harness(
        monkeypatch=monkeypatch,
        tmp_path=tmp_path,
        current_state=_current_state,
    )
    runtime.start()
    try:
        for prompt in ("first-before-repaint", "second-before-repaint"):
            response = client.post(
                "/v1/control/prompt",
                json={
                    "schema_version": 2,
                    "prompt": prompt,
                    "admission_policy": "if_no_pending",
                },
            )
            assert response.status_code == 200

        pending_input = "yes"
        blocked = client.post(
            "/v1/control/prompt",
            json={
                "schema_version": 2,
                "prompt": "blocked-after-repaint",
                "admission_policy": "if_no_pending",
            },
        )
        assert blocked.status_code == 409
        assert blocked.json()["detail"]["error_code"] == "pending_input"

        unconditional = client.post(
            "/v1/control/prompt",
            json={
                "schema_version": 2,
                "prompt": "always-after-repaint",
                "admission_policy": "always",
            },
        )
        assert unconditional.status_code == 200
    finally:
        runtime.shutdown()

    assert [prompt for prompt, _selection in fake_session.prompt_calls] == [
        "first-before-repaint",
        "second-before-repaint",
        "always-after-repaint",
    ]


def test_gateway_rejects_nondefault_policy_for_tui_new_session(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Keep nondefault observational policies out of the TUI reset workflow."""

    runtime, client, fake_session = _local_interactive_prompt_control_harness(
        monkeypatch=monkeypatch,
        tmp_path=tmp_path,
        current_state=_sample_gateway_tracked_state,
    )
    runtime.start()
    try:
        for admission_policy in ("if_no_pending", "always"):
            response = client.post(
                "/v1/control/prompt",
                json={
                    "schema_version": 2,
                    "prompt": admission_policy,
                    "admission_policy": admission_policy,
                    "chat_session": {"mode": "new"},
                },
            )
            assert response.status_code == 422
            detail = response.json()["detail"]
            assert detail["admission_policy"] == admission_policy
            assert detail["error_code"] == "invalid_admission_policy"
    finally:
        runtime.shutdown()

    assert fake_session.prompt_calls == []


def test_gateway_rejects_nondefault_policy_for_native_headless(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Keep provider-native pending semantics scoped to tracked TUI targets."""

    gateway_root = _seed_headless_gateway_root(tmp_path)
    fake_session = _FakeGatewayHeadlessSession()
    fake_controller = _FakeGatewayHeadlessController(fake_session)
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.HeadlessInteractiveSession",
        _FakeGatewayHeadlessSession,
    )
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.resume_runtime_session",
        lambda **_kwargs: fake_controller,
    )
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.tmux_session_exists",
        lambda **_kwargs: True,
    )
    runtime = GatewayServiceRuntime.from_gateway_root(
        gateway_root=gateway_root,
        host="127.0.0.1",
        port=43123,
    )
    client = gateway_fixture_client(runtime)

    runtime.start()
    try:
        for admission_policy in ("if_no_pending", "always"):
            response = client.post(
                "/v1/control/prompt",
                json={
                    "schema_version": 2,
                    "prompt": admission_policy,
                    "admission_policy": admission_policy,
                },
            )
            assert response.status_code == 422
            detail = response.json()["detail"]
            assert detail["admission_policy"] == admission_policy
            assert detail["error_code"] == "invalid_admission_policy"
    finally:
        runtime.shutdown()

    assert fake_session.prompt_calls == []


def _seed_cao_gateway_root_with_stalwart_mailbox(
    tmp_path: Path,
    *,
    terminal_id: str = "term-123",
) -> Path:
    manifest_path = default_manifest_path(tmp_path, "cao_rest", "cao-rest-1")
    plan = _sample_cao_plan_with_stalwart_mailbox(tmp_path)
    payload = build_session_manifest_payload(
        SessionManifestRequest(
            launch_plan=plan,
            role_name="role",
            brain_manifest_path=tmp_path / "brain.yaml",
            agent_name="HOUMAO-gpu",
            agent_id=derive_agent_id_from_name("HOUMAO-gpu"),
            tmux_session_name="HOUMAO-gpu",
            backend_state={
                "api_base_url": "http://localhost:9889",
                "session_name": "HOUMAO-gpu",
                "terminal_id": terminal_id,
                "profile_name": "runtime-profile",
                "profile_path": str(tmp_path / "runtime-profile.md"),
                "parsing_mode": "shadow_only",
                "turn_index": 1,
            },
        )
    )
    write_session_manifest(manifest_path, payload)

    mailbox = plan.mailboxes.online.binding
    assert isinstance(mailbox, StalwartMailboxResolvedConfig)
    credential_path = runtime_stalwart_credential_path(tmp_path, mailbox.credential_ref)
    credential_path.parent.mkdir(parents=True, exist_ok=True)
    credential_path.write_text(
        json.dumps(
            {
                "credential_ref": mailbox.credential_ref,
                "login_identity": mailbox.login_identity,
                "password": "stalwart-password",
            },
            indent=2,
            sort_keys=True,
        )
        + "\n",
        encoding="utf-8",
    )
    credential_path.chmod(0o600)
    materialize_stalwart_session_credential(
        runtime_root=tmp_path,
        session_root=manifest_path.parent,
        credential_ref=mailbox.credential_ref,
    )

    paths = ensure_gateway_capability(
        GatewayCapabilityPublication(
            manifest_path=manifest_path,
            backend="cao_rest",
            tool="codex",
            session_id="cao-rest-1",
            tmux_session_name="HOUMAO-gpu",
            working_directory=tmp_path,
            backend_state={
                "api_base_url": "http://localhost:9889",
                "terminal_id": terminal_id,
                "profile_name": "runtime-profile",
                "profile_path": str(tmp_path / "runtime-profile.md"),
                "parsing_mode": "shadow_only",
            },
            agent_def_dir=tmp_path / "agents",
        )
    )
    return paths.gateway_root


def _install_fake_live_mailbox_projection(
    monkeypatch: pytest.MonkeyPatch,
    *,
    manifest_path: Path,
) -> None:
    """Resolve live mailbox env from the current manifest for notifier tests."""

    def _read_tmux_env(*, session_name: str, variable_name: str) -> str | None:
        del session_name
        handle = load_session_manifest(manifest_path)
        payload = parse_session_manifest_payload(handle.payload, source=str(handle.path))
        mailbox = resolved_mailbox_config_from_payload(
            payload.launch_plan.mailboxes.offline.binding,
            manifest_path=handle.path,
        )
        if mailbox is None:
            return None
        return mailbox_env_bindings(mailbox).get(variable_name)

    monkeypatch.setattr(
        "houmao.agents.realm_controller.backends.tmux_runtime.read_tmux_session_environment_value",
        _read_tmux_env,
    )


def _deliver_unread_mailbox_message(
    tmp_path: Path,
    *,
    message_id: str = "msg-20260316T090000Z-a1b2c3d4e5f64798aabbccddeeff0011",
    created_at_utc: str = "2026-03-16T09:00:00Z",
    subject: str = "Gateway unread reminder",
    recipient_principal_id: str = derive_agent_id_from_name("HOUMAO-gpu"),
    recipient_address: str = "HOUMAO-gpu@agents.localhost",
    body_markdown: str = "Body\n",
) -> str:
    mailbox_root = tmp_path / "mailbox"
    sender = MailboxPrincipal(
        principal_id="HOUMAO-sender",
        address="HOUMAO-sender@agents.localhost",
    )
    recipient = MailboxPrincipal(
        principal_id=recipient_principal_id,
        address=recipient_address,
    )
    bootstrap_filesystem_mailbox(mailbox_root, principal=sender)
    bootstrap_filesystem_mailbox(mailbox_root, principal=recipient)

    staged_message = mailbox_root / "staging" / "gateway-unread.md"
    request = DeliveryRequest.from_payload(
        {
            "staged_message_path": str(staged_message),
            "message_id": message_id,
            "thread_id": message_id,
            "in_reply_to": None,
            "references": [],
            "created_at_utc": created_at_utc,
            "sender": {
                "principal_id": sender.principal_id,
                "address": sender.address,
            },
            "to": [
                {
                    "principal_id": recipient.principal_id,
                    "address": recipient.address,
                }
            ],
            "cc": [],
            "reply_to": [],
            "subject": subject,
            "attachments": [],
            "headers": {},
        }
    )
    _write_canonical_staged_message(staged_message, request, body_markdown=body_markdown)
    deliver_message(mailbox_root, request)
    return request.message_id


def test_gateway_request_model_rejects_invalid_submit_prompt_payload() -> None:
    with pytest.raises(ValidationError, match="prompt"):
        GatewayRequestCreateV1(
            kind="submit_prompt",
            payload=GatewayRequestPayloadSubmitPromptV1(prompt=""),
        )


def test_gateway_reminder_models_validate_schedule_repeat_and_batch_shape() -> None:
    with pytest.raises(ValidationError, match="exactly one of prompt or send_keys"):
        GatewayReminderDefinitionV1(
            mode="one_off",
            title="wake up",
            ranking=0,
            start_after_seconds=10,
        )

    with pytest.raises(ValidationError, match="exactly one of prompt or send_keys"):
        GatewayReminderDefinitionV1(
            mode="one_off",
            title="wake up",
            prompt="wake up",
            send_keys=GatewayReminderSendKeysV1(sequence="<\\[Escape\\]>"),
            ranking=0,
            start_after_seconds=10,
        )

    with pytest.raises(
        ValidationError, match="exactly one of start_after_seconds or deliver_at_utc"
    ):
        GatewayReminderDefinitionV1(
            mode="one_off",
            title="wake up",
            prompt="wake up",
            ranking=0,
            start_after_seconds=10,
            deliver_at_utc="2026-03-31T00:00:00+00:00",
        )

    with pytest.raises(ValidationError, match="repeat reminders require interval_seconds"):
        GatewayReminderDefinitionV1(
            mode="repeat",
            title="wake up",
            prompt="wake up",
            ranking=0,
            start_after_seconds=10,
        )

    with pytest.raises(
        ValidationError, match="one_off reminders must not include interval_seconds"
    ):
        GatewayReminderDefinitionV1(
            mode="one_off",
            title="wake up",
            prompt="wake up",
            ranking=0,
            start_after_seconds=10,
            interval_seconds=30,
        )

    with pytest.raises(ValidationError, match="reminders must not be empty"):
        GatewayReminderCreateBatchV1(reminders=[])

    send_keys_reminder = GatewayReminderDefinitionV1(
        mode="one_off",
        title="dismiss dialog",
        send_keys=GatewayReminderSendKeysV1(sequence="<[Escape]>"),
        ranking=0,
        start_after_seconds=10,
    )
    assert send_keys_reminder.prompt is None
    assert send_keys_reminder.send_keys is not None
    assert send_keys_reminder.send_keys.ensure_enter is True


def test_gateway_reminder_routes_batch_create_list_put_and_delete(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    gateway_root = _seed_cao_gateway_root(tmp_path)
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.CaoRestClient",
        lambda *args, **kwargs: _FakeCaoRestClient(base_url="http://localhost:9889"),
    )
    runtime = GatewayServiceRuntime.from_gateway_root(
        gateway_root=gateway_root,
        host="127.0.0.1",
        port=43123,
    )
    client = gateway_fixture_client(runtime)

    create_response = client.post(
        "/v1/reminders",
        json=GatewayReminderCreateBatchV1(
            reminders=[
                GatewayReminderDefinitionV1(
                    mode="one_off",
                    title="effective reminder",
                    prompt="effective reminder prompt",
                    ranking=-10,
                    start_after_seconds=60,
                ),
                GatewayReminderDefinitionV1(
                    mode="one_off",
                    title="blocked reminder",
                    prompt="blocked reminder prompt",
                    ranking=5,
                    start_after_seconds=30,
                ),
            ]
        ).model_dump(mode="json"),
    )

    assert create_response.status_code == 200
    create_payload = create_response.json()
    assert create_payload["effective_reminder_id"] is not None
    assert len(create_payload["reminders"]) == 2
    first_reminder = create_payload["reminders"][0]
    second_reminder = create_payload["reminders"][1]
    first_id = str(first_reminder["reminder_id"])
    second_id = str(second_reminder["reminder_id"])
    assert first_reminder["selection_state"] == "effective"
    assert first_reminder["delivery_state"] == "scheduled"
    assert first_reminder["delivery_kind"] == "prompt"
    assert first_reminder["send_keys"] is None
    assert second_reminder["selection_state"] == "blocked"
    assert second_reminder["blocked_by_reminder_id"] == first_id

    list_response = client.get("/v1/reminders")
    assert list_response.status_code == 200
    list_payload = list_response.json()
    assert list_payload["effective_reminder_id"] == first_id
    assert [reminder["reminder_id"] for reminder in list_payload["reminders"]] == [
        first_id,
        second_id,
    ]

    get_response = client.get(f"/v1/reminders/{first_id}")
    assert get_response.status_code == 200
    assert get_response.json()["prompt"] == "effective reminder prompt"
    assert get_response.json()["delivery_kind"] == "prompt"
    assert get_response.json()["send_keys"] is None

    put_response = client.put(
        f"/v1/reminders/{first_id}",
        json=GatewayReminderPutV1(
            mode="one_off",
            title="effective reminder delayed",
            prompt="effective reminder updated",
            ranking=10,
            start_after_seconds=120,
            paused=False,
        ).model_dump(mode="json"),
    )
    assert put_response.status_code == 200
    assert put_response.json()["selection_state"] == "blocked"
    assert put_response.json()["blocked_by_reminder_id"] == second_id

    list_after_put = client.get("/v1/reminders")
    assert list_after_put.status_code == 200
    assert list_after_put.json()["effective_reminder_id"] == second_id

    delete_response = client.delete(f"/v1/reminders/{second_id}")
    assert delete_response.status_code == 200
    assert delete_response.json()["action"] == "delete_reminder"
    assert delete_response.json()["reminder_id"] == second_id

    remaining_payload = client.get("/v1/reminders").json()
    assert remaining_payload["effective_reminder_id"] == first_id
    assert [reminder["reminder_id"] for reminder in remaining_payload["reminders"]] == [first_id]

    assert client.get(f"/v1/reminders/{second_id}").status_code == 404
    assert client.delete(f"/v1/reminders/{second_id}").status_code == 404
    assert (
        client.post("/v1/reminders", json={"schema_version": 1, "reminders": []}).status_code == 422
    )
    assert runtime.status().queue_depth == 0


def test_gateway_rest_backed_reminder_routes_reject_send_keys_delivery(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    gateway_root = _seed_cao_gateway_root(tmp_path)
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.CaoRestClient",
        lambda *args, **kwargs: _FakeCaoRestClient(base_url="http://localhost:9889"),
    )
    runtime = GatewayServiceRuntime.from_gateway_root(
        gateway_root=gateway_root,
        host="127.0.0.1",
        port=43123,
    )
    client = gateway_fixture_client(runtime)

    create_response = client.post(
        "/v1/reminders",
        json=GatewayReminderCreateBatchV1(
            reminders=[
                GatewayReminderDefinitionV1(
                    mode="one_off",
                    title="dismiss dialog",
                    send_keys=GatewayReminderSendKeysV1(sequence="<[Escape]>"),
                    ranking=0,
                    start_after_seconds=5,
                )
            ]
        ).model_dump(mode="json"),
    )

    assert create_response.status_code == 422
    assert "unsupported" in create_response.json()["detail"].lower()
    assert runtime.list_reminders().reminders == []


def test_gateway_reminder_ranking_tie_breaks_by_creation_order(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    gateway_root = _seed_cao_gateway_root(tmp_path)
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.CaoRestClient",
        lambda *args, **kwargs: _FakeCaoRestClient(base_url="http://localhost:9889"),
    )
    runtime = GatewayServiceRuntime.from_gateway_root(
        gateway_root=gateway_root,
        host="127.0.0.1",
        port=43123,
    )

    first_result = runtime.create_reminders(
        GatewayReminderCreateBatchV1(
            reminders=[
                GatewayReminderDefinitionV1(
                    mode="one_off",
                    title="first created",
                    prompt="first created prompt",
                    ranking=0,
                    start_after_seconds=60,
                )
            ]
        )
    )
    time.sleep(0.01)
    second_result = runtime.create_reminders(
        GatewayReminderCreateBatchV1(
            reminders=[
                GatewayReminderDefinitionV1(
                    mode="one_off",
                    title="second created",
                    prompt="second created prompt",
                    ranking=0,
                    start_after_seconds=60,
                )
            ]
        )
    )

    first_id = first_result.reminders[0].reminder_id
    second_id = second_result.reminders[0].reminder_id
    reminder_list = runtime.list_reminders()
    assert reminder_list.effective_reminder_id == first_id
    assert [reminder.reminder_id for reminder in reminder_list.reminders] == [first_id, second_id]
    assert runtime.get_reminder(reminder_id=second_id).blocked_by_reminder_id == first_id


def test_gateway_repeat_reminder_reschedules_without_catchup_burst(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    clock_now = datetime(2026, 1, 1, tzinfo=UTC)

    class _ReminderClock(datetime):
        @classmethod
        def now(cls, tz: tzinfo | None = None) -> datetime:
            """Advance reminder time only when the test wakes the scheduler."""

            return clock_now if tz is None else clock_now.astimezone(tz)

    monkeypatch.setattr(gateway_service_module, "datetime", _ReminderClock)

    class _BlockingRepeatFakeCaoRestClient(_FakeCaoRestClient):
        def __init__(self, base_url: str, timeout_seconds: float = 15.0) -> None:
            super().__init__(base_url=base_url, timeout_seconds=timeout_seconds)
            self.first_repeat_started = threading.Event()
            self.release_first_repeat = threading.Event()
            self.repeat_prompt_count = 0

        def send_terminal_input(self, terminal_id: str, message: str) -> CaoSuccessResponse:
            self.submitted_prompts.append((terminal_id, message))
            if message == "repeat reminder":
                self.repeat_prompt_count += 1
                if self.repeat_prompt_count == 1:
                    self.first_repeat_started.set()
                    assert self.release_first_repeat.wait(timeout=5.0)
            return CaoSuccessResponse(success=True)

    gateway_root = _seed_cao_gateway_root(tmp_path)
    fake_client = _BlockingRepeatFakeCaoRestClient(base_url="http://localhost:9889")
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.CaoRestClient",
        lambda *args, **kwargs: fake_client,
    )
    runtime = GatewayServiceRuntime.from_gateway_root(
        gateway_root=gateway_root,
        host="127.0.0.1",
        port=43123,
    )
    first_repeat_finished = threading.Event()
    second_repeat_finished = threading.Event()
    finish_reminder_execution = runtime._finish_reminder_execution

    def finish_and_signal(*, reminder_id: str, error_detail: str | None) -> None:
        """Observe completed scheduling before making the next clock advance."""

        finish_reminder_execution(reminder_id=reminder_id, error_detail=error_detail)
        if fake_client.repeat_prompt_count == 1:
            first_repeat_finished.set()
        elif fake_client.repeat_prompt_count == 2:
            second_repeat_finished.set()

    monkeypatch.setattr(runtime, "_finish_reminder_execution", finish_and_signal)

    runtime.start()
    try:
        reminder = runtime.create_reminders(
            GatewayReminderCreateBatchV1(
                reminders=[
                    GatewayReminderDefinitionV1(
                        mode="repeat",
                        title="repeat reminder",
                        prompt="repeat reminder",
                        ranking=0,
                        start_after_seconds=1,
                        interval_seconds=1,
                    )
                ]
            )
        )
        reminder_id = reminder.reminders[0].reminder_id
        first_due_at = clock_now + timedelta(seconds=1)
        with runtime.m_reminder_condition:
            clock_now = first_due_at
            runtime.m_reminder_condition.notify_all()

        assert fake_client.first_repeat_started.wait(timeout=5.0)
        # Finish after three anchored repeat boundaries have already passed.
        clock_now = first_due_at + timedelta(seconds=3.25)
        fake_client.release_first_repeat.set()
        assert first_repeat_finished.wait(timeout=5.0)

        next_due_at = first_due_at + timedelta(seconds=4)
        live_reminder = runtime.get_reminder(reminder_id=reminder_id)
        assert datetime.fromisoformat(live_reminder.next_due_at_utc) == next_due_at
        assert fake_client.repeat_prompt_count == 1
        with runtime.m_reminder_condition:
            assert runtime._effective_due_reminder_locked() is None
            clock_now = next_due_at
            runtime.m_reminder_condition.notify_all()

        assert second_repeat_finished.wait(timeout=5.0)
        assert fake_client.repeat_prompt_count == 2

        live_reminder = runtime.get_reminder(reminder_id=reminder_id)
        assert live_reminder.mode == "repeat"
        assert live_reminder.delivery_state == "scheduled"
        assert datetime.fromisoformat(live_reminder.next_due_at_utc) == next_due_at + timedelta(
            seconds=1
        )
        assert live_reminder.selection_state == "effective"
    finally:
        fake_client.release_first_repeat.set()
        runtime.delete_reminder(reminder_id=reminder_id)
        runtime.shutdown()


def test_gateway_paused_effective_reminder_blocks_lower_ranked_dispatch(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    gateway_root = _seed_cao_gateway_root(tmp_path)
    fake_client = _FakeCaoRestClient(base_url="http://localhost:9889")
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.CaoRestClient",
        lambda *args, **kwargs: fake_client,
    )
    runtime = GatewayServiceRuntime.from_gateway_root(
        gateway_root=gateway_root,
        host="127.0.0.1",
        port=43123,
    )

    runtime.start()
    try:
        create_result = runtime.create_reminders(
            GatewayReminderCreateBatchV1(
                reminders=[
                    GatewayReminderDefinitionV1(
                        mode="one_off",
                        title="paused effective",
                        prompt="paused effective prompt",
                        ranking=-10,
                        paused=True,
                        start_after_seconds=0.01,
                    ),
                    GatewayReminderDefinitionV1(
                        mode="one_off",
                        title="ready reminder",
                        prompt="ready reminder prompt",
                        ranking=0,
                        paused=False,
                        start_after_seconds=0.01,
                    ),
                ]
            )
        )
        paused_id = create_result.reminders[0].reminder_id
        blocked_id = create_result.reminders[1].reminder_id

        time.sleep(0.2)
        assert fake_client.submitted_prompts == []

        paused_reminder = runtime.get_reminder(reminder_id=paused_id)
        blocked_reminder = runtime.get_reminder(reminder_id=blocked_id)
        assert paused_reminder.selection_state == "effective"
        assert paused_reminder.delivery_state == "overdue"
        assert paused_reminder.paused is True
        assert blocked_reminder.selection_state == "blocked"
        assert blocked_reminder.blocked_by_reminder_id == paused_id

        updated_reminder = runtime.put_reminder(
            reminder_id=paused_id,
            request_payload=GatewayReminderPutV1(
                mode="one_off",
                title="paused effective delayed",
                prompt="paused effective prompt",
                ranking=10,
                paused=True,
                start_after_seconds=60,
            ),
        )
        assert updated_reminder.selection_state == "blocked"
        assert updated_reminder.blocked_by_reminder_id == blocked_id

        _wait_until(
            lambda: fake_client.submitted_prompts == [("term-123", "ready reminder prompt")],
            timeout_seconds=5.0,
        )
        assert all(
            message != "paused effective prompt" for _, message in fake_client.submitted_prompts
        )
    finally:
        runtime.shutdown()


def test_gateway_local_tmux_send_keys_reminders_execute_with_ensure_enter_rules(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    gateway_root = _seed_local_interactive_gateway_root(tmp_path)
    fake_session = _FakeGatewayHeadlessSession(
        tmux_session_name="HOUMAO-local",
        session_id=None,
        backend="local_interactive",
    )
    fake_controller = _FakeGatewayHeadlessController(fake_session)
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.HeadlessInteractiveSession",
        _FakeGatewayHeadlessSession,
    )
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.resume_runtime_session",
        lambda **_kwargs: fake_controller,
    )
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.tmux_session_exists",
        lambda *, session_name: session_name == "HOUMAO-local",
    )
    _FakeGatewayTrackingRuntime.reset()
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.SingleSessionTrackingRuntime",
        _FakeGatewayTrackingRuntime,
    )

    runtime = GatewayServiceRuntime.from_gateway_root(
        gateway_root=gateway_root,
        host="127.0.0.1",
        port=43123,
    )

    runtime.start()
    try:
        create_result = runtime.create_reminders(
            GatewayReminderCreateBatchV1(
                reminders=[
                    GatewayReminderDefinitionV1(
                        mode="one_off",
                        title="submit slash command",
                        send_keys=GatewayReminderSendKeysV1(sequence="/model"),
                        ranking=-30,
                        start_after_seconds=0.01,
                    ),
                    GatewayReminderDefinitionV1(
                        mode="one_off",
                        title="keep one trailing enter",
                        send_keys=GatewayReminderSendKeysV1(sequence="/model<[Enter]>"),
                        ranking=-20,
                        start_after_seconds=0.01,
                    ),
                    GatewayReminderDefinitionV1(
                        mode="one_off",
                        title="dismiss dialog",
                        send_keys=GatewayReminderSendKeysV1(
                            sequence="<[Escape]>",
                            ensure_enter=False,
                        ),
                        ranking=-10,
                        start_after_seconds=0.01,
                    ),
                ]
            )
        )

        assert [reminder.delivery_kind for reminder in create_result.reminders] == [
            "send_keys",
            "send_keys",
            "send_keys",
        ]
        assert create_result.reminders[0].send_keys is not None
        assert create_result.reminders[0].send_keys.ensure_enter is True
        assert create_result.reminders[2].send_keys is not None
        assert create_result.reminders[2].send_keys.ensure_enter is False

        _wait_until(lambda: len(fake_controller.send_input_calls) >= 3)
        assert fake_controller.send_input_calls == [
            ("/model<[Enter]>", False),
            ("/model<[Enter]>", False),
            ("<[Escape]>", False),
        ]
        assert fake_session.prompt_calls == []
        assert _FakeGatewayTrackingRuntime.m_prompt_notes == []
    finally:
        runtime.shutdown()


def test_gateway_service_accepts_requests_and_separates_health(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    gateway_root = _seed_cao_gateway_root(tmp_path)
    fake_client = _FakeCaoRestClient(base_url="http://localhost:9889")
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.CaoRestClient",
        lambda *args, **kwargs: fake_client,
    )
    monkeypatch.setattr(
        GatewayServiceRuntime,
        "_tui_prompt_not_ready_reasons_locked",
        lambda self: [],
    )
    monkeypatch.setattr(
        GatewayServiceRuntime,
        "_tui_prompt_not_ready_reasons_locked",
        lambda self: [],
    )
    monkeypatch.setattr(
        GatewayServiceRuntime,
        "_tui_prompt_not_ready_reasons_locked",
        lambda self: [],
    )

    runtime = GatewayServiceRuntime.from_gateway_root(
        gateway_root=gateway_root,
        host="127.0.0.1",
        port=43123,
    )

    runtime.start()
    try:
        health = runtime.health()
        assert health.protocol_version == "v1"

        status = runtime.status()
        assert status.gateway_health == "healthy"
        assert status.managed_agent_connectivity == "connected"

        accepted = runtime.create_request(
            GatewayRequestCreateV1(
                kind="submit_prompt",
                payload=GatewayRequestPayloadSubmitPromptV1(prompt="hello"),
            )
        )
        assert accepted.request_kind == "submit_prompt"

        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline and not fake_client.submitted_prompts:
            time.sleep(0.05)

        assert fake_client.submitted_prompts == [("term-123", "hello")]
    finally:
        runtime.shutdown()


def test_gateway_service_starts_from_manifest_when_internal_attach_contract_is_missing(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    gateway_root = _seed_cao_gateway_root(tmp_path)
    manifest_path = default_manifest_path(tmp_path, "cao_rest", "cao-rest-1")
    paths = gateway_paths_from_manifest_path(manifest_path)
    assert paths is not None
    paths.attach_path.unlink()
    fake_client = _FakeCaoRestClient(base_url="http://localhost:9889")
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.CaoRestClient",
        lambda *args, **kwargs: fake_client,
    )
    monkeypatch.setattr(
        GatewayServiceRuntime,
        "_tui_prompt_not_ready_reasons_locked",
        lambda self: [],
    )
    monkeypatch.setattr(
        GatewayServiceRuntime,
        "_tui_prompt_not_ready_reasons_locked",
        lambda self: [],
    )
    monkeypatch.setattr(
        GatewayServiceRuntime,
        "_tui_prompt_not_ready_reasons_locked",
        lambda self: [],
    )

    runtime = GatewayServiceRuntime.from_gateway_root(
        gateway_root=gateway_root,
        host="127.0.0.1",
        port=43123,
    )

    runtime.start()
    try:
        status = runtime.status()
    finally:
        runtime.shutdown()

    assert status.managed_agent_connectivity == "connected"
    assert paths.attach_path.is_file()


def test_gateway_service_rest_backed_recovery_relaunches_from_manifest_authority(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    gateway_root = _seed_cao_gateway_root(tmp_path, terminal_id="term-stale")
    manifest_path = default_manifest_path(tmp_path, "cao_rest", "cao-rest-1")
    relaunch_calls: list[str] = []

    class _RecoveringFakeCaoRestClient(_FakeCaoRestClient):
        def __init__(self, base_url: str, timeout_seconds: float = 15.0) -> None:
            super().__init__(base_url, timeout_seconds=timeout_seconds)
            self.m_live_terminal_id = "term-fresh"

        def get_terminal(self, terminal_id: str) -> CaoTerminal:
            if terminal_id != self.m_live_terminal_id:
                raise CaoApiError(
                    method="GET",
                    url=f"{self.base_url}/terminals/{terminal_id}",
                    detail="terminal missing",
                    status_code=404,
                )
            return super().get_terminal(terminal_id)

    def _relaunch() -> SimpleNamespace:
        relaunch_calls.append("relaunch")
        payload = json.loads(manifest_path.read_text(encoding="utf-8"))
        payload["backend_state"]["terminal_id"] = "term-fresh"
        payload["cao"]["terminal_id"] = "term-fresh"
        payload["interactive"]["terminal_id"] = "term-fresh"
        payload["gateway_authority"]["attach"]["terminal_id"] = "term-fresh"
        payload["gateway_authority"]["control"]["terminal_id"] = "term-fresh"
        manifest_path.write_text(
            json.dumps(payload, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        return SimpleNamespace(status="ok", detail="Runtime relaunched.")

    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.CaoRestClient",
        lambda *args, **kwargs: _RecoveringFakeCaoRestClient(*args, **kwargs),
    )
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.resume_runtime_session",
        lambda **_kwargs: SimpleNamespace(restart=_relaunch),
    )
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.tmux_session_exists",
        lambda *, session_name: session_name == "HOUMAO-gpu",
    )

    runtime = GatewayServiceRuntime.from_gateway_root(
        gateway_root=gateway_root,
        host="127.0.0.1",
        port=43123,
    )

    status = runtime.status()

    assert status.managed_agent_connectivity == "connected"
    assert status.request_admission == "open"
    assert relaunch_calls == ["relaunch"]


@pytest.mark.parametrize("has_current_authority", [True, False])
def test_gateway_service_restart_fences_pending_requests(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, has_current_authority: bool
) -> None:
    gateway_root = _seed_cao_gateway_root(tmp_path)
    fake_client = _FakeCaoRestClient(base_url="http://localhost:9889")
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.CaoRestClient",
        lambda *args, **kwargs: fake_client,
    )
    monkeypatch.setattr(
        GatewayServiceRuntime,
        "_tui_prompt_not_ready_reasons_locked",
        lambda self: [],
    )
    monkeypatch.setattr(
        GatewayServiceRuntime,
        "_tui_prompt_not_ready_reasons_locked",
        lambda self: [],
    )
    monkeypatch.setattr(
        GatewayServiceRuntime,
        "_tui_prompt_not_ready_reasons_locked",
        lambda self: [],
    )
    runtime = GatewayServiceRuntime.from_gateway_root(
        gateway_root=gateway_root,
        host="127.0.0.1",
        port=43123,
    )
    paths = gateway_paths_from_manifest_path(
        default_manifest_path(tmp_path, "cao_rest", "cao-rest-1")
    )
    assert paths is not None
    with sqlite3.connect(paths.queue_path) as connection:
        connection.execute(
            """
            INSERT INTO gateway_requests (
                request_id,
                request_kind,
                payload_json,
                state,
                accepted_at_utc,
                managed_agent_instance_epoch,
                result_json
            )
            VALUES (?, ?, ?, 'accepted', ?, ?, ?)
            """,
            (
                "gwreq-1",
                "submit_prompt",
                json.dumps({"prompt": "queued"}),
                "2026-03-13T00:00:00+00:00",
                1,
                json.dumps({"authority": None}) if has_current_authority else None,
            ),
        )
        connection.commit()

    runtime.start()
    try:
        assert _gateway_queue_rows(paths)["gwreq-1"][0] == "failed"
        assert fake_client.submitted_prompts == []
    finally:
        runtime.shutdown()


def _insert_gateway_queue_row(
    paths: GatewayPaths,
    *,
    request_id: str,
    request_kind: str,
    payload: dict[str, object],
    accepted_at_utc: str,
    epoch: int = 1,
) -> None:
    with sqlite3.connect(paths.queue_path) as connection:
        connection.execute(
            """
            INSERT INTO gateway_requests (
                request_id,
                request_kind,
                payload_json,
                state,
                accepted_at_utc,
                managed_agent_instance_epoch,
                result_json
            )
            VALUES (?, ?, ?, 'accepted', ?, ?, ?)
            """,
            (
                request_id,
                request_kind,
                json.dumps(payload, sort_keys=True),
                accepted_at_utc,
                epoch,
                json.dumps({"authority": None}),
            ),
        )
        connection.commit()


def _gateway_queue_rows(paths: GatewayPaths) -> dict[str, tuple[str, str | None]]:
    with sqlite3.connect(paths.queue_path) as connection:
        rows = connection.execute(
            """
            SELECT request_id, state, result_json
            FROM gateway_requests
            ORDER BY accepted_at_utc ASC
            """
        ).fetchall()
    return {str(request_id): (str(state), result_json) for request_id, state, result_json in rows}


def _gateway_events(paths: GatewayPaths) -> list[dict[str, object]]:
    return [
        json.loads(line)
        for line in paths.events_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def _enable_gateway_diagnostics(
    paths: GatewayPaths,
    *,
    max_bytes: int = 4096,
    backup_count: int = 2,
) -> None:
    desired_config = load_gateway_desired_config(paths.desired_config_path)
    write_gateway_desired_config(
        paths.desired_config_path,
        desired_config.model_copy(
            update={
                "desired_diagnostic_logging": GatewayDiagnosticLoggingConfigV1(
                    enabled=True,
                    max_bytes=max_bytes,
                    backup_count=backup_count,
                )
            }
        ),
    )


def _gateway_diagnostic_entries(paths: GatewayPaths) -> list[dict[str, object]]:
    if not paths.diagnostic_log_path.exists():
        return []
    return [
        json.loads(line)
        for line in paths.diagnostic_log_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def _wait_for_gateway_queue_idle(runtime: GatewayServiceRuntime) -> None:
    def _is_idle() -> bool:
        status = runtime.status()
        return status.queue_depth == 0 and status.active_execution == "idle"

    _wait_until(_is_idle, timeout_seconds=5.0)


def _start_cao_gateway_with_rows(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    rows: list[tuple[str, str, dict[str, object], int]],
) -> tuple[GatewayServiceRuntime, GatewayPaths, _FakeCaoRestClient]:
    gateway_root = _seed_cao_gateway_root(tmp_path)
    paths = gateway_paths_from_manifest_path(
        default_manifest_path(tmp_path, "cao_rest", "cao-rest-1")
    )
    assert paths is not None
    fake_client = _FakeCaoRestClient(base_url="http://localhost:9889")
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.CaoRestClient",
        lambda *args, **kwargs: fake_client,
    )
    runtime = GatewayServiceRuntime.from_gateway_root(
        gateway_root=gateway_root,
        host="127.0.0.1",
        port=43123,
    )
    runtime.start()
    with runtime.m_lock:
        for index, (request_id, request_kind, payload, epoch) in enumerate(rows):
            _insert_gateway_queue_row(
                paths,
                request_id=request_id,
                request_kind=request_kind,
                payload=payload,
                accepted_at_utc=f"2026-03-13T00:00:{index:02d}+00:00",
                epoch=epoch,
            )
    return runtime, paths, fake_client


def test_gateway_service_coalesces_duplicate_interrupts(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runtime, paths, fake_client = _start_cao_gateway_with_rows(
        tmp_path,
        monkeypatch,
        [
            ("gwreq-1", "interrupt", {}, 1),
            ("gwreq-2", "interrupt", {}, 1),
            ("gwreq-3", "interrupt", {}, 1),
        ],
    )
    try:
        _wait_for_gateway_queue_idle(runtime)
    finally:
        runtime.shutdown()

    assert fake_client.submitted_prompts == [("term-123", "<interrupt>")]
    rows = _gateway_queue_rows(paths)
    assert rows["gwreq-1"][0] == "completed"
    assert rows["gwreq-2"][0] == "coalesced"
    assert rows["gwreq-3"][0] == "coalesced"


def test_gateway_service_coalesces_duplicate_compact_prompts(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runtime, paths, fake_client = _start_cao_gateway_with_rows(
        tmp_path,
        monkeypatch,
        [
            ("gwreq-1", "submit_prompt", {"prompt": "/compact"}, 1),
            ("gwreq-2", "submit_prompt", {"prompt": "/compact"}, 1),
            ("gwreq-3", "submit_prompt", {"prompt": "/compact"}, 1),
        ],
    )
    try:
        _wait_for_gateway_queue_idle(runtime)
    finally:
        runtime.shutdown()

    assert fake_client.submitted_prompts == [("term-123", "/compact")]
    rows = _gateway_queue_rows(paths)
    assert rows["gwreq-1"][0] == "coalesced"
    assert rows["gwreq-2"][0] == "coalesced"
    assert rows["gwreq-3"][0] == "completed"


def test_gateway_service_context_control_supersession_uses_strongest_command(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runtime, paths, fake_client = _start_cao_gateway_with_rows(
        tmp_path,
        monkeypatch,
        [
            ("gwreq-1", "submit_prompt", {"prompt": "/compact"}, 1),
            ("gwreq-2", "submit_prompt", {"prompt": "/clear"}, 1),
            ("gwreq-3", "submit_prompt", {"prompt": "/new"}, 1),
        ],
    )
    try:
        _wait_for_gateway_queue_idle(runtime)
    finally:
        runtime.shutdown()

    assert fake_client.submitted_prompts == [("term-123", "/new")]
    rows = _gateway_queue_rows(paths)
    assert rows["gwreq-1"][0] == "coalesced"
    assert rows["gwreq-2"][0] == "coalesced"
    assert rows["gwreq-3"][0] == "completed"


def test_gateway_service_mixed_control_block_runs_interrupt_before_final_context(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runtime, paths, fake_client = _start_cao_gateway_with_rows(
        tmp_path,
        monkeypatch,
        [
            ("gwreq-1", "submit_prompt", {"prompt": "/compact"}, 1),
            ("gwreq-2", "interrupt", {}, 1),
            ("gwreq-3", "submit_prompt", {"prompt": "/clear"}, 1),
            ("gwreq-4", "submit_prompt", {"prompt": "/new"}, 1),
        ],
    )
    try:
        _wait_for_gateway_queue_idle(runtime)
    finally:
        runtime.shutdown()

    assert fake_client.submitted_prompts == [
        ("term-123", "<interrupt>"),
        ("term-123", "/new"),
    ]
    rows = _gateway_queue_rows(paths)
    assert rows["gwreq-1"][0] == "coalesced"
    assert rows["gwreq-2"][0] == "completed"
    assert rows["gwreq-3"][0] == "coalesced"
    assert rows["gwreq-4"][0] == "completed"


def test_gateway_service_control_coalescing_respects_prompt_notifier_and_epoch_boundaries(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # This regression isolates control coalescing; origin rejection has its own tests.
    monkeypatch.setattr(
        GatewayServiceRuntime, "_mail_reminder_origin_is_current", lambda self, request_id: True
    )
    from contextlib import nullcontext

    monkeypatch.setattr(
        GatewayServiceRuntime, "_mail_reminder_effect_lease", lambda self, request_id: nullcontext()
    )
    runtime, paths, fake_client = _start_cao_gateway_with_rows(
        tmp_path,
        monkeypatch,
        [
            ("gwreq-1", "submit_prompt", {"prompt": "/compact"}, 1),
            ("gwreq-2", "submit_prompt", {"prompt": "ordinary prompt"}, 1),
            ("gwreq-3", "submit_prompt", {"prompt": "/new"}, 1),
            ("gwreq-4", "mail_notifier_prompt", {"prompt": "/new"}, 1),
            ("gwreq-5", "submit_prompt", {"prompt": "/clear"}, 1),
            ("gwreq-6", "submit_prompt", {"prompt": "/new"}, 2),
        ],
    )
    try:
        _wait_for_gateway_queue_idle(runtime)
    finally:
        runtime.shutdown()

    assert fake_client.submitted_prompts == [
        ("term-123", "/compact"),
        ("term-123", "ordinary prompt"),
        ("term-123", "/new"),
        ("term-123", "/new"),
        ("term-123", "/clear"),
    ]
    rows = _gateway_queue_rows(paths)
    assert rows["gwreq-1"][0] == "completed"
    assert rows["gwreq-2"][0] == "completed"
    assert rows["gwreq-3"][0] == "completed"
    assert rows["gwreq-4"][0] == "completed"
    assert rows["gwreq-5"][0] == "completed"
    assert rows["gwreq-6"][0] == "failed"


def test_gateway_service_control_coalescing_records_audit_and_excludes_queue_depth(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runtime, paths, fake_client = _start_cao_gateway_with_rows(
        tmp_path,
        monkeypatch,
        [
            ("gwreq-1", "submit_prompt", {"prompt": "/compact"}, 1),
            ("gwreq-2", "submit_prompt", {"prompt": "/new"}, 1),
        ],
    )
    try:
        _wait_for_gateway_queue_idle(runtime)
        status = runtime.status()
    finally:
        runtime.shutdown()

    assert fake_client.submitted_prompts == [("term-123", "/new")]
    assert status.queue_depth == 0
    rows = _gateway_queue_rows(paths)
    state, result_json = rows["gwreq-1"]
    assert state == "coalesced"
    assert result_json is not None
    result = json.loads(result_json)
    assert result["coalesced_into_request_id"] == "gwreq-2"
    assert result["coalesced_reason"] == "superseded_control_intent"
    assert result["effective_actions"] == ["submit_prompt:/new"]
    events = _gateway_events(paths)
    coalesced_events = [event for event in events if event.get("kind") == "coalesced"]
    assert coalesced_events
    assert coalesced_events[-1]["coalesced_request_ids"] == ["gwreq-1"]
    assert coalesced_events[-1]["effective_actions"] == ["submit_prompt:/new"]


def test_gateway_service_blocks_replay_when_instance_changes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    gateway_root = _seed_cao_gateway_root(tmp_path, terminal_id="term-new")
    fake_client = _FakeCaoRestClient(base_url="http://localhost:9889")
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.CaoRestClient",
        lambda *args, **kwargs: fake_client,
    )
    runtime = GatewayServiceRuntime.from_gateway_root(
        gateway_root=gateway_root,
        host="127.0.0.1",
        port=43123,
    )
    manifest_path = default_manifest_path(tmp_path, "cao_rest", "cao-rest-1")
    paths = gateway_paths_from_manifest_path(manifest_path)
    assert paths is not None

    write_gateway_current_instance(
        paths.current_instance_path,
        GatewayCurrentInstanceV1(
            pid=12345,
            host="127.0.0.1",
            port=43123,
            managed_agent_instance_epoch=1,
            managed_agent_instance_id="term-old",
        ),
    )
    with sqlite3.connect(paths.queue_path) as connection:
        connection.execute(
            """
            INSERT INTO gateway_requests (
                request_id,
                request_kind,
                payload_json,
                state,
                accepted_at_utc,
                managed_agent_instance_epoch,
                result_json
            )
            VALUES (?, ?, ?, 'accepted', ?, ?, ?)
            """,
            (
                "gwreq-1",
                "submit_prompt",
                json.dumps({"prompt": "queued"}),
                "2026-03-13T00:00:00+00:00",
                1,
                json.dumps({"authority": None}),
            ),
        )
        connection.commit()

    runtime.start()
    status = runtime.status()
    runtime.shutdown()

    assert status.request_admission == "blocked_reconciliation"
    with sqlite3.connect(paths.queue_path) as connection:
        row = connection.execute(
            "SELECT state FROM gateway_requests WHERE request_id = ?",
            ("gwreq-1",),
        ).fetchone()
    assert row == ("failed",)
    assert fake_client.submitted_prompts == []


def test_gateway_mail_notifier_rejects_enablement_without_manifest_mailbox_binding(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    gateway_root = _seed_cao_gateway_root(tmp_path)
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.CaoRestClient",
        lambda *args, **kwargs: _FakeCaoRestClient(base_url="http://localhost:9889"),
    )
    runtime = GatewayServiceRuntime.from_gateway_root(
        gateway_root=gateway_root,
        host="127.0.0.1",
        port=43123,
    )

    status = runtime.get_mail_notifier(channel="offline")
    assert status.enabled is False
    assert status.supported is False
    assert status.support_error is not None

    with pytest.raises(HTTPException, match="no mailbox binding"):
        runtime.put_mail_notifier(GatewayMailNotifierPutV1(interval_seconds=60), channel="offline")


def test_gateway_mail_notifier_rejects_enablement_when_manifest_is_missing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    gateway_root = _seed_cao_gateway_root(tmp_path, mailbox_enabled=True)
    manifest_path = default_manifest_path(tmp_path, "cao_rest", "cao-rest-1")
    manifest_path.unlink()

    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.CaoRestClient",
        lambda *args, **kwargs: _FakeCaoRestClient(base_url="http://localhost:9889"),
    )
    with pytest.raises(SessionManifestError, match="not found"):
        GatewayServiceRuntime.from_gateway_root(
            gateway_root=gateway_root,
            host="127.0.0.1",
            port=43123,
        )


def test_retired_manifest_blocks_gateway_bootstrap_and_notifier_enablement(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Cached attach data cannot establish authority or change notifier state."""

    gateway_root = _seed_local_interactive_gateway_root(tmp_path, mailbox_enabled=True)
    runtime = GatewayServiceRuntime.from_gateway_root(
        gateway_root=gateway_root, host="127.0.0.1", port=43123
    )
    assert runtime.get_mail_notifier(channel="offline").supported
    manifest_path = default_manifest_path(tmp_path, "local_interactive", "local-interactive-1")
    paths = gateway_paths_from_manifest_path(manifest_path)
    assert paths is not None
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["agent_launch_authority"] = {"session_origin": "joined_tmux"}
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    saved_gateway_files = {
        path: path.read_bytes() for path in gateway_root.rglob("*") if path.is_file()
    }
    assert paths.attach_path in saved_gateway_files
    assert paths.queue_path in saved_gateway_files

    with pytest.raises(RetiredJoinedSessionError, match="Manual tmux adoption is retired"):
        GatewayServiceRuntime.from_gateway_root(
            gateway_root=gateway_root, host="127.0.0.1", port=43123
        )
    with pytest.raises(RetiredJoinedSessionError):
        ensure_gateway_capability(
            GatewayCapabilityPublication(
                manifest_path=manifest_path,
                backend="local_interactive",
                tool="codex",
                session_id="local-interactive-1",
                tmux_session_name="HOUMAO-local",
                working_directory=tmp_path,
                backend_state={},
            )
        )
    with pytest.raises(RetiredJoinedSessionError):
        build_gateway_manifest(attach_contract=runtime.m_attach_contract)
    monkeypatch.setattr(
        gateway_service_module, "gateway_access_for_manifest", gateway_access_for_manifest
    )
    with pytest.raises(RetiredJoinedSessionError):
        runtime.prepare_access()
    with pytest.raises(HTTPException, match="Manual tmux adoption is retired") as refused:
        runtime.put_mail_notifier(GatewayMailNotifierPutV1(interval_seconds=60), channel="offline")
    assert refused.value.status_code == 422
    assert {
        path: path.read_bytes() for path in gateway_root.rglob("*") if path.is_file()
    } == saved_gateway_files


def test_gateway_mail_notifier_supports_manifest_backed_mailbox_without_tmux_projection(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    gateway_root = _seed_cao_gateway_root(tmp_path, mailbox_enabled=True)
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.CaoRestClient",
        lambda *args, **kwargs: _FakeCaoRestClient(base_url="http://localhost:9889"),
    )
    monkeypatch.setattr(
        "houmao.agents.realm_controller.backends.tmux_runtime.read_tmux_session_environment_value",
        lambda **kwargs: None,
    )

    runtime = GatewayServiceRuntime.from_gateway_root(
        gateway_root=gateway_root,
        host="127.0.0.1",
        port=43123,
    )

    status = runtime.get_mail_notifier(channel="offline")
    assert status.enabled is False
    assert status.supported is True
    assert status.support_error is None

    enabled = runtime.put_mail_notifier(
        GatewayMailNotifierPutV1(interval_seconds=60), channel="offline"
    )
    assert enabled.supported is True
    assert enabled.enabled is True
    assert enabled.interval_seconds == 60


def test_gateway_mail_notifier_appendix_status_update_and_delete_semantics(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    gateway_root = _seed_cao_gateway_root(tmp_path, mailbox_enabled=True)
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.CaoRestClient",
        lambda *args, **kwargs: _FakeCaoRestClient(base_url="http://localhost:9889"),
    )
    monkeypatch.setattr(
        "houmao.agents.realm_controller.backends.tmux_runtime.read_tmux_session_environment_value",
        lambda **kwargs: None,
    )

    runtime = GatewayServiceRuntime.from_gateway_root(
        gateway_root=gateway_root,
        host="127.0.0.1",
        port=43123,
    )

    initial = runtime.get_mail_notifier(channel="offline")
    assert initial.appendix_text == ""

    enabled = runtime.put_mail_notifier(
        GatewayMailNotifierPutV1(
            interval_seconds=60,
            appendix_text="Only process urgent contract mail.",
        ),
        channel="offline",
    )
    assert enabled.enabled is True
    assert enabled.appendix_text == "Only process urgent contract mail."

    omitted = runtime.put_mail_notifier(
        GatewayMailNotifierPutV1(interval_seconds=30, mode="unread_only"), channel="offline"
    )
    assert omitted.interval_seconds == 30
    assert omitted.mode == "unread_only"
    assert omitted.appendix_text == "Only process urgent contract mail."

    disabled = runtime.delete_mail_notifier(channel="offline")
    assert disabled.enabled is False
    assert disabled.appendix_text == "Only process urgent contract mail."

    cleared = runtime.put_mail_notifier(
        GatewayMailNotifierPutV1(interval_seconds=45, appendix_text=""), channel="offline"
    )
    assert cleared.enabled is True
    assert cleared.appendix_text == ""


def test_gateway_mail_routes_support_filesystem_mailbox_without_runtime_roundtrip(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    gateway_root = _seed_cao_gateway_root(tmp_path, mailbox_enabled=True)
    unread_message_id = _deliver_unread_mailbox_message(tmp_path)
    operator_mailbox_dir = tmp_path / "mailbox" / "mailboxes" / HOUMAO_OPERATOR_ADDRESS
    with sqlite3.connect((tmp_path / "mailbox" / "index.sqlite").resolve()) as connection:
        connection.execute(
            "DELETE FROM mailbox_registrations WHERE address = ?",
            (HOUMAO_OPERATOR_ADDRESS,),
        )
        connection.commit()
    if operator_mailbox_dir.exists():
        shutil.rmtree(operator_mailbox_dir)
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.CaoRestClient",
        lambda *args, **kwargs: _FakeCaoRestClient(base_url="http://localhost:9889"),
    )
    runtime = GatewayServiceRuntime.from_gateway_root(
        gateway_root=gateway_root,
        host="127.0.0.1",
        port=43123,
    )
    client = gateway_fixture_client(runtime)

    status_response = client.get("/v1/email/status")
    assert status_response.status_code == 200
    assert status_response.json()["offline"]["transport"] == "filesystem"

    check_response = client.get(
        "/v1/email/offline/messages",
        params=GatewayMailListRequestV1(
            read_state="unread", limit=10, expected_binding_id=_test_binding_id(tmp_path, "offline")
        ).to_query(),
    )
    assert check_response.status_code == 200
    check_payload = check_response.json()
    assert check_payload["transport"] == "filesystem"
    assert check_payload["message_count"] == 1
    assert check_payload["unread_count"] == 1
    assert check_payload["messages"][0]["message_ref"] == _test_ref(
        tmp_path, f"filesystem:{unread_message_id}", "offline", kind="message"
    )

    peek_response = client.post(
        "/v1/email/offline/peek",
        json=GatewayMailMessageRequestV1(
            message_ref=_test_ref(tmp_path, f"filesystem:{unread_message_id}", "offline"),
            expected_binding_id=_test_binding_id(tmp_path, "offline"),
        ).model_dump(mode="json"),
    )
    assert peek_response.status_code == 200
    assert peek_response.json()["operation"] == "peek"
    assert peek_response.json()["message"]["read"] is False

    read_response = client.post(
        "/v1/email/offline/read",
        json=GatewayMailMessageRequestV1(
            message_ref=_test_ref(tmp_path, f"filesystem:{unread_message_id}", "offline"),
            expected_binding_id=_test_binding_id(tmp_path, "offline"),
        ).model_dump(mode="json"),
    )
    assert read_response.status_code == 200
    assert read_response.json()["operation"] == "read"
    assert read_response.json()["message"]["read"] is True

    send_response = client.post(
        "/v1/email/offline/send",
        json=GatewayMailSendRequestV1(
            to=["HOUMAO-sender@agents.localhost"],
            subject="Gateway route send",
            body_content="filesystem send body",
            expected_binding_id=_test_binding_id(tmp_path, "offline"),
        ).model_dump(mode="json"),
    )
    assert send_response.status_code == 200
    send_payload = send_response.json()
    assert send_payload["operation"] == "send"
    assert send_payload["transport"] == "filesystem"
    assert send_payload["message"]["message_ref"].startswith("houmao-mail:")

    post_response = client.post(
        "/v1/email/offline/post",
        json={
            "schema_version": 3,
            "expected_binding_id": _test_binding_id(tmp_path),
            "subject": "Gateway route post",
            "body_content": "filesystem operator-origin body",
        },
    )
    assert post_response.status_code == 200
    post_payload = post_response.json()
    assert post_payload["operation"] == "post"
    assert post_payload["transport"] == "filesystem"
    assert post_payload["message"]["unread"] is True
    assert post_payload["message"]["sender"]["address"] == HOUMAO_OPERATOR_ADDRESS
    assert post_payload["message"]["to"][0]["address"] == "HOUMAO-gpu@agents.localhost"
    with sqlite3.connect((tmp_path / "mailbox" / "index.sqlite").resolve()) as connection:
        post_row = connection.execute(
            "SELECT canonical_path FROM messages WHERE message_id = ?",
            (_test_raw_ref(tmp_path, post_payload["message"]["message_ref"]).split(":", 1)[1],),
        ).fetchone()
    assert post_row is not None
    post_message = parse_message_document(Path(str(post_row[0])).read_text(encoding="utf-8"))
    assert is_operator_origin_headers(post_message.headers) is True
    assert (
        post_message.headers[HOUMAO_REPLY_POLICY_HEADER_NAME]
        == HOUMAO_OPERATOR_MAILBOX_REPLY_POLICY_VALUE
    )
    assert (
        operator_origin_reply_policy(post_message.headers)
        == HOUMAO_OPERATOR_MAILBOX_REPLY_POLICY_VALUE
    )
    assert [principal.address for principal in post_message.reply_to] == [HOUMAO_OPERATOR_ADDRESS]

    reply_response = client.post(
        "/v1/email/offline/reply",
        json=GatewayMailReplyRequestV1(
            message_ref=_test_ref(tmp_path, f"filesystem:{unread_message_id}", "offline"),
            body_content="filesystem reply body",
            expected_binding_id=_test_binding_id(tmp_path, "offline"),
        ).model_dump(mode="json"),
    )
    assert reply_response.status_code == 200
    reply_payload = reply_response.json()
    assert reply_payload["operation"] == "reply"
    assert reply_payload["transport"] == "filesystem"
    assert reply_payload["message"]["subject"] == "Re: Gateway unread reminder"
    assert reply_payload["message"]["message_ref"].startswith("houmao-mail:")

    mark_response = client.post(
        "/v1/email/offline/mark",
        json=GatewayMailMarkRequestV1(
            message_refs=[_test_ref(tmp_path, f"filesystem:{unread_message_id}", "offline")],
            answered=True,
            expected_binding_id=_test_binding_id(tmp_path, "offline"),
        ).model_dump(mode="json"),
    )
    assert mark_response.status_code == 200
    assert mark_response.json()["operation"] == "mark"
    assert mark_response.json()["messages"][0]["answered"] is True

    move_response = client.post(
        "/v1/email/offline/move",
        json=GatewayMailMoveRequestV1(
            message_refs=[_test_ref(tmp_path, f"filesystem:{unread_message_id}", "offline")],
            destination_box="archive",
            expected_binding_id=_test_binding_id(tmp_path, "offline"),
        ).model_dump(mode="json"),
    )
    assert move_response.status_code == 200
    assert move_response.json()["operation"] == "move"
    assert move_response.json()["messages"][0]["box"] == "archive"
    assert move_response.json()["messages"][0]["archived"] is True

    archive_list_response = client.get(
        "/v1/email/offline/messages",
        params=GatewayMailListRequestV1(
            box="archive", limit=10, expected_binding_id=_test_binding_id(tmp_path, "offline")
        ).to_query(),
    )
    assert archive_list_response.status_code == 200
    assert [message["message_ref"] for message in archive_list_response.json()["messages"]] == [
        _test_ref(tmp_path, f"filesystem:{unread_message_id}")
    ]

    operator_reply_response = client.post(
        "/v1/email/offline/reply",
        json=GatewayMailReplyRequestV1(
            message_ref=post_payload["message"]["message_ref"],
            body_content="operator reply body",
            expected_binding_id=_test_binding_id(tmp_path, "offline"),
        ).model_dump(mode="json"),
    )
    assert operator_reply_response.status_code == 200
    operator_reply_payload = operator_reply_response.json()
    assert operator_reply_payload["operation"] == "reply"
    assert operator_reply_payload["message"]["to"][0]["address"] == HOUMAO_OPERATOR_ADDRESS

    with sqlite3.connect((tmp_path / "mailbox" / "index.sqlite").resolve()) as connection:
        operator_count = connection.execute(
            "SELECT COUNT(*) FROM mailbox_registrations WHERE address = ?",
            (HOUMAO_OPERATOR_ADDRESS,),
        ).fetchone()
    assert operator_count == (1,)


def test_gateway_diagnostics_capture_http_validation_without_raw_body(
    tmp_path: Path,
) -> None:
    gateway_root = _seed_cao_gateway_root(tmp_path)
    paths = gateway_paths_from_session_root(session_root=gateway_root.parent)
    _enable_gateway_diagnostics(paths)
    runtime = GatewayServiceRuntime.from_gateway_root(
        gateway_root=gateway_root,
        host="127.0.0.1",
        port=43123,
    )
    client = gateway_fixture_client(runtime)

    response = client.post(
        "/v1/email/offline/send",
        json={
            "schema_version": 1,
            "expected_binding_id": "fixture-binding",
            "to": "not-a-list",
            "subject": "Diagnostic validation",
            "body_content": "validation secret body",
            "authorization": "Bearer validation-secret-token",
        },
    )

    assert response.status_code == 422
    entries = _gateway_diagnostic_entries(paths)
    validation_entries = [
        entry for entry in entries if entry["event"] == "gateway.http_validation_failed"
    ]
    assert validation_entries
    assert validation_entries[-1]["path"] == "/v1/email/{channel}/send"
    assert validation_entries[-1]["status_code"] == 422
    assert validation_entries[-1]["validation_errors"]
    diagnostic_text = paths.diagnostic_log_path.read_text(encoding="utf-8")
    assert "validation secret body" not in diagnostic_text
    assert "validation-secret-token" not in diagnostic_text
    assert "input" not in json.dumps(validation_entries[-1], sort_keys=True)


@pytest.mark.parametrize("channel", ["offline", "online"])
def test_gateway_mail_list_validation_reports_only_schema_fields(
    tmp_path: Path, channel: str
) -> None:
    """Give clients concrete guidance without reflecting request data or log hints."""

    gateway_root = _seed_cao_gateway_root(tmp_path)
    paths = gateway_paths_from_session_root(session_root=gateway_root.parent)
    _enable_gateway_diagnostics(paths, max_bytes=32768)
    runtime = GatewayServiceRuntime.from_gateway_root(
        gateway_root=gateway_root, host="127.0.0.1", port=43123
    )
    client = gateway_fixture_client(runtime)
    url = f"/v1/email/{channel}/messages"
    details = {"expected_binding_id": "private-list-binding"}
    for field in ("unread_only", "private-arbitrary-list-key"):
        response = client.get(url, params={**details, field: "private-listed-value"})
        assert response.status_code == 422
        assert response.json()["error"]["code"] == "invalid_email_query"
        assert "read_state=unread" in response.json()["error"]["message"]
        assert field not in response.text and "private-listed-value" not in response.text
    invalid = client.get(url, params={**details, "read_state": "private-invalid-state"})
    assert invalid.status_code == 422 and "private-invalid-state" not in invalid.text
    log_text = paths.diagnostic_log_path.read_text()
    assert "private-" not in log_text


def test_gateway_diagnostics_capture_mailbox_success_failure_and_repair_hint(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    gateway_root = _seed_cao_gateway_root(tmp_path, mailbox_enabled=True)
    paths = gateway_paths_from_session_root(session_root=gateway_root.parent)
    _enable_gateway_diagnostics(paths, max_bytes=32768)
    _deliver_unread_mailbox_message(tmp_path)
    secret_attachment = tmp_path / "secret-attachment.txt"
    secret_attachment.write_text("attachment secret payload\n", encoding="utf-8")
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.CaoRestClient",
        lambda *args, **kwargs: _FakeCaoRestClient(base_url="http://localhost:9889"),
    )
    runtime = GatewayServiceRuntime.from_gateway_root(
        gateway_root=gateway_root,
        host="127.0.0.1",
        port=43123,
    )
    client = gateway_fixture_client(runtime)
    admin, signer = fixture_admin_key(tmp_path, "diagnostic-admin")
    enroll_fixture_admin(client, admin, signer)
    client.auth = FixtureProofAuth(signer, purpose="caller")

    success_response = client.post(
        "/v1/email/offline/send",
        json=GatewayMailSendRequestV1(
            to=["HOUMAO-sender@agents.localhost"],
            subject="Diagnostic success",
            body_content="mailbox success secret body",
            attachments=[{"path": str(secret_attachment), "label": "secret attachment label"}],
            expected_binding_id=_test_binding_id(tmp_path, "offline"),
        ).model_dump(mode="json"),
    )
    assert success_response.status_code == 200

    failure_response = client.post(
        "/v1/email/offline/send",
        json=GatewayMailSendRequestV1(
            to=["bare-agent-name"],
            subject="Diagnostic failure",
            body_content="mailbox failure secret body",
            attachments=[{"path": str(secret_attachment), "label": "secret attachment label"}],
            expected_binding_id=_test_binding_id(tmp_path, "offline"),
        ).model_dump(mode="json"),
    )
    assert failure_response.status_code == 502

    def _raise_repairable_mailbox_error(
        _request_payload: GatewayMailSendRequestV1,
        *,
        channel: str,
    ) -> GatewayMailActionResponseV1:
        raise HTTPException(
            status_code=502,
            detail="mailbox-local state update failed; run mailbox repair",
        )

    monkeypatch.setattr(runtime, "send_mail", _raise_repairable_mailbox_error)
    repair_response = client.post(
        "/v1/email/offline/send",
        json=GatewayMailSendRequestV1(
            to=["HOUMAO-sender@agents.localhost"],
            subject="Diagnostic repair",
            body_content="mailbox repair secret body",
            expected_binding_id=_test_binding_id(tmp_path, "offline"),
        ).model_dump(mode="json"),
    )
    assert repair_response.status_code == 502

    entries = _gateway_diagnostic_entries(paths)
    send_starts = [
        entry
        for entry in entries
        if entry["event"] == "gateway.mailbox_operation_started" and entry["operation"] == "send"
    ]
    send_completions = [
        entry
        for entry in entries
        if entry["event"] == "gateway.mailbox_operation_completed" and entry["operation"] == "send"
    ]
    send_failures = [
        entry
        for entry in entries
        if entry["event"] == "gateway.mailbox_operation_failed" and entry["operation"] == "send"
    ]
    assert send_starts
    assert send_completions
    assert send_failures
    assert send_failures[-1]["repair_hint"] == "run mailbox repair"
    diagnostic_text = paths.diagnostic_log_path.read_text(encoding="utf-8")
    assert "mailbox success secret body" not in diagnostic_text
    assert "mailbox failure secret body" not in diagnostic_text
    assert "mailbox repair secret body" not in diagnostic_text
    assert "attachment secret payload" not in diagnostic_text
    assert str(secret_attachment) not in diagnostic_text
    assert "secret attachment label" not in diagnostic_text
    assert "attachment_count" in diagnostic_text


def test_gateway_mail_send_reports_bare_agent_name_with_address_hint(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    gateway_root = _seed_cao_gateway_root(tmp_path, mailbox_enabled=True)
    bootstrap_filesystem_mailbox(
        tmp_path / "mailbox",
        principal=MailboxPrincipal(
            principal_id="HOUMAO-daq-mgr",
            address="daq-mgr@houmao.localhost",
        ),
    )
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.CaoRestClient",
        lambda *args, **kwargs: _FakeCaoRestClient(base_url="http://localhost:9889"),
    )
    runtime = GatewayServiceRuntime.from_gateway_root(
        gateway_root=gateway_root,
        host="127.0.0.1",
        port=43123,
    )
    client = gateway_fixture_client(runtime)

    response = client.post(
        "/v1/email/offline/send",
        json=GatewayMailSendRequestV1(
            to=["daq-mgr"],
            subject="Gateway route send",
            body_content="filesystem send body",
            expected_binding_id=_test_binding_id(tmp_path, "offline"),
        ).model_dump(mode="json"),
    )

    assert response.status_code == 502
    detail = response.json()["detail"]
    assert "filesystem mailbox recipient `daq-mgr` is not a registered mailbox address" in detail
    assert "`/v1/email/offline/send` expects email-like mailbox addresses" in detail
    assert "not managed-agent names" in detail
    assert "Did you mean `daq-mgr@houmao.localhost`?" in detail


def test_gateway_mail_send_reports_inactive_registration_separately(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    gateway_root = _seed_cao_gateway_root(tmp_path, mailbox_enabled=True)
    mailbox_root = tmp_path / "mailbox"
    bootstrap_filesystem_mailbox(
        mailbox_root,
        principal=MailboxPrincipal(
            principal_id="HOUMAO-stale",
            address="stale@houmao.localhost",
        ),
    )
    with sqlite3.connect((mailbox_root / "index.sqlite").resolve()) as connection:
        connection.execute(
            "UPDATE mailbox_registrations SET status = 'inactive' WHERE address = ?",
            ("stale@houmao.localhost",),
        )
        connection.commit()
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.CaoRestClient",
        lambda *args, **kwargs: _FakeCaoRestClient(base_url="http://localhost:9889"),
    )
    runtime = GatewayServiceRuntime.from_gateway_root(
        gateway_root=gateway_root,
        host="127.0.0.1",
        port=43123,
    )
    client = gateway_fixture_client(runtime)

    response = client.post(
        "/v1/email/offline/send",
        json=GatewayMailSendRequestV1(
            to=["stale@houmao.localhost"],
            subject="Gateway route send",
            body_content="filesystem send body",
            expected_binding_id=_test_binding_id(tmp_path, "offline"),
        ).model_dump(mode="json"),
    )

    assert response.status_code == 502
    detail = response.json()["detail"]
    assert (
        "filesystem mailbox recipient `stale@houmao.localhost` is registered with status "
        "`inactive`, not `active`"
    ) in detail
    assert "does not have an active mailbox registration" not in detail


def test_gateway_mail_reply_enabled_operator_post_routes_reply_to_reserved_operator_mailbox(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    gateway_root = _seed_cao_gateway_root(tmp_path, mailbox_enabled=True)
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.CaoRestClient",
        lambda *args, **kwargs: _FakeCaoRestClient(base_url="http://localhost:9889"),
    )
    runtime = GatewayServiceRuntime.from_gateway_root(
        gateway_root=gateway_root,
        host="127.0.0.1",
        port=43123,
    )
    client = gateway_fixture_client(runtime)

    post_response = client.post(
        "/v1/email/offline/post",
        json=GatewayMailPostRequestV1(
            subject="Gateway route post",
            body_content="filesystem operator-origin body",
            reply_policy=HOUMAO_OPERATOR_MAILBOX_REPLY_POLICY_VALUE,
            expected_binding_id=_test_binding_id(tmp_path, "offline"),
        ).model_dump(mode="json"),
    )
    assert post_response.status_code == 200
    post_payload = post_response.json()
    with sqlite3.connect((tmp_path / "mailbox" / "index.sqlite").resolve()) as connection:
        post_row = connection.execute(
            "SELECT canonical_path FROM messages WHERE message_id = ?",
            (_test_raw_ref(tmp_path, post_payload["message"]["message_ref"]).split(":", 1)[1],),
        ).fetchone()
    assert post_row is not None
    post_message = parse_message_document(Path(str(post_row[0])).read_text(encoding="utf-8"))
    assert is_operator_origin_headers(post_message.headers) is True
    assert (
        operator_origin_reply_policy(post_message.headers)
        == HOUMAO_OPERATOR_MAILBOX_REPLY_POLICY_VALUE
    )
    assert [principal.address for principal in post_message.reply_to] == [HOUMAO_OPERATOR_ADDRESS]

    reply_response = client.post(
        "/v1/email/offline/reply",
        json=GatewayMailReplyRequestV1(
            message_ref=post_payload["message"]["message_ref"],
            body_content="ready",
            expected_binding_id=_test_binding_id(tmp_path, "offline"),
        ).model_dump(mode="json"),
    )
    assert reply_response.status_code == 200
    reply_payload = reply_response.json()
    assert reply_payload["operation"] == "reply"
    with sqlite3.connect((tmp_path / "mailbox" / "index.sqlite").resolve()) as connection:
        reply_row = connection.execute(
            "SELECT canonical_path FROM messages WHERE message_id = ?",
            (_test_raw_ref(tmp_path, reply_payload["message"]["message_ref"]).split(":", 1)[1],),
        ).fetchone()
    assert reply_row is not None
    reply_message = parse_message_document(Path(str(reply_row[0])).read_text(encoding="utf-8"))
    assert [principal.address for principal in reply_message.to] == [HOUMAO_OPERATOR_ADDRESS]


def test_gateway_mail_explicit_no_reply_operator_post_rejects_reply(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    gateway_root = _seed_cao_gateway_root(tmp_path, mailbox_enabled=True)
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.CaoRestClient",
        lambda *args, **kwargs: _FakeCaoRestClient(base_url="http://localhost:9889"),
    )
    runtime = GatewayServiceRuntime.from_gateway_root(
        gateway_root=gateway_root,
        host="127.0.0.1",
        port=43123,
    )
    client = gateway_fixture_client(runtime)

    post_response = client.post(
        "/v1/email/offline/post",
        json=GatewayMailPostRequestV1(
            subject="Gateway route post",
            body_content="filesystem operator-origin body",
            reply_policy=HOUMAO_NO_REPLY_POLICY_VALUE,
            expected_binding_id=_test_binding_id(tmp_path, "offline"),
        ).model_dump(mode="json"),
    )
    assert post_response.status_code == 200
    post_payload = post_response.json()
    with sqlite3.connect((tmp_path / "mailbox" / "index.sqlite").resolve()) as connection:
        post_row = connection.execute(
            "SELECT canonical_path FROM messages WHERE message_id = ?",
            (_test_raw_ref(tmp_path, post_payload["message"]["message_ref"]).split(":", 1)[1],),
        ).fetchone()
    assert post_row is not None
    post_message = parse_message_document(Path(str(post_row[0])).read_text(encoding="utf-8"))
    assert is_operator_origin_headers(post_message.headers) is True
    assert operator_origin_reply_policy(post_message.headers) == HOUMAO_NO_REPLY_POLICY_VALUE
    assert post_message.reply_to == []

    reply_response = client.post(
        "/v1/email/offline/reply",
        json=GatewayMailReplyRequestV1(
            message_ref=post_payload["message"]["message_ref"],
            body_content="should fail",
            expected_binding_id=_test_binding_id(tmp_path, "offline"),
        ).model_dump(mode="json"),
    )
    assert reply_response.status_code == 422
    assert "operator-origin" in reply_response.json()["detail"]


def test_gateway_mail_self_send_stays_unread_until_explicit_mark_read(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    gateway_root = _seed_cao_gateway_root(tmp_path, mailbox_enabled=True)
    manifest_path = default_manifest_path(tmp_path, "cao_rest", "cao-rest-1")
    _install_fake_live_mailbox_projection(monkeypatch, manifest_path=manifest_path)
    paths = gateway_paths_from_manifest_path(manifest_path)
    assert paths is not None
    fake_client = _FakeCaoRestClient(base_url="http://localhost:9889")
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.CaoRestClient",
        lambda *args, **kwargs: fake_client,
    )
    monkeypatch.setattr(
        GatewayServiceRuntime,
        "_tui_prompt_not_ready_reasons_locked",
        lambda self: [],
    )

    runtime = GatewayServiceRuntime.from_gateway_root(
        gateway_root=gateway_root,
        host="127.0.0.1",
        port=43123,
    )
    runtime.start()
    client = gateway_fixture_client(runtime)
    try:
        send_response = client.post(
            "/v1/email/offline/send",
            json=GatewayMailSendRequestV1(
                to=["HOUMAO-gpu@agents.localhost"],
                subject="Gateway self-send",
                body_content="filesystem self-send body",
                expected_binding_id=_test_binding_id(tmp_path, "offline"),
            ).model_dump(mode="json"),
        )
        assert send_response.status_code == 200
        send_payload = send_response.json()
        self_message_ref = send_payload["message"]["message_ref"]
        assert send_payload["message"]["unread"] is True

        check_response = client.get(
            "/v1/email/offline/messages",
            params=GatewayMailListRequestV1(
                read_state="unread",
                limit=10,
                expected_binding_id=_test_binding_id(tmp_path, "offline"),
            ).to_query(),
        )
        assert check_response.status_code == 200
        check_payload = check_response.json()
        assert check_payload["unread_count"] == 1
        assert [message["message_ref"] for message in check_payload["messages"]] == [
            self_message_ref
        ]

        status = runtime.put_mail_notifier(
            GatewayMailNotifierPutV1(interval_seconds=1), channel="offline"
        )
        assert status.enabled is True
        assert status.supported is True
        assert status.mode == "any_inbox"

        _wait_until(lambda: len(fake_client.submitted_prompts) >= 1, timeout_seconds=5.0)
        _wait_until(
            lambda: any(
                row.outcome == "enqueued"
                and row.unread_summary
                and row.unread_summary[0].message_ref == self_message_ref
                for row in read_gateway_notifier_audit_records(paths.queue_path)
            ),
            timeout_seconds=5.0,
        )

        state_response = client.post(
            "/v1/email/offline/archive",
            json=GatewayMailArchiveRequestV1(
                message_refs=[self_message_ref],
                expected_binding_id=_test_binding_id(tmp_path, "offline"),
            ).model_dump(mode="json"),
        )
        assert state_response.status_code == 200
        assert state_response.json()["operation"] == "archive"

        post_mark_read_check = client.get(
            "/v1/email/offline/messages",
            params=GatewayMailListRequestV1(
                read_state="unread",
                limit=10,
                expected_binding_id=_test_binding_id(tmp_path, "offline"),
            ).to_query(),
        )
        assert post_mark_read_check.status_code == 200
        assert post_mark_read_check.json()["unread_count"] == 0

        _wait_until(
            lambda: any(
                row.outcome == "empty" and row.unread_count == 0
                for row in read_gateway_notifier_audit_records(paths.queue_path)
            ),
            timeout_seconds=5.0,
        )
    finally:
        runtime.shutdown()


def test_gateway_mail_read_route_marks_filesystem_message_read_without_queue_mutation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    gateway_root = _seed_cao_gateway_root(tmp_path, mailbox_enabled=True)
    unread_message_id = _deliver_unread_mailbox_message(tmp_path)
    mailbox_root = tmp_path / "mailbox"
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.CaoRestClient",
        lambda *args, **kwargs: _FakeCaoRestClient(base_url="http://localhost:9889"),
    )
    runtime = GatewayServiceRuntime.from_gateway_root(
        gateway_root=gateway_root,
        host="127.0.0.1",
        port=43123,
    )
    client = gateway_fixture_client(runtime)

    response = client.post(
        "/v1/email/offline/read",
        json=GatewayMailMessageRequestV1(
            message_ref=_test_ref(tmp_path, f"filesystem:{unread_message_id}", "offline"),
            expected_binding_id=_test_binding_id(tmp_path, "offline"),
        ).model_dump(mode="json"),
    )

    assert response.status_code == 200
    assert set(response.json()) == {
        "schema_version",
        "operation",
        "transport",
        "principal_id",
        "address",
        "message",
    }
    assert response.json()["transport"] == "filesystem"
    assert response.json()["operation"] == "read"
    assert response.json()["message"]["message_ref"] == _test_ref(
        tmp_path, f"filesystem:{unread_message_id}", "offline", kind="message"
    )
    assert response.json()["message"]["read"] is True
    assert runtime.status().queue_depth == 0

    local_sqlite_path = resolve_active_mailbox_local_sqlite_path(
        mailbox_root,
        address="HOUMAO-gpu@agents.localhost",
    )
    with sqlite3.connect(local_sqlite_path) as connection:
        state_row = connection.execute(
            "SELECT is_read FROM message_state WHERE message_id = ?",
            (unread_message_id,),
        ).fetchone()
    assert state_row == (1,)


def test_gateway_mail_mark_route_rejects_unsupported_mailbox_state_fields(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    gateway_root = _seed_cao_gateway_root(tmp_path, mailbox_enabled=True)
    unread_message_id = _deliver_unread_mailbox_message(tmp_path)
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.CaoRestClient",
        lambda *args, **kwargs: _FakeCaoRestClient(base_url="http://localhost:9889"),
    )
    runtime = GatewayServiceRuntime.from_gateway_root(
        gateway_root=gateway_root,
        host="127.0.0.1",
        port=43123,
    )
    client = gateway_fixture_client(runtime)

    response = client.post(
        "/v1/email/offline/mark",
        json={
            "schema_version": 1,
            "expected_binding_id": "fixture-binding",
            "message_refs": [f"filesystem:{unread_message_id}"],
            "read": True,
            "starred": True,
        },
    )

    assert response.status_code == 422
    assert "extra_forbidden" in response.text


def test_gateway_refuses_unconfigured_non_loopback_listener(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    gateway_root = _seed_cao_gateway_root(tmp_path, mailbox_enabled=True)
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.CaoRestClient",
        lambda *args, **kwargs: _FakeCaoRestClient(base_url="http://localhost:9889"),
    )
    runtime = GatewayServiceRuntime.from_gateway_root(
        gateway_root=gateway_root,
        host="0.0.0.0",
        port=43123,
    )
    with pytest.raises(gateway_service_module.GatewayError, match="valid owner access state"):
        create_app(runtime=runtime)


def test_gateway_mail_routes_reject_missing_mailbox_binding(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    gateway_root = _seed_cao_gateway_root(tmp_path)
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.CaoRestClient",
        lambda *args, **kwargs: _FakeCaoRestClient(base_url="http://localhost:9889"),
    )
    runtime = GatewayServiceRuntime.from_gateway_root(
        gateway_root=gateway_root,
        host="127.0.0.1",
        port=43123,
    )
    client = gateway_fixture_client(runtime)

    response = client.get(
        "/v1/email/offline/messages",
        params=GatewayMailListRequestV1(
            expected_binding_id=_test_binding_id(tmp_path, "offline")
        ).to_query(),
    )

    assert response.status_code == 422
    assert "no mailbox binding" in response.json()["detail"]


def test_gateway_mail_routes_support_stalwart_mailbox_with_mocked_jmap(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    gateway_root = _seed_cao_gateway_root_with_stalwart_mailbox(tmp_path)
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.CaoRestClient",
        lambda *args, **kwargs: _FakeCaoRestClient(base_url="http://localhost:9889"),
    )

    class _FakeStalwartJmapClient:
        def __init__(
            self, *, jmap_url: str, login_identity: str, credential_file: Path, **kwargs: object
        ) -> None:
            self.m_jmap_url = jmap_url
            self.m_login_identity = login_identity
            self.m_credential_file = credential_file
            self.m_read_updates: list[tuple[str, bool]] = []

        def status(self) -> dict[str, object]:
            return {"account_id": "acc-1"}

        def _messages(
            self,
            *,
            box: str,
            read_state: str,
            answered_state: str,
            archived: bool | None,
            limit: int | None,
            since: str | None,
        ) -> list[dict[str, object]]:
            del box, read_state, answered_state, archived, limit, since
            return [
                {
                    "id": "mail-1",
                    "threadId": "thread-1",
                    "receivedAt": "2026-03-19T08:00:00Z",
                    "subject": "Stalwart unread",
                    "preview": "preview",
                    "body": "full body",
                    "from": [{"email": "sender@agents.localhost", "name": "Sender"}],
                    "to": [{"email": "HOUMAO-gpu@agents.localhost"}],
                    "cc": [],
                    "replyTo": [],
                    "attachments": [],
                    "unread": True,
                }
            ]

        def validate_binding(self, *, sender_address: str | None = None) -> ValidatedJmapBinding:
            return ValidatedJmapBinding(
                account_id="acc-1",
                identity_id="identity-test",
                sender_address=sender_address or "HOUMAO-gpu@agents.localhost",
                discovery_url=self.m_jmap_url,
                api_url=self.m_jmap_url,
                capabilities={},
                mailbox_roles={"inbox": "inbox", "sent": "sent", "archive": "archive"},
                max_objects_in_get=200,
                max_calls_in_request=16,
                can_move=True,
                can_archive=True,
            )

        def primary_account_id(self) -> str:
            return "acc-1"

        def query_fingerprint(self, query: JmapMetadataQuery) -> str:
            return "test-view"

        def query_metadata_page(
            self,
            *,
            query: JmapMetadataQuery,
            limit: int = 50,
            position: int = 0,
            expected_query_state: str | None = None,
        ) -> JmapMetadataPage:
            rows = self._messages(
                box=query.box,
                read_state=query.read_state,
                answered_state=query.answered_state,
                archived=query.archived,
                limit=limit,
                since=query.since,
            )
            for row in rows:
                row["body"] = None
            return JmapMetadataPage(
                messages=rows,
                query_state="q1",
                position=position,
                has_more=False,
                complete=True,
                next_position=None,
            )

        def send(
            self,
            *,
            sender_address: str,
            to_addresses: list[str] | tuple[str, ...],
            cc_addresses: list[str] | tuple[str, ...],
            subject: str,
            body_content: str,
            attachments: list[Path] | tuple[Path, ...],
        ) -> dict[str, object]:
            del to_addresses, cc_addresses, subject, body_content, attachments
            return {
                "id": "sent-1",
                "threadId": "thread-sent-1",
                "receivedAt": "2026-03-19T08:01:00Z",
                "subject": "Stalwart send",
                "preview": "send preview",
                "body": "send body",
                "from": [{"email": sender_address}],
                "to": [{"email": "recipient@agents.localhost"}],
                "cc": [],
                "replyTo": [],
                "attachments": [],
                "unread": False,
            }

        def reply(
            self,
            *,
            message_ref: str,
            sender_address: str,
            body_content: str,
            attachments: list[Path] | tuple[Path, ...],
        ) -> dict[str, object]:
            del message_ref, body_content, attachments
            return {
                "id": "reply-1",
                "threadId": "thread-1",
                "receivedAt": "2026-03-19T08:02:00Z",
                "subject": "Re: Stalwart unread",
                "preview": "reply preview",
                "body": "reply body",
                "from": [{"email": sender_address}],
                "to": [{"email": "sender@agents.localhost"}],
                "cc": [],
                "replyTo": [],
                "attachments": [],
                "unread": False,
            }

        def mark(
            self,
            *,
            message_ref: str,
            read: bool | None,
            answered: bool | None,
            archived: bool | None,
        ) -> dict[str, object]:
            del answered, archived
            self.m_read_updates.append((message_ref, bool(read)))
            return {
                "id": message_ref,
                "threadId": "thread-1",
                "receivedAt": "2026-03-19T08:00:00Z",
                "subject": "Stalwart unread",
                "preview": "preview",
                "body": "full body",
                "from": [{"email": "sender@agents.localhost", "name": "Sender"}],
                "to": [{"email": "HOUMAO-gpu@agents.localhost"}],
                "cc": [],
                "replyTo": [],
                "attachments": [],
                "read": bool(read),
                "answered": False,
                "archived": False,
                "box": "inbox",
                "unread": not read,
            }

    monkeypatch.setattr(
        "houmao.mailbox.services.StalwartJmapClient",
        _FakeStalwartJmapClient,
    )
    monkeypatch.setattr(
        "houmao.mailbox.online_authority.StalwartJmapClient", _FakeStalwartJmapClient
    )
    monkeypatch.setattr("houmao.mailbox.online_binding.StalwartJmapClient", _FakeStalwartJmapClient)
    monkeypatch.setattr(
        GatewayServiceRuntime,
        "_tui_prompt_not_ready_reasons_locked",
        lambda self: [],
    )

    runtime = GatewayServiceRuntime.from_gateway_root(
        gateway_root=gateway_root,
        host="127.0.0.1",
        port=43123,
    )
    client = gateway_fixture_client(runtime)

    status_response = client.get("/v1/email/status")
    assert status_response.status_code == 200
    online_status = status_response.json()["online"]
    assert online_status["transport"] == "stalwart"
    assert set(online_status["supported_operations"]) == {
        "list",
        "peek",
        "read",
        "send",
        "reply",
        "mark",
        "move",
        "archive",
    }

    check_response = client.get(
        "/v1/email/online/messages",
        params=GatewayMailListRequestV1(
            read_state="unread", limit=5, expected_binding_id=_test_binding_id(tmp_path, "online")
        ).to_query(),
    )
    assert check_response.status_code == 200
    check_payload = check_response.json()
    assert check_payload["transport"] == "stalwart"
    assert check_payload["messages"][0]["message_ref"] == _test_ref(
        tmp_path, "stalwart:mail-1", "online", kind="message"
    )
    assert check_payload["messages"][0]["thread_ref"] == _test_ref(
        tmp_path, "stalwart-thread:thread-1", "online", kind="thread"
    )

    send_response = client.post(
        "/v1/email/online/send",
        json=GatewayMailSendRequestV1(
            to=["recipient@agents.localhost"],
            subject="ignored by fake client",
            body_content="hello from test",
            expected_binding_id=_test_binding_id(tmp_path, "online"),
        ).model_dump(mode="json"),
    )
    assert send_response.status_code == 200
    assert send_response.json()["message"]["message_ref"] == _test_ref(
        tmp_path, "stalwart:sent-1", "online", kind="message"
    )

    post_response = client.post(
        "/v1/email/online/post",
        json=GatewayMailPostRequestV1(
            subject="ignored by fake client",
            body_content="operator-origin body",
            expected_binding_id=_test_binding_id(tmp_path, "online"),
        ).model_dump(mode="json"),
    )
    assert post_response.status_code == 422
    assert "unsupported" in post_response.json()["detail"]

    reply_response = client.post(
        "/v1/email/online/reply",
        json=GatewayMailReplyRequestV1(
            message_ref=_test_ref(tmp_path, "stalwart:mail-1", "online"),
            body_content="reply body",
            expected_binding_id=_test_binding_id(tmp_path, "online"),
        ).model_dump(mode="json"),
    )
    assert reply_response.status_code == 200
    assert reply_response.json()["message"]["message_ref"] == _test_ref(
        tmp_path, "stalwart:reply-1", "online", kind="message"
    )

    state_response = client.post(
        "/v1/email/online/mark",
        json=GatewayMailMarkRequestV1(
            message_refs=[_test_ref(tmp_path, "stalwart:mail-1", "online")],
            read=True,
            expected_binding_id=_test_binding_id(tmp_path, "online"),
        ).model_dump(mode="json"),
    )
    assert state_response.status_code == 200
    assert state_response.json()["transport"] == "stalwart"
    assert state_response.json()["messages"][0]["message_ref"] == _test_ref(
        tmp_path, "stalwart:mail-1", "online", kind="message"
    )
    assert state_response.json()["messages"][0]["read"] is True


def test_gateway_mail_mark_route_rejects_malformed_stalwart_message_normalization(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    gateway_root = _seed_cao_gateway_root_with_stalwart_mailbox(tmp_path)
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.CaoRestClient",
        lambda *args, **kwargs: _FakeCaoRestClient(base_url="http://localhost:9889"),
    )

    class _MalformedStalwartJmapClient:
        def __init__(
            self, *, jmap_url: str, login_identity: str, credential_file: Path, **kwargs: object
        ) -> None:
            self.m_jmap_url = jmap_url

        def status(self) -> dict[str, object]:
            return {"account_id": "acc-1"}

        def validate_binding(self, *, sender_address: str | None = None) -> SimpleNamespace:
            return SimpleNamespace(
                account_id="acc-1",
                identity_id="identity-test",
                sender_address=sender_address,
                api_url=self.m_jmap_url,
            )

        def mark(
            self,
            *,
            message_ref: str,
            read: bool | None,
            answered: bool | None,
            archived: bool | None,
        ) -> dict[str, object]:
            del read, answered, archived
            return {
                "threadId": "thread-1",
                "receivedAt": "2026-03-19T08:00:00Z",
                "subject": "Stalwart unread",
                "preview": "preview",
                "body": "full body",
                "from": [{"email": "sender@agents.localhost", "name": "Sender"}],
                "to": [{"email": "HOUMAO-gpu@agents.localhost"}],
                "cc": [],
                "replyTo": [],
                "attachments": [],
            }

    monkeypatch.setattr(
        "houmao.mailbox.services.StalwartJmapClient",
        _MalformedStalwartJmapClient,
    )
    monkeypatch.setattr(
        "houmao.mailbox.online_authority.StalwartJmapClient", _MalformedStalwartJmapClient
    )
    monkeypatch.setattr(
        "houmao.mailbox.online_binding.StalwartJmapClient", _MalformedStalwartJmapClient
    )

    runtime = GatewayServiceRuntime.from_gateway_root(
        gateway_root=gateway_root,
        host="127.0.0.1",
        port=43123,
    )
    client = gateway_fixture_client(runtime)

    response = client.post(
        "/v1/email/online/mark",
        json=GatewayMailMarkRequestV1(
            message_refs=[_test_ref(tmp_path, "stalwart:mail-1", "online")],
            read=True,
            expected_binding_id=_test_binding_id(tmp_path, "online"),
        ).model_dump(mode="json"),
    )
    assert response.status_code == 502
    assert "mailbox payload is missing `id`" in response.json()["detail"]


def test_gateway_mail_notifier_polls_mailbox_local_state_and_repeats_after_restart(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    gateway_root = _seed_cao_gateway_root(tmp_path, mailbox_enabled=True)
    manifest_path = default_manifest_path(tmp_path, "cao_rest", "cao-rest-1")
    _install_fake_live_mailbox_projection(monkeypatch, manifest_path=manifest_path)
    paths = gateway_paths_from_manifest_path(manifest_path)
    assert paths is not None
    message_id = _deliver_unread_mailbox_message(tmp_path)
    update_mailbox_state(
        tmp_path / "mailbox",
        StateUpdateRequest(
            address="HOUMAO-gpu@agents.localhost",
            message_id=message_id,
            read=True,
            answered=True,
        ),
    )
    fake_client = _FakeCaoRestClient(base_url="http://localhost:9889")
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.CaoRestClient",
        lambda *args, **kwargs: fake_client,
    )
    monkeypatch.setattr(
        GatewayServiceRuntime,
        "_tui_prompt_not_ready_reasons_locked",
        lambda self: [],
    )

    runtime = GatewayServiceRuntime.from_gateway_root(
        gateway_root=gateway_root,
        host="127.0.0.1",
        port=43123,
    )
    runtime.start()
    try:
        status = runtime.put_mail_notifier(
            GatewayMailNotifierPutV1(interval_seconds=1), channel="offline"
        )
        assert status.enabled is True
        assert status.supported is True
        assert status.mode == "any_inbox"

        _wait_until(lambda: len(fake_client.submitted_prompts) >= 2, timeout_seconds=5.0)

        first_prompt = fake_client.submitted_prompts[0][1]
        repeated_prompt = fake_client.submitted_prompts[1][1]
        assert message_id not in first_prompt
        assert message_id not in repeated_prompt
        assert "You have mail in inbox." in first_prompt
        assert "Mode: `any_inbox` - open unarchived inbox mail" in first_prompt
        assert "Additional runtime guidance:" not in first_prompt
        assert "mark only those successfully processed emails read" not in first_prompt
        assert (
            "Mailbox API: `GET /v1/email/status`, `GET /v1/email/offline/messages`, `POST /v1/email/offline/peek|read|reply|send|post|mark|move|archive`."
            in first_prompt
        )
        assert "- `GET http://127.0.0.1:43123/v1/email/status`" not in first_prompt
    finally:
        runtime.shutdown()

    fake_client.submitted_prompts.clear()
    runtime = GatewayServiceRuntime.from_gateway_root(
        gateway_root=gateway_root,
        host="127.0.0.1",
        port=43123,
    )
    runtime.start()
    try:
        _wait_until(lambda: len(fake_client.submitted_prompts) >= 1, timeout_seconds=5.0)
        status = runtime.get_mail_notifier(channel="offline")
        assert status.enabled is True
        assert status.mode == "any_inbox"
        assert status.last_notification_at_utc is not None
    finally:
        runtime.shutdown()

    log_text = (gateway_root / "logs" / "gateway.log").read_text(encoding="utf-8")
    assert "mail notifier enabled" in log_text
    assert "mail notifier enqueued" in log_text
    audit_rows = read_gateway_notifier_audit_records(paths.queue_path)
    enqueued_rows = [row for row in audit_rows if row.outcome == "enqueued"]
    assert enqueued_rows
    assert not any(row.outcome == "dedup_skip" for row in audit_rows)
    assert len(enqueued_rows) >= 2
    assert enqueued_rows[-1].unread_count == 1
    assert enqueued_rows[-1].unread_summary[0].message_ref == _test_ref(
        tmp_path, f"filesystem:{message_id}", "offline", kind="message"
    )
    assert enqueued_rows[-1].enqueued_request_id is not None


def test_gateway_mail_notifier_unread_only_skips_read_unarchived_mail(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    gateway_root = _seed_cao_gateway_root(tmp_path, mailbox_enabled=True)
    manifest_path = default_manifest_path(tmp_path, "cao_rest", "cao-rest-1")
    _install_fake_live_mailbox_projection(monkeypatch, manifest_path=manifest_path)
    paths = gateway_paths_from_manifest_path(manifest_path)
    assert paths is not None
    read_message_id = _deliver_unread_mailbox_message(
        tmp_path,
        message_id="msg-20260316T091000Z-11111111111111111111111111111111",
    )
    update_mailbox_state(
        tmp_path / "mailbox",
        StateUpdateRequest(
            address="HOUMAO-gpu@agents.localhost",
            message_id=read_message_id,
            read=True,
            answered=True,
        ),
    )
    fake_client = _FakeCaoRestClient(base_url="http://localhost:9889")
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.CaoRestClient",
        lambda *args, **kwargs: fake_client,
    )
    monkeypatch.setattr(
        GatewayServiceRuntime,
        "_tui_prompt_not_ready_reasons_locked",
        lambda self: [],
    )

    runtime = GatewayServiceRuntime.from_gateway_root(
        gateway_root=gateway_root,
        host="127.0.0.1",
        port=43123,
    )
    runtime.start()
    try:
        status = runtime.put_mail_notifier(
            GatewayMailNotifierPutV1(interval_seconds=1, mode="unread_only"), channel="offline"
        )
        assert status.enabled is True
        assert status.mode == "unread_only"

        _wait_until(
            lambda: any(
                row.outcome == "empty" and row.unread_count == 0
                for row in read_gateway_notifier_audit_records(paths.queue_path)
            ),
            timeout_seconds=5.0,
        )
        assert fake_client.submitted_prompts == []

        unread_message_id = _deliver_unread_mailbox_message(
            tmp_path,
            message_id="msg-20260316T091100Z-22222222222222222222222222222222",
            created_at_utc="2026-03-16T09:11:00Z",
        )
        _wait_until(lambda: len(fake_client.submitted_prompts) >= 1, timeout_seconds=5.0)
        prompt = fake_client.submitted_prompts[0][1]
        assert "Mode: `unread_only` - unread unarchived inbox mail" in prompt
        assert "Start by listing unread inbox mail for this round." not in prompt
        assert "will not trigger another notification by itself" not in prompt
        assert "mark only those successfully processed emails read" not in prompt
    finally:
        runtime.shutdown()

    audit_rows = read_gateway_notifier_audit_records(paths.queue_path)
    enqueued_rows = [row for row in audit_rows if row.outcome == "enqueued"]
    assert enqueued_rows
    assert enqueued_rows[-1].unread_summary[0].message_ref == _test_ref(
        tmp_path, f"filesystem:{unread_message_id}", "offline", kind="message"
    )


def test_gateway_mail_notifier_local_interactive_waits_for_prompt_ready_posture_and_repeats(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    gateway_root = _seed_local_interactive_gateway_root(tmp_path, mailbox_enabled=True)
    message_id = _deliver_unread_mailbox_message(tmp_path)
    fake_session = _FakeGatewayHeadlessSession(
        tmux_session_name="HOUMAO-local",
        session_id=None,
        backend="local_interactive",
    )
    fake_controller = _FakeGatewayHeadlessController(fake_session)
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.HeadlessInteractiveSession",
        _FakeGatewayHeadlessSession,
    )
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.resume_runtime_session",
        lambda **_kwargs: fake_controller,
    )
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.tmux_session_exists",
        lambda *, session_name: session_name == "HOUMAO-local",
    )
    _FakeGatewayTrackingRuntime.reset()
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.SingleSessionTrackingRuntime",
        _FakeGatewayTrackingRuntime,
    )

    readiness = {"busy": True}

    def _tracking_state(self: _FakeGatewayTrackingRuntime) -> HoumaoTerminalStateResponse:
        state = _sample_gateway_tracked_state(self.m_identity)
        if not readiness["busy"]:
            return state
        return state.model_copy(
            update={
                "surface": state.surface.model_copy(
                    update={"accepting_input": "no", "editing_input": "yes", "ready_posture": "no"}
                ),
                "turn": state.turn.model_copy(update={"phase": "active"}),
                "stability": state.stability.model_copy(update={"stable": False}),
            }
        )

    monkeypatch.setattr(_FakeGatewayTrackingRuntime, "current_state", _tracking_state)

    runtime = GatewayServiceRuntime.from_gateway_root(
        gateway_root=gateway_root,
        host="127.0.0.1",
        port=43123,
    )
    runtime.start()
    try:
        runtime.put_mail_notifier(
            GatewayMailNotifierPutV1(
                interval_seconds=1,
                appendix_text="Prioritize contract notices before FYI updates.\nLeave billing alone.",
            ),
            channel="offline",
        )

        time.sleep(1.3)
        assert fake_session.prompt_calls == []

        readiness["busy"] = False
        _wait_until(lambda: len(fake_session.prompt_calls) >= 1, timeout_seconds=5.0)
        first_prompt = fake_session.prompt_calls[0][0]
        assert message_id not in first_prompt
        assert "Mode: `any_inbox` - open unarchived inbox mail" in first_prompt

        readiness["busy"] = True
        prompt_count = len(fake_session.prompt_calls)
        time.sleep(1.3)
        assert len(fake_session.prompt_calls) == prompt_count

        readiness["busy"] = False
        _wait_until(lambda: len(fake_session.prompt_calls) >= prompt_count + 1, timeout_seconds=5.0)
        repeated_prompt = fake_session.prompt_calls[-1][0]
        assert message_id not in repeated_prompt
        assert "Mode: `any_inbox` - open unarchived inbox mail" in repeated_prompt
    finally:
        runtime.shutdown()

    paths = gateway_paths_from_manifest_path(
        default_manifest_path(tmp_path, "local_interactive", "local-interactive-1")
    )
    assert paths is not None
    audit_rows = read_gateway_notifier_audit_records(paths.queue_path)
    busy_rows = [row for row in audit_rows if row.outcome == "busy_skip"]
    enqueued_rows = [row for row in audit_rows if row.outcome == "enqueued"]
    assert busy_rows
    assert enqueued_rows
    assert len(enqueued_rows) >= 2
    assert not any(row.outcome == "dedup_skip" for row in audit_rows)
    assert any(row.detail is not None and "not prompt-ready" in row.detail for row in busy_rows)
    log_text = paths.log_path.read_text(encoding="utf-8")
    assert "mail notifier poll deferred because the managed session is not prompt-ready" in log_text
    assert "suppressed" not in log_text


def test_gateway_mail_notifier_degraded_local_interactive_enqueues_without_reset(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    gateway_root = _seed_local_interactive_gateway_root(tmp_path, mailbox_enabled=True)
    message_id = _deliver_unread_mailbox_message(tmp_path)
    fake_session = _FakeGatewayHeadlessSession(
        tmux_session_name="HOUMAO-local",
        session_id=None,
        backend="local_interactive",
    )
    fake_controller = _FakeGatewayHeadlessController(fake_session)
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.HeadlessInteractiveSession",
        _FakeGatewayHeadlessSession,
    )
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.resume_runtime_session",
        lambda **_kwargs: fake_controller,
    )
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.tmux_session_exists",
        lambda *, session_name: session_name == "HOUMAO-local",
    )
    _FakeGatewayTrackingRuntime.reset()
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.SingleSessionTrackingRuntime",
        _FakeGatewayTrackingRuntime,
    )

    def _degraded_ready_state(
        self: _FakeGatewayTrackingRuntime,
    ) -> HoumaoTerminalStateResponse:
        state = _sample_gateway_tracked_state(self.m_identity)
        return state.model_copy(update={"chat_context": "degraded"})

    monkeypatch.setattr(_FakeGatewayTrackingRuntime, "current_state", _degraded_ready_state)
    runtime = GatewayServiceRuntime.from_gateway_root(
        gateway_root=gateway_root,
        host="127.0.0.1",
        port=43123,
    )
    runtime.start()
    try:
        runtime.put_mail_notifier(GatewayMailNotifierPutV1(interval_seconds=1), channel="offline")
        _wait_until(lambda: len(fake_session.prompt_calls) >= 1, timeout_seconds=5.0)
    finally:
        runtime.shutdown()

    assert fake_session.prompt_calls[0][0] != "/new"
    assert message_id not in fake_session.prompt_calls[0][0]
    paths = gateway_paths_from_manifest_path(
        default_manifest_path(tmp_path, "local_interactive", "local-interactive-1")
    )
    assert paths is not None
    audit_rows = read_gateway_notifier_audit_records(paths.queue_path)
    enqueued_rows = [row for row in audit_rows if row.outcome == "enqueued"]
    assert enqueued_rows
    assert enqueued_rows[-1].enqueued_request_id is not None
    assert not any(row.outcome == "clean_context_enqueued" for row in audit_rows)


def test_gateway_mail_notifier_degraded_non_codex_tui_enqueues_without_reset(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    gateway_root = _seed_local_interactive_gateway_root(
        tmp_path, tool="claude", mailbox_enabled=True
    )
    _deliver_unread_mailbox_message(tmp_path)
    fake_session = _FakeGatewayHeadlessSession(
        tmux_session_name="HOUMAO-local",
        session_id=None,
        backend="local_interactive",
    )
    fake_controller = _FakeGatewayHeadlessController(fake_session)
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.HeadlessInteractiveSession",
        _FakeGatewayHeadlessSession,
    )
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.resume_runtime_session",
        lambda **_kwargs: fake_controller,
    )
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.tmux_session_exists",
        lambda *, session_name: session_name == "HOUMAO-local",
    )
    _FakeGatewayTrackingRuntime.reset()
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.SingleSessionTrackingRuntime",
        _FakeGatewayTrackingRuntime,
    )

    def _degraded_ready_state(
        self: _FakeGatewayTrackingRuntime,
    ) -> HoumaoTerminalStateResponse:
        state = _sample_gateway_tracked_state(self.m_identity)
        return state.model_copy(update={"chat_context": "degraded"})

    monkeypatch.setattr(_FakeGatewayTrackingRuntime, "current_state", _degraded_ready_state)
    runtime = GatewayServiceRuntime.from_gateway_root(
        gateway_root=gateway_root,
        host="127.0.0.1",
        port=43123,
    )
    runtime.start()
    try:
        runtime.put_mail_notifier(GatewayMailNotifierPutV1(interval_seconds=1), channel="offline")
        _wait_until(lambda: len(fake_session.prompt_calls) >= 1, timeout_seconds=5.0)
    finally:
        runtime.shutdown()

    assert fake_session.prompt_calls[0][0] != "/clear"


def test_gateway_mail_notifier_clear_context_policy_resets_codex_degraded_context(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    gateway_root = _seed_local_interactive_gateway_root(tmp_path, mailbox_enabled=True)
    _deliver_unread_mailbox_message(tmp_path)
    fake_session = _FakeGatewayHeadlessSession(
        tmux_session_name="HOUMAO-local",
        session_id=None,
        backend="local_interactive",
    )
    fake_controller = _FakeGatewayHeadlessController(fake_session)
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.HeadlessInteractiveSession",
        _FakeGatewayHeadlessSession,
    )
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.resume_runtime_session",
        lambda **_kwargs: fake_controller,
    )
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.tmux_session_exists",
        lambda *, session_name: session_name == "HOUMAO-local",
    )
    _FakeGatewayTrackingRuntime.reset()
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.SingleSessionTrackingRuntime",
        _FakeGatewayTrackingRuntime,
    )

    def _degraded_ready_state(
        self: _FakeGatewayTrackingRuntime,
    ) -> HoumaoTerminalStateResponse:
        state = _sample_gateway_tracked_state(self.m_identity)
        return state.model_copy(
            update={
                "chat_context": "degraded",
                "chat_context_diagnostic": HoumaoDegradedChatContextDiagnostic(
                    tool_name="codex",
                    detector_name="codex_tui",
                    detector_version="0.116.x",
                    degraded_error_type="codex_remote_compact_stream_disconnected",
                    message_preview="remote compact stream disconnected",
                ),
            }
        )

    monkeypatch.setattr(_FakeGatewayTrackingRuntime, "current_state", _degraded_ready_state)
    runtime = GatewayServiceRuntime.from_gateway_root(
        gateway_root=gateway_root,
        host="127.0.0.1",
        port=43123,
    )
    runtime.start()
    try:
        runtime.put_mail_notifier(
            GatewayMailNotifierPutV1(interval_seconds=1, context_error_policy="clear_context"),
            channel="offline",
        )
        _wait_until(lambda: len(fake_session.prompt_calls) >= 2, timeout_seconds=5.0)
    finally:
        runtime.shutdown()

    assert fake_session.prompt_calls[0][0] == "/new"
    assert not fake_session.prompt_calls[1][0].startswith("/new")
    paths = gateway_paths_from_manifest_path(
        default_manifest_path(tmp_path, "local_interactive", "local-interactive-1")
    )
    assert paths is not None
    enqueued_rows = [
        row
        for row in read_gateway_notifier_audit_records(paths.queue_path)
        if row.outcome == "enqueued"
    ]
    assert enqueued_rows
    assert enqueued_rows[-1].context_error_policy == "clear_context"
    assert enqueued_rows[-1].context_action_outcome == "clear_context_completed"
    assert enqueued_rows[-1].degraded_tool_name == "codex"
    assert enqueued_rows[-1].degraded_error_type == "codex_remote_compact_stream_disconnected"


def test_gateway_mail_notifier_pre_notification_compacts_codex_before_prompt(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    gateway_root = _seed_local_interactive_gateway_root(tmp_path, mailbox_enabled=True)
    _deliver_unread_mailbox_message(tmp_path)
    fake_session = _FakeGatewayHeadlessSession(
        tmux_session_name="HOUMAO-local",
        session_id=None,
        backend="local_interactive",
    )
    fake_controller = _FakeGatewayHeadlessController(fake_session)
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.HeadlessInteractiveSession",
        _FakeGatewayHeadlessSession,
    )
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.resume_runtime_session",
        lambda **_kwargs: fake_controller,
    )
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.tmux_session_exists",
        lambda *, session_name: session_name == "HOUMAO-local",
    )
    _FakeGatewayTrackingRuntime.reset()
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.SingleSessionTrackingRuntime",
        _FakeGatewayTrackingRuntime,
    )
    runtime = GatewayServiceRuntime.from_gateway_root(
        gateway_root=gateway_root,
        host="127.0.0.1",
        port=43123,
    )
    runtime.start()
    try:
        runtime.put_mail_notifier(
            GatewayMailNotifierPutV1(
                interval_seconds=1,
                pre_notification_context_action="compact",
            ),
            channel="offline",
        )
        _wait_until(lambda: len(fake_session.prompt_calls) >= 2, timeout_seconds=5.0)
    finally:
        runtime.shutdown()

    assert fake_session.prompt_calls[0][0] == "/compact"
    assert not fake_session.prompt_calls[1][0].startswith("/compact")
    paths = gateway_paths_from_manifest_path(
        default_manifest_path(tmp_path, "local_interactive", "local-interactive-1")
    )
    assert paths is not None
    enqueued_rows = [
        row
        for row in read_gateway_notifier_audit_records(paths.queue_path)
        if row.outcome == "enqueued"
    ]
    assert enqueued_rows
    assert enqueued_rows[-1].pre_notification_context_action == "compact"
    assert enqueued_rows[-1].context_action_outcome == "pre_notification_compact_completed"


def test_gateway_mail_notifier_pre_notification_compaction_does_not_repeat_for_unchanged_mail(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    gateway_root = _seed_local_interactive_gateway_root(tmp_path, mailbox_enabled=True)
    message_id = _deliver_unread_mailbox_message(tmp_path)
    fake_session = _FakeGatewayHeadlessSession(
        tmux_session_name="HOUMAO-local",
        session_id=None,
        backend="local_interactive",
    )
    fake_controller = _FakeGatewayHeadlessController(fake_session)
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.HeadlessInteractiveSession",
        _FakeGatewayHeadlessSession,
    )
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.resume_runtime_session",
        lambda **_kwargs: fake_controller,
    )
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.tmux_session_exists",
        lambda *, session_name: session_name == "HOUMAO-local",
    )
    _FakeGatewayTrackingRuntime.reset()
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.SingleSessionTrackingRuntime",
        _FakeGatewayTrackingRuntime,
    )
    runtime = GatewayServiceRuntime.from_gateway_root(
        gateway_root=gateway_root,
        host="127.0.0.1",
        port=43123,
    )
    paths = gateway_paths_from_manifest_path(
        default_manifest_path(tmp_path, "local_interactive", "local-interactive-1")
    )
    assert paths is not None
    runtime.start()
    try:
        runtime.put_mail_notifier(
            GatewayMailNotifierPutV1(
                interval_seconds=1,
                pre_notification_context_action="compact",
            ),
            channel="offline",
        )
        _wait_until(
            lambda: sum(1 for prompt, _ in fake_session.prompt_calls if prompt != "/compact") >= 2,
            timeout_seconds=7.0,
        )
    finally:
        runtime.shutdown()

    compact_prompts = [prompt for prompt, _ in fake_session.prompt_calls if prompt == "/compact"]
    notifier_prompts = [prompt for prompt, _ in fake_session.prompt_calls if prompt != "/compact"]
    assert compact_prompts == ["/compact"]
    assert len(notifier_prompts) >= 2
    assert sum(1 for note in _FakeGatewayTrackingRuntime.m_prompt_notes if note == "/compact") == 1
    assert (
        len([note for note in _FakeGatewayTrackingRuntime.m_prompt_notes if note != "/compact"])
        >= 2
    )
    record = read_gateway_mail_notifier_record(
        paths.queue_path, scope_key=_test_scope_key(tmp_path, "offline")
    )
    assert record.compacted_eligible_message_refs == (
        _test_ref(tmp_path, f"filesystem:{message_id}"),
    )
    enqueued_rows = [
        row
        for row in read_gateway_notifier_audit_records(paths.queue_path)
        if row.outcome == "enqueued"
    ]
    assert len(enqueued_rows) >= 2
    assert (
        sum(
            1
            for row in enqueued_rows
            if row.context_action_outcome == "pre_notification_compact_completed"
        )
        == 1
    )


def test_gateway_mail_notifier_pre_notification_compaction_runs_once_for_expanded_mail_set(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    gateway_root = _seed_local_interactive_gateway_root(tmp_path, mailbox_enabled=True)
    message_id_a = _deliver_unread_mailbox_message(tmp_path)
    fake_session = _FakeGatewayHeadlessSession(
        tmux_session_name="HOUMAO-local",
        session_id=None,
        backend="local_interactive",
    )
    fake_controller = _FakeGatewayHeadlessController(fake_session)
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.HeadlessInteractiveSession",
        _FakeGatewayHeadlessSession,
    )
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.resume_runtime_session",
        lambda **_kwargs: fake_controller,
    )
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.tmux_session_exists",
        lambda *, session_name: session_name == "HOUMAO-local",
    )
    _FakeGatewayTrackingRuntime.reset()
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.SingleSessionTrackingRuntime",
        _FakeGatewayTrackingRuntime,
    )
    runtime = GatewayServiceRuntime.from_gateway_root(
        gateway_root=gateway_root,
        host="127.0.0.1",
        port=43123,
    )
    paths = gateway_paths_from_manifest_path(
        default_manifest_path(tmp_path, "local_interactive", "local-interactive-1")
    )
    assert paths is not None
    runtime.start()
    try:
        runtime.put_mail_notifier(
            GatewayMailNotifierPutV1(
                interval_seconds=1,
                pre_notification_context_action="compact",
            ),
            channel="offline",
        )
        _wait_until(lambda: len(fake_session.prompt_calls) >= 2, timeout_seconds=5.0)
        message_id_b = _deliver_unread_mailbox_message(
            tmp_path,
            message_id="msg-20260316T090100Z-b1c2d3e4f5a64798aabbccddeeff0022",
            created_at_utc="2026-03-16T09:01:00Z",
            subject="Gateway unread reminder two",
        )
        _wait_until(
            lambda: sum(1 for prompt, _ in fake_session.prompt_calls if prompt != "/compact") >= 3,
            timeout_seconds=8.0,
        )
    finally:
        runtime.shutdown()

    compact_prompts = [prompt for prompt, _ in fake_session.prompt_calls if prompt == "/compact"]
    assert compact_prompts == ["/compact", "/compact"]
    record = read_gateway_mail_notifier_record(
        paths.queue_path, scope_key=_test_scope_key(tmp_path, "offline")
    )
    assert record.compacted_eligible_message_refs == tuple(
        sorted(
            (
                _test_ref(tmp_path, f"filesystem:{message_id_a}"),
                _test_ref(tmp_path, f"filesystem:{message_id_b}"),
            )
        )
    )
    enqueued_rows = [
        row
        for row in read_gateway_notifier_audit_records(paths.queue_path)
        if row.outcome == "enqueued"
    ]
    assert len(enqueued_rows) >= 3
    assert (
        sum(
            1
            for row in enqueued_rows
            if row.context_action_outcome == "pre_notification_compact_completed"
        )
        == 2
    )


def test_gateway_mail_notifier_rejects_pre_notification_compact_for_non_codex_tui(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    gateway_root = _seed_local_interactive_gateway_root(
        tmp_path, tool="claude", mailbox_enabled=True
    )
    fake_session = _FakeGatewayHeadlessSession(
        tmux_session_name="HOUMAO-local",
        session_id=None,
        backend="local_interactive",
    )
    fake_controller = _FakeGatewayHeadlessController(fake_session)
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.HeadlessInteractiveSession",
        _FakeGatewayHeadlessSession,
    )
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.resume_runtime_session",
        lambda **_kwargs: fake_controller,
    )
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.tmux_session_exists",
        lambda *, session_name: session_name == "HOUMAO-local",
    )
    _FakeGatewayTrackingRuntime.reset()
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.SingleSessionTrackingRuntime",
        _FakeGatewayTrackingRuntime,
    )
    runtime = GatewayServiceRuntime.from_gateway_root(
        gateway_root=gateway_root,
        host="127.0.0.1",
        port=43123,
    )
    runtime.start()
    try:
        with pytest.raises(HTTPException) as exc_info:
            runtime.put_mail_notifier(
                GatewayMailNotifierPutV1(
                    interval_seconds=1,
                    pre_notification_context_action="compact",
                ),
                channel="offline",
            )
    finally:
        runtime.shutdown()

    assert exc_info.value.status_code == 422
    assert "Codex TUI" in str(exc_info.value.detail)


def test_gateway_mail_notifier_pre_notification_compaction_failure_is_audited(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    gateway_root = _seed_local_interactive_gateway_root(tmp_path, mailbox_enabled=True)
    _deliver_unread_mailbox_message(tmp_path)
    fake_session = _FakeGatewayHeadlessSession(
        tmux_session_name="HOUMAO-local",
        session_id=None,
        backend="local_interactive",
    )
    fake_controller = _FakeGatewayHeadlessController(fake_session)
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.HeadlessInteractiveSession",
        _FakeGatewayHeadlessSession,
    )
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.resume_runtime_session",
        lambda **_kwargs: fake_controller,
    )
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.tmux_session_exists",
        lambda *, session_name: session_name == "HOUMAO-local",
    )
    _FakeGatewayTrackingRuntime.reset()
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.SingleSessionTrackingRuntime",
        _FakeGatewayTrackingRuntime,
    )
    runtime = GatewayServiceRuntime.from_gateway_root(
        gateway_root=gateway_root,
        host="127.0.0.1",
        port=43123,
    )

    def _fail_compaction(*, lock_held: bool = False) -> object:
        del lock_held
        raise gateway_service_module.GatewayError("compact failed")

    monkeypatch.setattr(runtime, "_dispatch_tui_compaction_only", _fail_compaction)
    paths = gateway_paths_from_manifest_path(
        default_manifest_path(tmp_path, "local_interactive", "local-interactive-1")
    )
    assert paths is not None
    runtime.start()
    try:
        runtime.put_mail_notifier(
            GatewayMailNotifierPutV1(
                interval_seconds=1,
                pre_notification_context_action="compact",
            ),
            channel="offline",
        )
        _wait_until(
            lambda: any(
                row.outcome == "pre_notification_context_error"
                for row in read_gateway_notifier_audit_records(paths.queue_path)
            ),
            timeout_seconds=5.0,
        )
    finally:
        runtime.shutdown()

    assert fake_session.prompt_calls == []
    audit_rows = read_gateway_notifier_audit_records(paths.queue_path)
    failure_rows = [row for row in audit_rows if row.outcome == "pre_notification_context_error"]
    assert failure_rows
    assert failure_rows[-1].pre_notification_context_action == "compact"
    assert failure_rows[-1].context_action_outcome == "pre_notification_compact_failed"
    assert failure_rows[-1].detail == "compact failed"


def test_gateway_mail_notifier_clear_context_recovery_failure_is_audited(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    gateway_root = _seed_local_interactive_gateway_root(tmp_path, mailbox_enabled=True)
    _deliver_unread_mailbox_message(tmp_path)
    fake_session = _FakeGatewayHeadlessSession(
        tmux_session_name="HOUMAO-local",
        session_id=None,
        backend="local_interactive",
    )
    fake_controller = _FakeGatewayHeadlessController(fake_session)
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.HeadlessInteractiveSession",
        _FakeGatewayHeadlessSession,
    )
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.resume_runtime_session",
        lambda **_kwargs: fake_controller,
    )
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.tmux_session_exists",
        lambda *, session_name: session_name == "HOUMAO-local",
    )
    _FakeGatewayTrackingRuntime.reset()
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.SingleSessionTrackingRuntime",
        _FakeGatewayTrackingRuntime,
    )

    def _degraded_ready_state(
        self: _FakeGatewayTrackingRuntime,
    ) -> HoumaoTerminalStateResponse:
        state = _sample_gateway_tracked_state(self.m_identity)
        return state.model_copy(
            update={
                "chat_context": "degraded",
                "chat_context_diagnostic": HoumaoDegradedChatContextDiagnostic(
                    tool_name="codex",
                    detector_name="codex_tui",
                    detector_version="0.116.x",
                    degraded_error_type="codex_remote_compact_server_error",
                    message_preview="remote compact server error",
                ),
            }
        )

    monkeypatch.setattr(_FakeGatewayTrackingRuntime, "current_state", _degraded_ready_state)
    runtime = GatewayServiceRuntime.from_gateway_root(
        gateway_root=gateway_root,
        host="127.0.0.1",
        port=43123,
    )

    def _fail_reset(*, lock_held: bool = False) -> object:
        del lock_held
        raise gateway_service_module.GatewayError("reset failed")

    monkeypatch.setattr(runtime, "_dispatch_tui_context_reset_only", _fail_reset)
    paths = gateway_paths_from_manifest_path(
        default_manifest_path(tmp_path, "local_interactive", "local-interactive-1")
    )
    assert paths is not None
    runtime.start()
    try:
        runtime.put_mail_notifier(
            GatewayMailNotifierPutV1(interval_seconds=1, context_error_policy="clear_context"),
            channel="offline",
        )
        _wait_until(
            lambda: any(
                row.outcome == "context_recovery_error"
                for row in read_gateway_notifier_audit_records(paths.queue_path)
            ),
            timeout_seconds=5.0,
        )
    finally:
        runtime.shutdown()

    assert fake_session.prompt_calls == []
    audit_rows = read_gateway_notifier_audit_records(paths.queue_path)
    failure_rows = [row for row in audit_rows if row.outcome == "context_recovery_error"]
    assert failure_rows
    assert failure_rows[-1].context_error_policy == "clear_context"
    assert failure_rows[-1].context_action_outcome == "clear_context_failed"
    assert failure_rows[-1].degraded_tool_name == "codex"
    assert failure_rows[-1].degraded_error_type == "codex_remote_compact_server_error"
    assert failure_rows[-1].detail == "reset failed"


def test_gateway_mail_notifier_persistent_degraded_context_enqueues_without_mutating_mailbox_state(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    gateway_root = _seed_local_interactive_gateway_root(tmp_path, mailbox_enabled=True)
    message_id = _deliver_unread_mailbox_message(tmp_path)
    fake_session = _FakeGatewayHeadlessSession(
        tmux_session_name="HOUMAO-local",
        session_id=None,
        backend="local_interactive",
    )
    fake_controller = _FakeGatewayHeadlessController(fake_session)
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.HeadlessInteractiveSession",
        _FakeGatewayHeadlessSession,
    )
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.resume_runtime_session",
        lambda **_kwargs: fake_controller,
    )
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.tmux_session_exists",
        lambda *, session_name: session_name == "HOUMAO-local",
    )
    _FakeGatewayTrackingRuntime.reset()
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.SingleSessionTrackingRuntime",
        _FakeGatewayTrackingRuntime,
    )

    def _always_degraded(
        self: _FakeGatewayTrackingRuntime,
    ) -> HoumaoTerminalStateResponse:
        state = _sample_gateway_tracked_state(self.m_identity)
        return state.model_copy(update={"chat_context": "degraded"})

    monkeypatch.setattr(_FakeGatewayTrackingRuntime, "current_state", _always_degraded)
    mailbox_root = tmp_path / "mailbox"
    runtime = GatewayServiceRuntime.from_gateway_root(
        gateway_root=gateway_root,
        host="127.0.0.1",
        port=43123,
    )
    paths = gateway_paths_from_manifest_path(
        default_manifest_path(tmp_path, "local_interactive", "local-interactive-1")
    )
    assert paths is not None
    runtime.start()
    try:
        runtime.put_mail_notifier(GatewayMailNotifierPutV1(interval_seconds=1), channel="offline")
        _wait_until(
            lambda: any(
                row.outcome == "enqueued"
                for row in read_gateway_notifier_audit_records(paths.queue_path)
            ),
            timeout_seconds=5.0,
        )
    finally:
        runtime.shutdown()

    audit_rows = read_gateway_notifier_audit_records(paths.queue_path)
    enqueued_rows = [row for row in audit_rows if row.outcome == "enqueued"]
    assert enqueued_rows
    assert enqueued_rows[-1].enqueued_request_id is not None
    assert not any(row.outcome == "clean_context_enqueued" for row in audit_rows)
    with sqlite3.connect(paths.queue_path) as connection:
        queued_payload = connection.execute(
            "SELECT payload_json FROM gateway_requests WHERE request_id = ?",
            (enqueued_rows[-1].enqueued_request_id,),
        ).fetchone()
    assert queued_payload is not None
    payload = json.loads(queued_payload[0])
    assert set(payload) == {"prompt"}
    assert not str(payload["prompt"]).startswith("/new")
    local_sqlite_path = resolve_active_mailbox_local_sqlite_path(
        mailbox_root,
        address="HOUMAO-gpu@agents.localhost",
    )
    with sqlite3.connect(local_sqlite_path) as connection:
        state_row = connection.execute(
            "SELECT is_read FROM message_state WHERE message_id = ?",
            (message_id,),
        ).fetchone()
    assert state_row is None or state_row == (0,)


@pytest.mark.parametrize("tool", ["claude", "dsh"])
def test_gateway_mail_notifier_headless_uses_current_context_without_clean_context_selector(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    tool: str,
) -> None:
    gateway_root = _seed_headless_gateway_root(tmp_path, tool=tool)
    _deliver_unread_mailbox_message(
        tmp_path,
        recipient_principal_id=derive_agent_id_from_name("HOUMAO-headless"),
        recipient_address="HOUMAO-headless@agents.localhost",
    )
    backend = "dsh_headless" if tool == "dsh" else "claude_headless"
    fake_session = _FakeGatewayHeadlessSession(backend=backend)
    fake_controller = _FakeGatewayHeadlessController(fake_session)
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.HeadlessInteractiveSession",
        _FakeGatewayHeadlessSession,
    )
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.resume_runtime_session",
        lambda **_kwargs: fake_controller,
    )
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.tmux_session_exists",
        lambda **_kwargs: True,
    )
    with sqlite3.connect(tmp_path / "mailbox" / "index.sqlite") as connection:
        registration = connection.execute(
            "SELECT registration_id FROM mailbox_registrations WHERE address=? AND status='active'",
            ("HOUMAO-headless@agents.localhost",),
        ).fetchone()
    assert registration is not None
    mailbox = FilesystemMailboxResolvedConfig(
        transport="filesystem",
        principal_id=derive_agent_id_from_name("HOUMAO-headless"),
        address="HOUMAO-headless@agents.localhost",
        filesystem_root=(tmp_path / "mailbox").resolve(),
        bindings_version="offline-test-revision",
        agent_id=derive_agent_id_from_name("HOUMAO-headless"),
        binding_id=str(registration[0]),
    )
    runtime = GatewayServiceRuntime.from_gateway_root(
        gateway_root=gateway_root,
        host="127.0.0.1",
        port=43123,
    )
    from houmao.agents.realm_controller.manifest import (
        load_session_manifest,
        mutate_session_mailbox_binding,
    )

    assert runtime.m_manifest_path is not None
    stored = load_session_manifest(runtime.m_manifest_path).payload
    mutate_session_mailbox_binding(
        runtime.m_manifest_path,
        channel="offline",
        expected_revision=stored["launch_plan"]["mailboxes"]["offline"]["revision"],
        binding=mailbox,
        agent_id=stored["agent_id"],
        session_id=stored["runtime"]["session_id"],
    )
    monkeypatch.setattr(
        runtime, "_require_live_notifier_mailbox_config_locked", lambda *, channel: mailbox
    )
    monkeypatch.setattr(runtime, "_load_mailbox_config", lambda *, channel: mailbox)
    runtime.start()
    try:
        runtime.put_mail_notifier(GatewayMailNotifierPutV1(interval_seconds=1), channel="offline")
        assert fake_session.started_event.wait(timeout=5.0)
        _wait_until(lambda: len(fake_session.prompt_calls) >= 2, timeout_seconds=5.0)
    finally:
        runtime.shutdown()

    assert fake_session.session_selections
    assert getattr(fake_session.session_selections[0], "mode", None) != "new"
    paths = gateway_paths_from_manifest_path(
        default_manifest_path(tmp_path, backend, f"{tool}-headless-1")
    )
    assert paths is not None
    audit_rows = read_gateway_notifier_audit_records(paths.queue_path)
    assert any(row.outcome == "enqueued" for row in audit_rows)
    assert not any(row.outcome == "clean_context_enqueued" for row in audit_rows)


def test_gateway_mail_notifier_renders_gateway_bootstrap_prompt_with_houmao_gateway_skill(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    gateway_root = _seed_cao_gateway_root(tmp_path, mailbox_enabled=True)
    manifest_path = default_manifest_path(tmp_path, "cao_rest", "cao-rest-1")
    _install_fake_live_mailbox_projection(monkeypatch, manifest_path=manifest_path)
    paths = gateway_paths_from_manifest_path(manifest_path)
    assert paths is not None
    install_runtime_mailbox_system_skills_for_tool(tool="codex", home_path=tmp_path / "home")
    first_message_id = _deliver_unread_mailbox_message(
        tmp_path,
        message_id="msg-20260316T090000Z-11111111111111111111111111111111",
        created_at_utc="2026-03-16T09:00:00Z",
        subject="Gateway unread reminder one",
        body_markdown="TOP-SECRET-ONE\n",
    )
    second_message_id = _deliver_unread_mailbox_message(
        tmp_path,
        message_id="msg-20260316T090100Z-22222222222222222222222222222222",
        created_at_utc="2026-03-16T09:01:00Z",
        subject="Gateway unread reminder two",
        body_markdown="TOP-SECRET-TWO\n",
    )
    fake_client = _FakeCaoRestClient(base_url="http://localhost:9889")
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.CaoRestClient",
        lambda *args, **kwargs: fake_client,
    )
    monkeypatch.setattr(
        GatewayServiceRuntime,
        "_tui_prompt_not_ready_reasons_locked",
        lambda self: [],
    )

    runtime = GatewayServiceRuntime.from_gateway_root(
        gateway_root=gateway_root,
        host="127.0.0.1",
        port=43123,
    )
    runtime.start()
    try:
        runtime.put_mail_notifier(
            GatewayMailNotifierPutV1(
                interval_seconds=1,
                appendix_text="Prioritize contract notices before FYI updates.\nLeave billing alone.",
            ),
            channel="offline",
        )

        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline and not fake_client.submitted_prompts:
            time.sleep(0.05)

        assert len(fake_client.submitted_prompts) == 1
        prompt = fake_client.submitted_prompts[0][1]
        assert first_message_id not in prompt
        assert second_message_id not in prompt
        assert "Unread email summaries in the current snapshot:" not in prompt
        assert prompt.index("You have mail in inbox.") < prompt.index(
            "$houmao-agent-entrypoint process-emails-via-gateway http://127.0.0.1:43123"
        )
        assert "Mode: `any_inbox` - open unarchived inbox mail" in prompt
        assert "Choose which email or emails are relevant to process" not in prompt
        assert "thread_ref: filesystem:" not in prompt
        assert "from: HOUMAO-sender@agents.localhost" not in prompt
        assert "subject: Gateway unread reminder one" not in prompt
        assert "subject: Gateway unread reminder two" not in prompt
        assert "TOP-SECRET-ONE" not in prompt
        assert "TOP-SECRET-TWO" not in prompt
        assert "Nominated unread target" not in prompt
        assert "Remaining unread after this target" not in prompt
        assert "Use the installed Houmao email-processing skill" not in prompt
        assert "In Codex this Houmao skill is installed natively." not in prompt
        assert (
            "$houmao-agent-entrypoint process-emails-via-gateway http://127.0.0.1:43123" in prompt
        )
        assert (
            "Static sibling routing is installed: let the public agent entrypoint delegate "
            "to the `houmao-shared-routines` sibling, which loads only the selected "
            "parent-scoped child."
        ) in prompt
        assert "not as a registered slash skill" not in prompt
        assert "`/houmao-process-emails-via-gateway` lookup" not in prompt
        assert "Use the installed Houmao mailbox gateway skill" not in prompt
        assert "lower-level Houmao mailbox communication skill" not in prompt
        assert "Ordinary mailbox details: `houmao-agent-entrypoint agent-email-comms`." in prompt
        assert "Do not inspect the current project or runtime home for skill files." not in prompt
        assert "skills/mailbox/houmao-process-emails-via-gateway/SKILL.md" not in prompt
        assert "skills/mailbox/houmao-agent-email-comms/SKILL.md" not in prompt
        assert "skills/houmao-process-emails-via-gateway/SKILL.md" not in prompt
        assert "skills/houmao-agent-email-comms/SKILL.md" not in prompt
        assert "pixi run houmao-mgr agents self mail resolve-live" not in prompt
        assert "http://127.0.0.1:43123" in prompt
        assert (
            "Mailbox API: `GET /v1/email/status`, `GET /v1/email/offline/messages`, `POST /v1/email/offline/peek|read|reply|send|post|mark|move|archive`."
            in prompt
        )
        assert (
            "Additional runtime guidance:\n"
            "Prioritize contract notices before FYI updates.\n"
            "Leave billing alone." in prompt
        )
        assert "- `GET http://127.0.0.1:43123/v1/email/status`" not in prompt
        assert "- `POST http://127.0.0.1:43123/v1/email/offline/archive`" not in prompt
        assert "curl -sS -X POST" not in prompt
        assert "Houmao mailbox skills are not installed for this session." not in prompt
        assert "python -m houmao.agents.mailbox_runtime_support" not in prompt
        assert "deliver_message.py" not in prompt
        assert "update_mailbox_state.py" not in prompt
    finally:
        runtime.shutdown()

    audit_rows = read_gateway_notifier_audit_records(paths.queue_path)
    enqueued_rows = [row for row in audit_rows if row.outcome == "enqueued"]
    assert enqueued_rows
    latest_row = enqueued_rows[-1]
    assert latest_row.unread_count == 2
    assert [item.message_ref for item in latest_row.unread_summary] == [
        _test_ref(tmp_path, f"filesystem:{first_message_id}"),
        _test_ref(tmp_path, f"filesystem:{second_message_id}"),
    ]


@pytest.mark.parametrize(
    ("tool", "expected_invocation"),
    [
        (
            "claude",
            "/houmao-agent-entrypoint process-emails-via-gateway http://127.0.0.1:43123",
        ),
        (
            "kimi",
            "Use `houmao-agent-entrypoint process-emails-via-gateway` with the gateway "
            "above for this round, channel=offline",
        ),
    ],
)
def test_gateway_mail_notifier_renders_tool_native_skill_invocation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    tool: str,
    expected_invocation: str,
) -> None:
    gateway_root = _seed_cao_gateway_root(tmp_path, mailbox_enabled=True, tool=tool)
    manifest_path = default_manifest_path(tmp_path, "cao_rest", "cao-rest-1")
    _install_fake_live_mailbox_projection(monkeypatch, manifest_path=manifest_path)
    install_runtime_mailbox_system_skills_for_tool(tool=tool, home_path=tmp_path / "home")
    _deliver_unread_mailbox_message(tmp_path)
    fake_client = _FakeCaoRestClient(base_url="http://localhost:9889")
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.CaoRestClient",
        lambda *args, **kwargs: fake_client,
    )
    monkeypatch.setattr(
        GatewayServiceRuntime,
        "_tui_prompt_not_ready_reasons_locked",
        lambda self: [],
    )

    runtime = GatewayServiceRuntime.from_gateway_root(
        gateway_root=gateway_root,
        host="127.0.0.1",
        port=43123,
    )
    runtime.start()
    try:
        runtime.put_mail_notifier(GatewayMailNotifierPutV1(interval_seconds=1), channel="offline")

        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline and not fake_client.submitted_prompts:
            time.sleep(0.05)

        assert len(fake_client.submitted_prompts) == 1
        prompt = fake_client.submitted_prompts[0][1]
        assert "standalone slash-skill line above invokes" not in prompt
        assert expected_invocation in prompt
        assert (
            "Static sibling routing is installed: let the public agent entrypoint delegate "
            "to the `houmao-shared-routines` sibling, which loads only the selected "
            "parent-scoped child."
        ) in prompt
        assert "Ordinary mailbox details: `houmao-agent-entrypoint agent-email-comms`." in prompt
        assert "Do not inspect the current project or runtime home for skill files." not in prompt
        assert "skills/houmao-process-emails-via-gateway/SKILL.md" not in prompt
        assert "skills/houmao-agent-email-comms/SKILL.md" not in prompt
        assert "skills/mailbox/houmao-process-emails-via-gateway/SKILL.md" not in prompt
        assert "skills/mailbox/houmao-agent-email-comms/SKILL.md" not in prompt
        assert "not as a registered slash skill" not in prompt
    finally:
        runtime.shutdown()


@pytest.mark.parametrize(
    "missing_skill",
    [None, "houmao-agent-entrypoint", "houmao-shared-routines"],
)
def test_gateway_mail_notifier_falls_back_when_required_skill_is_missing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    missing_skill: str | None,
) -> None:
    gateway_root = _seed_cao_gateway_root(tmp_path, mailbox_enabled=True)
    manifest_path = default_manifest_path(tmp_path, "cao_rest", "cao-rest-1")
    _install_fake_live_mailbox_projection(monkeypatch, manifest_path=manifest_path)
    if missing_skill is not None:
        home_path = tmp_path / "home"
        install_runtime_mailbox_system_skills_for_tool(tool="codex", home_path=home_path)
        (home_path / "skills" / missing_skill / "SKILL.md").unlink()
    _deliver_unread_mailbox_message(tmp_path)
    fake_client = _FakeCaoRestClient(base_url="http://localhost:9889")
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.CaoRestClient",
        lambda *args, **kwargs: fake_client,
    )
    monkeypatch.setattr(
        GatewayServiceRuntime,
        "_tui_prompt_not_ready_reasons_locked",
        lambda self: [],
    )

    runtime = GatewayServiceRuntime.from_gateway_root(
        gateway_root=gateway_root,
        host="127.0.0.1",
        port=43123,
    )
    runtime.start()
    try:
        runtime.put_mail_notifier(GatewayMailNotifierPutV1(interval_seconds=1), channel="offline")

        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline and not fake_client.submitted_prompts:
            time.sleep(0.05)

        assert len(fake_client.submitted_prompts) == 1
        prompt = fake_client.submitted_prompts[0][1]
        assert "Houmao mailbox skills are not installed." in prompt
        assert "Use the mailbox API below directly for this round." in prompt
        assert "pixi run houmao-mgr agents self mail resolve-live" not in prompt
        assert "http://127.0.0.1:43123" in prompt
        assert (
            "Mailbox API: `GET /v1/email/status`, `GET /v1/email/offline/messages`, `POST /v1/email/offline/peek|read|reply|send|post|mark|move|archive`."
            in prompt
        )
        assert "- `GET http://127.0.0.1:43123/v1/email/status`" not in prompt
        assert "houmao-process-emails-via-gateway" not in prompt
        assert "houmao-agent-email-comms" not in prompt
        assert "houmao-agent-entrypoint" not in prompt
    finally:
        runtime.shutdown()


@pytest.mark.parametrize(
    ("tool", "channel", "missing_root"),
    [
        ("hermes", channel, missing_root)
        for channel in ("offline", "online")
        for missing_root in (None, "houmao-agent-entrypoint", "houmao-shared-routines")
    ]
    + [("dsh", "offline", None)],
)
def test_notifier_routes_through_installed_public_skills(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    tool: str,
    channel: str,
    missing_root: str | None,
) -> None:
    """Render a binding-scoped notifier round with or without both public roots."""

    if channel == "online":
        gateway_root = _seed_cao_gateway_root_with_stalwart_mailbox(tmp_path)
    else:
        gateway_root = _seed_cao_gateway_root(tmp_path, mailbox_enabled=True)
    runtime = GatewayServiceRuntime.from_gateway_root(
        gateway_root=gateway_root, host="127.0.0.1", port=43123
    )
    payload = runtime._load_manifest_payload_for_mailbox_support()
    target = payload.model_copy(
        update={"launch_plan": payload.launch_plan.model_copy(update={"tool": tool})}
    )
    monkeypatch.setattr(runtime, "_load_manifest_payload_for_mailbox_support", lambda: target)

    home = tmp_path / "home"
    install_runtime_mailbox_system_skills_for_tool(tool=tool, home_path=home)
    if missing_root is not None:
        (home / "skills" / missing_root / "SKILL.md").unlink()
    record = GatewayMailNotifierRecord(
        enabled=True,
        interval_seconds=10,
        mode="unread_only",
        appendix_text="",
        context_error_policy="resume",
        pre_notification_context_action="none",
        last_poll_at_utc=None,
        last_notification_at_utc=None,
        last_notified_digest=None,
        compacted_eligible_message_refs=(),
        last_error=None,
    )
    prompt, _ = runtime._build_mail_notifier_prompt(
        mode=record.mode,
        appendix_text=record.appendix_text,
        unread_messages=[],
        record=record,
        channel=channel,
        placement_writable=channel == "offline",
    )

    binding_id = _test_binding_id(tmp_path, channel)
    assert f"Mail channel: {channel}. Expected binding ID: {binding_id}." in prompt
    assert f"POST /v1/email/{channel}/peek|read" in prompt
    assert "SKILL-MAIN.md" not in prompt
    assert "skill_manage" not in prompt
    if tool == "dsh":
        assert "Use `houmao-agent-entrypoint process-emails-via-gateway`" in prompt
        assert "skill_view" not in prompt
    elif missing_root is None:
        assert 'skill_view(name="houmao-agent-entrypoint")' in prompt
        assert "select the `process-emails-via-gateway` route" in prompt
        assert (
            f"http://127.0.0.1:43123 channel={channel} expected_binding_id={binding_id}" in prompt
        )
        assert "delegate to the `houmao-shared-routines` sibling" in prompt
        assert "select `agent-email-comms` on the same public entrypoint" in prompt
    else:
        assert "Use the mailbox API below directly for this round." in prompt
        assert "skill_view" not in prompt
        assert "houmao-agent-entrypoint" not in prompt


@pytest.mark.parametrize("placement_writable", [True, False], ids=["writable", "protected"])
def test_gateway_mail_notifier_stalwart_adapter_defers_then_repeats_for_unchanged_unread_mail(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    placement_writable: bool,
) -> None:
    gateway_root = _seed_cao_gateway_root_with_stalwart_mailbox(tmp_path)
    manifest_path = default_manifest_path(tmp_path, "cao_rest", "cao-rest-1")
    _install_fake_live_mailbox_projection(monkeypatch, manifest_path=manifest_path)

    class _SlowFakeCaoRestClient(_FakeCaoRestClient):
        def send_terminal_input(self, terminal_id: str, message: str) -> CaoSuccessResponse:
            if message == "busy-work":
                time.sleep(1.5)
            return super().send_terminal_input(terminal_id, message)

    from tests.unit.mailbox.fake_notifier_client import (
        FakeNotifierJmapClient,
        install_notifier_client,
    )

    class _StalwartJmapClientForNotifier(FakeNotifierJmapClient):
        def validate_binding(self, *, sender_address: str | None = None) -> ValidatedJmapBinding:
            binding = super().validate_binding(sender_address=sender_address)
            return replace(binding, can_move=placement_writable, can_archive=placement_writable)

    install_notifier_client(monkeypatch, _StalwartJmapClientForNotifier)

    fake_client = _SlowFakeCaoRestClient(base_url="http://localhost:9889")
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.CaoRestClient",
        lambda *args, **kwargs: fake_client,
    )
    monkeypatch.setattr(
        GatewayServiceRuntime,
        "_tui_prompt_not_ready_reasons_locked",
        lambda self: [],
    )
    monkeypatch.setattr(
        GatewayServiceRuntime,
        "_tui_prompt_not_ready_reasons_locked",
        lambda self: [],
    )
    monkeypatch.setattr(
        GatewayServiceRuntime,
        "_tui_prompt_not_ready_reasons_locked",
        lambda self: [],
    )

    runtime = GatewayServiceRuntime.from_gateway_root(
        gateway_root=gateway_root,
        host="127.0.0.1",
        port=43123,
    )
    paths = gateway_paths_from_manifest_path(manifest_path)
    assert paths is not None

    runtime.start()
    try:
        runtime.create_request(
            GatewayRequestCreateV1(
                kind="submit_prompt",
                payload=GatewayRequestPayloadSubmitPromptV1(prompt="busy-work"),
            )
        )
        runtime.put_mail_notifier(GatewayMailNotifierPutV1(interval_seconds=1), channel="online")

        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            audit_rows = read_gateway_notifier_audit_records(paths.queue_path)
            outcomes = {row.outcome for row in audit_rows}
            if (
                "busy_skip" in outcomes
                and len([row for row in audit_rows if row.outcome == "enqueued"]) >= 2
                and len(fake_client.submitted_prompts) >= 3
            ):
                break
            time.sleep(0.05)

        assert fake_client.submitted_prompts[0] == ("term-123", "busy-work")
        assert len(fake_client.submitted_prompts) >= 3
        assert "stalwart:mail-1" not in fake_client.submitted_prompts[1][1]
        assert "stalwart:mail-1" not in fake_client.submitted_prompts[2][1]
        assert (
            "Use the mailbox API below directly for this round."
            in fake_client.submitted_prompts[1][1]
        )
        prompt = fake_client.submitted_prompts[1][1]
        operations = "peek|read|reply|send|mark"
        if placement_writable:
            operations += "|move|archive"
            assert "Archive successfully processed messages" in prompt
        else:
            assert "report completed messages for mailbox-owner filing" in prompt
        assert (
            f"Mailbox API: `GET /v1/email/status`, `GET /v1/email/online/messages`, `POST /v1/email/online/{operations}`."
            in prompt
        )
        assert (
            "- `POST http://127.0.0.1:43123/v1/email/online/archive`"
            not in fake_client.submitted_prompts[1][1]
        )
    finally:
        runtime.shutdown()

    audit_rows = read_gateway_notifier_audit_records(paths.queue_path)
    busy_rows = [row for row in audit_rows if row.outcome == "busy_skip"]
    enqueued_rows = [row for row in audit_rows if row.outcome == "enqueued"]
    assert busy_rows
    assert enqueued_rows
    assert len(enqueued_rows) >= 2
    assert not any(row.outcome == "dedup_skip" for row in audit_rows)
    assert enqueued_rows[-1].unread_summary[0].message_ref == _test_ref(
        tmp_path, "stalwart:mail-1", "online", kind="message"
    )


def test_gateway_mail_notifier_stalwart_adapter_records_poll_errors(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    gateway_root = _seed_cao_gateway_root_with_stalwart_mailbox(tmp_path)
    manifest_path = default_manifest_path(tmp_path, "cao_rest", "cao-rest-1")
    _install_fake_live_mailbox_projection(monkeypatch, manifest_path=manifest_path)

    from tests.unit.mailbox.fake_notifier_client import (
        FakeNotifierJmapClient,
        install_notifier_client,
    )

    class _FailingStalwartJmapClient(FakeNotifierJmapClient):
        def query_metadata_page(self, **kwargs):
            self.method_call_count += 1
            raise StalwartError("simulated stalwart mailbox failure")

    install_notifier_client(monkeypatch, _FailingStalwartJmapClient)

    fake_client = _FakeCaoRestClient(base_url="http://localhost:9889")
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.CaoRestClient",
        lambda *args, **kwargs: fake_client,
    )

    runtime = GatewayServiceRuntime.from_gateway_root(
        gateway_root=gateway_root,
        host="127.0.0.1",
        port=43123,
    )
    paths = gateway_paths_from_manifest_path(manifest_path)
    assert paths is not None

    runtime.start()
    try:
        runtime.put_mail_notifier(GatewayMailNotifierPutV1(interval_seconds=1), channel="online")

        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline:
            audit_rows = read_gateway_notifier_audit_records(paths.queue_path)
            if any(row.outcome == "poll_error" for row in audit_rows):
                break
            time.sleep(0.05)

        status = runtime.get_mail_notifier(channel="online")
        assert status.last_error is not None
        assert "Online observation degraded" in status.last_error
        assert fake_client.submitted_prompts == []
    finally:
        runtime.shutdown()

    audit_rows = read_gateway_notifier_audit_records(paths.queue_path)
    poll_error_rows = [row for row in audit_rows if row.outcome == "poll_error"]
    assert poll_error_rows
    assert poll_error_rows[-1].detail is not None
    assert "Online observation degraded" in poll_error_rows[-1].detail


def test_gateway_mail_notifier_defers_while_busy_and_logs_the_skip(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    gateway_root = _seed_cao_gateway_root(tmp_path, mailbox_enabled=True)
    manifest_path = default_manifest_path(tmp_path, "cao_rest", "cao-rest-1")
    _install_fake_live_mailbox_projection(monkeypatch, manifest_path=manifest_path)
    paths = gateway_paths_from_manifest_path(manifest_path)
    assert paths is not None
    message_id = _deliver_unread_mailbox_message(tmp_path)

    class _SlowFakeCaoRestClient(_FakeCaoRestClient):
        def send_terminal_input(self, terminal_id: str, message: str) -> CaoSuccessResponse:
            if message == "busy-work":
                time.sleep(1.5)
            return super().send_terminal_input(terminal_id, message)

    fake_client = _SlowFakeCaoRestClient(base_url="http://localhost:9889")
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.CaoRestClient",
        lambda *args, **kwargs: fake_client,
    )
    monkeypatch.setattr(
        GatewayServiceRuntime,
        "_tui_prompt_not_ready_reasons_locked",
        lambda self: [],
    )

    runtime = GatewayServiceRuntime.from_gateway_root(
        gateway_root=gateway_root,
        host="127.0.0.1",
        port=43123,
    )
    runtime.start()
    try:
        runtime.create_request(
            GatewayRequestCreateV1(
                kind="submit_prompt",
                payload=GatewayRequestPayloadSubmitPromptV1(prompt="busy-work"),
            )
        )
        runtime.put_mail_notifier(GatewayMailNotifierPutV1(interval_seconds=1), channel="offline")

        deadline = time.monotonic() + 4.5
        while time.monotonic() < deadline and len(fake_client.submitted_prompts) < 2:
            time.sleep(0.05)

        assert fake_client.submitted_prompts[0] == ("term-123", "busy-work")
        assert len(fake_client.submitted_prompts) == 2
        assert message_id not in fake_client.submitted_prompts[1][1]
        assert (
            "Mode: `any_inbox` - open unarchived inbox mail" in fake_client.submitted_prompts[1][1]
        )
    finally:
        runtime.shutdown()

    log_text = (gateway_root / "logs" / "gateway.log").read_text(encoding="utf-8")
    assert "mail notifier poll deferred" in log_text
    audit_rows = read_gateway_notifier_audit_records(paths.queue_path)
    busy_rows = [row for row in audit_rows if row.outcome == "busy_skip"]
    enqueued_rows = [row for row in audit_rows if row.outcome == "enqueued"]
    assert busy_rows
    assert enqueued_rows
    assert any(
        row.active_execution == "running" or (row.queue_depth is not None and row.queue_depth > 0)
        for row in busy_rows
    )
    assert enqueued_rows[-1].unread_summary[0].message_ref == _test_ref(
        tmp_path, f"filesystem:{message_id}", "offline", kind="message"
    )


def test_gateway_mail_notifier_enqueues_when_claude_tracked_surface_is_ready(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    gateway_root = _seed_cao_gateway_root(tmp_path, mailbox_enabled=True, tool="claude")
    manifest_path = default_manifest_path(tmp_path, "cao_rest", "cao-rest-1")
    _install_fake_live_mailbox_projection(monkeypatch, manifest_path=manifest_path)
    paths = gateway_paths_from_manifest_path(manifest_path)
    assert paths is not None
    message_id = _deliver_unread_mailbox_message(tmp_path)
    fake_client = _FakeCaoRestClient(base_url="http://localhost:9889")
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.CaoRestClient",
        lambda *args, **kwargs: fake_client,
    )
    _FakeGatewayTrackingRuntime.reset()
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.SingleSessionTrackingRuntime",
        _FakeGatewayTrackingRuntime,
    )

    def _style_classified_suggestion_ready_state(
        self: _FakeGatewayTrackingRuntime,
    ) -> HoumaoTerminalStateResponse:
        return _sample_gateway_tracked_state(self.m_identity)

    monkeypatch.setattr(
        _FakeGatewayTrackingRuntime,
        "current_state",
        _style_classified_suggestion_ready_state,
    )

    runtime = GatewayServiceRuntime.from_gateway_root(
        gateway_root=gateway_root,
        host="127.0.0.1",
        port=43123,
    )
    runtime.start()
    try:
        runtime.put_mail_notifier(GatewayMailNotifierPutV1(interval_seconds=60), channel="offline")
        runtime._run_notifier_cycle(channel="offline")
        _wait_until(lambda: len(fake_client.submitted_prompts) >= 1, timeout_seconds=5.0)
    finally:
        runtime.shutdown()

    assert _FakeGatewayTrackingRuntime.m_identities[0].tool == "claude"
    prompt = fake_client.submitted_prompts[0][1]
    assert message_id not in prompt
    assert "You have mail in inbox." in prompt

    audit_rows = read_gateway_notifier_audit_records(paths.queue_path)
    enqueued_rows = [row for row in audit_rows if row.outcome == "enqueued"]
    assert enqueued_rows
    assert enqueued_rows[-1].unread_summary[0].message_ref == _test_ref(
        tmp_path, f"filesystem:{message_id}", "offline", kind="message"
    )
    assert not any(row.outcome == "busy_skip" for row in audit_rows)


def test_gateway_mail_notifier_defers_when_claude_tracked_surface_reports_draft(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    gateway_root = _seed_cao_gateway_root(tmp_path, mailbox_enabled=True, tool="claude")
    manifest_path = default_manifest_path(tmp_path, "cao_rest", "cao-rest-1")
    _install_fake_live_mailbox_projection(monkeypatch, manifest_path=manifest_path)
    paths = gateway_paths_from_manifest_path(manifest_path)
    assert paths is not None
    _deliver_unread_mailbox_message(tmp_path)
    fake_client = _FakeCaoRestClient(base_url="http://localhost:9889")
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.CaoRestClient",
        lambda *args, **kwargs: fake_client,
    )
    _FakeGatewayTrackingRuntime.reset()
    monkeypatch.setattr(
        "houmao.agents.realm_controller.gateway_service.SingleSessionTrackingRuntime",
        _FakeGatewayTrackingRuntime,
    )

    def _draft_state(self: _FakeGatewayTrackingRuntime) -> HoumaoTerminalStateResponse:
        state = _sample_gateway_tracked_state(self.m_identity)
        return state.model_copy(
            update={
                "surface": state.surface.model_copy(update={"editing_input": "yes"}),
            }
        )

    monkeypatch.setattr(_FakeGatewayTrackingRuntime, "current_state", _draft_state)

    runtime = GatewayServiceRuntime.from_gateway_root(
        gateway_root=gateway_root,
        host="127.0.0.1",
        port=43123,
    )
    runtime.start()
    try:
        runtime.put_mail_notifier(GatewayMailNotifierPutV1(interval_seconds=60), channel="offline")
        runtime._run_notifier_cycle(channel="offline")
    finally:
        runtime.shutdown()

    assert _FakeGatewayTrackingRuntime.m_identities[0].tool == "claude"
    assert fake_client.submitted_prompts == []

    audit_rows = read_gateway_notifier_audit_records(paths.queue_path)
    busy_rows = [row for row in audit_rows if row.outcome == "busy_skip"]
    assert busy_rows
    assert busy_rows[-1].detail is not None
    assert "surface.editing_input='yes'" in busy_rows[-1].detail
    assert not any(row.outcome == "enqueued" for row in audit_rows)


class _PluginDispatchAdapter:
    """Deterministic native handoff seam with independently controlled completion."""

    def __init__(self, contract: object) -> None:
        self.attach_contract = contract
        self.generation = "generation-one"
        self.live = True
        self.started = threading.Event()
        self.release = threading.Event()
        self.finish = threading.Event()
        self.delivered: list[str] = []
        self.error_before_handoff = False
        self.replace_after_handoff = False

    def inspect_target(self) -> object:
        """Report readiness without manufacturing a dispatch acknowledgement."""

        return gateway_service_module._GatewayTargetState(
            instance_id="unchanged-logical-session",
            connectivity="connected" if self.live else "unavailable",
            terminal_surface_eligibility="ready" if self.live else "unknown",
            prompt_admission_open=self.live,
        )

    def capture_plugin_execution_identity(self) -> tuple[str, ...]:
        """Observe execution generation independently of the stable session ID."""

        if not self.live:
            raise RuntimeError("private native exception")
        return self.generation, "@1", "%1"

    def submit_plugin_event(
        self,
        *,
        prompt: str,
        turn_id: str,
        session_selection: object,
        control: HeadlessDispatchControl,
    ) -> None:
        """Wait at the client boundary, then submit only under a live grant."""

        self.started.set()
        assert self.release.wait(3)
        control.require_allowed()
        if self.error_before_handoff:
            raise RuntimeError("private launch exception")
        self.delivered.append(prompt)
        control.confirm_handoff()
        if self.replace_after_handoff:
            self.generation = "generation-two"
        self.finish.wait(3)

    def cancel_plugin_event(self, control: HeadlessDispatchControl) -> None:
        """Revoke this request without forwarding it to a replacement."""

        control.cancel()
        self.finish.set()


def _plugin_dispatch_runtime(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, tool: str = "claude"
) -> tuple[GatewayServiceRuntime, _PluginDispatchAdapter]:
    """Start the real core with a controlled native adapter and ordinary storage."""

    root = _seed_headless_gateway_root(tmp_path, tool=tool)
    runtime = GatewayServiceRuntime.from_gateway_root(
        gateway_root=root, host="127.0.0.1", port=43123
    )
    adapter = _PluginDispatchAdapter(runtime.m_attach_contract)
    runtime.m_adapter = adapter  # type: ignore[assignment]
    monkeypatch.setattr(runtime, "_prompt_dispatch_mode_locked", lambda **_kwargs: "local_headless")
    runtime.start()
    return runtime, adapter


def _dispatch_test_event(runtime: GatewayServiceRuntime, timeout: float = 1.0) -> object:
    """Send command-looking content through the normal plugin notification port."""

    return runtime.dispatch_plugin_event(
        PluginEvent(source_event_id="source-1", text="/new\n<[Enter]>"),
        instance_id="notifications",
        binding_id="binding-one",
        timeout_seconds=timeout,
        is_active=lambda: True,
    )


@pytest.mark.parametrize("invalidated_by", ["busy", "replacement"])
def test_plugin_dispatch_rechecks_observed_readiness_and_body_identity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, invalidated_by: str
) -> None:
    """An observation reserves nothing and cannot transfer to a replacement body."""

    runtime, adapter = _plugin_dispatch_runtime(tmp_path, monkeypatch)
    try:
        reading = runtime.observe_plugin_prompt_readiness()
        assert reading == (("generation-one", "@1", "%1"), True)
        if invalidated_by == "busy":
            runtime.m_plugin_dispatch_pending = True
            assert runtime.observe_plugin_prompt_readiness() == (reading[0], False)
        else:
            adapter.generation = "generation-two"
        with pytest.raises(PluginDispatchError) as caught:
            runtime.dispatch_plugin_event(
                PluginEvent(source_event_id="old", text="ordinary message"),
                instance_id="notifications",
                binding_id="binding-one",
                timeout_seconds=1.0,
                is_active=lambda: True,
                expected_body_identity=reading[0],
            )
        assert caught.value.error_code == (
            "not_ready" if invalidated_by == "busy" else "body_replaced"
        )
        assert caught.value.dispatch_outcome == "not_sent" and not adapter.started.is_set()
    finally:
        runtime.m_plugin_dispatch_pending = False
        runtime.shutdown()


@pytest.mark.parametrize("tool", ["claude", "dsh"])
def test_plugin_dispatch_waits_for_handoff_but_not_completed_turn(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tool: str
) -> None:
    """A started thread is insufficient; a confirmed native handoff is sufficient."""

    runtime, adapter = _plugin_dispatch_runtime(tmp_path, monkeypatch, tool=tool)
    results: list[object] = []
    sender = threading.Thread(target=lambda: results.append(_dispatch_test_event(runtime)))
    sender.start()
    try:
        assert adapter.started.wait(1)
        assert results == []
        assert adapter.delivered == []
        adapter.release.set()
        sender.join(1)
        assert not sender.is_alive()
        assert results[0].disposition == "dispatched"
        assert results[0].source_event_id == "source-1"
        assert runtime.m_direct_prompt_thread is not None
        assert runtime.m_direct_prompt_thread.is_alive()
        assert runtime.status().active_execution == "running"
        assert runtime.status().queue_depth == 0
        prompt = adapter.delivered[0]
        assert prompt.startswith("External service notification.")
        assert json.loads(prompt.split("\n", 1)[1])["event"]["text"] == "/new\n<[Enter]>"
        with sqlite3.connect(runtime.m_paths.queue_path) as connection:
            assert connection.execute("SELECT COUNT(*) FROM gateway_requests").fetchone()[0] == 0
    finally:
        adapter.release.set()
        adapter.finish.set()
        sender.join(2)
        runtime.shutdown()


@pytest.mark.parametrize("failure", ["death", "replacement", "launch", "timeout", "after_handoff"])
@pytest.mark.parametrize("tool", ["claude", "dsh"])
def test_plugin_failed_attempt_never_dispatches_after_recovery(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failure: str, tool: str
) -> None:
    """An unsuccessful request cannot later reach a ready or replacement body."""

    runtime, adapter = _plugin_dispatch_runtime(tmp_path, monkeypatch, tool=tool)
    errors: list[PluginDispatchError] = []

    def send() -> None:
        """Capture the typed request failure in the sender thread."""

        try:
            _dispatch_test_event(runtime, 0.15 if failure == "timeout" else 1.0)
        except PluginDispatchError as error:
            errors.append(error)

    sender = threading.Thread(target=send)
    sender.start()
    try:
        assert adapter.started.wait(1)
        if failure == "death":
            adapter.live = False
        elif failure == "replacement":
            adapter.generation = "generation-two"
        elif failure == "launch":
            adapter.error_before_handoff = True
        elif failure == "after_handoff":
            adapter.replace_after_handoff = True
        if failure != "timeout":
            adapter.release.set()
        sender.join(2)
        assert not sender.is_alive()
        assert len(errors) == 1
        error = errors[0]
        assert error.status_code == 503
        assert error.retryable is True
        assert error.source_event_id == "source-1"
        assert error.dispatch_outcome == "unknown"
        assert "private" not in str(error)
        before = len(adapter.delivered)
        adapter.live = True
        adapter.error_before_handoff = False
        adapter.replace_after_handoff = False
        adapter.release.set()
        adapter.finish.set()
        _wait_until(lambda: runtime.m_direct_prompt_thread is None)
        assert len(adapter.delivered) == before
        # Only a new sender request is allowed to try again.
        result = _dispatch_test_event(runtime)
        assert result.disposition == "dispatched"
        assert len(adapter.delivered) == before + 1
        assert runtime.status().queue_depth == 0
    finally:
        adapter.release.set()
        adapter.finish.set()
        sender.join(2)
        runtime.shutdown()


@pytest.mark.parametrize("tool", ["claude", "dsh"])
def test_plugin_busy_request_is_immediate_and_is_not_queued(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tool: str
) -> None:
    """Concurrent sender attempts fail while a confirmed headless turn runs."""

    runtime, adapter = _plugin_dispatch_runtime(tmp_path, monkeypatch, tool=tool)
    adapter.release.set()
    try:
        _dispatch_test_event(runtime)
        with pytest.raises(PluginDispatchError) as caught:
            _dispatch_test_event(runtime)
        assert caught.value.status_code == 409
        assert caught.value.dispatch_outcome == "not_sent"
        assert len(adapter.delivered) == 1
        assert runtime.status().queue_depth == 0
    finally:
        adapter.finish.set()
        runtime.shutdown()


@pytest.mark.parametrize("text", [" ", "x" * 65536])
def test_plugin_invalid_input_is_permanent_and_never_reaches_body(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, text: str
) -> None:
    """Reject invalid and oversized messages before allocating any attempt."""

    runtime, adapter = _plugin_dispatch_runtime(tmp_path, monkeypatch)
    try:
        with pytest.raises(PluginDispatchError) as caught:
            runtime.dispatch_plugin_event(
                PluginEvent(source_event_id="bad", text=text),
                instance_id="notifications",
                binding_id="binding-one",
                timeout_seconds=1.0,
                is_active=lambda: True,
            )
        assert caught.value.status_code == 422
        assert caught.value.retryable is False
        assert not adapter.started.is_set()
    finally:
        runtime.shutdown()


@pytest.mark.parametrize(
    "state_options",
    [
        {"pending_input": "yes"},
        {"pending_input": "unknown"},
        {"stable": False},
        {"editing_input": "yes"},
        {"accepting_input": "no", "ready_posture": "no", "turn_phase": "active"},
    ],
)
def test_plugin_uses_existing_tui_ready_only_gates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, state_options: dict[str, object]
) -> None:
    """Provider pending input and uncertain readiness remain immediate refusals."""

    runtime, _client, fake_session = _local_interactive_prompt_control_harness(
        monkeypatch=monkeypatch,
        tmp_path=tmp_path,
        current_state=lambda identity: _sample_gateway_tracked_state_variant(
            identity, **state_options
        ),
    )
    runtime.start()
    try:
        with pytest.raises(PluginDispatchError) as caught:
            _dispatch_test_event(runtime)
        assert caught.value.status_code == 409
        assert caught.value.retryable is True
        assert not fake_session.started_event.is_set()
        assert runtime.status().queue_depth == 0
    finally:
        runtime.shutdown()


def test_plugin_refuses_existing_accepted_core_work_without_adding_queue_rows(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Existing queue priority is respected while plugin content remains request-owned."""

    runtime, adapter = _plugin_dispatch_runtime(tmp_path, monkeypatch)
    monkeypatch.setattr(runtime, "_take_next_request", lambda: None)
    try:
        accepted = runtime.create_request(
            GatewayRequestCreateV1(
                kind="submit_prompt",
                payload=GatewayRequestPayloadSubmitPromptV1(prompt="existing work"),
            )
        )
        with pytest.raises(PluginDispatchError) as caught:
            _dispatch_test_event(runtime)
        assert caught.value.status_code == 409
        with sqlite3.connect(runtime.m_paths.queue_path) as connection:
            rows = connection.execute(
                "SELECT request_id, payload_json FROM gateway_requests"
            ).fetchall()
        assert len(rows) == 1
        assert rows[0][0] == accepted.request_id
        assert "source-1" not in rows[0][1]
        assert not adapter.started.is_set()
    finally:
        runtime.shutdown()


def test_plugin_checks_active_hook_gate_after_tui_readiness(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A ready-looking surface cannot bypass active hook admission."""

    runtime, _client, fake_session = _local_interactive_prompt_control_harness(
        monkeypatch=monkeypatch,
        tmp_path=tmp_path,
        current_state=lambda identity: _sample_gateway_tracked_state_variant(
            identity,
            turn_phase="active",
            observation_channels=[_hook_observation_channel("active")],
        ),
    )
    monkeypatch.setattr(runtime, "_require_tui_prompt_ready_locked", lambda **_kwargs: None)
    runtime.start()
    try:
        with pytest.raises(PluginDispatchError) as caught:
            _dispatch_test_event(runtime)
        assert caught.value.status_code == 409
        assert not fake_session.started_event.is_set()
    finally:
        runtime.shutdown()


def test_managed_plugin_adapter_requires_manifest_for_backed_dispatch() -> None:
    """Without scoped backing authority, immediate handoff cannot proceed."""

    adapter = object.__new__(gateway_service_module._ServerManagedHeadlessGatewayAdapter)
    adapter.m_client = None
    adapter.m_attach_contract = SimpleNamespace(manifest_path=None)
    adapter.m_managed_agent_ref = "same-logical-agent"
    control = HeadlessDispatchControl.from_callbacks(
        allowed=lambda: True, confirmed=lambda: None, deadline=time.monotonic() + 1
    )
    with pytest.raises(gateway_service_module.GatewayError, match="confirmation is unavailable"):
        adapter.submit_plugin_event(
            prompt="event", turn_id="turn-one", session_selection=None, control=control
        )
    assert not control.m_handoff_confirmed.is_set()


def test_managed_plugin_adapter_confirms_only_guarded_synchronous_execution(tmp_path: Path) -> None:
    """Managed direct execution selects the exact request fence before confirmation."""

    callbacks: list[object] = []
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps({"registry_generation_id": "one"}), encoding="utf-8")
    adapter = object.__new__(gateway_service_module._ServerManagedHeadlessGatewayAdapter)
    adapter.m_attach_contract = SimpleNamespace(manifest_path=str(manifest))
    adapter.m_managed_agent_ref = "same-logical-agent"

    def execute(request: object) -> object:
        """Verify the caller fence reaches the scoped synchronous execution API."""

        assert callbacks == []
        assert request.turn_id == "turn-one"
        path = Path(request.dispatch_guard_file)
        assert path == tmp_path / "manifest.turn-artifacts/turn-one/.dispatch-permission.json"
        assert json.loads(path.read_text(encoding="utf-8"))["active"] is True
        return SimpleNamespace(success=True)

    adapter.m_client = SimpleNamespace(dispatch=execute)
    control = HeadlessDispatchControl.from_callbacks(
        allowed=lambda: True,
        confirmed=lambda: callbacks.append("confirmed"),
        deadline=time.monotonic() + 1,
        manifest_path=manifest,
        generation_id="one",
    )
    adapter.submit_plugin_event(
        prompt="event", turn_id="turn-one", session_selection=None, control=control
    )
    assert callbacks == ["confirmed"]
    adapter.cancel_plugin_event(control)
    assert json.loads(control.m_permission_path.read_text(encoding="utf-8"))["active"] is False


def test_plugin_late_tui_pending_input_revokes_initially_ready_attempt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A changed readiness observation cannot be resumed by an old worker later."""

    options: dict[str, object] = {}
    runtime, _client, _session = _local_interactive_prompt_control_harness(
        monkeypatch=monkeypatch,
        tmp_path=tmp_path,
        current_state=lambda identity: _sample_gateway_tracked_state_variant(identity, **options),
    )
    entered = threading.Event()
    release = threading.Event()
    delivered: list[str] = []
    errors: list[PluginDispatchError] = []
    monkeypatch.setattr(
        runtime.m_adapter, "capture_plugin_execution_identity", lambda: ("generation", "%1")
    )

    def submit(*, prompt: str, control: HeadlessDispatchControl, **_kwargs: object) -> None:
        """Pause just before literal input can begin."""

        entered.set()
        assert release.wait(2)
        control.require_allowed()
        control.m_input_started.set()
        delivered.append(prompt)
        control.confirm_handoff()

    monkeypatch.setattr(runtime.m_adapter, "submit_plugin_event", submit)
    monkeypatch.setattr(runtime.m_adapter, "cancel_plugin_event", lambda control: control.cancel())
    runtime.start()

    def send() -> None:
        """Collect a rejected sender attempt."""

        try:
            _dispatch_test_event(runtime)
        except PluginDispatchError as error:
            errors.append(error)

    sender = threading.Thread(target=send)
    sender.start()
    try:
        assert entered.wait(1)
        options["pending_input"] = "yes"
        sender.join(1)
        assert len(errors) == 1
        assert errors[0].retryable
        options.clear()
        release.set()
        _wait_until(lambda: runtime.m_direct_prompt_thread is None)
        assert delivered == []
        assert runtime.status().queue_depth == 0
    finally:
        release.set()
        sender.join(2)
        runtime.shutdown()


def test_plugin_body_death_after_completed_response_does_not_resend_or_revise_success(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A later crash cannot change completed dispatch or create a recovery send."""

    runtime, adapter = _plugin_dispatch_runtime(tmp_path, monkeypatch)
    adapter.release.set()
    try:
        completed_response = _dispatch_test_event(runtime)
        assert completed_response.disposition == "dispatched"
        adapter.live = False
        adapter.finish.set()
        _wait_until(lambda: runtime.m_direct_prompt_thread is None)
        assert completed_response.disposition == "dispatched"
        assert completed_response.source_event_id == "source-1"
        assert len(adapter.delivered) == 1
        assert runtime.status().queue_depth == 0
        adapter.live = True
        assert len(adapter.delivered) == 1
        assert runtime.m_direct_prompt_thread is None
    finally:
        adapter.finish.set()
        runtime.shutdown()


def test_gateway_birth_is_private_and_generation_bound(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Reread refreshed instance evidence and never expose it through gateway discovery."""

    from houmao.agents.realm_controller import gateway_storage as storage
    from houmao.agents.realm_controller.gateway_models import GatewayCurrentInstanceV1
    from houmao.agents.realm_controller.backends.dispatch_control import (
        _dispatch_origin_birth_token,
    )
    import os

    _seed_local_interactive_gateway_root(tmp_path)
    paths = storage.gateway_paths_from_manifest_path(
        default_manifest_path(tmp_path, "local_interactive", "local-interactive-1")
    )
    assert paths is not None
    instance = GatewayCurrentInstanceV1(
        pid=os.getpid(),
        process_birth_token=_dispatch_origin_birth_token(os.getpid()),
        host="127.0.0.1",
        port=41234,
        managed_agent_instance_epoch=1,
        endpoint_descriptor={
            "protocol": "test",
            "presence_id": "test",
            "advertised_url": None,
            "admin_mode": "open",
            "target": {
                "owner": {"agent_id": "selected", "context_id": "ctx"},
                "incarnation": "gen",
            },
        },
    )
    for epoch in (1, 2):
        instance = instance.model_copy(update={"managed_agent_instance_epoch": epoch})
        storage.write_gateway_current_instance(paths.current_instance_path, instance)
        assert storage.load_gateway_current_instance(paths.current_instance_path) == instance
    assert paths.current_instance_path.stat().st_mode & 0o077 == 0
    assert (
        "process_birth_token"
        not in storage.refresh_gateway_manifest_publication(paths).model_dump_json()
    )

    def check(item: GatewayCurrentInstanceV1, gen: str = "gen") -> bool:
        """Select the exact gateway incarnation."""
        return storage.verify_gateway_process(
            paths, item, agent_id="selected", context_id="ctx", generation=gen
        )

    with pytest.raises(SessionManifestError, match="generation"):
        check(instance, "other")
    with pytest.raises(SessionManifestError, match="root"):
        check(instance)
    assert not check(instance.model_copy(update={"process_birth_token": "proc:0"}))
    paths.pid_path.write_text("42")
    with pytest.raises(SessionManifestError, match="conflicts"):
        check(instance)


@pytest.mark.parametrize("mode", ["lost", "auxiliary", "conflict"])
def test_checked_gateway_teardown_needs_no_live_publication(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    """Only a verified process and its exact auxiliary handles permit teardown."""

    from houmao.agents.realm_controller import runtime, gateway_storage as storage
    from houmao.agents.realm_controller.gateway_models import GatewayCurrentInstanceV1

    root = _seed_local_interactive_gateway_root(tmp_path)
    paths = runtime._teardown_gateway_paths(root.parent / "manifest.json")
    aux = mode == "auxiliary"
    instance = GatewayCurrentInstanceV1(
        pid=234,
        process_birth_token="proc:45",
        host="127.0.0.1",
        port=43012,
        managed_agent_instance_epoch=1,
        execution_mode="tmux_auxiliary_window" if aux else "detached_process",
        tmux_window_id="@4" if aux else None,
        tmux_window_index="2" if aux else None,
        tmux_pane_id="%7" if aux else None,
    )
    storage.write_gateway_current_instance(paths.current_instance_path, instance)
    sent = []
    monkeypatch.setattr(
        runtime, "unset_tmux_session_environment_shared", lambda **_: pytest.fail("terminal write")
    )
    monkeypatch.setattr(
        runtime.RuntimeSessionController,
        "ensure_gateway_capability",
        lambda *_: pytest.fail("publication"),
    )
    monkeypatch.setattr(runtime, "_stop_pinned_gateway", lambda item: sent.append(item.pid))
    monkeypatch.setattr(runtime, "_gateway_listener_available_for_bind", lambda **_: True)

    def settle() -> bool:
        """Use saved paths with no controller or live publication."""
        return runtime._settle_gateway(
            paths,
            agent_id="selected",
            generation="gen",
            binding=None,
            session_name="aux" if aux else None,
        )

    if mode == "conflict":
        with pytest.raises(SessionManifestError, match="conflicts"):
            settle()
        assert not sent and paths.current_instance_path.exists()
        return
    monkeypatch.setattr(runtime, "verify_gateway_process", lambda *a, **k: True)
    if aux:
        from types import SimpleNamespace

        monkeypatch.setattr(
            runtime,
            "_find_tmux_pane",
            lambda **k: SimpleNamespace(
                pane_id="%7", window_id="@4", window_index="2", pane_dead=False
            ),
        )
        monkeypatch.setattr(
            runtime.TmuxServer, "checked_command", lambda self, args: sent.append(args)
        )
    assert settle()
    assert sent == ([["kill-window", "-t", "@4"], 234] if aux else [234])
    assert not paths.current_instance_path.exists() and not paths.pid_path.exists()
