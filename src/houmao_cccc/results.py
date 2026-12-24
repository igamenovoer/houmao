"""Content projections shared by the managed CLI and the optional gateway's HTTP routes."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

Handle = Annotated[str, Field(min_length=1, max_length=256)]
Descriptor = Annotated[str, Field(min_length=1, max_length=1024)]
Label = Annotated[str, Field(max_length=128, pattern=r"^[a-zA-Z0-9_.:-]*$")]


class Projection(BaseModel):
    """Allow only declared public fields across a service boundary."""

    model_config = ConfigDict(extra="ignore", strict=True)


class Member(Projection):
    """Public identity of an addressable native Actor."""

    id: Descriptor
    title: str | None = None
    role: str | None = None
    enabled: bool | None = None
    receive_status: Label | None = None


class Members(Projection):
    """The selected Actor's addressable roster."""

    members: list[Member]


class PreviewResult(Projection):
    """A full-length projected prefix and digest under its fresh message handle."""

    handle: Handle
    sender: Descriptor
    timestamp: Descriptor
    mode: Literal["send", "request_reply"]
    reply_to: Handle | None = None
    preview: str = Field(max_length=50)
    preview_truncated: bool
    body_md5: str = Field(pattern=r"^[0-9a-f]{32}$")


class MessagePage(Projection):
    """A bounded ordered page from an original Actor-visible snapshot."""

    messages: list[PreviewResult] = Field(max_length=100)
    next_cursor: str | None


class Stored(Projection):
    """A chat mutation confirmed by provider evidence."""

    status: Literal["stored"]
    operation_id: Descriptor
    handle: Handle


class DeferredStored(Projection):
    """One confirmed deferred write."""

    status: Literal["stored"]
    operation_id: Descriptor
    event_ref: str


class Marker(Projection):
    """Silent Actor-specific read or processing status."""

    status: Literal["read", "processed"]
    handle: Handle


class Reconciled(Projection):
    """A scoped original write has either a stored handle or unknown coverage."""

    status: Literal["stored", "unknown"]
    operation_id: Descriptor
    handle: Handle | None = None
    coverage: Literal["complete", "incomplete", "no_local_intent"] | None = None

    @model_validator(mode="after")
    def validate_outcome(self) -> Reconciled:
        """Require exactly the evidence applicable to the decision."""
        if (self.status == "stored") != (self.handle is not None) or (self.status == "unknown") != (
            self.coverage is not None
        ):
            raise ValueError("Incomplete operation evidence")
        return self


class Notice(Projection):
    """Native count-notice handoff status."""

    dispatch_id: Descriptor
    outcome: Label
    watermark: int
    retryable: bool | None = None
    error_code: Label | None = None


class Attempt(Projection):
    """One native delivery attempt with its scoped evidence."""

    id: Descriptor | None = None
    attempt_id: Descriptor | None = None
    event_id: Descriptor | None = None
    actor_id: Descriptor | None = None
    actor_generation: Descriptor | None = None
    lease_generation: int | None = None
    sequence: int | None = None
    state: Label | None = None
    retryable: bool | None = None
    error_code: Label | None = None
    record_kind: Label | None = None
    inbox_state: Label | None = None
    retrieved: bool | None = None
    notice: Notice | None = None


class Milestone(Projection):
    """Provenance for one recipient observation."""

    evidence_kind: Literal["agent_reported", "harness_observed"]


class Milestones(Projection):
    """Evidence established for one original registration."""

    queued: Milestone | None = None
    processed: Milestone | None = None
    presented: Milestone | None = None


class NativeProgress(Projection):
    """Native response facts visible to a recipient or sender."""

    delivery_state: Label | None = None
    replied: bool | None = None
    reply_requested: bool | None = None
    cancelled: bool | None = None


class InboxProgress(Projection):
    """Explicit read state independent of private retrieval and presentation."""

    inbox_state: Label | None = None
    retrieved: bool | None = None
    acknowledged: bool | None = None


class Recipient(Projection):
    """One addressed registration with typed observations."""

    actor_id: Descriptor
    actor_generation: Descriptor
    native: NativeProgress
    milestones: Milestones
    inbox: InboxProgress


class Counts(Projection):
    """Numbers of supported settled milestones."""

    queued: int
    presented: int
    processed: int


