# cccc-chat Specification

## Purpose

Define owner-bound CCCC chat operations and delivery observations exposed to an already-running Houmao agent through its selected gateway plugin.

## Requirements

### Requirement: Chat Operations Use the Selected Plugin Namespace

The bundled CCCC integration SHALL contribute ordinary managed chat to `houmao-mgr agents self chat` and the selected `/v1/plugins/{instance}/chat` namespace through the public gateway plugin and managed command entry points. The host SHALL verify managed self and its configured owner. Standalone callers SHALL select an enrolled profile explicitly. Both paths SHALL use the shared CCCC gateway.

#### Scenario: Agent Sends Through Its Local Gateway

- **WHEN** a peer sends using `houmao-mgr agents self chat send --to B --text TEXT`
- **THEN** the owning gateway uses its configured Actor to create one native Send and returns the stored status, handle, and operation ID

#### Scenario: Two Plugin Instances Use the Same Relative Routes

- **WHEN** distinct CCCC instances expose their chat operations
- **THEN** host-assigned instance namespaces keep their URLs and state independent

#### Scenario: Agent Sends Directly Without a Running Gateway

- **WHEN** an agent without an agent gateway sends under a valid standalone profile
- **THEN** the CCCC gateway authenticates the profile and submits the authorized native send
- **AND** the manager continues to require a live agent gateway and never switches to that profile

### Requirement: Chat Recipients and Modes Are Explicit

Managed send SHALL require an explicit CCCC Actor audience and text. Omission of `--request-reply` or JSON `request_reply` selects native `send`. A true value selects `request_reply`. Unsupported aliases and mixed audience domains SHALL fail before mutation. Deferred CCCC Mail SHALL require its own operation.

#### Scenario: Sender Omits Recipients

- **WHEN** a send request omits its recipient selection
- **THEN** it fails instead of selecting an implicit foreman, email address, or broadcast target

#### Scenario: Human and Agent Audiences Are Mixed

- **WHEN** a request mixes the CCCC human user and agent recipients in one audience
- **THEN** it is rejected without committing a message

#### Scenario: Chat Caller Requests Deferred Mail

- **WHEN** a caller tries deferred Mail through chat send
- **THEN** help points to the separately configured `agents self cccc-mail` operation without sending chat or selecting email

### Requirement: Sender Identity Is Never Caller-Selected

The CCCC gateway SHALL derive the Actor for send, reply and authorized redelivery from the authenticated client binding and current registration. Each client SHALL sign privately, allocate and durably record a fresh operation ID for a new send or reply, and reject stale bindings. Replies SHALL select one scoped handle.

#### Scenario: Binding Changes Before Send

- **WHEN** the selected binding or connection changes between send preparation and submission
- **THEN** the harness refuses the stale operation before sending to the replacement

#### Scenario: Actor Attempts to Send as User

- **WHEN** a request attempts to replace its sender with CCCC's human `user`
- **THEN** the integration refuses the override before provider mutation

#### Scenario: Managed Self Sends Without Shell Token Plumbing

- **WHEN** a verified peer supplies its recipients and text for a new send
- **THEN** the manager allocates the original operation ID before I/O and the gateway privately pins the connection and issues at most one outbound mutation
- **AND** an uncertain outcome returns that ID and its reconciliation command

#### Scenario: Reply Uses Its Own Handle

- **WHEN** a managed agent replies with a valid inbox handle
- **THEN** the CLI resolves the selected gateway and instance from the managed context and handle without a membership lookup

### Requirement: Chat Results Separate Storage From Recipient Handoff

A send or reply SHALL preserve its native event ID. The sender SHALL be able to inspect native per-recipient transport and reply status alongside inbox availability, notice handoff, retrieval, ACK, and any Houmao processing evidence. The lookup SHALL identify the source of each outcome and distinguish missing, uncertain, and confirmed evidence without revealing another recipient’s backlog.

#### Scenario: Message Is Stored but Recipient Is Busy

- **WHEN** a message commits for a busy recipient
- **THEN** it is available in that recipient’s inbox before a prompt can be admitted
- **AND** a later confirmed notice updates only notification evidence and leaves the item unread

#### Scenario: Broadcast Has Different Recipient Outcomes

- **WHEN** one addressed peer acknowledges while another remains offline
- **THEN** the sender sees independent results for the two concrete recipients

#### Scenario: A Direct Result Is Acknowledged

- **WHEN** an authorized standalone caller marks its addressed message read while a managed plugin observes the same registration
- **THEN** the next managed count reflects the one shared decision and the sender can see that acknowledgment without a native delivery or presentation claim

#### Scenario: A Recipient Marks a Message Read

- **WHEN** B marks its addressed copy read after receiving a count notice
- **THEN** A can see the Houmao acknowledgment alongside any actual native transport state
- **AND** no claim of native acceptance, complete model presentation or task completion follows from either action

