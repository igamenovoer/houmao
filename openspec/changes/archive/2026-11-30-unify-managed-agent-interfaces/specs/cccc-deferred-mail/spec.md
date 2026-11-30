# Spec Delta

## MODIFIED Requirements

### Requirement: CCCC Mail Is Explicitly Selected Outside Email Slots

Managed deferred Mail SHALL use `houmao-mgr agents self cccc-mail` on one verified instance. Explicit direct Mail SHALL use its selected Actor profile. Ordinary `email --channel offline|online` and CCCC chat SHALL keep independent identity, binding and storage.

#### Scenario: All Communication Systems Coexist

- **WHEN** all three channels coexist
- **THEN** managed help directs deferred batch processing to `cccc-mail consume`, team conversation to `chat`, and address-based email to `email`

#### Scenario: Stalwart Is Unavailable

- **WHEN** the caller explicitly selects CCCC Mail during a Stalwart outage
- **THEN** supported CCCC operations remain usable without contacting Stalwart or changing canonical identity

#### Scenario: Email Send Has an Uncertain Outcome

- **WHEN** an email send might have succeeded before its connection failed
- **THEN** the integration does not mirror or retry that message through CCCC

### Requirement: Read Consumes the Next Ordered Batch

`cccc-mail consume` and `POST /v1/plugins/{instance}/mail/consume` SHALL advance only the next Actor-visible deferred batch in append order. The harness SHALL pin the expected cursor and operation ID and honor the selected count and byte limits. Direct Mail SHALL preserve its existing receipt and cursor contract.

#### Scenario: Inbox Contains Interleaved Chat and Mail

- **WHEN** the caller consumes its next Mail batch from interleaved ledger traffic
- **THEN** only eligible Mail events are returned in append order and the cursor commits through the returned batch boundary

#### Scenario: More Mail Remains

- **WHEN** the inbox contains more eligible Mail than one bounded batch
- **THEN** read advances only through that batch and reports remaining work without claiming all Mail was consumed

#### Scenario: A Managed Caller Discovers the Consumption Effect

- **WHEN** the agent asks for consume help or inspects the deferred cursor
- **THEN** help explains the before/after cursor and batch limits, and cursor inspection leaves the next batch available

### Requirement: Lost Read Responses Have Explicit Reconciliation

A lost or interrupted consuming-read response SHALL be reported as uncertain without automatic mutation retry. The caller SHALL be able to inspect its scoped operation receipt and current cursor without consumption, then retrieve consumed event content through non-consuming history. Reconciliation SHALL NOT infer a failed read merely from a missing response.

#### Scenario: Response Is Lost After Commit

- **WHEN** a consuming write commits but its batch response is lost
- **THEN** the scoped receipt identifies consumed events and the committed boundary
- **AND** the authorized `cccc-mail history` operation retrieves previously consumed deferred events without consuming another batch or exposing their bodies in ordinary chat history

#### Scenario: Provider Outcome Cannot Yet Be Established

- **WHEN** a read times out and reconciliation cannot determine whether it committed
- **THEN** the caller receives an unknown outcome rather than a fabricated failure or new read

### Requirement: Mail Notices Remain Deferred and Ordinary

CCCC Mail notices SHALL retain their qualified content-free, immediate ordinary-admission policy. The gateway SHALL process them independently of chat inbox notification timing, unread state, and receipts. Only an explicit consuming Mail read SHALL advance its cursor. Refused Mail notices SHALL follow the native Mail policy independently of chat recovery.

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

- **WHEN** the agent uses direct `houmao-cccc` to pull chat while deferred Mail exists for the same Actor
- **THEN** the direct pull returns only eligible chat and leaves deferred Mail available for a separate explicit Mail read

#### Scenario: The Same Actor Has Pending Chat and Mail

- **WHEN** the Actor lists chat, opens and acknowledges a chat item, then explicitly consumes a Mail batch
- **THEN** only the selected chat item leaves its chat inbox and only the explicit Mail read advances its Mail cursor
- **AND** chat notice reconciliation leaves the ordinary Mail notice policy and offline and online email reminder state intact
