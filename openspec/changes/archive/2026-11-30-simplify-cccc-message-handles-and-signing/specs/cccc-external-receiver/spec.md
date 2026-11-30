# Spec Delta

## MODIFIED Requirements

### Requirement: Gateway Reads and Acknowledgments Are Message Scoped

Houmao SHALL use the qualified provider’s existing bounded headers, immutable body pages, and idempotent final-page receipt for one addressed event. The gateway SHALL resolve an agent’s handle and perform the receipt exchange under the current Group, Actor generation, lease, and binding. Reading pages SHALL preserve unread state. The gateway SHALL retain the distinction between a page served to the harness and a body presented to the agent.

#### Scenario: An Agent Opens a Message Behind an Oversized Head

- **WHEN** the agent selects an addressed event by its scope-bound reference
- **THEN** the provider returns just the selected body page, budgets the complete serialized result including gateway overhead, and preserves older unread items

#### Scenario: A Client Presents Another Message’s Continuation

- **WHEN** a cursor is used with a different event, owner, registration, binding, or incompatible paging parameters
- **THEN** the operation fails explicitly without exposing the other body or altering counts

#### Scenario: Two Readers Acknowledge the Same Event

- **WHEN** two authorized callers acknowledge the same addressed event under the same registration, or one retries after an interrupted response
- **THEN** at most one unread-to-read transition commits and both can reconcile the acknowledged state after restart
- **AND** merely listing or reading a partial page never acknowledges the event, and another registration’s handle cannot acknowledge this recipient’s copy

#### Scenario: A Selected Message Handle Expires

- **WHEN** the caller’s handle expires before acknowledgment
- **THEN** it can refresh the exact visible event under current authority, obtain a new handle, and explicitly acknowledge the retained copy

#### Scenario: An Unsettled Receipt Expires

- **WHEN** an internal final-page receipt expires before an eligible retained copy is acknowledged
- **THEN** the gateway can reopen that event under the same authority, obtain a fresh receipt and reconcile one exact ACK
- **AND** an expired agent handle still requires a scoped refresh, and a receipt never becomes an agent-facing argument

### Requirement: Receiver Compatibility Is Explicitly Negotiated

The integration SHALL verify protocol v2, Actor generation, negotiated limits and the existing operations required by each receiver mode. Gateway chat SHALL require `chat_inbox_notices_v1`. Houmao SHALL implement handles and progress against the shipped CCCC interfaces and vendor namespace without an additional CCCC patch.

#### Scenario: Stock Service Lacks the Receiver Interface

- **WHEN** a healthy CCCC service does not advertise the required receiver contract
- **THEN** the client reports managed receiver incompatibility before receiving chat, independently of support for native status and vendor ledger events on stock CCCC
- **AND THEN** it excludes human Web messaging, administrator MCP, terminal injection, and body-specific native receivers as substitutes

#### Scenario: Protocol Version Is Unsupported

- **WHEN** the service advertises an unsupported protocol version or omits a required capability for the selected transport or client
- **THEN** the affected operations remain unavailable with a safe compatibility diagnostic before any claim or mutation

#### Scenario: Either End Has Only Full-Message Gateway Delivery

- **WHEN** a new plugin connects to an older receiver or an old gateway requests a chat lease from the upgraded provider
- **THEN** gateway chat fails with a compatibility diagnostic before any full-body offer or prompt
- **AND** independently qualified direct pull and Mail remain separately identified

### Requirement: A Pull Returns One Bounded Snapshot of Pending Chat

Each native direct pull SHALL atomically select a bounded ordered prefix under the current direct lease. Houmao’s handle-based direct CLI SHALL request single-item selections when assembling a bounded ordered result for the agent. Scheduled gateway polling SHALL read the authoritative count and watermark without claiming message bodies.

#### Scenario: Multiple Messages Are Pending at the Pull Boundary

- **WHEN** a direct client requests several independently acknowledgeable items
- **THEN** each provider call selects at most one event under its own snapshot, and later arrivals can join a later selection
- **AND** a managed gateway poll returns notice metadata

#### Scenario: The Next Message Does Not Fit in the Same Pull

- **WHEN** another complete item would exceed negotiated credit or the remaining CLI response budget
- **THEN** the client bounds the native selection and identifies the fitting prefix or the provider’s typed single-offer size failure
- **AND** any already exposed claim retains its own scope and reconciliation evidence, and the gateway inbox can still serve retained addressed items in pages

### Requirement: Direct Receivers Acknowledge Exact Retrieved Batches

The deployed provider SHALL retain atomic settlement of its recorded direct batch using the existing finite Actor-scoped receipt, including after lease release. Houmao SHALL privately bind each new agent handle to one separately recorded single-item batch. Its ACK SHALL submit only that receipt. Historical multi-item receipts SHALL retain their original meaning.