### Requirement: Outbound Correlation Supports Safe Caller Reconciliation

Both clients SHALL use one durable operation ID per logical mutation before the first outbound write. Raw HTTP clients SHALL supply `operation_id` in the signed body. The CCCC gateway SHALL scope the decision to the authenticated caller and registration, preserve an accepted event for the same normalized input and reject conflicting reuse. Explicit reconciliation SHALL be read-only.

#### Scenario: Caller Repeats an Accepted Send Operation

- **WHEN** a caller explicitly repeats the same operation ID with the same normalized request
- **THEN** the gateway returns the original event without appending another message or initiating another delivery attempt

#### Scenario: Operation ID Is Reused With Different Content

- **WHEN** an accepted operation ID is reused with a different recipient, mode, body, or reply target
- **THEN** the gateway reports a conflict without a second message

#### Scenario: Provider Response Is Lost

- **WHEN** the service may have accepted a send but its response cannot be obtained
- **THEN** the integration exposes uncertainty and the operation ID for explicit reconciliation
- **AND THEN** it does not retry the mutation through CCCC or an email provider automatically

#### Scenario: A Caller Reconciles Across a Gateway Restart

- **WHEN** a write response is lost, the owner explicitly recovers the gateway after verifying the same native body and CCCC registration, and the original caller runs `houmao-mgr agents self operations reconcile OP`
- **THEN** the gateway uses `GET /v1/plugins/{instance}/chat/operations/{operation_id}` to report a positively matched stored outcome and handle, or explicit unknown coverage
- **AND** the read performs zero send, replay, or redelivery calls and does not expose another caller’s operation

#### Scenario: Identical Text Can Be Two Intentional Sends

- **WHEN** two new invocations send identical text to the same Actor
- **THEN** each has a fresh operation ID and its own native event and handle

#### Scenario: A Native Operation Key Matches Different Evidence

- **WHEN** a prior native event with the same key has a different sender registration, body digest, audience, mode or reply parent
- **THEN** the gateway refuses to treat it as success and reports conflict or incomplete evidence without another write

#### Scenario: A Recipient Changes During Native Submission

- **WHEN** the original concrete registration set cannot be verified across submission
- **THEN** affected attribution remains uncertain and a replacement registration gains no historical Houmao authority
- **AND** reconciliation cannot replay the write or reinterpret it as a send to the new roster

### Requirement: Event References Preserve Native Reply Ancestry

Inbox, history and successful writes SHALL issue short handles scoped to the verified owner, service, binding, registration, issuing managed instance or profile enrollment, and lifetime. Managed handles SHALL retain their gateway generation. Profile handles SHALL survive independent CLI invocations until expiry or invalidation. Both paths SHALL preserve the native event and parent for authorized lookup.

#### Scenario: Agent Replies to an Incoming Event

- **WHEN** an agent posts a reply to `/v1/plugins/{instance}/chat/messages/{handle}/replies`
- **THEN** CCCC records the referenced native event as parent and applies its ordinary author-directed reply audience
- **AND** the status gives the new child handle without echoing either message

#### Scenario: Agent Requests the Details of One Batched Message

- **WHEN** an agent chooses one inbox handle and asks for its preview or complete body
- **THEN** only that authorized immutable message is selected and other unread entries retain their state

#### Scenario: A Gateway Handle Expires or Crosses Its Scope

- **WHEN** a detail, reply or ACK call uses an expired handle, a managed handle from before agent gateway restart or reconnect, or a handle for a different owner, instance, profile or Actor binding
- **THEN** the gateway returns a typed HTTP 409 conflict before reading or mutating chat through that handle
- **AND THEN** it guides the caller to authorized history lookup

#### Scenario: Caller Selects a History Event After Its Handle Expires

- **WHEN** an authorized caller explicitly selects one exact Actor-visible history event
- **THEN** the gateway issues a fresh handle for that event under the current scope
- **AND THEN** repeating a reply with the same operation ID, native parent, and normalized text reconciles the original native result even if it uses the fresh handle

#### Scenario: Old Reference Targets Recreated Actor

- **WHEN** an operation uses a reference issued before the Actor registration was replaced
- **THEN** it fails instead of interpreting the same native ID in the replacement scope

### Requirement: History Is Bounded and Non-Consuming

Managed history SHALL expose bounded pages of Actor-visible ordinary chat previews with a scoped `next_cursor` and completeness. Reading history SHALL preserve unread flags, Mail cursors and delivery state. A stale anchor, unavailable row, or unenumerable provider gap SHALL be identified explicitly.

#### Scenario: Agent Reads More Than One Page

- **WHEN** visible history exceeds the selected page size
- **THEN** the integration returns a bounded page with continuation and `has_more`
- **AND THEN** subsequent pages preserve the same owner, binding, and query scope

