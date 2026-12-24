"""Typed gateway boundary and persistence models.

This module centralizes the strict schemas used by gateway capability
publication, durable gateway storage, and the HTTP surface exposed by a live
gateway instance.
"""

from __future__ import annotations

import math
from datetime import UTC, datetime
from typing import Literal, TypeAlias

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    JsonValue as PydanticJsonValue,
    TypeAdapter,
    ValidationError,
    field_validator,
    model_validator,
)

from houmao.agents.model_selection import ModelConfig, ModelReasoningConfig, parse_reasoning_level
from houmao.agents.realm_controller.managed_control import (
    MANAGED_SERVICE_BACKENDS,
    MANAGED_WEB_BACKENDS,
    ManagedControlCapabilitiesV1,
    ManagedControlObservationV1,
    ServiceTurnActivityV1,
    validate_optional_service_timeout,
)
from houmao.agents.realm_controller.run_modes import (
    RUNTIME_OWNED_TMUX_BACKENDS,
    RunMode,
    validate_mode_binding,
)
from houmao.agents.realm_controller.models import BackendKind, CaoParsingMode, SessionEvent
from houmao.agents.realm_controller.native_surface import NativeSurfaceV1, WebNativeSurfaceV1
from houmao.hook_observation.health import HookChannelState
from houmao.gateway.plugins import GatewayPluginConfiguration
from houmao.gateway.deployment import GatewayEndpointDescriptor
from houmao.mailbox.models import (
    GatewayMailboxParticipantV1 as GatewayMailboxParticipantV1,
    GatewayMailboxAttachmentV1 as GatewayMailboxAttachmentV1,
    GatewayMailboxMessageV1 as GatewayMailboxMessageV1,
    GatewayMailStatusV1 as GatewayMailStatusV1,
    GatewayMailListRequestV1 as GatewayMailListRequestV1,
    GatewayMailSyncStatusV1 as GatewayMailSyncStatusV1,
    GatewayMailListResponseV1 as GatewayMailListResponseV1,
    GatewayMailMessageRequestV1 as GatewayMailMessageRequestV1,
    GatewayMailMessageResponseV1 as GatewayMailMessageResponseV1,
    GatewayMailMarkRequestV1 as GatewayMailMarkRequestV1,
    GatewayMailMoveRequestV1 as GatewayMailMoveRequestV1,
    GatewayMailArchiveRequestV1 as GatewayMailArchiveRequestV1,
    GatewayMailAttachmentUploadV1 as GatewayMailAttachmentUploadV1,
    GatewayMailSendRequestV1 as GatewayMailSendRequestV1,
    GatewayMailPostRequestV1 as GatewayMailPostRequestV1,
    GatewayMailReplyRequestV1 as GatewayMailReplyRequestV1,
    GatewayMailActionResponseV1 as GatewayMailActionResponseV1,
    GatewayMailLifecycleResponseV1 as GatewayMailLifecycleResponseV1,
)


GatewayHost = Literal["127.0.0.1", "0.0.0.0"]
GatewayProtocolVersion = Literal["v1"]
GatewayRequestKind = Literal["submit_work_request", "submit_prompt", "interrupt"]
GatewayStoredRequestKind = Literal[
    "submit_work_request", "submit_prompt", "interrupt", "mail_notifier_prompt"
]
GatewayReminderMode = Literal["one_off", "repeat"]
GatewayReminderDeliveryKind = Literal["prompt", "send_keys"]
GatewayReminderSelectionState = Literal["effective", "blocked"]
GatewayReminderDeliveryState = Literal["scheduled", "overdue", "executing"]
GatewayHealthState = Literal["healthy", "not_attached"]
GatewayConnectivityState = Literal["connected", "unavailable"]
GatewayChatSessionSelectorMode = Literal["auto", "new", "current", "tool_last_or_new", "exact"]
GatewayHeadlessStartupDefaultMode = Literal["new", "tool_last_or_new", "exact"]
GatewayRecoveryState = Literal["idle", "awaiting_rebind", "reconciliation_required"]
GatewayAdmissionState = Literal[
    "open",
    "blocked_unavailable",
    "blocked_reconciliation",
]
GatewaySurfaceEligibilityState = Literal["ready", "unknown", "not_ready"]
GatewayExecutionState = Literal["idle", "running"]
GatewayPromptAdmissionPolicy = Literal["ready_only", "if_no_pending", "always"]
GatewayCurrentExecutionMode = Literal["detached_process", "tmux_auxiliary_window"]
GatewayStoredRequestState = Literal[
    "accepted",
    "running",
    "observing",
    "completed",
    "failed",
    "coalesced",
    "uncertain",
]
GatewayMailPostReplyPolicy = Literal["none", "operator_mailbox"]
GatewayMailReadFilter = Literal["any", "read", "unread"]
GatewayMailAnsweredFilter = Literal["any", "answered", "unanswered"]
GatewayMailLifecycleOperation = Literal["mark", "move", "archive"]
GatewayMailNotifierMode = Literal["any_inbox", "unread_only"]
GatewayMailNotifierContextErrorPolicy = Literal["continue_current", "clear_context"]
GatewayMailNotifierPreNotificationContextAction = Literal["none", "compact"]
GatewayJsonScalar: TypeAlias = str | int | float | bool | None
GatewayJsonValue: TypeAlias = (
    GatewayJsonScalar | list["GatewayJsonValue"] | dict[str, "GatewayJsonValue"]
)
GatewayJsonObject: TypeAlias = dict[str, GatewayJsonValue]

GATEWAY_ATTACH_SCHEMA_VERSION = 1
GATEWAY_MANIFEST_SCHEMA_VERSION = 1
GATEWAY_PROTOCOL_VERSION: GatewayProtocolVersion = "v1"
GATEWAY_STATE_SCHEMA_VERSION = 1
GATEWAY_DESIRED_CONFIG_SCHEMA_VERSION = 1
GATEWAY_CURRENT_INSTANCE_SCHEMA_VERSION = 1
GATEWAY_REQUEST_SCHEMA_VERSION = 1
GATEWAY_PROMPT_CONTROL_SCHEMA_VERSION = 2
GATEWAY_NEXT_PROMPT_SESSION_SCHEMA_VERSION = 1
GATEWAY_REMINDER_SCHEMA_VERSION = 1
GATEWAY_MAIL_NOTIFIER_SCHEMA_VERSION = 1
GATEWAY_MAIL_SCHEMA_VERSION = 3
GATEWAY_MEMORY_SCHEMA_VERSION = 1
DEFAULT_GATEWAY_MAIL_NOTIFIER_MODE: GatewayMailNotifierMode = "any_inbox"
DEFAULT_GATEWAY_MAIL_NOTIFIER_CONTEXT_ERROR_POLICY: GatewayMailNotifierContextErrorPolicy = (
    "continue_current"
)
DEFAULT_GATEWAY_MAIL_NOTIFIER_PRE_NOTIFICATION_CONTEXT_ACTION: GatewayMailNotifierPreNotificationContextAction = "none"
DEFAULT_GATEWAY_TUI_WATCH_POLL_INTERVAL_SECONDS = 0.5
DEFAULT_GATEWAY_TUI_STABILITY_THRESHOLD_SECONDS = 1.0
DEFAULT_GATEWAY_TUI_COMPLETION_STABILITY_SECONDS = 1.0
DEFAULT_GATEWAY_TUI_UNKNOWN_TO_STALLED_TIMEOUT_SECONDS = 30.0
DEFAULT_GATEWAY_TUI_STALE_ACTIVE_RECOVERY_SECONDS = 5.0
DEFAULT_GATEWAY_TUI_FINAL_STABLE_ACTIVE_RECOVERY_SECONDS = 20.0
DEFAULT_GATEWAY_DIAGNOSTIC_LOG_MAX_BYTES = 1_048_576
DEFAULT_GATEWAY_DIAGNOSTIC_LOG_BACKUP_COUNT = 5
MAX_GATEWAY_DIAGNOSTIC_LOG_MAX_BYTES = 1_073_741_824
MAX_GATEWAY_DIAGNOSTIC_LOG_BACKUP_COUNT = 100


def default_gateway_execution_mode_for_backend(
    backend: BackendKind,
) -> GatewayCurrentExecutionMode:
    """Return the default gateway execution mode for one managed backend."""

    if backend == "houmao_server_rest":
        return "tmux_auxiliary_window"
    return "detached_process"


def _validate_gateway_backend_metadata_shape(
    *,
    backend: BackendKind,
    backend_metadata: (
        GatewayAttachBackendMetadataHeadlessV1
        | GatewayAttachBackendMetadataCaoV1
        | GatewayAttachBackendMetadataHoumaoServerV1
        | GatewayAttachBackendMetadataWebV1
        | GatewayAttachBackendMetadataServiceV1
        | None
    ) = None,
    context: str,
) -> None:
    """Validate backend-specific gateway metadata against one backend kind."""

    if backend in MANAGED_WEB_BACKENDS:
        if not isinstance(backend_metadata, GatewayAttachBackendMetadataWebV1):
            raise ValueError(f"{context} must use the Web attach schema for backend={backend}")
        validate_mode_binding(backend_metadata.tool, "web", backend)
        return
    if backend in MANAGED_SERVICE_BACKENDS:
        if not isinstance(backend_metadata, GatewayAttachBackendMetadataServiceV1):
            raise ValueError(f"{context} must use the service attach schema for backend={backend}")
        validate_mode_binding(backend_metadata.tool, "service", backend)
        return
    if backend == "cao_rest":
        if not isinstance(backend_metadata, GatewayAttachBackendMetadataCaoV1):
            raise ValueError(f"{context} must use the CAO attach schema for backend=cao_rest")
        return
    if backend == "houmao_server_rest":
        if not isinstance(
            backend_metadata,
            GatewayAttachBackendMetadataHoumaoServerV1,
        ):
            raise ValueError(
                f"{context} must use the houmao-server attach schema for backend=houmao_server_rest"
            )
        return
    if backend in RUNTIME_OWNED_TMUX_BACKENDS:
        if not isinstance(backend_metadata, GatewayAttachBackendMetadataHeadlessV1):
            raise ValueError(
                f"{context} must use the headless attach schema for tmux-backed "
                "local/headless backends"
            )
        return
    raise ValueError(f"backend={backend!r} is not gateway-capable in v1")