#### Scenario: A Later CLI Invocation Acknowledges a Direct Pull

- **WHEN** the same Actor acknowledges the middle of three separately claimed items after releasing the direct lease
- **THEN** the provider records direct read and clears unread once for that item, preserving sibling outcomes and any notice evidence

#### Scenario: A Direct Receipt Is Repeated or Used Outside Its Scope

- **WHEN** the same Actor repeats a previously settled direct acknowledgment
- **THEN** CCCC returns the original result without advancing another claim
- **AND WHEN** another Actor, a replacement registration, or an expired unsettled receipt is presented
- **THEN** the provider rejects it with a typed scope or expiry error and leaves other deliveries intact

#### Scenario: A Direct Retrieval Is Never Acknowledged

- **WHEN** the acknowledgment window expires after possible exposure
- **THEN** the provider records uncertainty for the exposed claim and excludes it from automatic re-offering

#### Scenario: A Retained Claim Contains Multiple Events

- **WHEN** a caller selects one member of an earlier multi-item provider claim
- **THEN** Houmao reports that individual settlement is unavailable for that claim and preserves every sibling instead of submitting the batch receipt

#### Scenario: A Compatible Registration Reconnects After Partial Settlement

- **WHEN** receipt or handle lookup resumes after a restart
- **THEN** the same binding can reconcile retained singleton claims and fresh handles against their original receipts, and a replacement registration cannot inherit them

## ADDED Requirements

### Requirement: Native Send Status Is Produced by CCCC Operations

The integration SHALL use supported native operations for the original message and consume CCCC’s resulting projection. Only the daemon SHALL author `runtime.delivery`. The sender’s native transport state SHALL equal the latest daemon observation for the original source event and recipient. CCCC’s daemon SHALL own the delivery, Mail and reply facts used by the stock interface.

#### Scenario: A Native Transport Accepts the Original Send

- **WHEN** CCCC undertakes a real per-message handoff and the supported recipient transport accepts the original payload
- **THEN** its claim denotes the start of the attempt and its acceptance is visible as `delivery_state=accepted` for that recipient through `ledger_statuses` and the stock interface
- **AND** Houmao can also record an exact gateway queue observation if it witnessed one

#### Scenario: A Gateway Is Offline or Receives Only a Count Notice

- **WHEN** the provider stores ordinary Send M for an offline B, or B’s gateway later settles a notice covering M’s arrival watermark
- **THEN** storage and notice settlement supply no per-message native acceptance or read state for M
- **AND** Houmao preserves any actual empty, claimed, accepted, failed, ambiguous or withdrawn native state on M and never dispatches a second body to manufacture a receipt

#### Scenario: A Recipient Consumes Mail or Moves a Linked Task

- **WHEN** a recipient consumes an actual Mail prefix or an authorized actor moves an explicitly linked task to `active` or `done`
- **THEN** CCCC shows the Mail read cursor or the actual task state in its own interface
- **AND** an ordinary Send retains its original mode and gains no invented native read or processed field

#### Scenario: A Recipient Replies After Acting

- **WHEN** an addressed recipient replies through the supported reply operation
- **THEN** the one child carries `reply_to` for the original event and CCCC derives the original recipient’s reply status with its existing cancellation rules
- **AND** the sender can still inspect a prior empty or ambiguous transport state alongside a real reply

### Requirement: Vendor Progress Uses the Existing Group Ledger Extension

Houmao SHALL publish silent `x.houmao.message_progress` events through a trusted adapter using CCCC’s existing `event_append` daemon operation. Each observation SHALL reference its original Group, event, recipient registration and generation, stage, evidence kind and stable evidence ID. It SHALL be recoverable through existing ledger queries without adding stock status fields, changing CCCC source, or requiring a custom Web interface.

#### Scenario: A Recorder Restarts After an Uncertain Append

- **WHEN** a gateway retries an observation after losing the append response or an index rebuild sees duplicate records
- **THEN** readers fold them into one logical observation for that original recipient and evidence ID and retain independent observations for other events or recipients
- **AND** replay creates zero chat events, receiver offers or model prompts

#### Scenario: The Agent Receives Only a Notice, Header or Partial Body

- **WHEN** the gateway has only a count, has served a page itself, or has evidence of only part of a body in model input
- **THEN** it can expose those specific facts and leaves presentation of the complete message unknown
- **AND** it records `queued` only for a durable gateway queue entry identifying the specific message, and `presented` only with matching model-input evidence

#### Scenario: A Sender Queries an Unavailable or Rebuilt Index

- **WHEN** a trusted adapter has a gap or recovers using a bounded `ledger_search` over all event kinds
- **THEN** the lookup preserves available native facts, identifies gaps in vendor coverage, and eventually recovers scoped observations by original event and recipient generation
- **AND** querying or replaying the index changes no inbox, native state, chat transcript, or agent prompt
