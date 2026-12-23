# cccc-deferred-mail Specification

## Purpose

Define explicit CCCC deferred Mail operations and authoritative ordered-batch consumption without changing Houmao email identities, introducing gateway message retention, or hiding uncertain outcomes.

## Requirements

### Requirement: Mail Extends the Qualified CCCC Binding

Deferred Mail SHALL use the same shared CCCC gateway, enrolled owner and native registration as chat. Both managed and profile clients SHALL qualify non-consuming inspection and consuming reads separately. Only the CCCC gateway SHALL perform native operations and record read decisions. Clients SHALL NOT switch authority on failure.

#### Scenario: Chat Works but Provider Lacks Read Reconciliation

- **WHEN** a stock daemon supports Mail reads but has no caller receipt operation
- **THEN** chat stays available and both clients require working service journaling and qualified native cursor inspection to consume Mail
- **AND** otherwise consuming reads remain unavailable

#### Scenario: Chat Works but a Mail Operation Is Missing

- **WHEN** a daemon has qualified chat and history but cannot provide the selected Mail read operation
- **THEN** the gateway advertises only supported operations without consuming Mail as a probe

#### Scenario: Mail Package Upgrade Preserves Owner

- **WHEN** a gateway recovers a verified binding after a plugin upgrade
- **THEN** agent identity, native body, conversation and registration remain unchanged

#### Scenario: An Agent Reads Mail Without a Running Gateway

- **WHEN** a standalone caller runs `houmao-cccc --profile NAME mail consume` without a running agent gateway
- **THEN** the shared CCCC gateway verifies the profile's permission, expected cursor and operation ID under the same limits as managed consumption
- **AND** a subsequent invocation of `houmao-cccc --profile NAME mail receipt OP` under that enrollment can reconcile the decision without consuming again

#### Scenario: A Managed Caller Has No Live Agent Gateway

- **WHEN** a managed Mail operation cannot reach its agent gateway
- **THEN** the manager fails without reading a local profile or contacting a native provider

### Requirement: CCCC Mail Is Explicitly Selected Outside Email Slots

Managed clients SHALL use `houmao-mgr agents self cccc-mail` on one verified instance. Standalone clients SHALL use `houmao-cccc --profile NAME mail`. Both SHALL support authorized status, peek, cursor, history, send, reply, consume and receipt operations at the CCCC gateway. Neither client SHALL use ordinary chat for deferred delivery or change `email --channel offline|online` identity, binding or storage.

#### Scenario: All Communication Systems Coexist

- **WHEN** all three channels coexist
- **THEN** managed help directs deferred batch processing to `cccc-mail consume`, team conversation to `chat`, and address-based email to `email`

#### Scenario: Stalwart Is Unavailable

- **WHEN** the caller explicitly selects CCCC Mail during a Stalwart outage
- **THEN** supported CCCC operations remain usable without contacting Stalwart or changing canonical identity

#### Scenario: Email Send Has an Uncertain Outcome

- **WHEN** an email send might have succeeded before its connection failed
- **THEN** the integration does not mirror or retry that message through CCCC

### Requirement: Mail Recipients Are Qualified CCCC Actors

Mail send SHALL require explicit recipients in the binding's advertised Actor scope and derive the sender from the verified gateway binding. Human-user audiences, arbitrary email addresses, offline principals, and unsupported cross-Group recipients SHALL fail before mutation without address translation.

#### Scenario: Sender Uses an Actor Recipient

- **WHEN** the caller selects an authorized Actor in the bound Group
- **THEN** CCCC stores deferred Mail under the owner's Actor identity

#### Scenario: Recipient Is an Email Address or Human User

- **WHEN** a Mail request targets an external email address, offline principal, or CCCC `user`
- **THEN** it returns a structured unsupported-recipient error without creating mail in any backend

### Requirement: Mail Send and Reply Remain Deferred

The Mail send and reply operations SHALL use native `mail` mode, preserve event IDs and structured reply ancestry, and use scoped operation IDs recorded before native I/O. They SHALL report storage acceptance separately from consumption or task completion and SHALL NOT promote correspondence into direct chat delivery.

#### Scenario: Agent Replies Through the Mail Surface

- **WHEN** an agent replies to a scoped CCCC event through Mail
- **THEN** the new event uses `mail` mode and the original native event remains its reply parent
- **AND THEN** neither a direct prompt nor an email-provider mutation is implied

#### Scenario: Send Response Is Lost

- **WHEN** CCCC may have committed a Mail send or reply before the response is lost
- **THEN** the result is uncertain and exposes its operation identity for explicit reconciliation
- **AND THEN** neither client nor the CCCC gateway resends automatically or switches providers