def _parse_gateway_datetime(value: str) -> datetime:
    """Parse one gateway-protocol timestamp into a UTC datetime."""

    normalized = value.strip()
    if normalized.endswith("Z"):
        normalized = normalized[:-1] + "+00:00"
    parsed = datetime.fromisoformat(normalized)
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def _validate_web_attach_surface(metadata: object, surface: NativeSurfaceV1 | None) -> None:
    """Preserve the native Web binding and exclude human surfaces from services."""

    if isinstance(metadata, GatewayAttachBackendMetadataServiceV1) and surface is not None:
        raise ValueError("Gateway service attachment cannot publish a human surface")

    if isinstance(metadata, GatewayAttachBackendMetadataWebV1):
        if not isinstance(surface, WebNativeSurfaceV1) or (
            surface.origin != metadata.origin
            or surface.native_session_id != metadata.identity.native_session_id
        ):
            raise ValueError("Web gateway metadata requires its matching native Web surface")
    elif isinstance(surface, WebNativeSurfaceV1):
        raise ValueError("A Web native surface requires Web gateway metadata")


class _StrictGatewayModel(BaseModel):
    """Base configuration for strict gateway payload models."""

    model_config = ConfigDict(extra="forbid", strict=True)


class GatewayDiagnosticLoggingConfigV1(_StrictGatewayModel):
    """Resolved gateway diagnostic logging configuration."""

    enabled: bool = False
    max_bytes: int = DEFAULT_GATEWAY_DIAGNOSTIC_LOG_MAX_BYTES
    backup_count: int = DEFAULT_GATEWAY_DIAGNOSTIC_LOG_BACKUP_COUNT

    @field_validator("max_bytes")
    @classmethod
    def _validate_max_bytes(cls, value: int) -> int:
        """Validate the bounded active diagnostic log size."""

        if isinstance(value, bool):
            raise ValueError("must be an integer")
        if value < 1:
            raise ValueError("must be >= 1")
        if value > MAX_GATEWAY_DIAGNOSTIC_LOG_MAX_BYTES:
            raise ValueError(f"must be <= {MAX_GATEWAY_DIAGNOSTIC_LOG_MAX_BYTES}")
        return value

    @field_validator("backup_count")
    @classmethod
    def _validate_backup_count(cls, value: int) -> int:
        """Validate the bounded rotated diagnostic log count."""

        if isinstance(value, bool):
            raise ValueError("must be an integer")
        if value < 0:
            raise ValueError("must be >= 0")
        if value > MAX_GATEWAY_DIAGNOSTIC_LOG_BACKUP_COUNT:
            raise ValueError(f"must be <= {MAX_GATEWAY_DIAGNOSTIC_LOG_BACKUP_COUNT}")
        return value


class BlueprintGatewayDefaults(_StrictGatewayModel):
    """Optional gateway defaults accepted from an agent blueprint."""

    host: GatewayHost | None = None
    port: int | None = None
    diagnostic_logging: GatewayDiagnosticLoggingConfigV1 | None = None

    @field_validator("port")
    @classmethod
    def _validate_port(cls, value: int | None) -> int | None:
        """Validate the optional blueprint port range."""

        if value is None:
            return None
        if value < 1 or value > 65535:
            raise ValueError("must be between 1 and 65535")
        return value


class GatewayTuiTrackingTimingConfigV1(_StrictGatewayModel):
    """Resolved gateway-owned TUI tracking timing configuration."""

    watch_poll_interval_seconds: float = DEFAULT_GATEWAY_TUI_WATCH_POLL_INTERVAL_SECONDS
    stability_threshold_seconds: float = DEFAULT_GATEWAY_TUI_STABILITY_THRESHOLD_SECONDS
    completion_stability_seconds: float = DEFAULT_GATEWAY_TUI_COMPLETION_STABILITY_SECONDS
    unknown_to_stalled_timeout_seconds: float = (
        DEFAULT_GATEWAY_TUI_UNKNOWN_TO_STALLED_TIMEOUT_SECONDS
    )
    stale_active_recovery_seconds: float = DEFAULT_GATEWAY_TUI_STALE_ACTIVE_RECOVERY_SECONDS
    final_stable_active_recovery_seconds: float = (
        DEFAULT_GATEWAY_TUI_FINAL_STABLE_ACTIVE_RECOVERY_SECONDS
    )

    @field_validator(
        "watch_poll_interval_seconds",
        "stability_threshold_seconds",
        "completion_stability_seconds",
        "unknown_to_stalled_timeout_seconds",
        "stale_active_recovery_seconds",
        "final_stable_active_recovery_seconds",
        mode="before",
    )
    @classmethod
    def _positive_float(cls, value: object) -> float:
        """Validate one required positive timing value."""

        if isinstance(value, bool) or not isinstance(value, int | float):
            raise ValueError("must be numeric")
        normalized = float(value)
        if not math.isfinite(normalized) or normalized <= 0:
            raise ValueError("must be > 0")
        return normalized


class GatewayTuiTrackingTimingOverridesV1(_StrictGatewayModel):
    """Partial gateway-owned TUI tracking timing overrides."""

    watch_poll_interval_seconds: float | None = None
    stability_threshold_seconds: float | None = None
    completion_stability_seconds: float | None = None
    unknown_to_stalled_timeout_seconds: float | None = None
    stale_active_recovery_seconds: float | None = None
    final_stable_active_recovery_seconds: float | None = None

    @field_validator(
        "watch_poll_interval_seconds",
        "stability_threshold_seconds",
        "completion_stability_seconds",
        "unknown_to_stalled_timeout_seconds",
        "stale_active_recovery_seconds",
        "final_stable_active_recovery_seconds",
        mode="before",
    )
    @classmethod
    def _optional_positive_float(cls, value: object) -> float | None:
        """Validate one optional positive timing override."""

        if value is None:
            return None
        if isinstance(value, bool) or not isinstance(value, int | float):
            raise ValueError("must be numeric")
        normalized = float(value)
        if not math.isfinite(normalized) or normalized <= 0:
            raise ValueError("must be > 0")
        return normalized

    def has_values(self) -> bool:
        """Return whether any override value is present."""

        return any(
            value is not None
            for value in (
                self.watch_poll_interval_seconds,
                self.stability_threshold_seconds,
                self.completion_stability_seconds,
                self.unknown_to_stalled_timeout_seconds,
                self.stale_active_recovery_seconds,
                self.final_stable_active_recovery_seconds,
            )
        )


GatewayTuiTrackingTimingInput: TypeAlias = (
    GatewayTuiTrackingTimingConfigV1 | GatewayTuiTrackingTimingOverridesV1
)


def resolve_gateway_tui_tracking_timing_config(
    *,
    explicit: GatewayTuiTrackingTimingInput | None = None,
    desired: GatewayTuiTrackingTimingConfigV1 | None = None,
) -> GatewayTuiTrackingTimingConfigV1:
    """Resolve effective gateway TUI tracking timings from override, desired, and default."""

    defaults = GatewayTuiTrackingTimingConfigV1()
    return GatewayTuiTrackingTimingConfigV1(
        watch_poll_interval_seconds=_resolve_tui_timing_field(
            "watch_poll_interval_seconds",
            explicit=explicit,
            desired=desired,
            defaults=defaults,
        ),
        stability_threshold_seconds=_resolve_tui_timing_field(
            "stability_threshold_seconds",
            explicit=explicit,
            desired=desired,
            defaults=defaults,
        ),
        completion_stability_seconds=_resolve_tui_timing_field(
            "completion_stability_seconds",
            explicit=explicit,
            desired=desired,
            defaults=defaults,
        ),
        unknown_to_stalled_timeout_seconds=_resolve_tui_timing_field(
            "unknown_to_stalled_timeout_seconds",
            explicit=explicit,
            desired=desired,
            defaults=defaults,
        ),
        stale_active_recovery_seconds=_resolve_tui_timing_field(
            "stale_active_recovery_seconds",
            explicit=explicit,
            desired=desired,
            defaults=defaults,
        ),
        final_stable_active_recovery_seconds=_resolve_tui_timing_field(
            "final_stable_active_recovery_seconds",
            explicit=explicit,
            desired=desired,
            defaults=defaults,
        ),
    )


def _resolve_tui_timing_field(
    field_name: str,
    *,
    explicit: GatewayTuiTrackingTimingInput | None,
    desired: GatewayTuiTrackingTimingConfigV1 | None,
    defaults: GatewayTuiTrackingTimingConfigV1,
) -> float:
    """Resolve one gateway TUI timing field by precedence."""

    if explicit is not None:
        explicit_value = getattr(explicit, field_name)
        if explicit_value is not None:
            return float(explicit_value)
    if desired is not None:
        desired_value = getattr(desired, field_name)
        if desired_value is not None:
            return float(desired_value)
    return float(getattr(defaults, field_name))


class GatewayDshCapabilitiesV1(_StrictGatewayModel):
    """Describe qualified DSH headless operations and native accounting."""

    supported_operations: list[str] = Field(
        default_factory=lambda: [
            "create",
            "exact_resume",
            "prompt",
            "cancel",
            "close",
            "model_selection",
            "native_system_prompt",
            "skills",
            "journal_accounting",
            "native_home",
            "common_plugin_observation",
            "native_home_refresh",
        ]
    )
    unsupported_operations: list[str] = Field(
        default_factory=lambda: [
            "load",
            "transcript_replay",
            "delete",
            "fork",
            "additional_workspaces",
            "raw_keys",
            "mcp",
            "acp_wire_reload",
            "interactive_web",
        ]
    )
    resource_activation: Literal["next-invocation"] = "next-invocation"
    accounting_source: Literal["dsh-journal-v4"] = "dsh-journal-v4"


class GatewayAttachBackendMetadataHeadlessV1(_StrictGatewayModel):
    """Attach metadata for tmux-backed headless runtimes."""

    session_id: str | None = None
    tool: str
    native_capabilities: GatewayDshCapabilitiesV1 | None = None
    managed_api_base_url: str | None = None
    managed_agent_ref: str | None = None

    @field_validator("session_id", "managed_api_base_url", "managed_agent_ref")
    @classmethod
    def _optional_not_blank(cls, value: str | None) -> str | None:
        """Validate the optional persisted headless session identifier."""

        if value is None:
            return None
        if not value.strip():
            raise ValueError("must not be empty")
        return value

    @field_validator("tool")
    @classmethod
    def _tool_not_blank(cls, value: str) -> str:
        """Validate the required headless tool name."""

        if not value.strip():
            raise ValueError("must not be empty")
        return value

    @model_validator(mode="after")
    def _validate_server_managed_fields(self) -> "GatewayAttachBackendMetadataHeadlessV1":
        """Require server-managed routing fields to appear as one complete group."""

        managed_fields = (
            self.managed_api_base_url is not None,
            self.managed_agent_ref is not None,
        )
        if any(managed_fields) and not all(managed_fields):
            raise ValueError("managed_api_base_url and managed_agent_ref must be set together")
        return self


