# Spec Delta

## ADDED Requirements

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

The qualified provider SHALL expose bounded inbox headers, immutable body pages, and idempotent exact-message acknowledgment. It SHALL check Actor, Group, registration generation, logical binding, selection and limits before releasing content or committing a decision. A final-page receipt SHALL identify one addressed event. Reading and retrying pages SHALL NOT mark that event read.

#### Scenario: An Agent Opens a Message Behind an Oversized Head

- **WHEN** the agent selects an addressed event by its scope-bound reference
- **THEN** the provider returns just the selected body page, budgets the complete serialized result including gateway overhead, and preserves older unread items

#### Scenario: A Client Presents Another Message’s Continuation

- **WHEN** a cursor is used with a different event, owner, registration, binding, or incompatible paging parameters
- **THEN** the operation fails explicitly without exposing the other body or altering counts

#### Scenario: Two Readers Acknowledge the Same Event

- **WHEN** two authorized callers present receipts for the same registration and event, or one retries after an interrupted response
- **THEN** at most one unread-to-read transition commits and both can reconcile the acknowledged state after restart
- **AND** a partial page or a receipt from another recipient cannot acknowledge the event

#### Scenario: An Unsettled Receipt Expires

- **WHEN** the caller’s receipt expires before acknowledgment
- **THEN** it receives a typed expiry result and can reopen the retained item for a fresh receipt without implicitly consuming it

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

## MODIFIED Requirements

### Requirement: Receiver Compatibility Is Explicitly Negotiated

The integration SHALL verify protocol v2, the selected Actor generation, negotiated limits and the operations required by the client. Gateway chat SHALL require the explicit `chat_inbox_notices_v1` capability and matching lease selection on both sides. Incompatible peers SHALL report unavailability before automatic chat delivery.

#### Scenario: Stock Service Lacks the Receiver Interface

- **WHEN** a healthy CCCC service does not advertise the required receiver contract
- **THEN** the client reports receiver incompatibility before receiving chat
- **AND THEN** it excludes human Web messaging, administrator MCP, terminal injection, and body-specific native receivers as substitutes

#### Scenario: Protocol Version Is Unsupported

- **WHEN** the service advertises an unsupported protocol version or omits a required capability for the selected transport or client
- **THEN** the affected operations remain unavailable with a safe compatibility diagnostic

#### Scenario: Either End Has Only Full-Message Gateway Delivery

- **WHEN** a new plugin connects to an older receiver or an old gateway requests a chat lease from the upgraded provider
- **THEN** gateway chat fails with a compatibility diagnostic before any full-body offer or prompt
- **AND** independently qualified direct pull and Mail remain separately identified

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

A direct-profile pull SHALL atomically select and claim a bounded ordered prefix under its own lease. Scheduled gateway polling SHALL obtain an authoritative unread count and watermark without claiming or returning message bodies.

#### Scenario: Multiple Messages Are Pending at the Pull Boundary

- **WHEN** a direct client pulls eligible messages
- **THEN** the result is one bounded ordered batch, with later arrivals left for a subsequent pull
- **AND** a gateway poll at an equivalent boundary returns notice metadata

#### Scenario: The Next Message Does Not Fit in the Same Pull

- **WHEN** another complete direct offer would exceed the negotiated limit
- **THEN** the direct result returns the fitting prefix and applies its typed single-offer size policy
- **AND** the gateway inbox continues to expose any retained addressed item through bounded detail reads

### Requirement: Push Publishes Ordered Offers on an Authorized Stream

CCCC SHALL expose authenticated change notifications under the current push gateway lease. Each notice observation SHALL identify the recipient’s unread count and arrival watermark without per-message metadata or bodies. Flow control and observation gaps SHALL allow recovery through an authoritative count and bounded inbox scan.

#### Scenario: An Actor Receives Chat Over the Push Stream

- **WHEN** addressed chat commits and the gateway has push credit
- **THEN** the stream exposes notice metadata and the peer can retrieve the event on demand

#### Scenario: The Push Receiver Reaches Capacity

- **WHEN** the receiver pauses consumption during a burst
- **THEN** the provider retains addressed entries and a later resynchronization obtains the latest count and watermark

### Requirement: Direct Receivers Acknowledge Exact Retrieved Batches

A direct client SHALL use a temporary pull lease and obtain a finite Actor-scoped receipt for the exact recorded batch. A later direct acknowledgment SHALL apply atomically to those addressed entries, including after lease release. Direct delivery status SHALL retain its own provenance.

#### Scenario: A Later CLI Invocation Acknowledges a Direct Pull

- **WHEN** the same Actor acknowledges a direct batch after releasing its lease
- **THEN** the provider records direct read for the exact events, clears their recipient unread state once, and preserves notice evidence

#### Scenario: A Direct Receipt Is Repeated or Used Outside Its Scope

- **WHEN** the same Actor repeats a previously settled direct acknowledgment
- **THEN** CCCC returns the original result without advancing another claim
- **AND WHEN** another Actor, a replacement registration, or an expired unsettled receipt is presented
- **THEN** the provider rejects the request with a typed scope or expiry error and leaves other deliveries unchanged

#### Scenario: A Direct Retrieval Is Never Acknowledged

- **WHEN** the acknowledgment window expires for a direct retrieval whose content may have reached the CLI caller
- **THEN** CCCC records uncertainty for that exact retrieval and excludes it from automatic re-offering

## REMOVED Requirements

### Requirement: Success Means Confirmed Ordinary Handoff

**Reason**: A gateway notice carries an aggregate count and cannot confirm any body retrieval.

**Migration**: Inspect notice evidence by watermark and explicit read or acknowledgment evidence for individual events.

### Requirement: Gateway Queue Reads Have an Additive Receiver Capability

**Reason**: The new gateway lease requires a negotiated recipient inbox rather than staged-body reads.

**Migration**: Negotiate `chat_inbox_notices_v1` and its bounded operations.

### Requirement: Gateway Tool Reads Claim an Exact Ordered Head

**Reason**: Inbox users choose an addressed item independently of its position.

**Migration**: List header pages and request one immutable event page by reference.

### Requirement: Gateway Tool Reads Reconcile by Caller Operation ID

**Reason**: Gateway detail pages are repeatable and create no consuming FIFO claim.

**Migration**: Retry the selected page or reconcile acknowledgment using the same exact receipt.

### Requirement: Gateway Tool Receipts Confirm Only the Exact Read

**Reason**: Managed acknowledgment now targets one complete message for a recipient.

**Migration**: Use the final-page receipt for that event. Direct batch receipts retain their distinct scope.
