# cccc-external-receiver Specification

## Purpose

Define the provider-side contract that lets an external gateway receive CCCC delivery attempts and report actual handoff without giving CCCC control of its agent process.

## Requirements

### Requirement: Receiver Compatibility Is Explicitly Negotiated

Both clients SHALL verify the selected CCCC gateway's protocol, binding, allowed operations and limits. The service SHALL independently qualify stock daemon IPC v1, Group and Actor generations, required operations and bounded responses before enabling each feature. Unsupported capabilities SHALL fail explicitly.

#### Scenario: Stock Service Lacks the Receiver Interface

- **WHEN** the configured local daemon supports the required native messaging contract but has no receiver routes
- **THEN** the CCCC gateway provides managed and standalone chat without upstream grant issuance, patch metadata or a progress server

#### Scenario: Protocol Version Is Unsupported

- **WHEN** the daemon lacks a required operation, reports incompatible IPC or omits required identity fields
- **THEN** the affected feature stays unavailable with a sanitized reason and no probe mutation or alternate transport

#### Scenario: Either End Has Only Full-Message Gateway Delivery

- **WHEN** a legacy client expects full-body offers or a target supports only the old patched API
- **THEN** unsupported selection is rejected and no body-bearing prompt or receiver request is emitted

#### Scenario: A Remote Endpoint Is Selected

- **WHEN** upstream configuration selects a remote daemon, patched receiver, CCCC Web URL or progress server in place of private IPC
- **THEN** selection fails explicitly without Web sends, administrator MCP, terminal injection or automatic fallback

### Requirement: Provider Credentials Authorize One Actor Registration

The CCCC gateway SHALL authenticate each managed, standalone or recovery operator request against a current client enrollment and binding in every admin mode. It SHALL derive the owner, Group, Actor, registration generations and allowed actions from the server record. A binding credential SHALL grant no gateway or CCCC administration, other Actor, human `user` identity or implicit management authority.

#### Scenario: Actor Token Is Used With Another Group

- **WHEN** a request attempts to select a Group or Actor outside the authenticated binding
- **THEN** the service refuses it before reading private history or changing state

#### Scenario: Actor Name Is Recreated

- **WHEN** the bound Group or Actor is removed and recreated with the same name
- **THEN** credentials, leases, handles and receipts for the old generation cannot target the replacement

#### Scenario: An Unauthorized or Replayed Request Arrives

- **WHEN** proof for an Actor operation is missing, expired, revoked, replayed or inconsistent with the target, action or request content
- **THEN** the service rejects the request before native I/O, including on loopback and when no credentials are enrolled
- **AND** valid proof without the required permission yields a distinct authorization failure

#### Scenario: Administration Is Open or an Admin Is Authenticated

- **WHEN** an unsigned caller on an open gateway or a caller with only admin proof requests chat, Mail, notification intake or operator recovery
- **THEN** the gateway refuses the Actor operation before native access
- **AND** the caller must use a separately enrolled client with the required type, binding and action

### Requirement: External Receivers Do Not Grant Process Ownership

Houmao SHALL bind only qualified passive Actors. CCCC lifecycle changes SHALL NOT initiate or control a Houmao body through this integration. Gateways SHALL guard against unintended native launches and suspend delivery when membership or runtime safety cannot be verified.

#### Scenario: CCCC Group Is Stopped

- **WHEN** the operator pauses or stops the Group
- **THEN** automatic intake suspends without affecting body PID or conversation
- **AND** resumption requires fresh registration checks and reconciliation

#### Scenario: The Operator Re-Enables an Actor

- **WHEN** an explicit human send or operator action changes an Actor's passive posture
- **THEN** no second agent or connector starts for the qualified configuration
- **AND** the CCCC gateway suspends incompatible access for both client types and preserves actual native status until the operator restores a safe selection

#### Scenario: The Actor Has a Launch Target

- **WHEN** an Actor has an executable, linked runtime, active owner, native session or unverified launch state
- **THEN** the binding stays unavailable without stopping, changing or configuring that Actor

### Requirement: One Current Receiver Lease Controls Intake

The CCCC gateway SHALL grant at most one current managed notice lease per installation, Group generation and Actor registration. The service SHALL fence stale polls, dispatch starts and outcomes by lease generation. Ordinary operations, including standalone inbox access, SHALL require no notice lease. The lease SHALL grant no control over native clients.

#### Scenario: Two Receivers Claim the Same Actor

- **WHEN** two authorized agent gateway instances claim the same registration
- **THEN** at most one holds notification authority and the other reports a conflict without consuming or notifying