class GatewayWebEntryTicketV1(_StrictGatewayModel):
    """Return the browser's single-use entry URL and its display expiry."""

    url: str = Field(min_length=1, repr=False)
    expires_at_utc: str = Field(min_length=1)


class GatewayWebExecutionIdentityV1(_StrictGatewayModel):
    """Identify one owned native Web execution without connection credentials."""

    protocol_version: Literal[1] = 1
    agent_id: str = Field(min_length=1)
    runtime_session_id: str = Field(min_length=1)
    generation: str = Field(min_length=1)
    host_incarnation: str = Field(min_length=1)
    native_session_id: str = Field(min_length=1)
    agent_incarnation: str = Field(min_length=1)

    @field_validator("protocol_version", mode="before")
    @classmethod
    def _exact_protocol_version(cls, value: object) -> object:
        """Reject boolean or string lookalikes for the native protocol version."""

        if type(value) is not int or value != 1:
            raise ValueError("native Web protocol_version must be integer 1")
        return value


class GatewayAttachBackendMetadataServiceV1(_StrictGatewayModel):
    """Describe a service attach route without publishing its private channel."""

    control_kind: Literal["service"] = "service"
    tool: str = Field(min_length=1)


class GatewayAttachBackendMetadataWebV1(_StrictGatewayModel):
    """Public Web location and identity, separate from tmux supervision."""

    surface_kind: Literal["web"] = "web"
    tool: Literal["dsh", "kimi"] = "dsh"
    origin: str
    browser_url: str
    identity: GatewayWebExecutionIdentityV1
    resource_activation: Literal["native-config-resources"] | None = "native-config-resources"
    accounting_source: Literal["dsh-journal-v4"] | None = "dsh-journal-v4"
    supported_operations: list[str] = Field(
        default_factory=lambda: [
            "prompt",
            "interrupt",
            "web_state",
            "web_history",
            "exact_resume",
            "native_system_prompt",
            "skills",
            "journal_accounting",
            "admission_receipt",
            "operator_admission_policies",
            "native_home",
            "common_plugin_observation",
            "native_home_refresh",
        ]
    )
    unsupported_operations: list[str] = Field(
        default_factory=lambda: [
            "raw_keys",
            "terminal_capture",
            "terminal_parser",
            "terminal_history",
            "terminal_tracking",
            "tui_timing",
            "external_host_adoption",
            "hot_code_hmr",
        ]
    )

    @field_validator("origin", "browser_url")
    @classmethod
    def _public_local_url(cls, value: str) -> str:
        """Reject credentials and signed connection URLs from public metadata."""

        return WebNativeSurfaceV1(origin=value, native_session_id="location-validation").origin

    @model_validator(mode="after")
    def _same_browser_origin(self) -> "GatewayAttachBackendMetadataWebV1":
        """Keep the human location bound to the owned local Web host."""

        if self.browser_url != self.origin:
            raise ValueError("browser_url must identify the same token-free owned origin")
        return self


class GatewayWebActiveTurnV1(_StrictGatewayModel):
    """Native active turn identity, independent of any caller's wait."""

    turn: int = Field(ge=0)
    start_sequence: int = Field(ge=0)


class GatewayWebLastTurnV1(_StrictGatewayModel):
    """Native terminal turn evidence."""

    turn: int = Field(ge=0)
    result: str
    end_sequence: int = Field(ge=0)


class GatewayWebPendingInputV1(_StrictGatewayModel):
    """Server-observed input identity without executable prompt payload."""

    message_id: str
    placement: Literal["next_turn", "next_step"]
    operation_id: str | None = None
    operator: bool | None = None


class GatewayWebModelV1(_StrictGatewayModel):
    """Live native model selection, including browser changes."""

    provider: str
    model: str
    reasoning_effort: str | None = None


class GatewayWebInputClaimV1(_StrictGatewayModel):
    """A native inbox claim that associates one input with one actual turn."""

    message_id: str
    operation_id: str | None = None
    turn: int = Field(ge=0)


class GatewayWebAdmissionV1(_StrictGatewayModel):
    """Native policy eligibility sampled by a read-only observation."""

    ready_only: bool = False
    if_no_pending: bool = False
    always: bool = False
    reason: str | None = None


class GatewayWebControlStateV1(_StrictGatewayModel):
    """Shared structured Web inspection contract for gateway and passive routes."""

    schema_version: Literal[1] = 1
    surface_kind: Literal["web"] = "web"
    identity: GatewayWebExecutionIdentityV1
    origin: str
    browser_url: str
    availability: Literal["available", "unavailable"]
    control_available: bool = False
    host_process_alive: bool | None = None
    native_agent_live: bool | None = None
    observed_at_utc: str
    sequence: int = Field(ge=0)
    cursor: int = Field(ge=-1)
    active_turn: GatewayWebActiveTurnV1 | None = None
    last_turn: GatewayWebLastTurnV1 | None = None
    activity: ServiceTurnActivityV1 | None = None
    pending_inbox: list[GatewayWebPendingInputV1] = Field(default_factory=list)
    interaction_waits: list[Literal["approval", "question", "other"]] = Field(default_factory=list)
    admission: GatewayWebAdmissionV1 = Field(default_factory=GatewayWebAdmissionV1)
    model: GatewayWebModelV1 | None = None
    input_claims: list[GatewayWebInputClaimV1] = Field(default_factory=list)
    observed_mixed_input_turns: list[int] = Field(default_factory=list)
    can_accept_prompt_now: bool = False
    source: Literal["gateway", "direct"] = "direct"
    diagnostics: list[str] = Field(default_factory=list)

    @field_validator("origin", "browser_url")
    @classmethod
    def _public_origin(cls, value: str) -> str:
        """Apply the same credential-free location contract to live observations."""

        return WebNativeSurfaceV1(origin=value, native_session_id="location-validation").origin

    @model_validator(mode="after")
    def _unavailable_closes_admission(self) -> "GatewayWebControlStateV1":
        """Prevent stale or unavailable observations from claiming readiness."""

        if self.availability == "unavailable" and (
            self.can_accept_prompt_now
            or self.admission.ready_only
            or self.admission.if_no_pending
            or self.admission.always
        ):
            raise ValueError("unavailable Web control cannot admit input")
        if self.admission.ready_only and (
            self.active_turn is not None or self.pending_inbox or self.interaction_waits
        ):
            raise ValueError(
                "ready-only Web admission requires native idle, unblocked, empty inbox"
            )
        if self.admission.if_no_pending and (self.pending_inbox or self.interaction_waits):
            raise ValueError("conditional Web admission requires unblocked empty inbox")
        return self


class GatewayWebHistoryEntryV1(_StrictGatewayModel):
    """One bounded native transition with execution identity and sequence."""

    sequence: int = Field(ge=0)
    event: str
    observed_at_utc: str
    identity: GatewayWebExecutionIdentityV1
    metadata: dict[str, PydanticJsonValue] = Field(default_factory=dict)


class GatewayWebHistoryV1(_StrictGatewayModel):
    """Recent native transitions, never supervisory console parsing."""

    surface_kind: Literal["web"] = "web"
    identity: GatewayWebExecutionIdentityV1
    sequence: int = Field(ge=0)
    entries: list[GatewayWebHistoryEntryV1] = Field(default_factory=list)
    has_more: bool = False
    reconciled: bool = True


class GatewayAttachBackendMetadataCaoV1(_StrictGatewayModel):
    """Attach metadata for runtime-owned `cao_rest` sessions."""

    api_base_url: str
    terminal_id: str
    profile_name: str
    profile_path: str
    parsing_mode: CaoParsingMode
    tmux_window_name: str | None = None

    @field_validator(
        "api_base_url",
        "terminal_id",
        "profile_name",
        "profile_path",
    )
    @classmethod
    def _not_blank(cls, value: str) -> str:
        """Validate that required CAO metadata fields are non-empty."""

        if not value.strip():
            raise ValueError("must not be empty")
        return value

    @field_validator("tmux_window_name")
    @classmethod
    def _optional_tmux_window_name(cls, value: str | None) -> str | None:
        """Validate the optional tmux window name."""

        if value is None:
            return None
        if not value.strip():
            raise ValueError("must not be empty")
        return value


class GatewayAttachBackendMetadataHoumaoServerV1(_StrictGatewayModel):
    """Attach metadata for runtime-owned `houmao_server_rest` sessions."""

    api_base_url: str
    session_name: str
    terminal_id: str
    parsing_mode: CaoParsingMode
    tmux_window_name: str | None = None

    @field_validator("api_base_url", "session_name", "terminal_id")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("must not be empty")
        return value

    @field_validator("tmux_window_name")
    @classmethod
    def _optional_tmux_window_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if not value.strip():
            raise ValueError("must not be empty")
        return value


class GatewayAttachContractV1(_StrictGatewayModel):
    """Stable gateway attachability contract for one live tmux session."""

    schema_version: int = Field(default=GATEWAY_ATTACH_SCHEMA_VERSION)
    attach_identity: str
    backend: BackendKind
    tmux_session_name: str
    working_directory: str
    backend_metadata: (
        GatewayAttachBackendMetadataHeadlessV1
        | GatewayAttachBackendMetadataCaoV1
        | GatewayAttachBackendMetadataHoumaoServerV1
        | GatewayAttachBackendMetadataWebV1
        | GatewayAttachBackendMetadataServiceV1
        | None
    ) = None
    manifest_path: str | None = None
    agent_def_dir: str | None = None
    runtime_session_id: str | None = None
    native_surface: NativeSurfaceV1 | None = None
    desired_host: GatewayHost | None = None
    desired_port: int | None = None

    @field_validator(
        "attach_identity",
        "tmux_session_name",
        "working_directory",
        "manifest_path",
        "agent_def_dir",
        "runtime_session_id",
    )
    @classmethod
    def _optional_not_blank(cls, value: str | None) -> str | None:
        """Validate optional attach-contract string fields."""

        if value is None:
            return None
        if not value.strip():
            raise ValueError("must not be empty")
        return value

    @field_validator("desired_port")
    @classmethod
    def _desired_port_range(cls, value: int | None) -> int | None:
        """Validate the optional desired gateway port."""

        if value is None:
            return None
        if value < 1 or value > 65535:
            raise ValueError("must be between 1 and 65535")
        return value

    @model_validator(mode="after")
    def _validate_schema_and_backend_metadata(self) -> "GatewayAttachContractV1":
        """Validate schema version and backend-specific metadata shape."""

        if self.schema_version != GATEWAY_ATTACH_SCHEMA_VERSION:
            raise ValueError(f"schema_version must be {GATEWAY_ATTACH_SCHEMA_VERSION}")
        _validate_web_attach_surface(self.backend_metadata, self.native_surface)
        _validate_gateway_backend_metadata_shape(
            backend=self.backend,
            backend_metadata=self.backend_metadata,
            context="backend_metadata",
        )
        return self


