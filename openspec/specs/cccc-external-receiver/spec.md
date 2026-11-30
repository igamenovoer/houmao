# cccc-external-receiver Specification

## Purpose

Define the provider-side contract that lets an external gateway receive CCCC delivery attempts and report actual handoff without giving CCCC control of its agent process.

## Requirements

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

### Requirement: Provider Credentials Authorize One Actor Registration

The receiver interface SHALL authenticate credentials bound to a preprovisioned Group, Actor, and registration generation. Provider operations SHALL derive sender and visibility authority from that grant. Binding credentials SHALL NOT authorize service administration, another Actor, or human-user impersonation.

#### Scenario: Actor Token Is Used With Another Group

- **WHEN** a request supplies Group or Actor selectors outside its authenticated grant
- **THEN** the provider rejects it before reading private history or changing state

#### Scenario: Actor Name Is Recreated

- **WHEN** an Actor is removed and recreated with the same display identifier
- **THEN** grants and receiver leases for its former registration fail as stale

### Requirement: External Receivers Do Not Grant Process Ownership

An externally controlled Actor SHALL identify its receive capability separately from a CCCC-managed runtime. Group, Actor, or receiver lifecycle operations SHALL NOT launch, stop, reset, or inject directly into the external agent body.

#### Scenario: CCCC Group Is Stopped

- **WHEN** an operator stops a Group containing a Houmao-backed external Actor
- **THEN** CCCC stops offers and retires applicable receive authority
- **AND THEN** the Houmao body remains running with its conversation intact

### Requirement: One Current Receiver Lease Controls Intake

CCCC SHALL allow one active intake lease per Actor registration across gateway and direct clients. Each lease SHALL authorize a transport and fence retired streams, polls, notice starts and settlements, or direct claims. A replacement SHALL wait for release or expiry unless a CCCC operator authorizes takeover.

#### Scenario: Two Receivers Claim the Same Actor

- **WHEN** a gateway or direct client requests intake while another holds the valid lease
- **THEN** it receives a lease conflict and the current receiver retains exclusive intake authority

#### Scenario: Gateway Crashes Before Its Lease Expires

- **WHEN** a replacement gateway or direct CLI presents ordinary Actor credentials while the crashed gateway's lease remains valid
- **THEN** acquisition reports a conflict until the old lease expires or a CCCC operator retires it
- **AND THEN** the replacement can resume provider-owned unstarted work under its new generation

#### Scenario: Gateway Switches Transport

- **WHEN** a running gateway changes between pull and push
- **THEN** it retires the old receiver generation before the new transport acquires intake
- **AND THEN** CCCC rejects new delivery operations from the retired generation

#### Scenario: Actor Credentials Attempt Forced Takeover

- **WHEN** a request with only ordinary Actor authority asks to replace an unexpired receiver lease
- **THEN** CCCC refuses takeover and preserves the current lease

#### Scenario: CCCC Operator Explicitly Takes Over

- **WHEN** a CCCC operator authorizes early receiver takeover through a separate management operation
- **THEN** CCCC fences the old lease generation and permits a replacement to acquire intake
- **AND THEN** CCCC recovers unstarted work, preserves settled outcomes, and classifies exposed unsettled gateway handoffs as uncertain
- **AND THEN** the external agent body stays under Houmao control

#### Scenario: Old Receiver Acknowledges After Replacement

- **WHEN** a gateway outcome presents an expired or replaced lease generation
- **THEN** CCCC rejects it without settling a replacement receiver's attempt

### Requirement: Delivery Offers Are Bounded and Attempt-Scoped

Managed gateway offers SHALL contain bounded count and notice-correlation data for the current registration and lease. Direct pull offers SHALL contain the existing bounded sender, text, timestamp, mode, ancestry and delivery reference. Each receiver SHALL validate scope and validity for its selected contract.

#### Scenario: Offer Exceeds the Event Envelope Limit

- **WHEN** the addressed event is larger than the notice budget or the selected detail page size
- **THEN** its gateway notice still carries only count information and the stored body is retrievable in bounded pages
- **AND** direct pull continues to enforce its own negotiated offer size

#### Scenario: Offer Deadline Expires Before Dispatch

- **WHEN** an unstarted notice offer expires
- **THEN** that offer loses dispatch authority and the retained chat can still be listed under a valid binding

### Requirement: Body Loss Before Confirmation Fails the Attempt

After a managed notice start, body replacement, gateway loss, cancellation, or timeout SHALL yield a known unsuccessful outcome or uncertainty unless notice handoff was confirmed. The result SHALL apply to the notice alone. Unacknowledged chat SHALL remain available across receiver replacement.

#### Scenario: Body Restarts During Dispatch