#### Scenario: Gateway Crashes Before Its Lease Expires

- **WHEN** the original agent gateway exits or loses connectivity without releasing its lease
- **THEN** after bounded expiry a verified replacement can acquire a fresh generation and reconcile prior notice evidence
- **AND** an unresolved notice start remains possibly exposed across expiry and service restart

#### Scenario: A Profile Reads During Managed Intake

- **WHEN** a standalone profile sends, reads or acknowledges while a managed lease exists
- **THEN** the operation uses ordinary permissions and cannot acquire, renew, displace or settle that lease
- **AND** the active holder refreshes the shared count before dispatch and suppresses a drained notice

#### Scenario: Actor Credentials Attempt Forced Takeover

- **WHEN** a caller submits an Actor credential or takeover instruction to displace the current gateway
- **THEN** the gateway rejects the unsupported input before any native call and leaves the current intake owner in place

#### Scenario: CCCC Operator Explicitly Takes Over

- **WHEN** an operator takes control of an Actor through native CCCC lifecycle operations
- **THEN** the gateway suspends intake on detecting the changed posture and leaves the native operator in control
- **AND** a replacement agent gateway requires lease release or expiry and fresh verification

#### Scenario: Old Receiver Acknowledges After Replacement

- **WHEN** a retired worker attempts to settle a notice under a superseded epoch
- **THEN** its write fails and the current gateway's evidence stays intact

#### Scenario: A Holder Is Still Live

- **WHEN** another process tries to displace a holder whose lease remains valid
- **THEN** the replacement receives a conflict and cannot force a takeover

#### Scenario: Gateway Switches Transport

- **WHEN** a gateway switches between push and polling
- **THEN** old observation and settlement authority is revoked and covered arrivals remain quiet

### Requirement: Delivery Offers Are Bounded and Attempt-Scoped

Managed notice observations SHALL carry bounded registration-scoped count and correlation data. A notice SHALL expire or lose authority when its binding or intake epoch changes. An observation SHALL confer no message acknowledgment.

#### Scenario: Offer Exceeds the Event Envelope Limit

- **WHEN** an addressable retained message exceeds the notice budget
- **THEN** the prompt still contains only the count and fixed guidance and the message can be read within the qualified content limits

#### Scenario: Offer Deadline Expires Before Dispatch

- **WHEN** a worker tries to dispatch after the offer deadline expires or the binding or epoch changes
- **THEN** the gateway refuses dispatch and preserves unread state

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

The CCCC gateway SHALL durably distinguish confirmed handoff, proven non-exposure and possible exposure. An unsettled start with possible exposure SHALL suppress automatic redispatch of that coverage and leave every message unread until explicitly acknowledged.

#### Scenario: Body Receives Content but Acknowledgement Is Lost

- **WHEN** a count may have reached the body before the gateway lost the handoff result
- **THEN** it records an uncertain notice without inferring message acceptance or read state

#### Scenario: Daemon Restarts With an Offered Attempt

- **WHEN** a daemon or gateway restarts between observation, dispatch start and confirmation
- **THEN** unstarted work is reconciled against current eligibility and prior possibly exposed coverage stays suppressed

### Requirement: Fresh Retries Belong to the Sender

Fresh retries SHALL require the original authorized sender, original event and eligible recipient. A retry SHALL create a distinct Houmao notice attempt while preserving earlier evidence and unread state. It SHALL NOT invoke native delivery, append a new message or replay a body.

#### Scenario: Sender Retries a Refused Message

- **WHEN** the original sender retries an unsuccessful notice for a still-unread item
- **THEN** the receiver can observe the request without a new native chat and reconcile one fresh attempt

#### Scenario: Uncertain Retry Lacks Explicit Duplicate Consent

- **WHEN** the original sender retries a possibly exposed notice without acknowledging possible duplication
- **THEN** the request conflicts and creates no new attempt

#### Scenario: The Item Is Already Read

- **WHEN** the sender retries an acknowledged item
- **THEN** the result shows that state and the peer receives no prompt

#### Scenario: Another Actor Attempts Delivery Retry

- **WHEN** a different Actor requests retry for a message it did not send
- **THEN** the gateway rejects the request before creating an attempt

### Requirement: Duplicate Transport Activity Does Not Create New Handoffs

Houmao SHALL serialize notice starts and preserve terminal decisions by registration, binding, identity and coverage. A repeated operation SHALL resolve the original decision. Conflicting reuse SHALL fail.