class Coverage(Projection):
    """Completeness of each independent progress source."""

    recipients: Literal["original_registrations", "attempts_only", "unavailable"]
    native: Literal["available", "partial", "unavailable"]
    vendor: Literal["complete", "incomplete"]
    attempts_truncated: bool | None


class Progress(Projection):
    """Scoped and bounded progress for the selected event."""

    recipient_count: int
    counts: Counts
    coverage: Coverage
    recipients: list[Recipient]
    next_cursor: str | None


class DeliveryProgress(Projection):
    """Status and safe references for one ordinary delivery read."""

    handle: Handle
    progress: Progress
    deliveries: list[Attempt] = Field(max_length=100)
    has_more: bool | None


RESULTS: dict[str, type[BaseModel]] = {
    "chat.members": Members,
    "chat.inbox": MessagePage,
    "chat.history": MessagePage,
    "chat.preview": PreviewResult,
    "chat.send": Stored,
    "chat.reply": Stored,
    "chat.mark-read": Marker,
    "chat.mark-processed": Marker,
    "chat.progress": DeliveryProgress,
    "operations.reconcile": Reconciled,
    "cccc-mail.send": DeferredStored,
    "cccc-mail.reply": DeferredStored,
}


class DeferredIdentity(Projection):
    """Selected Actor and deferred channel."""

    backend: Literal["cccc-mail"]
    binding_id: Descriptor
    group_id: Descriptor
    actor_id: Descriptor


class DeferredStatus(DeferredIdentity):
    """Bounded non-consuming observations of the deferred service."""

    connection: Label
    qualified: bool
    available: bool
    observed_at: str | None
    observation_age_seconds: float | None
    stale: bool
    current_truth: Literal["unknown", "sampled"]
    pending_count: int | None
    count_accuracy: Label
    consumed: Literal[False]


class Cursor(Projection):
    """An authoritative native deferred boundary."""

    event_id: str
    ts: str = ""
    updated_at: str = ""


class DeferredCursor(DeferredIdentity):
    """The native cursor and its binding-scoped reference."""

    cursor: Cursor
    cursor_ref: str
    consumed: bool


class DeferredReceipt(Projection):
    """An authoritative decision associated with one consuming operation."""

    operation_id: Descriptor
    actor_generation: Descriptor
    before_cursor: str
    after_cursor: str
    event_ids: list[str]
    outcome: Literal["consumed", "empty"]
    read_event_id: str
    before_cursor_ref: str
    after_cursor_ref: str
    read_ref: str
    event_refs: list[str]


class ReceiptLookup(DeferredIdentity):
    """Scope a remembered batch decision to the caller's reference."""

    operation_id: Descriptor
    read_ref: str
    found: bool
    consumed: Literal[False]
    outcome: Literal["unknown", "consumed", "empty"]
    receipt: DeferredReceipt | None = None
    expected_cursor: str | None = None
    selected_through: str | None = None
    current_cursor: str | None = None
    recovery: Literal["review_required", "released"] | None = None


class DeferredContent(Projection):
    """Visible native content and message ancestry."""

    message_mode: Literal["mail"]
    text: str
    to: list[str] | None = None
    reply_to: str | None = None


class DeferredMessage(Projection):
    """One complete selected deferred message."""

    id: Descriptor
    event_id: Descriptor
    event_ref: str
    by: Descriptor
    ts: str
    kind: Literal["chat.message"]
    data: DeferredContent


class DeferredBatch(DeferredCursor):
    """A bounded peek or consuming read of corresponding native messages."""

    messages: list[DeferredMessage]
    has_more: bool
    count_accuracy: Label | None = None
    operation_id: Descriptor | None = None
    read_ref: str | None = None
    outcome: Label | None = None
    receipt: DeferredReceipt | None = None


class DeferredHistoryRow(Projection):
    """One retained deferred event under its selected Actor scope."""

    sender: Descriptor
    timestamp: Descriptor
    text: str
    event_ref: str


class DeferredHistory(Projection):
    """A page from the non-consuming deferred history operation."""

    messages: list[DeferredHistoryRow]
    next_cursor: str | None


RESULTS.update(
    {
        "cccc-mail.status": DeferredStatus,
        "cccc-mail.cursor": DeferredCursor,
        "cccc-mail.receipt": ReceiptLookup,
        "cccc-mail.peek": DeferredBatch,
        "cccc-mail.consume": DeferredBatch,
        "cccc-mail.history": DeferredHistory,
    }
)