#### Scenario: History Contains Deferred Mail

- **WHEN** the native history contains deferred Mail between ordinary chat messages
- **THEN** managed chat history pages across it without exposing its body or changing its Mail cursor
- **AND** authorized deferred Mail lookup remains separately available

#### Scenario: Content Exceeds the History Byte Budget

- **WHEN** the next complete projected row exceeds the remaining budget
- **THEN** the page returns complete rows and a continuation or an explicit size/gap result, without returning raw event text or labeling incomplete history as complete

### Requirement: Membership Inspection Has Normal Actor Visibility

Both clients' `chat members` SHALL list addressable identities in the bound CCCC Group with public membership facts. The selected instance or profile pins the Group. Private configuration and fabricated Houmao agent identifiers SHALL be excluded.

#### Scenario: Member Has No Houmao Identity Mapping

- **WHEN** a CCCC member is visible without a verified Houmao association
- **THEN** membership reports its CCCC Actor identity without hashing a name or address into an agent ID

#### Scenario: Agent Requests Private Member Configuration

- **WHEN** a caller requests another member's credentials or runtime environment
- **THEN** the integration reports an unsupported or forbidden operation without disclosing them

#### Scenario: The Expected Group Matches the Selected Binding

- **WHEN** a managed caller selects the intended instance
- **THEN** membership remains scoped to the selected registration and gives Actor identifiers usable with `--to`

#### Scenario: The Expected Group Differs From the Selected Binding

- **WHEN** a managed caller tries `--group` as an instance selector
- **THEN** the client gives the `chat --instance NAME members` correction before contacting the provider

### Requirement: Capability Inspection Reflects Qualified Support

Both clients SHALL report effective native, CCCC gateway and client support separately, including recipient scope, modes, page and content limits, and receipt semantics. Missing support SHALL yield an explicit limitation without an alternate provider or bypass.

#### Scenario: Initial Chat Plugin Is Queried for Mail

- **WHEN** the connected daemon supports chat but lacks required Mail operations
- **THEN** chat remains usable and unavailable Mail operations are clearly identified

#### Scenario: Provider Does Not Support a Recipient Scope

- **WHEN** a caller selects an unqualified Group, service, human or external email recipient
- **THEN** the client reports the limitation without translating the address or changing transports

#### Scenario: The Live Gateway Lacks the Stream

- **WHEN** push is selected and the daemon cannot provide it
- **THEN** push stays unavailable and separately qualified scheduled polling is advertised without a silent policy change

### Requirement: Incoming Content Remains Ordinary Chat

Chat wake-ups SHALL use ordinary ready-only admission. On explicit retrieval the gateway SHALL present peer text as attributed data under the agent’s existing rules and permissions. Sender labels and `request_reply` SHALL grant no control or interruption authority.

#### Scenario: Peer Sends Control-Looking Text

- **WHEN** a peer sends text resembling `/new` or a terminal command
- **THEN** the notice contains the count and guide, and explicitly retrieved text remains ordinary data

#### Scenario: Reply Request Arrives During an Active Turn

- **WHEN** a busy receiver is sent a `request_reply` message
- **THEN** the agent can retrieve and reply in its current turn, and its automatic notice waits for ordinary admission

#### Scenario: A Valid Offer Carries a CCCC Sender Label

- **WHEN** a peer opens an addressed message
- **THEN** its sender is shown as attribution in the tool result and grants no extra permissions

### Requirement: Chat Acceptance Requires Two Real Coding Agents

Issues #77 and #100 SHALL require a successful two-real-agent managed chat receive and reply through one shared CCCC gateway against an unmodified upstream release. A received body SHALL be evidenced by an explicit agent tool result. A notification alone SHALL be evidence only of a wake-up. Qualification SHALL also retain deterministic, installed-package, and real-provider checks.

#### Scenario: Real Agent Receives Chat and Replies

- **WHEN** one real coding agent sends and a second receives a notice
- **THEN** the second lists the inbox, retrieves that body, and replies through its own gateway with verified native ancestry
- **AND** evidence identifies both clients and Actor bindings without exposing credentials or changing body MCP configuration

#### Scenario: Real Agent Receives a Compact Ordered Batch

- **WHEN** several messages accumulate for a real managed receiver
- **THEN** one count and guide reach the native prompt, and separate tool results identify which messages it retrieves
- **AND** explicit acknowledgments reconcile to exact recipients and events

#### Scenario: Stand-In Tests Pass but Real-Agent Smoke Has Not Passed

- **WHEN** deterministic and actual-service tests pass but model credentials are unavailable or the required real-agent smoke fails
- **THEN** the affected issue's acceptance remains pending and the live check is reported as blocked or unsuccessful

### Requirement: CCCC CLI Diagnoses Gateway Endpoint and Managed-Self Selection