#### Scenario: Accepted Attempt Is Observed Again

- **WHEN** the receiver observes an accepted watermark after stream replay or a switch to polling
- **THEN** it records no second handoff

#### Scenario: Outcome Is Submitted Twice

- **WHEN** the same notice and outcome are settled twice
- **THEN** only the original outcome is reported and no chat item is marked read

#### Scenario: A Batch Identity Is Reused With Different Attempts

- **WHEN** a caller reuses a coalesced batch identity with different coverage or a conflicting outcome
- **THEN** the gateway reports conflict and preserves the original evidence

### Requirement: Reconnection Separates Observation From Delivery

The CCCC gateway SHALL restore the verified enrollment and acknowledgment state, reconcile native events in append order, and resolve old notice outcomes before authorizing a new notice. Reconnection SHALL never turn arbitrary history into delivery.

#### Scenario: Events Arrive While the Gateway Is Down

- **WHEN** an established recipient reconnects after addressed chat arrives while it was offline
- **THEN** it can list retained unread items and receive a coalesced notice without reviving covered work

#### Scenario: Observation Cursor Is Stale

- **WHEN** a saved anchor cannot be resumed or a page cannot be verified
- **THEN** the gateway reports a gap and withholds authoritative counts and fresh notices until coverage is restored

#### Scenario: An Enrollment Is New

- **WHEN** an operator first binds an Actor with existing chat history
- **THEN** the gateway records a starting boundary and keeps historical chat available through authorized history without prompting for it

### Requirement: Compatibility Evidence Is Reproducible

Qualification SHALL demonstrate managed and standalone access to an unmodified upstream release through the same CCCC gateway. Record the version, immutable release or source identity, executable digest, client protocol, IPC capabilities, topology and observed results. The supported path SHALL require no patched binary, additional progress adapter, separate plugin wheel, or reference checkout.

#### Scenario: Fresh Checkout Builds the Qualified Service

- **WHEN** an operator follows the published procedure with stock CCCC and an installed `Houmao` wheel
- **THEN** both managed and standalone clients exchange chat and Mail via the shared CCCC gateway without Rust patch preparation, patched receiver grants, a separate CCCC plugin wheel, or client-side native access

#### Scenario: Compatible Service Is Unavailable During Qualification

- **WHEN** a qualification environment lacks the required stock daemon or fixtures
- **THEN** the report identifies failed setup or unexecuted checks and never substitutes a health response or stand-in pass

### Requirement: CCCC Retains Pending Chat Until a Receiver Can Deliver It

CCCC SHALL remain the store of addressed native chat. Houmao SHALL make retained chat available independently of busy bodies, lease loss, expired handles and notice outcomes. Houmao SHALL report observed retention or capacity failures separately from delivery and acknowledgment.

#### Scenario: Chat Arrives While the Gateway Is Down

- **WHEN** a message arrives after enrollment while the gateway is offline
- **THEN** the verified registration can recover it on reconnect

#### Scenario: The Recipient Is Busy When Several Messages Arrive

- **WHEN** several messages arrive during a turn
- **THEN** the caller can read them in order before the next notice and waiting creates no terminal refusal

#### Scenario: CCCC Reaches Its Pending Chat Retention Limit

- **WHEN** the native service can no longer supply an event needed to reconstruct an enrolled inbox
- **THEN** the gateway reports a retention or coverage gap and cannot count that loss as a read or a handoff

#### Scenario: A Local Bound Is Reached

- **WHEN** an event or page cannot be indexed within the declared limit
- **THEN** the result identifies the limit and affected coverage without discarding unread state or advancing past a gap

### Requirement: Push Publishes Ordered Offers on an Authorized Stream

The CCCC gateway SHALL observe local daemon events as hints and reconcile them through bounded native queries. It SHALL expose scoped count and watermark updates on an authenticated outbound subscription from the agent gateway. Only the agent gateway SHALL render count and guide for ordinary admission. Raw events and foreign registrations SHALL remain private.

#### Scenario: An Actor Receives Chat Over the Push Stream

- **WHEN** the selected daemon emits a native chat event for a verified recipient
- **THEN** the service reconciles the inbox and offers scoped metadata to the current managed holder for its next admission opportunity

#### Scenario: The Stream Is Interrupted

- **WHEN** the stream repeats, omits or reorders observations across a disconnect
- **THEN** the receiver converges on native append order with one entry per eligible event and no duplicate covered notice

#### Scenario: The Push Receiver Reaches Capacity