class GatewayManifestV1(_StrictGatewayModel):
    """Derived outward-facing gateway bookkeeping for one session-owned gateway root."""

    schema_version: int = Field(default=GATEWAY_MANIFEST_SCHEMA_VERSION)
    attach_identity: str
    backend: BackendKind
    tmux_session_name: str
    working_directory: str
    backend_metadata: (
        GatewayAttachBackendMetadataHeadlessV1
        | GatewayAttachBackendMetadataCaoV1
        | GatewayAttachBackendMetadataHoumaoServerV1
        | GatewayAttachBackendMetadataWebV1
        | GatewayAttachBackendMetadataServiceV1
        | None
    ) = None
    manifest_path: str | None = None
    agent_def_dir: str | None = None
    runtime_session_id: str | None = None
    native_surface: NativeSurfaceV1 | None = None
    desired_host: GatewayHost | None = None
    desired_port: int | None = None
    gateway_pid: int | None = None
    gateway_host: GatewayHost | None = None
    gateway_port: int | None = None
    gateway_protocol_version: GatewayProtocolVersion | None = None
    gateway_execution_mode: GatewayCurrentExecutionMode | None = None
    gateway_tmux_window_id: str | None = None
    gateway_tmux_window_index: str | None = None
    gateway_tmux_pane_id: str | None = None

    @field_validator(
        "attach_identity",
        "tmux_session_name",
        "working_directory",
        "manifest_path",
        "agent_def_dir",
        "runtime_session_id",
        "gateway_tmux_window_id",
        "gateway_tmux_window_index",
        "gateway_tmux_pane_id",
    )
    @classmethod
    def _optional_not_blank(cls, value: str | None) -> str | None:
        """Validate required and optional manifest string fields."""

        if value is None:
            return None
        if not value.strip():
            raise ValueError("must not be empty")
        return value

    @field_validator("desired_port", "gateway_port")
    @classmethod
    def _optional_port_range(cls, value: int | None) -> int | None:
        """Validate desired and live gateway listener ports."""

        if value is None:
            return None
        if value < 1 or value > 65535:
            raise ValueError("must be between 1 and 65535")
        return value

    @field_validator("gateway_pid")
    @classmethod
    def _optional_gateway_pid(cls, value: int | None) -> int | None:
        """Validate the optional published gateway pid."""

        if value is None:
            return None
        if value <= 0:
            raise ValueError("must be > 0")
        return value

    @model_validator(mode="after")
    def _validate_schema_and_live_fields(self) -> "GatewayManifestV1":
        """Validate schema version, backend metadata, and live publication shape."""

        if self.schema_version != GATEWAY_MANIFEST_SCHEMA_VERSION:
            raise ValueError(f"schema_version must be {GATEWAY_MANIFEST_SCHEMA_VERSION}")
        if self.backend_metadata is None:
            if (
                self.backend not in MANAGED_WEB_BACKENDS
                or self.gateway_pid is not None
                or self.native_surface is not None
            ):
                raise ValueError(
                    "backend_metadata may only be omitted for non-live prepared Web manifests"
                )
        else:
            _validate_web_attach_surface(self.backend_metadata, self.native_surface)
            _validate_gateway_backend_metadata_shape(
                backend=self.backend,
                backend_metadata=self.backend_metadata,
                context="backend_metadata",
            )

        live_fields = (
            self.gateway_pid is not None,
            self.gateway_host is not None,
            self.gateway_port is not None,
            self.gateway_protocol_version is not None,
            self.gateway_execution_mode is not None,
        )
        if any(live_fields) and not all(live_fields):
            raise ValueError(
                "gateway_pid, gateway_host, gateway_port, gateway_protocol_version, and "
                "gateway_execution_mode must be set together"
            )

        tmux_fields = (
            self.gateway_tmux_window_id,
            self.gateway_tmux_window_index,
            self.gateway_tmux_pane_id,
        )
        if self.gateway_execution_mode is None:
            if any(value is not None for value in tmux_fields):
                raise ValueError(
                    "gateway tmux execution handle fields require gateway_execution_mode"
                )
            return self
        if self.gateway_execution_mode == "detached_process":
            if any(value is not None for value in tmux_fields):
                raise ValueError(
                    "detached_process gateway manifest must not include tmux execution handle fields"
                )
            return self
        if any(value is None for value in tmux_fields):
            raise ValueError(
                "tmux_auxiliary_window gateway manifest requires gateway_tmux_window_id, "
                "gateway_tmux_window_index, and gateway_tmux_pane_id"
            )
        if self.gateway_tmux_window_index == "0":
            raise ValueError("tmux auxiliary gateway window must not use window index 0")
        return self


class GatewayDesiredConfigV1(_StrictGatewayModel):
    """Persisted desired listener configuration for a gateway root."""

    schema_version: int = Field(default=GATEWAY_DESIRED_CONFIG_SCHEMA_VERSION)
    desired_host: GatewayHost | None = None
    desired_port: int | None = None
    desired_execution_mode: GatewayCurrentExecutionMode = Field(default="detached_process")
    desired_tui_tracking_timings: GatewayTuiTrackingTimingConfigV1 | None = None
    desired_diagnostic_logging: GatewayDiagnosticLoggingConfigV1 | None = None
    desired_plugins: GatewayPluginConfiguration | None = None

    @field_validator("desired_port")
    @classmethod
    def _port_range(cls, value: int | None) -> int | None:
        """Validate the optional desired listener port."""

        if value is None:
            return None
        if value < 1 or value > 65535:
            raise ValueError("must be between 1 and 65535")
        return value

    @model_validator(mode="after")
    def _validate_schema(self) -> "GatewayDesiredConfigV1":
        """Validate the desired-config schema version."""

        if self.schema_version != GATEWAY_DESIRED_CONFIG_SCHEMA_VERSION:
            raise ValueError(f"schema_version must be {GATEWAY_DESIRED_CONFIG_SCHEMA_VERSION}")
        return self


class GatewayCurrentInstanceV1(_StrictGatewayModel):
    """Ephemeral run-state metadata for one live gateway process."""

    schema_version: int = Field(default=GATEWAY_CURRENT_INSTANCE_SCHEMA_VERSION)
    protocol_version: GatewayProtocolVersion = Field(default=GATEWAY_PROTOCOL_VERSION)
    pid: int
    process_birth_token: str | None = Field(default=None, min_length=1)
    host: GatewayHost
    port: int
    execution_mode: GatewayCurrentExecutionMode = Field(default="detached_process")
    tmux_window_id: str | None = None
    tmux_window_index: str | None = None
    tmux_pane_id: str | None = None
    managed_agent_instance_epoch: int
    managed_agent_instance_id: str | None = None
    endpoint_descriptor: GatewayEndpointDescriptor | None = None

    @field_validator("pid", "port", "managed_agent_instance_epoch")
    @classmethod
    def _positive_int(cls, value: int) -> int:
        """Validate positive integer run-state counters."""

        if value <= 0:
            raise ValueError("must be > 0")
        return value

    @field_validator(
        "managed_agent_instance_id",
        "tmux_window_id",
        "tmux_window_index",
        "tmux_pane_id",
    )
    @classmethod
    def _optional_not_blank(cls, value: str | None) -> str | None:
        """Validate optional current-instance string fields."""

        if value is None:
            return None
        if not value.strip():
            raise ValueError("must not be empty")
        return value

    @model_validator(mode="after")
    def _validate_schema(self) -> "GatewayCurrentInstanceV1":
        """Validate the current-instance schema version."""

        if self.schema_version != GATEWAY_CURRENT_INSTANCE_SCHEMA_VERSION:
            raise ValueError(f"schema_version must be {GATEWAY_CURRENT_INSTANCE_SCHEMA_VERSION}")
        if self.execution_mode == "detached_process":
            if any(
                value is not None
                for value in (self.tmux_window_id, self.tmux_window_index, self.tmux_pane_id)
            ):
                raise ValueError(
                    "detached_process current-instance payload must not include tmux execution "
                    "handle fields"
                )
            return self
        if any(
            value is None
            for value in (self.tmux_window_id, self.tmux_window_index, self.tmux_pane_id)
        ):
            raise ValueError(
                "tmux_auxiliary_window current-instance payload requires tmux_window_id, "
                "tmux_window_index, and tmux_pane_id"
            )
        if self.tmux_window_index == "0":
            raise ValueError("tmux auxiliary gateway window must not use window index 0")
        return self


class GatewayHealthResponseV1(_StrictGatewayModel):
    """`GET /health` response."""

    protocol_version: GatewayProtocolVersion = Field(default=GATEWAY_PROTOCOL_VERSION)
    status: Literal["ok"] = "ok"


class GatewayChatSessionSelectorV1(_StrictGatewayModel):
    """Explicit chat-session selector for prompt submission."""

    mode: GatewayChatSessionSelectorMode
    id: str | None = None

    @field_validator("id")
    @classmethod
    def _optional_id_not_blank(cls, value: str | None) -> str | None:
        """Validate one optional provider session id."""

        if value is None:
            return None
        if not value.strip():
            raise ValueError("must not be empty")
        return value

    @model_validator(mode="after")
    def _validate_selector(self) -> "GatewayChatSessionSelectorV1":
        """Require `id` only for exact selector mode."""

        if self.mode == "exact":
            if self.id is None:
                raise ValueError("chat_session.id is required when mode=exact")
            return self
        if self.id is not None:
            raise ValueError("chat_session.id is only allowed when mode=exact")
        return self


class GatewayExecutionModelReasoningV1(_StrictGatewayModel):
    """Normalized reasoning override for one request-scoped execution model."""

    level: int

    @field_validator("level")
    @classmethod
    def _validate_level(cls, value: int) -> int:
        """Require one normalized reasoning level."""

        parsed = parse_reasoning_level(value, source="execution.model.reasoning")
        assert parsed is not None
        return parsed