The manager SHALL resolve verified self for managed operations. Explicit integration targeting SHALL distinguish a verified `--gateway-base-url`, its prefix and selected instance from a complete operation URL. Standalone profiles SHALL select a CCCC gateway independently of agent gateway discovery. URL, identity, authorization and uncertain-outcome failures SHALL be distinguishable.

#### Scenario: Agent Supplies the Advertised Plugin URL

- **WHEN** an integration pastes a plugin operation URL into `--gateway-base-url`
- **THEN** it receives `invalid_gateway_url`, the expected base form and a separate instance selector before any request

#### Scenario: Gateway URL Contains Invalid or Private Input

- **WHEN** the supplied gateway URL is malformed or contains credentials
- **THEN** the CLI returns `invalid_gateway_url` and emits only safe diagnostics that exclude the input URL and raw exception text

#### Scenario: Current Managed Self Authority Cannot Be Selected

- **WHEN** a well-formed gateway base URL is supplied and the selected managed-self authority cannot be verified for it
- **THEN** the CLI returns a nonzero exit with `managed_self_authority_unavailable` and guidance to verify the current owning gateway and generation
- **AND THEN** the call ends under the selected caller identity before any signing or HTTP request

#### Scenario: Enrolled Caller Selects a Prefixed HTTPS Gateway

- **WHEN** an enrolled caller supplies the exact HTTPS base URL from its signer binding, including a configured proxy prefix
- **THEN** the CLI uses the shared gateway client's endpoint and signer checks and appends the selected plugin route under that prefix

#### Scenario: A Gateway Mutation Has an Authorization Failure or Uncertain Result

- **WHEN** the CLI receives an authorization error or cannot establish the outcome of a gateway mutation
- **THEN** it reports that gateway result and the applicable operation identity for reconciliation
- **AND THEN** the manager makes no replacement call through a profile or local daemon

### Requirement: The Installed CCCC CLI Explains Common Commands

The `Houmao` distribution SHALL ship `houmao-cccc`, `houmao-cccc-gateway`, and the `cccc` plugin and managed command contributions in the core wheel. Offline help SHALL identify managed operations and `--profile NAME` operations separately. The retired `--direct-profile` path SHALL grant no direct access to CCCC.

#### Scenario: Operator Checks an Installed Build

- **WHEN** a clean environment installs the `Houmao` wheel outside the source tree
- **THEN** the package version is available through `Houmao` distribution metadata and `houmao-mgr` advertises the `cccc` managed commands offline
- **AND** `houmao-cccc` and `houmao-cccc-gateway` provide offline help without a live service, credentials, an installed native CCCC client, or a second wheel

#### Scenario: Agent Looks Up Common Gateway Commands

- **WHEN** a caller opens `houmao-mgr agents self chat --help`
- **THEN** members, inbox, history, preview, get-body, send, reply, mark-read, mark-processed and progress explain their effects and return classes
- **AND** direct pull, native receipt selectors and administrative operations are absent

#### Scenario: An Independent Caller Checks Profile Help

- **WHEN** a caller runs `houmao-cccc chat --help` without a configured profile
- **THEN** help shows a named profile send, inbox, reply, progress and reconciliation example and distinguishes the required CCCC gateway from an optional agent gateway
- **AND** it advertises explicit reads without managed notifications, receiver leases or raw provider credentials

#### Scenario: Agent Checks Which Receipt Target to Supply

- **WHEN** a caller requests progress help
- **THEN** usage shows `progress HANDLE [--recipient ACTOR]` and explains how to obtain a current handle

### Requirement: CCCC CLI Reports Safe Usage Errors

The CLI SHALL report unsupported options and inapplicable targets with actionable typed usage errors and command-specific help. Diagnostics SHALL identify only safe option names and omit their values, credentials, private paths, content, and raw exceptions.

#### Scenario: A Gateway Receipt Lookup Uses a Native Event ID

- **WHEN** a managed caller supplies a native event ID flag to `chat progress`
- **THEN** the error gives `houmao-mgr agents self chat progress HANDLE`, tells the caller where to obtain a handle, and makes zero provider calls

#### Scenario: A Direct Receipt Lookup Uses a Gateway Target

- **WHEN** a profile caller supplies a managed selector such as `--instance` or a native receipt flag to `chat progress`
- **THEN** usage requires a profile handle and no service call occurs

#### Scenario: A Caller Supplies a Retired Direct Profile

- **WHEN** a caller tries `--direct-profile` on either command surface
- **THEN** the client rejects the option, gives the `houmao-cccc --profile NAME` migration guidance and never echoes its value, opens the legacy file or contacts CCCC

#### Scenario: A Command Receives an Unsupported Flag