- **WHEN** a burst exceeds bounded stream intake or the upstream replay window
- **THEN** the gateway reconciles retained history in pages or reports incomplete coverage before issuing a count

### Requirement: Mail Notices Use Their Separate Immediate Contract

The CCCC gateway SHALL derive distinct bounded managed Mail notices from native observations and keep ordinary chat pending and batching rules scoped to chat. Mail notices SHALL use immediate ordinary admission and their existing outcome and consumption semantics.

#### Scenario: A Mail Notice Reaches a Busy Gateway

- **WHEN** the gateway observes a Mail notice while the body is busy
- **THEN** the integration records the ordinary readiness refusal for the notice and leaves the deferred Mail cursor unchanged
- **AND THEN** ordinary chat retained for that Actor remains independently eligible for delivery


### Requirement: Gateway Reads and Acknowledgments Are Message Scoped

The CCCC gateway SHALL validate owner, binding, registration, visibility, event and limits for each managed or standalone read or acknowledgment. It SHALL commit an idempotent read transition for exactly the selected recipient and event. Fetching the body or a preview SHALL preserve unread state.

#### Scenario: An Agent Opens a Message Behind an Oversized Head

- **WHEN** an earlier body exceeds the agent's read budget
- **THEN** a later eligible message can be opened by handle independently

#### Scenario: A Client Presents Another Message’s Continuation

- **WHEN** a caller changes registration, selection or owner while paging
- **THEN** the gateway rejects the continuation without content disclosure or state change

#### Scenario: Two Readers Acknowledge the Same Event

- **WHEN** concurrent or repeated authorized requests select the same copy
- **THEN** the unread count decreases once and the decision survives restart

#### Scenario: A Selected Message Handle Expires

- **WHEN** an old handle no longer authorizes acknowledgment
- **THEN** the caller can recover a fresh handle from authorized history and resolve the same copy without a provider receipt

#### Scenario: An Unsettled Receipt Expires

- **WHEN** either client presents an old patched receiver receipt after cutover
- **THEN** the receipt cannot acknowledge anything and the caller must obtain a current authorized handle for a retained item

### Requirement: Notice Attempts Cover an Arrival Watermark

Each notice start SHALL bind the registration, current intake epoch, dispatch ID and arrival watermark before ordinary dispatch. Houmao SHALL store notice evidence separately from per-event facts.

#### Scenario: A Notice Reaches a Verified Body

- **WHEN** the gateway confirms ordinary admission, including a verified native queue receipt where supported
- **THEN** the watermark is covered without acknowledging any chat item

#### Scenario: Notice Admission Is Lost

- **WHEN** the response is lost after a start
- **THEN** that coverage becomes uncertain and unread items remain available to later arrivals and explicit reads

#### Scenario: Readiness Changes Before Admission

- **WHEN** final admission proves the agent was busy before exposure
- **THEN** a new readiness check and current count can authorize another attempt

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

### Requirement: A Shared CCCC Gateway Mediates Houmao Operations

Managed plugins and standalone profiles SHALL use `houmao-cccc-gateway` for every Houmao CCCC operation. The CCCC gateway SHALL run in CCCC's trusted domain and perform upstream operations using private local Unix IPC v1. Its client interface SHALL expose only explicitly authorized Houmao operations. Clients SHALL need no access to the daemon socket, CCCC home or native administration credentials.

#### Scenario: Agents Run Under Different OS Accounts

- **WHEN** a local agent and the CCCC service share a host or container under different users and the agent cannot open CCCC's socket
- **THEN** an authenticated call to the CCCC gateway succeeds within its binding and only the service opens the native socket
- **AND** the client needs no shared filesystem with the CCCC account

#### Scenario: An Agent Runs on a Different Host or in Another Container

- **WHEN** a remote managed plugin or standalone client calls the CCCC gateway over authenticated HTTPS
- **THEN** the CCCC gateway uses its own local socket and the same Actor and authorization checks as for local clients
- **AND** no daemon port, socket mount, incoming agent callback or CCCC Web credential crosses that boundary

#### Scenario: A Caller Tries to Select Another Sender

- **WHEN** a client supplies a sender override, foreign Group, socket, upstream URL or generic daemon or MCP operation
- **THEN** the CCCC gateway rejects the request before native I/O and discloses no foreign history

#### Scenario: A Native Client Uses the Daemon

- **WHEN** a client outside Houmao writes an otherwise visible native message
- **THEN** the CCCC gateway honors native visibility and attribution without inferring Houmao authentication or processing evidence
- **AND** filesystem permissions and direct native access remain the administrator's responsibility, without a Houmao permission audit, repair or bypass guarantee