### Requirement: Inspection Does Not Consume Mail

Mail status, peek, cursor inspection, receipt lookup, and chat history SHALL NOT advance the deferred-inbox cursor. Peek SHALL return a bounded next-batch view and current scoped cursor. Status SHALL distinguish unknown, stale, sampled, or capped counts from authoritative complete counts.

#### Scenario: Agent Peeks Repeatedly

- **WHEN** an agent repeats peek and status against an unchanged pending batch
- **THEN** the same messages remain eligible and no Mail-read fact is created

#### Scenario: Cached Status Is Stale During an Outage

- **WHEN** the provider is unavailable after a previous Mail observation
- **THEN** status identifies the observation's age and unavailable current truth instead of reporting an empty inbox

### Requirement: Read Consumes the Next Ordered Batch

Managed `cccc-mail consume`, `POST /v1/plugins/{instance}/mail/consume` and profile `mail consume` SHALL select the next Actor-visible deferred batch in append order. Each client SHALL pin the expected cursor and operation ID before submission. The CCCC gateway SHALL honor count and byte limits and verify the exact selected prefix against the native result before reporting success.

#### Scenario: Inbox Contains Interleaved Chat and Mail

- **WHEN** the caller consumes its next Mail batch from interleaved ledger traffic
- **THEN** only eligible Mail events are returned in append order and the cursor commits through the returned batch boundary

#### Scenario: More Mail Remains

- **WHEN** the inbox contains more eligible Mail than one bounded batch
- **THEN** read advances only through that batch and reports remaining work without claiming all Mail was consumed

#### Scenario: A Managed Caller Discovers the Consumption Effect

- **WHEN** the agent asks for consume help or inspects the deferred cursor
- **THEN** help explains the before/after cursor and batch limits, and cursor inspection leaves the next batch available

### Requirement: Limits Are Applied Before Cursor Advancement

Before requesting native consumption, the CCCC gateway SHALL select a complete leading Mail prefix within the caller's count and encoded byte budgets. It SHALL limit the native read to that exact count, avoid a consuming call for an empty or oversized first entry, and report possible advancement if a conflicting native read changes the returned prefix.

#### Scenario: Count Limit Splits a Batch

- **WHEN** only a leading subset fits the selected count and byte budgets
- **THEN** the gateway asks for only that many messages and returns the complete verified subset with its boundary

#### Scenario: First Message Exceeds the Supported Byte Limit

- **WHEN** no complete message fits or the preview cannot be bounded
- **THEN** the gateway reports a size or inspection failure without issuing a consuming read

#### Scenario: An External Consumer Changes the Prefix

- **WHEN** another native reader advances the cursor after selection and the returned batch differs or exceeds the budget
- **THEN** the gateway reports possible consumption and an uncertain operation with the available cursor evidence
- **AND** it returns no truncated success and never asks for another batch to compensate

### Requirement: Cursor Preconditions Serialize Consumption

A consuming operation SHALL compare its expected cursor under exclusive Houmao authority for the Actor and reject a known mismatch before native consumption. The CCCC gateway SHALL serialize both managed and standalone clients across hosts and credentials for that registration. Other native clients can change the same cursor outside that authority.

#### Scenario: Two Callers Read From the Same Cursor

- **WHEN** a managed client and an authorized profile for the same registration race from the same cursor and a nonempty prefix is available
- **THEN** at most one consumes that prefix and the other receives a conflict or unresolved-operation result without consuming the next prefix

#### Scenario: Gateway Has an Old Cursor After Reconnect

- **WHEN** the fresh native cursor differs from the caller's expected cursor
- **THEN** the gateway returns `cursor_conflict` without consuming and exposes non-consuming cursor inspection

#### Scenario: A Prior Read Is Still Unresolved

- **WHEN** a new operation from either client would overlap a read whose native completion remains possible
- **THEN** the gateway blocks further consumption until reconciliation or explicit operator recovery establishes a safe boundary
- **AND** history and cursor inspection remain available

#### Scenario: An Operator Releases an Unresolved Read

- **WHEN** an operator with separate recovery permission confirms that the prior request can no longer execute and supplies its operation ID, original registration and verified current cursor
- **THEN** the gateway verifies the matching reservation and current boundary before allowing future reads with fresh IDs
- **AND** it records the decision without consuming Mail, advancing the cursor, changing the original unknown outcome or authorizing reuse of that ID
- **AND** a changed cursor, stale registration or unauthorized actor leaves the reservation in place