- **WHEN** the selected body is replaced after the receiver records dispatch start and before handoff confirmation
- **THEN** the attempt fails or becomes uncertain according to the available evidence
- **AND THEN** the old dispatch authority is fenced from the replacement body

#### Scenario: Body Dies After Completed Success

- **WHEN** the capturing body dies after it received a confirmed notice
- **THEN** the notice evidence is preserved, its watermark is deduplicated, and the recipient can still retrieve unread items

### Requirement: Provider Outcomes Preserve Ambiguity

CCCC SHALL retain stable identities and outcomes for notification attempts, direct reads, and exact recipient acknowledgments. A pending, started, refused, failed, or uncertain notice SHALL leave inbox contents available. A possible native exposure SHALL NOT be automatically replayed as a fresh notice for the same watermark.

#### Scenario: Body Receives Content but Acknowledgement Is Lost

- **WHEN** CCCC cannot establish whether the count notice reached the body
- **THEN** the provider reports uncertainty for that attempt without counting any message as read

#### Scenario: Daemon Restarts With an Offered Attempt

- **WHEN** the daemon recovers an unstarted notice or one with a start marker and possible exposure
- **THEN** unstarted work can be offered after a fresh count check, while unresolved exposure remains uncertain

### Requirement: Fresh Retries Belong to the Sender

A fresh sender-requested notification attempt for an unread event SHALL require authorization, retain the native event and earlier outcomes, and use a new attempt identity. Retry of possible prior exposure SHALL require explicit duplicate consent. Retrying SHALL NOT append a new inbox entry, change an acknowledgment, or send the message body to the agent.

#### Scenario: Sender Retries a Refused Message

- **WHEN** the original sender requests a permitted retry of a terminal unsuccessful notice for retained unread chat
- **THEN** a new notice attempt can cover the current count while preserving the original event and prior refusal
- **AND** if the recipient already acknowledged the event, the result reports that state without waking the recipient

#### Scenario: Another Actor Attempts Delivery Retry

- **WHEN** an Actor requests retry of an outgoing event it does not own
- **THEN** CCCC refuses the request before creating an attempt

#### Scenario: Uncertain Retry Lacks Explicit Duplicate Consent

- **WHEN** a sender requests retry of an uncertain handoff without acknowledging possible duplication
- **THEN** CCCC returns an uncertainty conflict without creating an attempt

### Requirement: Duplicate Transport Activity Does Not Create New Handoffs

CCCC SHALL serialize notice starts and preserve terminal decisions. Repeated activity with the same notice identity and coverage SHALL reconcile the original decision. Conflicting reuse SHALL fail. Direct batch claims SHALL continue to bind exact membership. Gateway source IDs alone confer no deduplication authority.

#### Scenario: Accepted Attempt Is Observed Again

- **WHEN** recovery encounters an accepted attempt
- **THEN** it reconciles the CCCC receipt without invoking body dispatch again

#### Scenario: Outcome Is Submitted Twice

- **WHEN** a scoped settlement repeats the original notice identity, coverage, and outcome
- **THEN** CCCC returns the original decision without creating another prompt or marking any chat read

#### Scenario: A Batch Identity Is Reused With Different Attempts

- **WHEN** a caller reuses a notice identity for another watermark or a direct claim identity for a different batch
- **THEN** the provider reports a conflict and preserves the original decision

### Requirement: Reconnection Separates Observation From Delivery

Reconnect SHALL obtain a current lease, recover the registration’s unread state from CCCC, and reconcile notice outcomes before issuing another wake-up. History, receipt inspection and Mail cursors SHALL remain independent. Observation gaps SHALL be explicit.

#### Scenario: Events Arrive While the Gateway Is Down

- **WHEN** addressed chat accumulates during gateway downtime
- **THEN** the replacement gateway can list all retained unread entries and coalesce new arrivals into one notice
- **AND** earlier acknowledgments and uncertain notice outcomes retain their original meanings

#### Scenario: Observation Cursor Is Stale

- **WHEN** the provider cannot resume a cursor
- **THEN** it returns an explicit stale or gap result and allows a new bounded listing without changing recipient state

### Requirement: Compatibility Evidence Is Reproducible

The supported deployment SHALL identify the CCCC source revision, protocol version, and any applied compatibility patches. Required receiver changes SHALL be reproducible from durable tracked inputs. Qualification SHALL exercise the actual provider interface and authoritative receipts, not only a fake service or Web health endpoint.

#### Scenario: Fresh Checkout Builds the Qualified Service

- **WHEN** a developer follows the documented pinned deployment procedure
- **THEN** receiver compatibility can be reproduced without private modifications in a reference checkout

#### Scenario: Compatible Service Is Unavailable During Qualification