class GatewayExecutionModelV1(_StrictGatewayModel):
    """Request-scoped unified execution-model payload."""

    name: str | None = None
    reasoning: GatewayExecutionModelReasoningV1 | None = None

    @field_validator("name")
    @classmethod
    def _optional_name_not_blank(cls, value: str | None) -> str | None:
        """Require a non-empty model name when present."""

        if value is None:
            return None
        stripped = value.strip()
        if not stripped:
            raise ValueError("must not be empty")
        return stripped

    @model_validator(mode="after")
    def _validate_not_empty(self) -> "GatewayExecutionModelV1":
        """Require at least one normalized execution-model field."""

        if self.name is None and self.reasoning is None:
            raise ValueError("execution.model must include `name` or `reasoning`")
        return self

    def to_model_config(self) -> ModelConfig:
        """Return the normalized execution-model config."""

        return ModelConfig(
            name=self.name,
            reasoning=(
                ModelReasoningConfig(level=self.reasoning.level)
                if self.reasoning is not None
                else None
            ),
        )

    @classmethod
    def from_model_config(cls, config: ModelConfig | None) -> "GatewayExecutionModelV1 | None":
        """Build one request payload from a normalized config."""

        if config is None or config.is_empty():
            return None
        return cls(
            name=config.name,
            reasoning=(
                GatewayExecutionModelReasoningV1(level=config.reasoning.level)
                if config.reasoning is not None
                else None
            ),
        )


class GatewayExecutionOverrideV1(_StrictGatewayModel):
    """Request-scoped execution override payload."""

    model: GatewayExecutionModelV1

    def to_model_config(self) -> ModelConfig:
        """Return the normalized request-scoped model override."""

        return self.model.to_model_config()

    @classmethod
    def from_model_config(cls, config: ModelConfig | None) -> "GatewayExecutionOverrideV1 | None":
        """Build one execution-override payload from a normalized config."""

        model_payload = GatewayExecutionModelV1.from_model_config(config)
        if model_payload is None:
            return None
        return cls(model=model_payload)


class GatewayHeadlessCurrentChatSessionV1(_StrictGatewayModel):
    """Pinned current provider session for one headless managed agent."""

    id: str

    @field_validator("id")
    @classmethod
    def _id_not_blank(cls, value: str) -> str:
        """Validate one pinned provider session id."""

        if not value.strip():
            raise ValueError("must not be empty")
        return value


class GatewayHeadlessStartupDefaultV1(_StrictGatewayModel):
    """Persisted first-chat fallback for one headless managed agent."""

    mode: GatewayHeadlessStartupDefaultMode
    id: str | None = None

    @field_validator("id")
    @classmethod
    def _optional_id_not_blank(cls, value: str | None) -> str | None:
        """Validate one optional exact startup session id."""

        if value is None:
            return None
        if not value.strip():
            raise ValueError("must not be empty")
        return value

    @model_validator(mode="after")
    def _validate_startup_default(self) -> "GatewayHeadlessStartupDefaultV1":
        """Require `id` only for exact startup-default mode."""

        if self.mode == "exact":
            if self.id is None:
                raise ValueError("startup_default.id is required when mode=exact")
            return self
        if self.id is not None:
            raise ValueError("startup_default.id is only allowed when mode=exact")
        return self


class GatewayHeadlessNextPromptOverrideV1(_StrictGatewayModel):
    """One-shot override for the next accepted auto prompt."""

    mode: Literal["new"]


class GatewayHeadlessChatSessionStateV1(_StrictGatewayModel):
    """Live headless chat-session state exposed by the gateway."""

    current: GatewayHeadlessCurrentChatSessionV1 | None = None
    startup_default: GatewayHeadlessStartupDefaultV1
    next_prompt_override: GatewayHeadlessNextPromptOverrideV1 | None = None


class GatewayRequestPayloadSubmitWorkRequestV1(_StrictGatewayModel):
    """Caller-provided content for a gateway-authored work request."""

    text: str = Field(max_length=65_536)

    @field_validator("text")
    @classmethod
    def _nonempty_text(cls, value: str) -> str:
        """Require nonempty request text within the UTF-8 byte budget."""

        if not value.strip() or len(value.encode("utf-8")) > 65_536:
            raise ValueError("must contain between 1 and 65536 UTF-8 bytes of nonempty text")
        return value


class GatewayRequestPayloadSubmitPromptV1(_StrictGatewayModel):
    """Public payload for `submit_prompt` requests."""

    prompt: str
    turn_id: str | None = None
    chat_session: GatewayChatSessionSelectorV1 | None = None
    execution: GatewayExecutionOverrideV1 | None = None
    turn_timeout_seconds: float | None = Field(default=None, exclude_if=lambda value: value is None)
    inactivity_timeout_seconds: float | None = Field(
        default=None, exclude_if=lambda value: value is None
    )

    @field_validator("prompt", "turn_id")
    @classmethod
    def _optional_not_blank(cls, value: str | None) -> str | None:
        """Validate submitted prompt strings when present."""

        if value is None:
            return None
        if not value.strip():
            raise ValueError("must not be empty")
        return value

    @field_validator("turn_timeout_seconds", "inactivity_timeout_seconds", mode="before")
    @classmethod
    def _validate_service_timeouts(cls, value: object) -> float | None:
        """Validate optional positive finite turn budgets."""

        return validate_optional_service_timeout(value, field_name="turn timeout")


class GatewayRequestPayloadInterruptV1(_StrictGatewayModel):
    """Public payload for `interrupt` requests."""

    pass


class GatewayInterruptControlRequestV1(_StrictGatewayModel):
    """Dispatch policy for a verbatim interrupt on the selected target."""

    dispatch: Literal["immediate", "queued"] = "immediate"
    pause_reminders: bool = True


class GatewayControlInputRequestV1(_StrictGatewayModel):
    """`POST /v1/control/send-keys` request body."""

    sequence: str
    escape_special_keys: bool = False

    @field_validator("sequence")
    @classmethod
    def _sequence_not_blank(cls, value: str) -> str:
        """Validate the raw control-input sequence."""

        if not value.strip():
            raise ValueError("must not be empty")
        return value


class GatewayControlInputResultV1(_StrictGatewayModel):
    """Successful raw control-input response body."""

    status: Literal["ok"] = "ok"
    action: Literal["control_input"] = "control_input"
    detail: str

    @field_validator("detail")
    @classmethod
    def _detail_not_blank(cls, value: str) -> str:
        """Validate the successful control-input detail string."""

        if not value.strip():
            raise ValueError("must not be empty")
        return value


class GatewayPromptControlRequestV1(_StrictGatewayModel):
    """`POST /v1/control/prompt` request body."""

    schema_version: int = Field(default=GATEWAY_PROMPT_CONTROL_SCHEMA_VERSION)
    dispatch: Literal["immediate", "queued"] = "immediate"
    prompt: str
    admission_policy: GatewayPromptAdmissionPolicy = "ready_only"
    chat_session: GatewayChatSessionSelectorV1 | None = None
    execution: GatewayExecutionOverrideV1 | None = None
    turn_timeout_seconds: float | None = Field(default=None, exclude_if=lambda value: value is None)
    inactivity_timeout_seconds: float | None = Field(
        default=None, exclude_if=lambda value: value is None
    )

    @field_validator("prompt")
    @classmethod
    def _prompt_not_blank(cls, value: str) -> str:
        """Validate the direct-control prompt text."""

        if not value.strip():
            raise ValueError("must not be empty")
        return value

    @field_validator("turn_timeout_seconds", "inactivity_timeout_seconds", mode="before")
    @classmethod
    def _validate_service_timeouts(cls, value: object) -> float | None:
        """Validate optional positive finite turn budgets."""

        return validate_optional_service_timeout(value, field_name="turn timeout")

    @model_validator(mode="after")
    def _validate_schema(self) -> "GatewayPromptControlRequestV1":
        """Validate the direct prompt-control schema version."""

        if self.schema_version != GATEWAY_PROMPT_CONTROL_SCHEMA_VERSION:
            raise ValueError(f"schema_version must be {GATEWAY_PROMPT_CONTROL_SCHEMA_VERSION}")
        return self


class GatewayPromptControlResultV1(_StrictGatewayModel):
    """Successful direct prompt-control response body."""

    status: Literal["ok"] = "ok"
    action: Literal["submit_prompt"] = "submit_prompt"
    sent: bool = True
    admission_policy: GatewayPromptAdmissionPolicy
    detail: str
    operation_id: str | None = Field(default=None, exclude_if=lambda value: value is None)
    outcome: Literal["queued", "handed_off"] | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    native_prompt_id: str | None = Field(default=None, exclude_if=lambda value: value is None)
    turn_id: str | None = Field(default=None, exclude_if=lambda value: value is None)

    @model_validator(mode="after")
    def _validate_handoff(self) -> "GatewayPromptControlResultV1":
        """Require the send flag and durable operation ID to agree with the evidence."""

        if self.outcome is not None and (
            not self.operation_id or self.sent != (self.outcome == "handed_off")
        ):
            raise ValueError("Prompt outcome, operation identity, and send flag disagree")
        return self

    @field_validator("detail")
    @classmethod
    def _detail_not_blank(cls, value: str) -> str:
        """Validate the successful prompt-control detail string."""

        if not value.strip():
            raise ValueError("must not be empty")
        return value


class GatewayHeadlessNextPromptSessionRequestV1(_StrictGatewayModel):
    """`POST /v1/control/headless/next-prompt-session` request body."""

    schema_version: int = Field(default=GATEWAY_NEXT_PROMPT_SESSION_SCHEMA_VERSION)
    mode: Literal["new"]

    @model_validator(mode="after")
    def _validate_schema(self) -> "GatewayHeadlessNextPromptSessionRequestV1":
        """Validate the next-prompt-session schema version."""

        if self.schema_version != GATEWAY_NEXT_PROMPT_SESSION_SCHEMA_VERSION:
            raise ValueError(f"schema_version must be {GATEWAY_NEXT_PROMPT_SESSION_SCHEMA_VERSION}")
        return self


class GatewayPromptControlErrorV1(_StrictGatewayModel):
    """Structured refusal payload for direct prompt control."""

    status: Literal["error"] = "error"
    action: Literal["submit_prompt"] = "submit_prompt"
    sent: Literal[False] = False
    admission_policy: GatewayPromptAdmissionPolicy
    error_code: str
    detail: str

    @field_validator("error_code", "detail")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        """Validate non-empty prompt-control error fields."""

        if not value.strip():
            raise ValueError("must not be empty")
        return value