### Requirement: Read Operation Receipts Are Authoritative and Durable

The CCCC gateway SHALL reserve a durable read identity scoped to the original caller and Actor registration before consumption. A confirmed receipt SHALL preserve the request fingerprint, before and after boundaries, exact selected event references and decision without content. Matching retries SHALL retrieve the decision. Conflicting reuse SHALL fail.

#### Scenario: Matching Read Operation Is Repeated

- **WHEN** a completed operation ID and normalized request recur after a gateway restart
- **THEN** the gateway returns the original receipt without another native read

#### Scenario: A Different Caller Requests a Receipt

- **WHEN** a profile presents a managed operation ID or another enrollment's receipt for the same Actor
- **THEN** the service refuses to disclose that caller's receipt or replay the read, even when both clients can inspect the current cursor

#### Scenario: New Mail Arrives After an Empty Read

- **WHEN** an empty result is recorded and later Mail arrives
- **THEN** repeating the original operation still returns its empty decision and the new Mail stays unread

#### Scenario: Read ID Is Reused With Another Request

- **WHEN** a read ID is reused with different limits or a different cursor
- **THEN** the gateway reports conflict before consumption

### Requirement: Lost Read Responses Have Explicit Reconciliation

A lost or interrupted response SHALL trigger read-only reconciliation by the original caller and operation ID. The CCCC gateway SHALL distinguish a confirmed service receipt, proof that no request was sent, and uncertainty. Native cursor movement alone SHALL NOT prove which caller consumed the batch.

#### Scenario: Response Is Lost After Commit

- **WHEN** the caller loses the gateway response after the verified decision commits
- **THEN** receipt lookup recovers the original boundaries and exact references and Mail history recovers authorized content without advancing the cursor

#### Scenario: Provider Outcome Cannot Yet Be Established

- **WHEN** the daemon may have committed but the gateway lacks definitive result evidence
- **THEN** receipt lookup reports unknown with the original operation ID, known boundaries and a safe recovery action
- **AND** neither reconnect nor an explicit retry of that ID issues another consuming call

#### Scenario: An Independent Reader Advances the Cursor

- **WHEN** reconciliation observes the expected target cursor but cannot attribute the read to the original operation
- **THEN** the gateway reports uncertainty without manufacturing a confirmed receipt

### Requirement: Provider Restart Preserves Read Decisions

After daemon, service or client restart, the CCCC gateway SHALL respect the native Mail cursor, restore its own read decisions and preserve unresolved operations. An archived or expired operation identity SHALL NOT become a new read within its registration.

#### Scenario: CCCC Restarts Between Read Fact and Cursor Save

- **WHEN** CCCC restarts between recording a native read and updating its cursor before the gateway can establish its own receipt
- **THEN** the gateway observes the recovered native boundary and keeps missing attribution unknown without rewriting CCCC storage

#### Scenario: Old Read Receipt Was Archived

- **WHEN** a caller repeats a read identity whose receipt was archived
- **THEN** the gateway resolves the existing decision or reports it expired without a new read

### Requirement: Mail References Are Owner and Generation Scoped

Mail message, cursor, and read-operation references SHALL carry verifiable owner, binding, and Actor-registration scope. References from another owner, endpoint, Actor generation, or email channel SHALL fail before retrieval or mutation. Native CCCC event IDs SHALL remain available as provenance.

#### Scenario: Another Gateway Presents a Mail Cursor

- **WHEN** a gateway submits a cursor or receipt handle belonging to another Actor binding
- **THEN** it fails without inspecting or advancing either Actor's inbox

#### Scenario: Actor Identifier Is Reused

- **WHEN** a former Actor's reference is presented after recreation under the same identifier
- **THEN** the reference is stale and cannot target the new registration's Mail

### Requirement: Mail Does Not Emulate Email Lifecycle Operations

Capabilities SHALL expose deferred-batch consumption and its supported native operations explicitly. Unsupported per-message mark-unread, move, archive, email submission, or attachment operations SHALL fail without fake success. Replying or receiving a notice SHALL NOT implicitly advance the Mail cursor.

#### Scenario: Caller Requests Email Archive Semantics

- **WHEN** a caller tries to archive CCCC Mail through an unsupported operation
- **THEN** it receives a structured unsupported-operation result without consuming the batch

#### Scenario: Agent Replies Without Reading the Batch

- **WHEN** an agent sends a Mail reply using a visible event reference without a consuming read
- **THEN** the reply is recorded while the deferred-inbox cursor remains unchanged

### Requirement: Mail Notices Remain Deferred and Ordinary