### Requirement: The CCCC Gateway Owns Coordination State

One CCCC gateway SHALL coordinate each installation. Its private SQLite database SHALL retain service identity and signing key, admin roster, bindings, client public keys, grants, revocations, revisions, enrollment boundaries, read decisions, operation identities, notice coverage and progress across restarts. Clients SHALL use authorized operations without sharing private storage. Durable records SHALL exclude message bodies and rendered prompts.

#### Scenario: Two Client Types Use the Same Registration

- **WHEN** separately authorized managed and standalone clients inspect the same registration from different machines
- **THEN** both see one consistent unread view and one native Mail cursor, with separate caller permissions, handles and private operation receipts

#### Scenario: Two Service Processes Claim the Same Installation

- **WHEN** another CCCC gateway starts against the configured installation while its coordinator is active
- **THEN** it cannot start a second authority over that installation or silently select a different state store

#### Scenario: The Service Cannot Restore Durable State

- **WHEN** required state is missing or inconsistent for an enrolled binding
- **THEN** dependent operations report recovery required without reconstructing prior acknowledgments from native history, reissuing pending mutations or notifying from a new empty state

#### Scenario: A Gateway Restarts After Access Changes

- **WHEN** a service restarts after a client key rotation, a grant change, a revocation and an admin key change
- **THEN** it uses the same service identity and signing key and the latest committed access and coordination records
- **AND** old challenges, network sessions and active leases cannot resume under the new process incarnation
- **AND** ordinary clients can reconcile recorded decisions with fresh proof and current permissions

#### Scenario: The Service Cannot Verify Its Authorization State

- **WHEN** required state for a known installation is missing, corrupt, incompatible or belongs to another installation
- **THEN** the service refuses startup or reports HTTP 503 on dependent live requests without disclosing protected data
- **AND** neither an old service snapshot nor an initial admin seed can substitute for the database or reopen administration

#### Scenario: A Process Exits During an Access Change

- **WHEN** the process exits before or after committing a client or admin update and before the caller receives a response
- **THEN** authorized inspection after restart shows either the complete earlier state or the complete committed change with its revision and audit entry
- **AND** recovery never silently reissues a native action or resets a registration boundary

### Requirement: Houmao Tracks Addressed Unread Chat

The CCCC gateway SHALL maintain one ordered unread entry per eligible ordinary event and recipient registration from the enrollment boundary. It SHALL preserve confirmed acknowledgments and explicit gaps across restarts. Houmao SHALL bind fanout from either client to the original concrete audience and distinguish native role visibility from proven historical membership.

#### Scenario: A Broadcast Commits Before the Sender Crashes

- **WHEN** a gateway loses its reply after committing a broadcast and the roster changes before recovery
- **THEN** each original eligible registration can recover its one copy from the committed event
- **AND** a newly added member receives no old work and uncertain audience evidence stays incomplete

#### Scenario: An Actor Is Recreated

- **WHEN** an Actor name is removed and registered again
- **THEN** the new generation inherits no unread entries, claims, permissions, acknowledgments or progress from its predecessor

#### Scenario: External Role Routing Is Ambiguous

- **WHEN** an externally written role selector and a later roster change leave the original recipient uncertain
- **THEN** the gateway uses current native authorization for reads and reports incomplete historical attribution instead of assigning an old receipt to a new Actor

#### Scenario: A Retained Message Is Missing

- **WHEN** a previously indexed event is no longer available through authorized lookup
- **THEN** the gateway reports the gap separately from read, notification and task progress

### Requirement: Houmao Progress Stays Outside the CCCC Ledger

The CCCC gateway SHALL record scoped processing evidence in its own state and combine it with separately attributed native status on authorized reads. A durable observation SHALL identify the event, Group and Actor generations, stage, evidence kind and stable evidence ID. It SHALL require no custom fields, raw event append, synthetic messages or separate progress service.

#### Scenario: A Reporting Gateway Restarts

- **WHEN** the recipient repeats an observation after a lost response
- **THEN** the sender sees one logical observation and no new native messages, read events, obligations or prompts

#### Scenario: Only Part of a Message Was Served

- **WHEN** a peer receives a count notice, a preview or a partial result
- **THEN** processing and complete model presentation remain unknown without separate evidence for that event

#### Scenario: No Local Evidence Exists

- **WHEN** a sender asks about a native participant or an incomplete observation record
- **THEN** available daemon facts remain visible with missing Houmao evidence marked unknown