class GatewayRequestCreateV1(_StrictGatewayModel):
    """`POST /v1/requests` request body."""

    schema_version: int = Field(default=GATEWAY_REQUEST_SCHEMA_VERSION)
    kind: GatewayRequestKind
    payload: (
        GatewayRequestPayloadSubmitWorkRequestV1
        | GatewayRequestPayloadSubmitPromptV1
        | GatewayRequestPayloadInterruptV1
    )

    @model_validator(mode="after")
    def _validate_payload_shape(self) -> "GatewayRequestCreateV1":
        """Validate request schema version and payload-kind correspondence."""

        if self.schema_version != GATEWAY_REQUEST_SCHEMA_VERSION:
            raise ValueError(f"schema_version must be {GATEWAY_REQUEST_SCHEMA_VERSION}")
        if self.kind == "submit_work_request" and not isinstance(
            self.payload, GatewayRequestPayloadSubmitWorkRequestV1
        ):
            raise ValueError("submit_work_request requires submit_work_request payload")
        if self.kind == "submit_prompt" and not isinstance(
            self.payload, GatewayRequestPayloadSubmitPromptV1
        ):
            raise ValueError("submit_prompt requires submit_prompt payload")
        if self.kind == "interrupt" and not isinstance(
            self.payload, GatewayRequestPayloadInterruptV1
        ):
            raise ValueError("interrupt requires interrupt payload")
        return self


class GatewayAcceptedRequestV1(_StrictGatewayModel):
    """Receipt for gateway admission, with a saved headless turn reference when available."""

    request_id: str
    request_kind: GatewayRequestKind
    state: GatewayStoredRequestState
    accepted_at_utc: str
    queue_depth: int
    managed_agent_instance_epoch: int
    native_admission: Literal["queued", "handed_off"] | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    native_prompt_id: str | None = Field(default=None, exclude_if=lambda value: value is None)
    turn_id: str | None = Field(default=None, exclude_if=lambda value: value is None)

    @field_validator("request_id", "accepted_at_utc")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        """Validate non-empty accepted-request identifiers and timestamps."""

        if not value.strip():
            raise ValueError("must not be empty")
        return value


class GatewayReminderSendKeysV1(_StrictGatewayModel):
    """Reminder-local raw control-input payload."""

    sequence: str
    ensure_enter: bool = True

    @field_validator("sequence")
    @classmethod
    def _not_blank_sequence(cls, value: str) -> str:
        """Validate non-empty reminder send-keys payloads."""

        if not value.strip():
            raise ValueError("must not be empty")
        return value


class GatewayReminderDefinitionV1(_StrictGatewayModel):
    """Shared mutable reminder fields used by create and update routes."""

    mode: GatewayReminderMode
    title: str
    prompt: str | None = None
    send_keys: GatewayReminderSendKeysV1 | None = None
    ranking: int
    paused: bool = False
    start_after_seconds: int | float | None = None
    deliver_at_utc: str | None = None
    interval_seconds: int | float | None = None

    @field_validator("title", "prompt", "deliver_at_utc")
    @classmethod
    def _optional_not_blank_text(cls, value: str | None) -> str | None:
        """Validate non-empty reminder text and timestamp fields."""

        if value is None:
            return None
        if not value.strip():
            raise ValueError("must not be empty")
        return value

    @field_validator("deliver_at_utc")
    @classmethod
    def _validate_deliver_at_utc(cls, value: str | None) -> str | None:
        """Validate the optional absolute delivery timestamp."""

        if value is None:
            return None
        _parse_gateway_datetime(value)
        return value

    @field_validator("start_after_seconds", "interval_seconds")
    @classmethod
    def _positive_finite_seconds(cls, value: int | float | None) -> int | float | None:
        """Validate one optional positive finite seconds value."""

        if value is None:
            return None
        numeric_value = float(value)
        if not math.isfinite(numeric_value):
            raise ValueError("must be finite")
        if numeric_value <= 0:
            raise ValueError("must be > 0")
        return value

    @model_validator(mode="after")
    def _validate_shape(self) -> "GatewayReminderDefinitionV1":
        """Validate reminder scheduling shape and mode-specific fields."""

        if (self.prompt is None) == (self.send_keys is None):
            raise ValueError("exactly one of prompt or send_keys must be set")
        if (self.start_after_seconds is None) == (self.deliver_at_utc is None):
            raise ValueError("exactly one of start_after_seconds or deliver_at_utc must be set")
        if self.mode == "repeat" and self.interval_seconds is None:
            raise ValueError("repeat reminders require interval_seconds")
        if self.mode == "one_off" and self.interval_seconds is not None:
            raise ValueError("one_off reminders must not include interval_seconds")
        return self


class GatewayReminderCreateBatchV1(_StrictGatewayModel):
    """`POST /v1/reminders` request body."""

    schema_version: int = Field(default=GATEWAY_REMINDER_SCHEMA_VERSION)
    reminders: list[GatewayReminderDefinitionV1]

    @model_validator(mode="after")
    def _validate_schema(self) -> "GatewayReminderCreateBatchV1":
        """Validate the reminder-create batch schema version and contents."""

        if self.schema_version != GATEWAY_REMINDER_SCHEMA_VERSION:
            raise ValueError(f"schema_version must be {GATEWAY_REMINDER_SCHEMA_VERSION}")
        if not self.reminders:
            raise ValueError("reminders must not be empty")
        return self


class GatewayReminderPutV1(GatewayReminderDefinitionV1):
    """`PUT /v1/reminders/{reminder_id}` request body."""

    schema_version: int = Field(default=GATEWAY_REMINDER_SCHEMA_VERSION)

    @model_validator(mode="after")
    def _validate_schema(self) -> "GatewayReminderPutV1":
        """Validate the reminder-update schema version."""

        if self.schema_version != GATEWAY_REMINDER_SCHEMA_VERSION:
            raise ValueError(f"schema_version must be {GATEWAY_REMINDER_SCHEMA_VERSION}")
        return self


class GatewayReminderV1(_StrictGatewayModel):
    """One live reminder returned by gateway reminder routes."""

    schema_version: int = Field(default=GATEWAY_REMINDER_SCHEMA_VERSION)
    reminder_id: str
    mode: GatewayReminderMode
    delivery_kind: GatewayReminderDeliveryKind
    title: str
    prompt: str | None = None
    send_keys: GatewayReminderSendKeysV1 | None = None
    ranking: int
    paused: bool
    selection_state: GatewayReminderSelectionState
    delivery_state: GatewayReminderDeliveryState
    created_at_utc: str
    next_due_at_utc: str
    interval_seconds: int | float | None = None
    last_started_at_utc: str | None = None
    blocked_by_reminder_id: str | None = None

    @field_validator(
        "reminder_id",
        "title",
        "prompt",
        "created_at_utc",
        "next_due_at_utc",
        "last_started_at_utc",
        "blocked_by_reminder_id",
    )
    @classmethod
    def _optional_not_blank(cls, value: str | None) -> str | None:
        """Validate required and optional reminder text fields."""

        if value is None:
            return None
        if not value.strip():
            raise ValueError("must not be empty")
        return value

    @field_validator("created_at_utc", "next_due_at_utc", "last_started_at_utc")
    @classmethod
    def _optional_valid_timestamp(cls, value: str | None) -> str | None:
        """Validate reminder response timestamps."""

        if value is None:
            return None
        _parse_gateway_datetime(value)
        return value

    @field_validator("interval_seconds")
    @classmethod
    def _optional_positive_interval(cls, value: int | float | None) -> int | float | None:
        """Validate the optional repeat interval."""

        if value is None:
            return None
        numeric_value = float(value)
        if not math.isfinite(numeric_value):
            raise ValueError("must be finite")
        if numeric_value <= 0:
            raise ValueError("must be > 0")
        return value

    @model_validator(mode="after")
    def _validate_reminder_shape(self) -> "GatewayReminderV1":
        """Validate response invariants for one reminder."""

        if self.schema_version != GATEWAY_REMINDER_SCHEMA_VERSION:
            raise ValueError(f"schema_version must be {GATEWAY_REMINDER_SCHEMA_VERSION}")
        if (self.prompt is None) == (self.send_keys is None):
            raise ValueError("exactly one of prompt or send_keys must be set")
        if self.mode == "repeat" and self.interval_seconds is None:
            raise ValueError("repeat reminders require interval_seconds")
        if self.mode == "one_off" and self.interval_seconds is not None:
            raise ValueError("one_off reminders must not include interval_seconds")
        if self.delivery_kind == "prompt" and self.prompt is None:
            raise ValueError("delivery_kind=prompt requires prompt")
        if self.delivery_kind == "send_keys" and self.send_keys is None:
            raise ValueError("delivery_kind=send_keys requires send_keys")
        if self.selection_state == "effective" and self.blocked_by_reminder_id is not None:
            raise ValueError("effective reminders must not include blocked_by_reminder_id")
        if self.selection_state == "blocked" and self.blocked_by_reminder_id is None:
            raise ValueError("blocked reminders require blocked_by_reminder_id")
        return self


class GatewayReminderCreateResultV1(_StrictGatewayModel):
    """`POST /v1/reminders` response body."""

    schema_version: int = Field(default=GATEWAY_REMINDER_SCHEMA_VERSION)
    effective_reminder_id: str | None = None
    reminders: list[GatewayReminderV1]

    @field_validator("effective_reminder_id")
    @classmethod
    def _optional_not_blank_reminder_id(cls, value: str | None) -> str | None:
        """Validate one optional effective reminder identifier."""

        if value is None:
            return None
        if not value.strip():
            raise ValueError("must not be empty")
        return value

    @model_validator(mode="after")
    def _validate_schema(self) -> "GatewayReminderCreateResultV1":
        """Validate the reminder-create result schema version."""

        if self.schema_version != GATEWAY_REMINDER_SCHEMA_VERSION:
            raise ValueError(f"schema_version must be {GATEWAY_REMINDER_SCHEMA_VERSION}")
        return self


class GatewayReminderListV1(_StrictGatewayModel):
    """`GET /v1/reminders` response body."""

    schema_version: int = Field(default=GATEWAY_REMINDER_SCHEMA_VERSION)
    effective_reminder_id: str | None = None
    reminders: list[GatewayReminderV1]

    @field_validator("effective_reminder_id")
    @classmethod
    def _optional_not_blank_reminder_id(cls, value: str | None) -> str | None:
        """Validate one optional effective reminder identifier."""

        if value is None:
            return None
        if not value.strip():
            raise ValueError("must not be empty")
        return value

    @model_validator(mode="after")
    def _validate_schema(self) -> "GatewayReminderListV1":
        """Validate the reminder list schema version."""

        if self.schema_version != GATEWAY_REMINDER_SCHEMA_VERSION:
            raise ValueError(f"schema_version must be {GATEWAY_REMINDER_SCHEMA_VERSION}")
        return self