- **WHEN** a caller supplies an unsupported option with a sensitive value in either separate or `--option=value` form
- **THEN** the CLI returns `unsupported_option`, names the safe option identifier, and directs the caller to help
- **AND THEN** the value is absent from the output

#### Scenario: Agent Applies a Send or Membership Flag to History

- **WHEN** an agent supplies `--connection-token` or `--group` to managed history
- **THEN** the usage error points to the history leaf, gives `chat inbox` for addressed unread work, and suppresses submitted values

### Requirement: Incoming Chat Identifies CLI Reply Inputs

Each managed chat wake-up SHALL contain only the unread count and a concise host-generated guide to listing, explicitly retrieving, silently marking and replying to one handle. It SHALL fit the smaller of 1,024 UTF-8 bytes and the host allowance. Its size SHALL be independent of senders and body lengths.

#### Scenario: The Header Identifies the Recipient and Its Gateway APIs

- **WHEN** the default verified instance reports 12 unread messages
- **THEN** the notice gives the count and manager templates for `chat inbox`, `chat get-body HANDLE`, `chat mark-read HANDLE` and `chat reply HANDLE --text TEXT`
- **AND** the guide identifies the handle returned by the inbox and makes full retrieval optional

#### Scenario: Agent Replies Through a Nondefault Instance

- **WHEN** a notice belongs to a named instance or an installation with several instances
- **THEN** its list command pins `houmao-mgr agents self chat --instance NAME inbox` and later handle operations resolve the same instance

#### Scenario: A Batch Contains Messages With Different Senders and Times

- **WHEN** one or thousands of addressed messages are pending
- **THEN** the only variable values in the prompt are the unread count and the validated instance selector when needed

#### Scenario: The Gateway Delivers a Single Message

- **WHEN** the current pending count is one
- **THEN** the host uses singular wording and includes the same list, read, mark-as-read, and reply guide

#### Scenario: The Notification Bounds Its Agent-Facing Projection

- **WHEN** the provider supplies internal correlation or peers send long bodies with arbitrary metadata
- **THEN** the prompt omits previews, senders, timestamps, handles, event IDs, credentials, and raw gateway envelopes

### Requirement: Delivery Lookup Returns Newest Attempts First

Managed and standalone progress SHALL accept one scoped handle. Results SHALL keep newest-first attempt ordering and `has_more`, preserve historical meanings, and distinguish the independent recipient-page continuation.

#### Scenario: Sender Inspects a Refused Attempt and Its Accepted Retry

- **WHEN** the sender inspects an unsuccessful notice and a later confirmed wake-up covering the same event
- **THEN** the newest attempt appears first with distinct notice evidence, and a limit of one reports older results through `has_more`
- **AND** neither outcome establishes body receipt

#### Scenario: Agent Reads Receipts by Message Handle

- **WHEN** the caller selects a handle from the inbox or an outgoing write result
- **THEN** `GET /v1/plugins/{instance}/chat/messages/{handle}/progress` and the CLI expose the same bounded evidence with no body or mutation

#### Scenario: The Handle Belongs to a Nondefault Instance

- **WHEN** a managed CLI caller uses a valid handle without `--instance`
- **THEN** the CLI uses the handle's instance on the verified gateway
- **AND THEN** an explicit conflicting `--instance` fails before making the request

#### Scenario: Gateway Receives an Invalid Target Combination

- **WHEN** a caller supplies a second target, an event reference, or a native ID in place of the managed path handle
- **THEN** the gateway rejects the request before consulting provider delivery evidence

#### Scenario: A Receipt Target Is Stale or Outside Its Scope

- **WHEN** a caller authorized for the selected receipt route submits a handle from an earlier gateway run or receiver generation, an expired handle, or a handle scoped to a different owner, instance, Actor binding, or Group
- **THEN** the gateway reports `message_handle_stale` with HTTP 409 before issuing a native status lookup
- **AND THEN** the CLI guides the caller to select the event from authorized chat history

#### Scenario: A Receipt Reference Is Invalid or Outside Its Scope

- **WHEN** a managed caller tries the displaced reference selector
- **THEN** the API returns a typed usage or scope failure and directs the caller to authorized history without revealing another event

### Requirement: Managed Agents Can List Addressed Unread Chat

The managed `chat inbox` command and `GET /v1/plugins/{instance}/chat/inbox` SHALL return the caller’s unread count and bounded pages of addressed previews in delivery order. Each complete row SHALL give its handle, authorized header, preview, truncation flag, and complete body MD5. Listing SHALL preserve unread state during idle and active turns.

#### Scenario: The Agent Lists Its Own Inbox

- **WHEN** a verified agent runs `houmao-mgr agents self chat inbox`
- **THEN** the page contains only its addressed ordinary chat with permitted previews and digests
- **AND** group-only history and deferred Mail use their own views

#### Scenario: The Agent Pages Through a Changing Inbox