- **WHEN** live receiver qualification lacks its required service build or credentials
- **THEN** the report identifies an explicit setup failure or unexecuted check instead of successful qualification

### Requirement: CCCC Retains Pending Chat Until a Receiver Can Deliver It

CCCC SHALL retain addressed chat availability under the declared retention policy, including while a recipient is offline or busy. A notification, gateway lease expiry, direct retrieval without acknowledgment, or retired handle SHALL NOT mark an item read. The provider SHALL distinguish retention loss from receipt or task completion.

#### Scenario: Chat Arrives While the Gateway Is Down

- **WHEN** the provider stores an addressed event while the recipient is offline
- **THEN** the event enters the recipient’s inbox and appears under the next authorized connection

#### Scenario: The Recipient Is Busy When Several Messages Arrive

- **WHEN** the recipient continues its current turn
- **THEN** each addressed message is available on demand in provider order and waiting creates no sender retry or terminal refusal

#### Scenario: CCCC Reaches Its Pending Chat Retention Limit

- **WHEN** an Actor's pending chat reaches a provider capacity or age limit
- **THEN** CCCC reports the affected delivery and the applicable limit explicitly
- **AND THEN** the reported outcome identifies the original event and recipient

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

### Requirement: Push Publishes Ordered Offers on an Authorized Stream

CCCC SHALL expose authenticated change notifications under the current push gateway lease. Each notice observation SHALL identify the recipient’s unread count and arrival watermark without per-message metadata or bodies. Flow control and observation gaps SHALL allow recovery through an authoritative count and bounded inbox scan.

#### Scenario: An Actor Receives Chat Over the Push Stream

- **WHEN** addressed chat commits and the gateway has push credit
- **THEN** the stream exposes notice metadata and the peer can retrieve the event on demand

#### Scenario: The Push Receiver Reaches Capacity

- **WHEN** the receiver pauses consumption during a burst
- **THEN** the provider retains addressed entries and a later resynchronization obtains the latest count and watermark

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

### Requirement: Mail Notices Use Their Separate Immediate Contract

The provider SHALL identify Mail notices as a distinct bounded offer type and keep ordinary chat pending and batching rules scoped to chat. Mail notices SHALL use immediate ordinary admission and their existing outcome and consumption semantics.

#### Scenario: A Mail Notice Reaches a Busy Gateway

- **WHEN** the current receiver offers a Mail notice while the body is busy
- **THEN** the integration records the ordinary readiness refusal for the notice and leaves the deferred Mail cursor unchanged
- **AND THEN** ordinary chat retained for that Actor remains independently eligible for delivery


### Requirement: CCCC Owns Addressed Unread Chat

CCCC SHALL persist one unread entry per native chat event and concrete recipient registration in the selected Group. It SHALL commit or recover the addressed entries with the stored event and preserve their original order. Its authoritative count SHALL include retained unread entries beyond any page or lease credit. Receipt retries and separate notices SHALL NOT add entries.

#### Scenario: The Provider Restarts During Fanout

- **WHEN** a broadcast commits and the daemon restarts before completing fanout bookkeeping
- **THEN** recovery exposes one entry to each intended Actor generation and the matching exact count, including Actors without a gateway

#### Scenario: The Same Actor Name Is Registered Again

- **WHEN** credentials rotate within a registration or the Actor is subsequently recreated
- **THEN** rotation preserves that registration’s inbox and acknowledgments, while a replacement generation cannot inherit them

#### Scenario: A Retained Delivery Expires

- **WHEN** a declared storage retention limit affects unread work
- **THEN** CCCC reports the affected event, recipient and expiry separately from read or notification success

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

### Requirement: Notice Attempts Cover an Arrival Watermark

CCCC SHALL identify each managed notice attempt by recipient registration, selected binding, lease generation, and an arrival watermark. It SHALL retain the outcome separately from per-message unread state. Confirmed, definitively unsent, and uncertain attempts SHALL be distinguishable across process restarts.

#### Scenario: A Notice Reaches a Verified Body

- **WHEN** the gateway confirms its registered count notice through qualified ordinary admission, including an exact Hermes native queue receipt where supported
- **THEN** CCCC records notice handoff and the covered watermark, with zero recipient acknowledgments

#### Scenario: Notice Admission Is Lost

- **WHEN** the gateway or daemon loses the response after possible native admission
- **THEN** CCCC records or reconciles the original attempt as uncertain and suppresses automatic replay of that watermark
- **AND** all unacknowledged messages remain readable and later arrivals can trigger a new notice

#### Scenario: Readiness Changes Before Admission

- **WHEN** the body becomes busy before dispatch and the adapter proves no exposure
- **THEN** the notice is eligible for a fresh fenced start after a count refresh under current readiness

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