class GatewayReminderDeleteResultV1(_StrictGatewayModel):
    """`DELETE /v1/reminders/{reminder_id}` response body."""

    schema_version: int = Field(default=GATEWAY_REMINDER_SCHEMA_VERSION)
    status: Literal["ok"] = "ok"
    action: Literal["delete_reminder"] = "delete_reminder"
    reminder_id: str
    deleted: Literal[True] = True
    detail: str

    @field_validator("reminder_id", "detail")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        """Validate non-empty delete-response fields."""

        if not value.strip():
            raise ValueError("must not be empty")
        return value

    @model_validator(mode="after")
    def _validate_schema(self) -> "GatewayReminderDeleteResultV1":
        """Validate the reminder deletion schema version."""

        if self.schema_version != GATEWAY_REMINDER_SCHEMA_VERSION:
            raise ValueError(f"schema_version must be {GATEWAY_REMINDER_SCHEMA_VERSION}")
        return self


NotifyBlockRender = Literal["enabled", "disabled"]
NotifyBlockAuthMode = Literal["permissive-log", "required"]
NotifyBlockAuthVerifier = Literal["none", "shared-token"]


class GatewayMailNotifierPutV1(_StrictGatewayModel):
    """`PUT /v1/mail-notifier` request body."""

    schema_version: int = Field(default=GATEWAY_MAIL_NOTIFIER_SCHEMA_VERSION)
    enabled: Literal[True] = True
    interval_seconds: int
    mode: GatewayMailNotifierMode = Field(default=DEFAULT_GATEWAY_MAIL_NOTIFIER_MODE)
    appendix_text: str = ""
    context_error_policy: GatewayMailNotifierContextErrorPolicy = Field(
        default=DEFAULT_GATEWAY_MAIL_NOTIFIER_CONTEXT_ERROR_POLICY
    )
    pre_notification_context_action: GatewayMailNotifierPreNotificationContextAction = Field(
        default=DEFAULT_GATEWAY_MAIL_NOTIFIER_PRE_NOTIFICATION_CONTEXT_ACTION
    )
    notify_block_render: NotifyBlockRender | None = None
    notify_block_auth_mode: NotifyBlockAuthMode | None = None
    notify_block_auth_verifier: NotifyBlockAuthVerifier | None = None
    notify_block_shared_tokens: list[str] | None = None
    notify_block_per_message_chars: int | None = None
    notify_block_total_chars: int | None = None

    @field_validator("interval_seconds")
    @classmethod
    def _positive_interval_seconds(cls, value: int) -> int:
        """Validate a positive notifier polling interval."""

        if value <= 0:
            raise ValueError("must be > 0")
        return value

    @model_validator(mode="after")
    def _validate_schema(self) -> "GatewayMailNotifierPutV1":
        """Validate the notifier request schema version."""

        if self.schema_version != GATEWAY_MAIL_NOTIFIER_SCHEMA_VERSION:
            raise ValueError(f"schema_version must be {GATEWAY_MAIL_NOTIFIER_SCHEMA_VERSION}")
        return self


class GatewayMailNotifierStatusV1(_StrictGatewayModel):
    """`GET|PUT|DELETE /v1/mail-notifier` response body."""

    schema_version: int = Field(default=GATEWAY_MAIL_NOTIFIER_SCHEMA_VERSION)
    enabled: bool
    interval_seconds: int | None = None
    mode: GatewayMailNotifierMode = Field(default=DEFAULT_GATEWAY_MAIL_NOTIFIER_MODE)
    appendix_text: str = ""
    context_error_policy: GatewayMailNotifierContextErrorPolicy = Field(
        default=DEFAULT_GATEWAY_MAIL_NOTIFIER_CONTEXT_ERROR_POLICY
    )
    pre_notification_context_action: GatewayMailNotifierPreNotificationContextAction = Field(
        default=DEFAULT_GATEWAY_MAIL_NOTIFIER_PRE_NOTIFICATION_CONTEXT_ACTION
    )
    notify_block_render: NotifyBlockRender = "enabled"
    notify_block_auth_mode: NotifyBlockAuthMode = "permissive-log"
    notify_block_auth_verifier: NotifyBlockAuthVerifier = "none"
    notify_block_shared_tokens: list[str] = Field(default_factory=list)
    notify_block_per_message_chars: int = 512
    notify_block_total_chars: int = 2048
    supported: bool
    support_error: str | None = None
    last_poll_at_utc: str | None = None
    last_notification_at_utc: str | None = None
    last_error: str | None = None

    sync: GatewayMailSyncStatusV1 | None = None

    @field_validator("interval_seconds")
    @classmethod
    def _optional_positive_interval(cls, value: int | None) -> int | None:
        """Validate the optional notifier interval."""

        if value is None:
            return None
        if value <= 0:
            raise ValueError("must be > 0")
        return value

    @field_validator(
        "support_error",
        "last_poll_at_utc",
        "last_notification_at_utc",
        "last_error",
    )
    @classmethod
    def _optional_not_blank_text(cls, value: str | None) -> str | None:
        """Validate optional notifier status text fields."""

        if value is None:
            return None
        if not value.strip():
            raise ValueError("must not be empty")
        return value

    @model_validator(mode="after")
    def _validate_notifier_status(self) -> "GatewayMailNotifierStatusV1":
        """Validate notifier status invariants."""

        if self.schema_version != GATEWAY_MAIL_NOTIFIER_SCHEMA_VERSION:
            raise ValueError(f"schema_version must be {GATEWAY_MAIL_NOTIFIER_SCHEMA_VERSION}")
        if self.enabled and self.interval_seconds is None:
            raise ValueError("enabled notifier status requires interval_seconds")
        return self


class GatewayHookObservationCountersV1(_StrictGatewayModel):
    """Bounded hook observation counters published on gateway status."""

    events_seen: int = 0
    normalized_events: int = 0
    unknown_events: int = 0
    malformed_events: int = 0
    orphan_terminals: int = 0
    orphan_generations: int = 0
    duplicate_events: int = 0
    steer_events: int = 0
    turn_epochs: int = 0
    compaction_boundaries: int = 0
    allow_settles: int = 0
    deny_settles: int = 0
    terminal_gaps: int = 0


class GatewayObservationChannelV1(_StrictGatewayModel):
    """Additive state for one provider hook observation channel.

    Mirrors the tracked-state observation-channel payload without importing
    ``houmao.server.models`` (which imports this module).
    """

    channel: Literal["hook"] = "hook"
    provider: str = "claude"
    state: HookChannelState
    detail: str | None = None
    generation: int | None = None
    last_event_name: str | None = None
    last_event_at_utc: str | None = None
    last_sequence: int | None = None
    counters: GatewayHookObservationCountersV1 | None = None
    conflict_reasons: list[str] = Field(default_factory=list)


class GatewayStatusV1(_StrictGatewayModel):
    """Stable gateway status shared by `state.json` and `GET /v1/status`."""

    schema_version: int = Field(default=GATEWAY_STATE_SCHEMA_VERSION)
    protocol_version: GatewayProtocolVersion = Field(default=GATEWAY_PROTOCOL_VERSION)
    attach_identity: str
    backend: BackendKind
    mode: RunMode | None = Field(default=None, exclude_if=lambda value: value is None)
    tmux_session_name: str
    gateway_health: GatewayHealthState
    managed_agent_connectivity: GatewayConnectivityState
    managed_agent_recovery: GatewayRecoveryState
    request_admission: GatewayAdmissionState
    terminal_surface_eligibility: GatewaySurfaceEligibilityState
    active_execution: GatewayExecutionState
    execution_mode: GatewayCurrentExecutionMode = Field(default="detached_process")
    queue_depth: int
    gateway_host: GatewayHost | None = None
    gateway_port: int | None = None
    gateway_tmux_window_id: str | None = None
    gateway_tmux_window_index: str | None = None
    gateway_tmux_pane_id: str | None = None
    managed_agent_instance_epoch: int
    managed_agent_instance_id: str | None = None
    observation_channels: list[GatewayObservationChannelV1] | None = None
    native_surface_kind: Literal["terminal", "web", "headless"] | None = None
    native_surface: NativeSurfaceV1 | None = None
    native_surface_eligibility: GatewaySurfaceEligibilityState | None = None
    web: GatewayWebControlStateV1 | None = None
    service: ManagedControlObservationV1 | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    capabilities: ManagedControlCapabilitiesV1 | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    observation: ManagedControlObservationV1 | None = Field(
        default=None, exclude_if=lambda value: value is None
    )

    @field_validator(
        "attach_identity",
        "tmux_session_name",
        "gateway_tmux_window_id",
        "gateway_tmux_window_index",
        "gateway_tmux_pane_id",
        "managed_agent_instance_id",
    )
    @classmethod
    def _optional_not_blank(cls, value: str | None) -> str | None:
        """Validate optional status string fields."""

        if value is None:
            return None
        if not value.strip():
            raise ValueError("must not be empty")
        return value

    @field_validator("queue_depth", "managed_agent_instance_epoch")
    @classmethod
    def _non_negative_int(cls, value: int) -> int:
        """Validate non-negative queue and epoch counters."""

        if value < 0:
            raise ValueError("must be >= 0")
        return value

    @field_validator("gateway_port")
    @classmethod
    def _gateway_port_range(cls, value: int | None) -> int | None:
        """Validate the optional published live gateway port."""

        if value is None:
            return None
        if value < 1 or value > 65535:
            raise ValueError("must be between 1 and 65535")
        return value

    @model_validator(mode="after")
    def _validate_schema(self) -> "GatewayStatusV1":
        """Validate schema version and offline-status invariants."""

        if self.schema_version != GATEWAY_STATE_SCHEMA_VERSION:
            raise ValueError(f"schema_version must be {GATEWAY_STATE_SCHEMA_VERSION}")
        if self.service is not None and (
            self.mode != "service"
            or self.native_surface is not None
            or self.service.source != "service_native"
        ):
            raise ValueError("Service state requires native service evidence and service mode")
        if self.gateway_health == "not_attached":
            if self.gateway_host is not None or self.gateway_port is not None:
                raise ValueError("offline gateway status must omit live gateway host and port")
        elif self.gateway_host is None or self.gateway_port is None:
            raise ValueError("healthy gateway status must include live gateway host and port")

        tmux_fields = (
            self.gateway_tmux_window_id,
            self.gateway_tmux_window_index,
            self.gateway_tmux_pane_id,
        )
        if self.execution_mode == "detached_process":
            if any(value is not None for value in tmux_fields):
                raise ValueError(
                    "detached_process gateway status must not include gateway tmux surface fields"
                )
            return self

        if self.gateway_health == "healthy":
            if self.gateway_tmux_window_id is None or self.gateway_tmux_window_index is None:
                raise ValueError(
                    "healthy tmux_auxiliary_window gateway status requires "
                    "gateway_tmux_window_id and gateway_tmux_window_index"
                )
        elif any(value is not None for value in tmux_fields):
            if self.gateway_tmux_window_id is None or self.gateway_tmux_window_index is None:
                raise ValueError(
                    "tmux_auxiliary_window gateway status requires "
                    "gateway_tmux_window_id and gateway_tmux_window_index when tmux metadata "
                    "is present"
                )
        if self.gateway_tmux_window_index == "0":
            raise ValueError("gateway tmux window index must not be 0")
        return self