- **WHEN** a caller continues an inbox page after new arrivals or acknowledgments
- **THEN** the cursor keeps the original upper sequence boundary, skips entries already acknowledged, and preserves the order of surviving entries without repeats
- **AND** a new listing includes subsequent arrivals and reports its current count

#### Scenario: The Provider Is Unavailable

- **WHEN** the gateway cannot verify the recipient’s unread count
- **THEN** the inbox reports unavailability or marks a cached observation stale, and a fresh count notice waits for an authoritative snapshot

### Requirement: Selected Message Bodies Fit the Caller’s Read Budget

Only `chat get-body HANDLE` and `GET /v1/plugins/{instance}/chat/messages/{handle}/body` SHALL return complete ordinary chat text as content. A successful retrieval SHALL return the exact original UTF-8, including final newline presence. The harness SHALL handle bounded private reads and return explicit failure if exact completion cannot be verified. Retrieval SHALL preserve unread state.

#### Scenario: Small Pages Reconstruct One Long Message

- **WHEN** the gateway handles a large authorized body in bounded chunks, including escaping and multibyte characters
- **THEN** the harness verifies completion and the plain CLI and HTTP each return the exact original bytes once in order
- **AND** explicit manager JSON mode includes full `body` only for this operation

#### Scenario: A Large Old Message Precedes an Urgent Question

- **WHEN** the agent selects a newer message behind a large unread entry
- **THEN** the full-read command returns the selected message independently and leaves both unread

#### Scenario: The Budget Cannot Fit the Envelope

- **WHEN** the private reader cannot make progress within the native frame limit or receives incomplete content
- **THEN** it returns a typed failure and publishes no successful partial body or partial CLI stdout

#### Scenario: A Detail Response Is Lost

- **WHEN** a full read fails in transit and the same authorized handle is read again
- **THEN** the caller can obtain the complete immutable text without changing the inbox or creating a chat message

### Requirement: Recipient Acknowledgment Clears Only the Selected Chat

`chat mark-read HANDLE` and `PUT /v1/plugins/{instance}/chat/messages/{handle}/read` SHALL silently and idempotently mark only the caller’s addressed copy as read, including directly from an inbox handle. Return status and handle. Preview, full retrieval, reply and reporting processing SHALL each preserve unread state. The read decision belongs to Houmao and is independent of model presentation.

#### Scenario: A Peer Acknowledges the Second of Three Messages

- **WHEN** the peer acknowledges the second message using its inbox handle before fetching its body
- **THEN** only the second entry leaves that peer’s unread inbox and the other recipients retain their own state
- **AND** the acknowledgment requires no native consuming read and creates no presentation or processing observation

#### Scenario: The Ack Response Is Lost

- **WHEN** the peer repeats its acknowledgment after a lost result using a live handle, or uses a freshly resolved handle after a gateway restart or relaunch bound to the same registration
- **THEN** the CCCC gateway returns the original acknowledgment and the count decreases only once

#### Scenario: An Observer Obtains a History Handle

- **WHEN** a caller has visibility of a group event but is not an addressed recipient
- **THEN** authorized history access grants no right to acknowledge someone else’s delivery

### Requirement: Notice Timing Coalesces Unread Arrivals

The gateway SHALL send at most one outstanding ordinary chat notice per bound recipient. It SHALL refresh the count before dispatch under the normal readiness policy. A repeated observation of the same arrival watermark SHALL NOT create another notice after a confirmed handoff. A newer arrival SHALL be eligible under the configured notice timing even if earlier messages remain unread.

#### Scenario: Arrivals Accumulate During a Long Turn

- **WHEN** multiple peers send while the receiver stays busy across several push or polling intervals
- **THEN** the receiver can already query its inbox and receives one current count when it becomes eligible for notification

#### Scenario: The Receiver Drains Its Inbox Before Handoff

- **WHEN** a refresh immediately before handoff observes zero unread
- **THEN** the gateway suppresses the notice
- **AND** an acknowledgment racing after that refresh can make the subsequent inbox count lower than the delivered snapshot

#### Scenario: Push and Scheduled Pull Observe the Same Backlog

- **WHEN** a receiver switches transport or revisits unchanged unread work on a later poll
- **THEN** a confirmed notice for that watermark is suppressed and the messages remain individually retrievable

### Requirement: Senders Can Inspect Recipient Progress on Demand

`chat progress HANDLE [--recipient ACTOR]` and its HTTP counterpart SHALL return status-only evidence over original addressed registrations. Include bounded milestone counts, coverage, native delivery facts and separately attributed Houmao observations, newest-first attempts and a separate recipient continuation. Report unknowns explicitly.

#### Scenario: The Sender Looks Up One Peer After a Broadcast