The CCCC gateway SHALL derive content-free Mail notices from verified native arrivals for a managed subscriber only. The agent gateway SHALL apply immediate ordinary admission independently of chat timing and receipts. A standalone profile SHALL have no automatic Mail notification path. Only an explicit consuming Mail read SHALL advance the cursor.

#### Scenario: Notice Arrives While Body Is Busy

- **WHEN** a CCCC Mail notice reaches a busy body
- **THEN** it reports the ordinary readiness refusal without queueing or reading the batch
- **AND THEN** later body readiness alone does not replay that notice

#### Scenario: Notice Reaches a Ready Body

- **WHEN** a deferred Mail notice reaches a ready agent
- **THEN** it identifies the selected deferred service and gives its managed inspection and explicit `cccc-mail consume` guidance without ordinary chat body text or an automatic cursor advance

#### Scenario: A Mail Notice Arrives During Chat Batching

- **WHEN** a Mail notice becomes eligible while a chat notice is coalescing or waiting on readiness
- **THEN** the gateway evaluates the Mail notice under the Mail policy
- **AND** the chat notification watermark, chat unread count, and Mail cursor stay independent

#### Scenario: A Direct Client Pulls Ordinary Chat

- **WHEN** a standalone profile lists and explicitly reads ordinary chat while the Actor has pending Mail
- **THEN** the profile neither receives Mail in chat nor consumes Mail, starts a worker or issues a prompt

#### Scenario: A Gateway Polls Ordinary Chat

- **WHEN** the gateway polls for chat while deferred Mail exists
- **THEN** it neither includes Mail in the ordinary chat count nor advances the Mail cursor

#### Scenario: The Same Actor Has Pending Chat and Mail

- **WHEN** the Actor lists chat, opens and acknowledges a chat item, then explicitly consumes a Mail batch
- **THEN** only the selected chat item leaves its chat inbox and only the explicit Mail read advances its Mail cursor
- **AND** chat notice reconciliation leaves the ordinary Mail notice policy and offline and online email reminder state intact

### Requirement: Existing Email Reminders Stay Independent

CCCC Mail SHALL preserve offline and online email reminder intervals, eligibility, and compaction state. CCCC's native notice policy SHALL NOT replace periodic email reminders or import their queue and archive semantics into plugin delivery.

#### Scenario: Unchanged Email Work Remains Eligible

- **WHEN** unchanged offline or Stalwart inbox work spans reminder intervals while CCCC Mail is enabled
- **THEN** its existing periodic reminders remain eligible under the email contract
- **AND THEN** CCCC notice or cursor activity does not reset email compaction history

### Requirement: Mail Qualification Covers Actual Cursor and Outage Boundaries

Qualification SHALL exercise both client types, native consuming reads, service receipts, external cursor races and crash recovery against unmodified CCCC through independently installed packages. Evidence SHALL distinguish executed runtime checks from model smoke tests and unexecuted workloads, and SHALL exclude private credentials and message content by default.

#### Scenario: Two Actors Exchange Deferred Mail During Email Failure

- **WHEN** two qualified clients exchange and consume CCCC Mail through one shared service while their Stalwart endpoint is unavailable
- **THEN** native event IDs, ordered cursor advancement, reply ancestry, and independent canonical email identities are verified

#### Scenario: Qualification Uses Only a Fake Consuming Read

- **WHEN** only deterministic fake-provider tests have executed
- **THEN** the report does not claim live CCCC Mail compatibility or completed issue acceptance

### Requirement: Mail Acceptance Requires Two Real Coding Agents

Issue #78 acceptance SHALL require a successful deferred Mail send/read/reply smoke with two real managed coding agents using separate agent gateways and Actors through one CCCC gateway backed by a stock daemon. It SHALL supplement deterministic stand-in and provider tests. Chat evidence alone SHALL NOT satisfy this gate. Missing model credentials or unsuccessful execution SHALL leave Mail acceptance pending.

#### Scenario: Real Agents Exchange and Consume Deferred Mail

- **WHEN** one real managed coding agent sends deferred Mail and the other explicitly reads its next batch and replies through Mail
- **THEN** evidence verifies deferred mode, committed cursor advancement, and native reply ancestry under their distinct bindings
- **AND THEN** client and result evidence excludes credentials and identifies the actual agent workflow

#### Scenario: Chat Smoke Passes but Real-Agent Mail Smoke Does Not

- **WHEN** chat qualification and deterministic Mail tests pass but the two-real-agent Mail smoke is unexecuted or unsuccessful
- **THEN** issue #78 acceptance remains pending without waiving or substituting the required Mail workflow