class GatewayServiceRequestSnapshotV1(_StrictGatewayModel):
    """Read exact request evidence from the persistent native owner."""

    request_id: str
    generation_id: str
    service_incarnation: str
    native_session_id: str
    native_turn_id: str | None = None
    state: Literal[
        "reserved", "submitting", "handed_off", "completed", "interrupted", "failed", "uncertain"
    ]
    accepted_at_utc: str | None = None
    handoff_at_utc: str | None = None
    completed_at_utc: str | None = None
    events: list[SessionEvent] = Field(default_factory=list)
    activity: ServiceTurnActivityV1 | None = None

    @field_validator("events", mode="before")
    @classmethod
    def _decode_session_events(cls, value: object) -> list[SessionEvent]:
        """Decode public JSON objects before strict gateway dataclass validation."""

        return TypeAdapter(list[SessionEvent]).validate_python(value, strict=False)

    @field_validator("activity", mode="before")
    @classmethod
    def _decode_activity(cls, value: object) -> ServiceTurnActivityV1 | None:
        """Decode optional live service activity dicts under strict gateway validation."""

        if value is None or isinstance(value, ServiceTurnActivityV1):
            return value
        return ServiceTurnActivityV1.model_validate(value)


class GatewayHeadlessControlStateV1(_StrictGatewayModel):
    """Read-optimized live control posture for one attached headless agent."""

    schema_version: int = Field(default=GATEWAY_STATE_SCHEMA_VERSION)
    runtime_resumable: bool
    tmux_session_live: bool
    can_accept_prompt_now: bool
    interruptible: bool
    chat_session: GatewayHeadlessChatSessionStateV1
    request_admission: GatewayAdmissionState
    active_execution: GatewayExecutionState
    queue_depth: int
    active_turn_id: str | None = None

    @field_validator("queue_depth")
    @classmethod
    def _non_negative_queue_depth(cls, value: int) -> int:
        """Validate the live queue depth."""

        if value < 0:
            raise ValueError("must be >= 0")
        return value

    @field_validator("active_turn_id")
    @classmethod
    def _active_turn_id_not_blank(cls, value: str | None) -> str | None:
        """Validate the optional active turn id."""

        if value is None:
            return None
        if not value.strip():
            raise ValueError("must not be empty")
        return value

    @model_validator(mode="after")
    def _validate_schema(self) -> "GatewayHeadlessControlStateV1":
        """Validate the shared gateway-state schema version."""

        if self.schema_version != GATEWAY_STATE_SCHEMA_VERSION:
            raise ValueError(f"schema_version must be {GATEWAY_STATE_SCHEMA_VERSION}")
        return self


GatewayMemoryEntryKind = Literal["file", "directory", "symlink", "other"]
GatewayMemoryActionKind = Literal[
    "write_page",
    "append_page",
    "delete_page",
]


class GatewayMemorySummaryV1(_StrictGatewayModel):
    """`GET /v1/memory` response body."""

    schema_version: int = Field(default=GATEWAY_MEMORY_SCHEMA_VERSION)
    memory_root: str
    memo_file: str
    pages_dir: str

    @field_validator("memory_root", "memo_file", "pages_dir")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        """Validate required memory summary strings."""

        if not value.strip():
            raise ValueError("must not be empty")
        return value

    @model_validator(mode="after")
    def _validate_schema(self) -> "GatewayMemorySummaryV1":
        """Validate the memory schema version."""

        if self.schema_version != GATEWAY_MEMORY_SCHEMA_VERSION:
            raise ValueError(f"schema_version must be {GATEWAY_MEMORY_SCHEMA_VERSION}")
        return self


class GatewayMemoryMemoResponseV1(_StrictGatewayModel):
    """Memory memo response body."""

    schema_version: int = Field(default=GATEWAY_MEMORY_SCHEMA_VERSION)
    memo_file: str
    content: str

    @field_validator("memo_file")
    @classmethod
    def _memo_file_not_blank(cls, value: str) -> str:
        """Validate the memo file string."""

        if not value.strip():
            raise ValueError("must not be empty")
        return value


class GatewayMemoryMemoWriteRequestV1(_StrictGatewayModel):
    """Memory memo write or append request body."""

    schema_version: int = Field(default=GATEWAY_MEMORY_SCHEMA_VERSION)
    content: str


class GatewayMemoryPagePathRequestV1(_StrictGatewayModel):
    """Pages-directory path request body."""

    schema_version: int = Field(default=GATEWAY_MEMORY_SCHEMA_VERSION)
    path: str

    @field_validator("path")
    @classmethod
    def _path_not_blank(cls, value: str) -> str:
        """Validate one page-relative path string."""

        if not value.strip():
            raise ValueError("must not be empty")
        return value


class GatewayMemoryPageTreeRequestV1(_StrictGatewayModel):
    """Pages-directory tree request body."""

    schema_version: int = Field(default=GATEWAY_MEMORY_SCHEMA_VERSION)
    path: str = "."

    @field_validator("path")
    @classmethod
    def _path_not_blank(cls, value: str) -> str:
        """Validate one optional page-relative tree path string."""

        if not value.strip():
            raise ValueError("must not be empty")
        return value


class GatewayMemoryPageWriteRequestV1(GatewayMemoryPagePathRequestV1):
    """Pages-directory file write or append request body."""

    content: str


class GatewayMemoryPageEntryV1(_StrictGatewayModel):
    """One pages-directory entry returned by memory routes."""

    path: str
    relative_link: str
    absolute_path: str
    kind: GatewayMemoryEntryKind
    size_bytes: int | None = None

    @field_validator("path", "relative_link", "absolute_path")
    @classmethod
    def _path_not_blank(cls, value: str) -> str:
        """Validate one page entry path string."""

        if not value.strip():
            raise ValueError("must not be empty")
        return value

    @field_validator("size_bytes")
    @classmethod
    def _optional_non_negative_size(cls, value: int | None) -> int | None:
        """Validate optional file size."""

        if value is None:
            return None
        if value < 0:
            raise ValueError("must be >= 0")
        return value


class GatewayMemoryPagePathResolutionV1(_StrictGatewayModel):
    """Pages-directory path resolution response body."""

    schema_version: int = Field(default=GATEWAY_MEMORY_SCHEMA_VERSION)
    path: str
    relative_link: str
    absolute_path: str
    exists: bool
    kind: GatewayMemoryEntryKind | None = None
    size_bytes: int | None = None

    @field_validator("path", "relative_link", "absolute_path")
    @classmethod
    def _path_not_blank(cls, value: str) -> str:
        """Validate one page path-resolution string."""

        if not value.strip():
            raise ValueError("must not be empty")
        return value

    @field_validator("size_bytes")
    @classmethod
    def _optional_non_negative_size(cls, value: int | None) -> int | None:
        """Validate optional file size."""

        if value is None:
            return None
        if value < 0:
            raise ValueError("must be >= 0")
        return value


class GatewayMemoryPageTreeResponseV1(_StrictGatewayModel):
    """Pages-directory tree response body."""

    schema_version: int = Field(default=GATEWAY_MEMORY_SCHEMA_VERSION)
    root: str
    path: str
    entries: list[GatewayMemoryPageEntryV1]

    @field_validator("root", "path")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        """Validate tree response path strings."""

        if not value.strip():
            raise ValueError("must not be empty")
        return value


class GatewayMemoryPageResponseV1(_StrictGatewayModel):
    """Pages-directory file read response body."""

    schema_version: int = Field(default=GATEWAY_MEMORY_SCHEMA_VERSION)
    path: str
    relative_link: str
    absolute_path: str
    content: str

    @field_validator("path", "relative_link", "absolute_path")
    @classmethod
    def _path_not_blank(cls, value: str) -> str:
        """Validate one page file path string."""

        if not value.strip():
            raise ValueError("must not be empty")
        return value


class GatewayMemoryActionResponseV1(_StrictGatewayModel):
    """Memory mutation response body."""

    schema_version: int = Field(default=GATEWAY_MEMORY_SCHEMA_VERSION)
    success: bool = True
    action: GatewayMemoryActionKind
    path: str | None = None
    relative_link: str | None = None
    absolute_path: str | None = None
    detail: str

    @field_validator("path", "relative_link", "absolute_path", "detail")
    @classmethod
    def _optional_not_blank(cls, value: str | None) -> str | None:
        """Validate optional action path strings and required detail."""

        if value is None:
            return None
        if not value.strip():
            raise ValueError("must not be empty")
        return value


def format_gateway_validation_error(prefix: str, exc: ValidationError) -> str:
    """Format gateway validation errors for operator-facing messages.

    Parameters
    ----------
    prefix:
        Human-readable prefix describing the payload being validated.
    exc:
        Pydantic validation error raised for the payload.

    Returns
    -------
    str
        Concise message containing the first few field-level validation errors.
    """

    details: list[str] = []
    for issue in exc.errors(include_url=False):
        location = _format_error_location(issue.get("loc", ()))
        details.append(f"{location}: {issue.get('msg', 'validation failed')}")
        if len(details) >= 3:
            break
    joined = "; ".join(details) if details else "validation failed"
    return f"{prefix}: {joined}"


def _format_error_location(location: object) -> str:
    """Render one pydantic error location as a dotted field path."""

    if not isinstance(location, tuple) or not location:
        return "$"

    path = "$"
    for item in location:
        if isinstance(item, int):
            path += f"[{item}]"
            continue
        path += f".{item}"
    return path