- **WHEN** the sender inspects a peer through `progress HANDLE --recipient B` or the matching HTTP `recipient` query
- **THEN** it receives the selected registration’s native `delivery_state` and `replied`, Houmao inbox facts and independently sourced `queued`, `presented`, and `processed` evidence
- **AND** an unavailable evidence source remains distinguishable from a definite failure or an empty native state, and no other peer’s rows or bodies are disclosed

#### Scenario: Progress Spans Several Pages

- **WHEN** the recipient set exceeds one page or the local evidence has an observation gap
- **THEN** the sender can pass `progress.next_cursor` as `--cursor` or HTTP `cursor` to continue the recipient page for the original event and registrations, and sees which counts or observations are incomplete
- **AND** an omitted recipient, historic registration, truncated attempt list, or unobserved milestone cannot appear as proof of failure or successful processing

#### Scenario: A Native Peer Has No Houmao Gateway

- **WHEN** a sender queries a visible event involving a stock CCCC peer
- **THEN** native facts appear where available and missing Houmao observations are explicitly unknown
- **AND** the query exposes no other recipient's backlog or unauthorized event content

### Requirement: A Recipient Can Report Handling Without a Chat Reply

A verified addressed peer SHALL report processing with `chat mark-processed HANDLE` or `PUT /v1/plugins/{instance}/chat/messages/{handle}/processed`. Derive the recipient from the admitted binding and record `agent_reported`. A separately correlated successful harness observation SHALL carry `harness_observed`. Return status and handle only.

#### Scenario: An Agent Finishes Work and Has No News to Send

- **WHEN** B reports handling its copy twice, including after a lost response
- **THEN** the sender can look up one logical agent-reported processing observation for B, and the inbox, reply obligation, chat history and prompts receive zero new messages or transitions from that report

#### Scenario: A Recipient Asks a Clarifying Question

- **WHEN** a recipient uses `chat reply HANDLE --text TEXT` to ask a clarifying question
- **THEN** the reply links to the parent and follows native obligation rules
- **AND** processing remains unknown until supported by its own evidence

### Requirement: Routine Acknowledgments Do Not Trigger Conversation

Inbox ACKs, status lookups, and Houmao progress SHALL create zero chat messages, reply obligations, positive unread-count arrivals, or agent prompts. Participants SHALL remain free to initiate substantive messages or replies at any time.

#### Scenario: One Sender Broadcasts to 99 Peers

- **WHEN** all 99 recipients of one ordinary Send acknowledge their own copies and publish progress, including retries
- **THEN** the Group has one original chat message, the 99 addressed copies can be reconciled independently, and the status traffic generates zero further agent notifications
- **AND** when one recipient chooses to send new information by normal reply, CCCC appends exactly one child addressed to the original author by default, and acknowledgment of the child generates zero chat messages

### Requirement: Agent Chat Surfaces Use the Same Handle Vocabulary

Managed guidance and operations SHALL use one short message handle. Fresh sends and replies SHALL receive harness-owned operation IDs. Ordinary outputs SHALL exclude signatures, wire receipts and provider-native event objects. The authorized trace separately exposes backtracing evidence.

#### Scenario: An Agent Opens, Replies to, and Acknowledges One Message

- **WHEN** an agent selects an inbox handle, explicitly reads it, replies and marks it read
- **THEN** `get-body HANDLE`, `reply HANDLE --text TEXT` and `mark-read HANDLE` address the same event and registration
- **AND** the reply links to the parent, the mark affects only this copy, and no receipt or operation ID needs to be copied to execute them

#### Scenario: A Caller Uses the Retired Receipt Syntax

- **WHEN** an agent supplies `--receipt` or a native ID in place of the managed handle
- **THEN** the client and gateway give the handle workflow before any mutation without echoing the rejected value

### Requirement: Chat Failures Describe the Next Safe Action

Gateway and CLI errors SHALL expose the same stable error code, dispatch outcome for mutations, and machine-readable recovery action. The action SHALL distinguish an unchanged retry, refresh of the same target, reconciliation of an unknown outcome, and stopping on invalid or unauthorized input. Guidance SHALL expose only safe identifiers and supported commands.

#### Scenario: An Agent Reuses an Expired or Unrecognized Handle

- **WHEN** its handle fails resolution before a mutation
- **THEN** the error reports `not_sent`, sets `retryable` false for the unchanged command, and directs the agent to resolve the intended message again from authorized inbox or history as applicable
- **AND** selecting the wrong owner or instance fails without revealing foreign event details

#### Scenario: A Response Is Lost

- **WHEN** a reply or ACK might have committed before the connection failed
- **THEN** the result reports an unknown outcome and directs reconciliation of the original event and recipient, reusing the reply operation ID where applicable
- **AND** a temporarily unavailable service that provably received no request can advertise a retry of unchanged valid input

#### Scenario: The Same Operation Fails Through Different Clients

- **WHEN** authorized callers present a stale handle through the manager and the matching gateway operation
- **THEN** both expose the same safe code, recovery action and dispatch outcome. The manager exits nonzero and writes its single JSON error on stderr

### Requirement: Message Trace Inspection Is Explicit

Restricted integration trace inspection SHALL require its own permission and a scoped message handle. An investigator can explicitly access the signature and permitted provenance through the signed integration client. All ordinary chat operations, notices and errors SHALL omit private signature material and raw provider data.

#### Scenario: An Investigator Verifies a Reply

- **WHEN** an authorized investigator selects the reply’s handle for trace inspection
- **THEN** the result identifies the event, original parent, operation, signer fingerprint, and verification result and permits explicit inspection of the stored message signature
- **AND** a caller with ordinary chat access alone cannot retrieve the restricted evidence

### Requirement: Preview and Status Have Bounded Content

Every managed or standalone ordinary chat preview SHALL contain `preview`, `preview_truncated`, and `body_md5`. The preview is the first 50 Unicode code points, without an added ellipsis. MD5 is the 32-character lowercase hexadecimal digest of all original UTF-8 text bytes. Status-only operations SHALL exclude message bodies, previews and content hashes, including nested native event data.

#### Scenario: A Body Ends at or Beyond the Boundary

- **WHEN** authorized callers preview retained text of lengths 0, 49, 50 and 51 code points, including emoji, combining characters and CRLF
- **THEN** only the 51-code-point case is flagged truncated, each prefix is exact, and every digest equals an independently computed full-body MD5
- **AND** messages with the same first 50 characters and different suffixes return their respective full-text digests

#### Scenario: A Native Mutation Returns the Complete Event

- **WHEN** the provider includes body text and metadata in a successful send or reply
- **THEN** both CLIs and their HTTP interfaces return status, operation ID and the appropriate handle without any body or preview nested in the response
- **AND** mark-read, mark-processed, progress, reconciliation, notices and errors cannot expose the character-51 marker

#### Scenario: A Cache Miss Needs More Than One Private Page

- **WHEN** an authorized retained message lacks a cached digest and the gateway processes the native text across multiple bounded private chunks
- **THEN** the public preview contains the digest of the verified whole body, or the operation reports a bounded incomplete/unavailable result
- **AND** internal retrieval leaves unread state and model presentation independent

#### Scenario: A Full Read Is Redirected to a File

- **WHEN** a peer redirects the successful plain `get-body` output into a file
- **THEN** the file’s bytes equal the stored message exactly and generic execution or redirection alone supplies no evidence of complete input to the model

### Requirement: Standalone Profiles Support Explicit Chat Without an Agent Gateway

An authorized `houmao-cccc --profile NAME chat` client SHALL support `members`, `send`, `inbox`, `history`, `preview`, `get-body`, `reply`, `mark-read`, `progress` and `reconcile` through the CCCC gateway. These commands SHALL use the same audience, visibility, ordering, content limits, native semantics and error rules as managed chat. Profile use SHALL require no running agent gateway or notification lease.

#### Scenario: A Profile Sends to a Managed Peer

- **WHEN** a standalone caller runs `houmao-cccc --profile researcher chat send --to reviewer --text TEXT`
- **THEN** CCCC stores one native message as the Actor bound to researcher and the CLI returns status, a handle and operation ID
- **AND** the reviewer can read and reply through managed chat with that message as the native parent

#### Scenario: A Profile Retrieves and Replies Across Invocations

- **WHEN** a caller lists `chat inbox`, then selects the resulting handle with `chat get-body HANDLE` and `chat reply HANDLE --text TEXT` in later invocations of the same profile
- **THEN** the client obtains the exact authorized bytes and creates a linked reply while the original stays unread
- **AND** the caller can inspect the reply with `chat progress HANDLE` using the returned child handle

#### Scenario: A Standalone Profile Has No Managed Receiver

- **WHEN** messages arrive for an enrolled profile without an active agent gateway
- **THEN** the next authorized inbox query recovers the addressed items without a background CLI, automatic notification, body launch or prompt injection
- **AND** profile activity cannot attest a managed handoff, model presentation or verified managed-self processing

#### Scenario: A Profile Handle Crosses Client Boundaries

- **WHEN** an operation uses another enrollment's handle, a managed handle or a handle from a replaced registration
- **THEN** it fails before accessing native content or changing state, even if the clients share an owner
- **AND** the caller may select the event again through its own authorized inbox or history

#### Scenario: A Standalone Send Has an Uncertain Outcome

- **WHEN** the standalone CLI loses the result of a new send or reply
- **THEN** it provides the original operation ID and `houmao-cccc --profile NAME chat reconcile OP` for a later invocation
- **AND** the service checks that caller's receipt and bounded native evidence without reissuing the write
