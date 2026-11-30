# cccc-chat Specification

## Purpose

Define owner-bound CCCC chat operations and delivery observations exposed to an already-running Houmao agent through its selected gateway plugin.

## Requirements

### Requirement: Chat Operations Use the Selected Plugin Namespace

The integration SHALL expose addressed inbox listing, bounded message details, explicit acknowledgment, send, reply, retry, bounded history, membership, capabilities, and delivery status under the selected plugin namespace. Gateway credentials SHALL stay with the gateway. Direct clients SHALL use the explicitly selected owner-bound Actor profile for qualified operations.

#### Scenario: Agent Sends Through Its Local Gateway

- **WHEN** an agent invokes the installed client through its verified local gateway and selected plugin instance
- **THEN** the operation uses the configured CCCC binding and the gateway retains control of provider credentials

#### Scenario: Two Plugin Instances Use the Same Relative Routes

- **WHEN** distinct CCCC instances expose their chat operations
- **THEN** host-assigned instance namespaces keep their URLs and state independent

#### Scenario: Agent Sends Directly Without a Running Gateway

- **WHEN** an agent invokes a qualified common chat operation using an explicitly selected direct profile
- **THEN** the client makes the operation against the exact CCCC origin and Actor configured in that profile
- **AND THEN** the result uses the common operation's delivery and reconciliation semantics

### Requirement: Chat Recipients and Modes Are Explicit

Chat send SHALL require an explicit recipient selection within the binding's advertised CCCC scope and mode `send` or `request_reply`. Unsupported aliases, mixed audience domains, or recipients SHALL fail before mutation. Deferred `mail` mode SHALL require the separate Mail capability and operation.

#### Scenario: Sender Omits Recipients

- **WHEN** a send request omits its recipient selection
- **THEN** it fails instead of selecting an implicit foreman, email address, or broadcast target

#### Scenario: Human and Agent Audiences Are Mixed

- **WHEN** a request mixes the CCCC human user and agent recipients in one audience
- **THEN** it is rejected without committing a message

#### Scenario: Chat Caller Requests Deferred Mail

- **WHEN** a caller selects `mail` through the chat send operation
- **THEN** the integration rejects the mode and identifies the separate Mail capability when available

### Requirement: Sender Identity Is Never Caller-Selected

Send, reply, and retry SHALL use the authenticated Actor of the selected owner binding. Gateway sends SHALL validate the connection token from recipient discovery. The managed CLI SHALL obtain it for an initial send when the caller omits it. Replies SHALL use the scoped handle, and direct mutations SHALL use the selected Actor profile. Stale or conflicting authority SHALL fail before mutation.

#### Scenario: Binding Changes Before Send

- **WHEN** a caller sends with a connection token obtained from recipient discovery before a binding or connection generation change
- **THEN** the operation fails as stale and leaves the replacement binding untouched

#### Scenario: Actor Attempts to Send as User

- **WHEN** a request attempts to replace its sender with CCCC's human `user`
- **THEN** the integration refuses the override before provider mutation

#### Scenario: Managed Self Sends Without Shell Token Plumbing

- **WHEN** an agent supplies recipients, text, and a caller-owned operation ID to `chat send`
- **THEN** the CLI obtains the token for that same verified instance and submits one send
- **AND** a stale token or uncertain mutation is surfaced with the operation ID and cannot trigger an automatic resend

#### Scenario: Reply Uses Its Own Handle

- **WHEN** an agent replies with a valid inbox handle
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

- **WHEN** a direct client acknowledges a selected item in a retrieved batch
- **THEN** the deployed receiver commits the one-item direct receipt and CCCC projects the corresponding native `accepted` handoff for that event and recipient
- **AND** the sender can see that this receipt covers direct intake, independently of model presentation and task completion

### Requirement: Outbound Correlation Supports Safe Caller Reconciliation

Send and reply SHALL accept a caller operation ID scoped to the owner, binding, and operation. The provider SHALL preserve the original event for an accepted operation ID and reject conflicting reuse. Lost mutation responses SHALL be reported as uncertain without automatic resend or backend switching.

#### Scenario: Caller Repeats an Accepted Send Operation

- **WHEN** a caller explicitly repeats the same operation ID with the same normalized request
- **THEN** the provider returns the original event without appending another message or initiating another delivery attempt

#### Scenario: Operation ID Is Reused With Different Content

- **WHEN** an accepted operation ID is reused with a different recipient, mode, body, or reply target
- **THEN** the provider reports a conflict without a second message

#### Scenario: Provider Response Is Lost

- **WHEN** the service may have accepted a send but its response cannot be obtained
- **THEN** the integration exposes uncertainty and the operation ID for explicit reconciliation
- **AND THEN** it does not retry the mutation through CCCC or an email provider automatically

### Requirement: Event References Preserve Native Reply Ancestry

Inbox listing and authorized history SHALL issue short gateway handles scoped to the owner, instance, binding, current gateway and receiver generation, and lifetime. Details, replies, and acknowledgments SHALL resolve the exact referenced event under that scope. Explicit results SHALL preserve native event IDs and authorized ancestry. Direct pull SHALL continue to issue short message handles usable across CLI invocations by the same registration.

#### Scenario: Agent Replies to an Incoming Event

- **WHEN** an agent submits text, an operation ID, and the valid handle for one message to `POST /v1/plugins/{instance}/chat/reply`
- **THEN** CCCC records that message's original native event as the structured reply parent
- **AND THEN** the reply sender remains the Actor bound to the gateway

#### Scenario: Agent Requests the Details of One Batched Message

- **WHEN** the agent selects one live inbox handle
- **THEN** it receives a bounded page of that event’s content, recorded sender, timestamp, mode, and authorized parent reference
- **AND** other entries retain distinct handles and unread state

#### Scenario: A Gateway Handle Expires or Crosses Its Scope

- **WHEN** a detail, reply, or ACK call uses an expired handle, a handle from before restart or reconnect, or a handle for a different owner, instance, or Actor binding
- **THEN** the gateway returns a typed HTTP 409 conflict before reading or mutating chat through that handle
- **AND THEN** it guides the caller to authorized history lookup

#### Scenario: Caller Selects a History Event After Its Handle Expires

- **WHEN** an authorized caller explicitly selects one exact Actor-visible history event
- **THEN** the gateway issues a fresh handle for that event under the current scope
- **AND THEN** repeating a reply with the same operation ID, native parent, and normalized text reconciles the original provider result even if it uses the fresh handle

#### Scenario: Old Reference Targets Recreated Actor

- **WHEN** an operation uses a reference issued before the Actor registration was replaced
- **THEN** it fails instead of interpreting the same native ID in the replacement scope

### Requirement: History Is Bounded and Non-Consuming

History SHALL expose Actor-visible messages with finite count and byte limits, scoped continuation, and explicit completeness. Reading chat history SHALL NOT advance the Mail cursor, acknowledge a delivery, or dispatch history into the body. Invalid or stale anchors SHALL fail explicitly.

#### Scenario: Agent Reads More Than One Page

- **WHEN** visible history exceeds the selected page size
- **THEN** the integration returns a bounded page with continuation and `has_more`
- **AND THEN** subsequent pages preserve the same owner, binding, and query scope

#### Scenario: History Contains Deferred Mail

- **WHEN** history includes a visible message in Mail mode
- **THEN** returning that history leaves its deferred-inbox cursor unchanged

#### Scenario: Content Exceeds the History Byte Budget

- **WHEN** visible history content exceeds the response budget
- **THEN** the response identifies its incomplete content or returns an explicit limit error
- **AND THEN** it does not silently label truncated content as complete

### Requirement: Membership Inspection Has Normal Actor Visibility

Membership inspection SHALL report only the selected Group's Actor-visible public membership and receive status. It SHALL NOT expose private runtime homes, execution credentials, or service administration operations. Unverified Houmao identities SHALL remain CCCC participants without synthesized agent IDs. `members --group` SHALL assert equality with the selected binding's Group before membership is read.

#### Scenario: Member Has No Houmao Identity Mapping

- **WHEN** a CCCC member is visible without a verified Houmao association
- **THEN** membership reports its CCCC Actor identity without hashing a name or address into an agent ID

#### Scenario: Agent Requests Private Member Configuration

- **WHEN** a caller requests another member's credentials or runtime environment
- **THEN** the integration reports an unsupported or forbidden operation without disclosing them

#### Scenario: The Expected Group Matches the Selected Binding

- **WHEN** an authorized gateway or direct caller runs `members` with a `--group` value equal to the selected Group
- **THEN** the result has the same visibility and shape as a `members` request with no assertion

#### Scenario: The Expected Group Differs From the Selected Binding

- **WHEN** an authorized caller asserts another Group through `members --group`
- **THEN** the CLI reports `group_conflict` and explains how to select the intended gateway instance or direct Actor profile
- **AND THEN** the integration returns no membership and issues no provider membership request

### Requirement: Capability Inspection Reflects Qualified Support

Capabilities SHALL report effective provider and plugin support, recipient scope, modes, page/content limits, and receipt semantics. An unavailable or unqualified operation SHALL remain unavailable rather than be emulated through another channel or privileged endpoint.

#### Scenario: Initial Chat Plugin Is Queried for Mail

- **WHEN** change 01 is installed without the deferred Mail implementation
- **THEN** capabilities report Mail operations unavailable even if native CCCC documentation describes them

#### Scenario: Provider Does Not Support a Recipient Scope

- **WHEN** a caller selects unsupported cross-Group or external-email delivery
- **THEN** the integration reports that limitation without translating the address or choosing another transport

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

Issues #77 and #100 SHALL require a successful two-real-agent managed chat receive and reply against compatible actual CCCC. A received body SHALL be evidenced by an explicit agent tool result. A notification alone SHALL be evidence only of a wake-up. Qualification SHALL also retain deterministic, installed-package, and real-provider checks.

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

`houmao-cccc` SHALL support verified managed self and explicit authorized gateway selection. Explicit selection SHALL use `--gateway-url` for the base URL and `--instance` for the plugin namespace. Direct mode SHALL require a selected private profile. Invalid gateway URLs and unavailable managed-self authority SHALL return distinct actionable JSON errors before HTTP access. Gateway authorization failures and uncertain mutations SHALL stay bound to the original request.

#### Scenario: Agent Supplies the Advertised Plugin URL

- **WHEN** an agent passes `http://127.0.0.1:PORT/v1/plugins/INSTANCE` as `--gateway-url`
- **THEN** the CLI returns a nonzero exit with `invalid_gateway_url` and guidance to use the gateway base URL with `--instance` to select the plugin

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
- **AND THEN** the CLI makes no replacement provider call using a direct profile

### Requirement: The Installed CCCC CLI Explains Common Commands

`houmao-cccc --version` SHALL report the installed distribution version and exit successfully. Top-level and command-specific help SHALL explain managed inbox, detail, acknowledgment, send, reply, progress reporting and sender status lookup. It SHALL distinguish direct-profile usage. Help and version SHALL run offline without identity or service resolution.

#### Scenario: Operator Checks an Installed Build

- **WHEN** an operator runs `houmao-cccc --version` from the installed distribution without a subcommand or connection configuration
- **THEN** the CLI reports the installed `houmao-cccc` distribution version and exits zero

#### Scenario: Agent Looks Up Common Gateway Commands

- **WHEN** an agent runs `houmao-cccc --help` or `houmao-cccc chat inbox --help`
- **THEN** help gives working managed-self examples for ACK and reply using the same handle, explains the fresh reply operation ID, and distinguishes the addressed inbox from group history
- **AND** the agent can discover how to look up a recipient’s progress or record its own handling without sending a chat reply
- **AND** top-level help covers binding, members, deliveries, optional explicit send token, and separately scoped direct-profile commands

#### Scenario: Agent Checks Which Receipt Target to Supply

- **WHEN** an agent runs `houmao-cccc chat deliveries --help`
- **THEN** help identifies `--handle` and `--event-ref` as gateway targets and `--event-id` as the direct target, and shows the managed sender’s optional `--recipient` filter

### Requirement: CCCC CLI Reports Safe Usage Errors

The CLI SHALL report unsupported options and inapplicable targets with actionable typed usage errors and command-specific help. Diagnostics SHALL identify only safe option names and omit their values, credentials, private paths, content, and raw exceptions.

#### Scenario: A Gateway Receipt Lookup Uses a Native Event ID

- **WHEN** a gateway-mode caller supplies `chat deliveries --event-id`
- **THEN** the CLI reports `gateway_delivery_requires_event_ref_or_handle` and points to `--handle` or `--event-ref` before contacting the gateway

#### Scenario: A Direct Receipt Lookup Uses a Gateway Target

- **WHEN** a direct-profile caller supplies `chat deliveries --handle` or `chat deliveries --event-ref`
- **THEN** the CLI reports `direct_delivery_requires_event_id` and points to `--event-id` before opening the profile or contacting CCCC

#### Scenario: A Command Receives an Unsupported Flag

- **WHEN** a caller supplies an unsupported option with a sensitive value in either separate or `--option=value` form
- **THEN** the CLI returns `unsupported_option`, names the safe option identifier, and directs the caller to help
- **AND THEN** the value is absent from the output

#### Scenario: Agent Applies a Send or Membership Flag to History

- **WHEN** the agent runs `chat history` with `--connection-token` or `--group`
- **THEN** the CLI returns a nonzero typed usage result pointing to `chat history --help` and `chat inbox` for addressed unread chat without echoing the value

### Requirement: Incoming Chat Identifies CLI Reply Inputs

Each automatic managed chat prompt SHALL contain only the unread count and one host-authored concise guide to listing messages, reading and marking a chosen handle as read, and replying with a caller-owned operation ID. The complete rendered notice SHALL fit 1,024 UTF-8 bytes and remain independent of body lengths and number of senders.

#### Scenario: The Header Identifies the Recipient and Its Gateway APIs

- **WHEN** the default verified instance reports 12 unread messages
- **THEN** the notice says `You have 12 unread CCCC messages.` and shows `houmao-cccc chat inbox`, `houmao-cccc chat details --handle HANDLE`, `houmao-cccc chat ack --handle HANDLE`, and `houmao-cccc chat reply --handle HANDLE --operation-id REPLY_ID --text "your reply"`
- **AND** guidance identifies HANDLE as a value from the inbox and advises using a fresh reply ID for a new reply and the same ID for a retry

#### Scenario: Agent Replies Through a Nondefault Instance

- **WHEN** the notice belongs to an instance named `team`
- **THEN** its list command is `houmao-cccc --instance team chat inbox`
- **AND** the selected handle routes subsequent details, ACK, and reply through that verified instance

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

Gateway delivery lookup SHALL accept one current handle or scoped event reference. Direct lookup SHALL accept one native event ID within the selected Actor’s visibility. Results SHALL identify what each attempt confirms and preserve original historical meanings. Lookup SHALL return newest matching attempts first with the requested limit and `has_more`.

#### Scenario: Sender Inspects a Refused Attempt and Its Accepted Retry

- **WHEN** the sender inspects an unsuccessful notice and a later confirmed wake-up covering the same event
- **THEN** the newest attempt appears first with distinct notice evidence, and a limit of one reports older results through `has_more`
- **AND** neither outcome establishes body receipt

#### Scenario: Agent Reads Receipts by Message Handle

- **WHEN** an authorized caller selects an inbox handle or its outgoing `event.handle`
- **THEN** `GET /v1/plugins/{instance}/chat/deliveries?handle=HANDLE` and the CLI expose the same bounded Actor-visible results as the corresponding event reference
- **AND** the lookup claims, acknowledges, and retries zero deliveries

#### Scenario: The Handle Belongs to a Nondefault Instance

- **WHEN** a CLI caller uses a valid handle without `--instance`
- **THEN** the CLI uses the handle's instance on the verified gateway
- **AND THEN** an explicit conflicting `--instance` fails before making the request

#### Scenario: Gateway Receives an Invalid Target Combination

- **WHEN** the gateway receives no receipt selector, both selector forms, a repeated selector, or a native event ID as the selector
- **THEN** it rejects the lookup with a typed usage error before requesting any provider receipts

#### Scenario: A Receipt Target Is Stale or Outside Its Scope

- **WHEN** a caller authorized for the selected receipt route submits a handle from an earlier gateway run or receiver generation, an expired handle, or a handle scoped to a different owner, instance, Actor binding, or Group
- **THEN** the gateway reports `message_handle_stale` with HTTP 409 before issuing a provider receipt lookup
- **AND THEN** the CLI guides the caller to select the event from authorized chat history

#### Scenario: A Receipt Reference Is Invalid or Outside Its Scope

- **WHEN** a caller submits a mistyped or out-of-scope gateway event reference
- **THEN** the gateway reports `reference_scope_error` with HTTP 422
- **AND THEN** the CLI guides the caller to select the event from authorized chat history

### Requirement: Direct CLI Pull Returns One Ordered Chat Result

Direct `houmao-cccc` SHALL support on-demand pull through an explicit Actor profile. The bounded ordered CLI result SHALL expose sender, original timestamp, mode, body, and a Houmao handle for each item. Direct `chat reply --handle` and `chat ack --handle` SHALL accept the same item handle across CLI invocations. Each handle eligible for individual ACK SHALL correspond to a native single-item claim.

#### Scenario: An Agent Pulls Chat Without a Running Gateway

- **WHEN** an agent selects a valid direct profile and requests chat for which it can acquire the Actor's pull lease
- **THEN** the CLI returns one bounded result in CCCC selection order, identifying any partial selection if a later native claim fails
- **AND** each item belongs to its own provider selection boundary and a later arrival can be eligible for a later claim
- **AND THEN** the agent receives it as a CLI tool result without a gateway prompt

#### Scenario: An Agent Acknowledges or Replies to a Direct Pull

- **WHEN** the same Actor uses a subsequent direct invocation to select a live handle for one event in the pull
- **THEN** CCCC records a direct read for that recipient’s copy or a reply with that event as parent, respectively
- **AND THEN** acknowledgment remains distinct from a confirmed gateway handoff

#### Scenario: A Gateway Still Holds the Actor Lease

- **WHEN** a direct invocation attempts a pull while that Actor has a current gateway receiver lease
- **THEN** the CLI reports the provider's lease conflict without taking over intake

### Requirement: Managed Agents Can List Addressed Unread Chat

The selected gateway SHALL expose `GET /v1/plugins/{instance}/chat/inbox` and `houmao-cccc chat inbox` during idle and active turns. The response SHALL give the recipient’s unread count and a bounded page of headers in CCCC delivery order. Each header SHALL identify the sender, timestamp, mode, body size, and a scoped handle. Listing SHALL leave every message unread.

#### Scenario: The Agent Lists Its Own Inbox

- **WHEN** a verified managed agent runs `houmao-cccc chat inbox`
- **THEN** the selected instance returns headers for its addressed `send` and `request_reply` events, excluding bodies, previews, deferred Mail, and group history visible only as an observer

#### Scenario: The Agent Pages Through a Changing Inbox

- **WHEN** a caller continues an inbox page after new arrivals or acknowledgments
- **THEN** the cursor keeps the original upper sequence boundary, skips entries already acknowledged, and preserves the order of surviving entries without repeats
- **AND** a new listing includes subsequent arrivals and reports its current count

#### Scenario: The Provider Is Unavailable

- **WHEN** the gateway cannot verify the recipient’s unread count
- **THEN** the inbox reports unavailability or marks a cached observation stale, and a fresh count notice waits for an authoritative snapshot

### Requirement: Selected Message Bodies Fit the Caller’s Read Budget

The detail API and `houmao-cccc chat details --handle HANDLE` SHALL return only the selected message’s bounded content and authorized metadata. Both inbox pages and detail pages SHALL accept a byte budget up to the negotiated ceiling. A body that exceeds the budget SHALL have a scoped continuation. Reading any page or replying SHALL leave the recipient’s unread state intact.

#### Scenario: Small Pages Reconstruct One Long Message

- **WHEN** a message contains multibyte characters and escaped text and exceeds the requested response budget
- **THEN** each complete serialized response, including the handle, metadata and continuation, fits the budget
- **AND** following the continuations reconstructs the exact text, with explicit completion and no split Unicode character

#### Scenario: A Large Old Message Precedes an Urgent Question

- **WHEN** an agent selects the newer message by its inbox handle
- **THEN** the gateway returns that question within the caller’s budget and leaves the older item available

#### Scenario: The Budget Cannot Fit the Envelope

- **WHEN** the requested byte limit cannot hold the response envelope and forward progress
- **THEN** the API returns a typed limit error without consuming the item or silently truncating it

#### Scenario: A Detail Response Is Lost

- **WHEN** an agent repeats the same authorized detail request or continuation
- **THEN** it can recover the same part of the immutable event and the inbox count is unchanged

### Requirement: Recipient Acknowledgment Clears Only the Selected Chat

The gateway SHALL accept exactly one `handle` in `POST /v1/plugins/{instance}/chat/ack`. The CLI SHALL accept `chat ack --handle HANDLE`. ACK SHALL silently mark only the caller’s addressed copy as read. A valid header handle suffices. Status SHALL distinguish a provider-served page, an inbox ACK, an observed presentation to the model, and processing. Reading a page, reporting processing, and replying SHALL each preserve unread state.

#### Scenario: A Peer Acknowledges the Second of Three Messages

- **WHEN** the peer acknowledges the second message using its inbox handle before fetching its body
- **THEN** only the second entry leaves that peer’s unread inbox and the other recipients retain their own state
- **AND** if the harness retrieves the final page to obtain a private receipt, provider retrieval can become true while agent presentation and processing remain unobserved

#### Scenario: The Ack Response Is Lost

- **WHEN** the peer repeats its acknowledgment after a lost result using a live handle, or uses a freshly resolved handle after gateway reattachment to the same registration
- **THEN** CCCC returns the original acknowledged state and the count decreases only once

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

The managed `chat deliveries --handle HANDLE` command and its gateway route SHALL expose a bounded `progress` summary over the original addressed registrations. It SHALL include milestone counts, coverage, and a recipient page or selected peer. Existing newest-first attempt results and `has_more` SHALL retain their meanings on unfiltered requests.

#### Scenario: The Sender Looks Up One Peer After a Broadcast

- **WHEN** the sender uses the outgoing handle with `--recipient B` or `GET /v1/plugins/{instance}/chat/deliveries?handle=HANDLE&recipient=B`
- **THEN** CLI and HTTP return that recipient’s native `delivery_state` and `replied`, the available inbox facts, and independently sourced `queued`, `presented`, and `processed` observations
- **AND** an observed milestone can overlap a native state, and an unavailable source is identified separately from an empty native delivery state or a definite failure
- **AND** a recipient-specific lookup exposes only that registration’s rows and attempts

#### Scenario: Progress Spans Several Pages

- **WHEN** the recipient set exceeds one page or the vendor index has an observation gap
- **THEN** the sender can pass `progress.next_cursor` as `--cursor` or HTTP `cursor` to continue the recipient page for the original event and registrations, and sees which counts or observations are incomplete
- **AND** an omitted recipient, historic registration, truncated attempt list, or unobserved milestone cannot appear as proof of failure or successful processing

### Requirement: A Recipient Can Report Handling Without a Chat Reply

A verified, addressed managed recipient SHALL be able to report handling via `houmao-cccc chat mark-processed --handle HANDLE` or `POST /v1/plugins/{instance}/chat/processed`. The gateway SHALL derive the Actor from the caller and binding and record `processed` with `evidence_kind=agent_reported`. When a harness observes a successful action correlated to that event and recipient, its observation SHALL use `harness_observed`.

#### Scenario: An Agent Finishes Work and Has No News to Send

- **WHEN** B reports handling its copy twice, including after a lost response
- **THEN** the sender can look up one logical agent-reported processing observation for B, and the inbox, reply obligation, chat history and prompts receive zero new messages or transitions from that report

#### Scenario: A Recipient Asks a Clarifying Question

- **WHEN** B uses `chat reply --handle HANDLE` to ask the author a question before acting on the requested work
- **THEN** CCCC records one linked reply and Houmao can cite the resulting child event ID
- **AND** CCCC’s applicable reply obligation follows its normal rules, while processing remains unknown until its own evidence exists

### Requirement: Routine Acknowledgments Do Not Trigger Conversation

Inbox ACKs, status lookups, and vendor progress SHALL create zero chat messages, reply obligations, positive unread-count arrivals, or agent prompts. Participants SHALL remain free to initiate substantive messages or replies at any time.

#### Scenario: One Sender Broadcasts to 99 Peers

- **WHEN** all 99 recipients of one ordinary Send acknowledge their own copies and publish progress, including retries
- **THEN** the Group has one original chat message, the 99 addressed copies can be reconciled independently, and the status traffic generates zero further agent notifications
- **AND** when one recipient chooses to send new information by normal reply, CCCC appends exactly one child addressed to the original author by default, and acknowledgment of the child generates zero chat messages

### Requirement: Agent Chat Surfaces Use the Same Handle Vocabulary

Normal chat outputs, notices, help, and packaged skills SHALL show the applicable handle commands. Managed details SHALL return the same selected handle, explicit completion, the native event ID, and authorized reply ancestry. ACK and reply SHALL require no receipt, signature, raw event ID, or signer-selected fields in their agent inputs. A new reply SHALL still use a new caller-chosen operation ID.

#### Scenario: An Agent Opens, Replies to, and Acknowledges One Message

- **WHEN** an agent selects the handle from its inbox, reads the body, and runs `chat reply --handle HANDLE --operation-id ID --text TEXT` followed by `chat ack --handle HANDLE`
- **THEN** the reply cites the original native event, ACK marks only that addressed copy, and the ordinary results expose no proof to transcribe
- **AND** the selected instance, operation-ID retry rule, and ACK syntax agree across the CLI, detail guidance, and installed skills

#### Scenario: A Caller Uses the Retired Receipt Syntax

- **WHEN** an agent supplies `--receipt` or a raw native ID in place of the handle on ordinary chat ACK
- **THEN** the CLI identifies the supported handle workflow before dispatch, omits the rejected value, and the gateway rejects equivalent malformed JSON without changing the inbox

### Requirement: Chat Failures Describe the Next Safe Action

Gateway and CLI errors SHALL expose the same stable error code, dispatch outcome for mutations, and machine-readable recovery action. The action SHALL distinguish an unchanged retry, refresh of the same target, reconciliation of an unknown outcome, and stopping on invalid or unauthorized input. Guidance SHALL expose only safe identifiers and supported commands.

#### Scenario: An Agent Reuses an Expired or Unrecognized Handle

- **WHEN** its handle fails resolution before a mutation
- **THEN** the error reports `not_sent`, sets `retryable` false for the unchanged command, and directs the agent to resolve the intended message again from authorized inbox, pull, or history as applicable
- **AND** selecting the wrong owner or instance fails without revealing foreign event details

#### Scenario: A Response Is Lost

- **WHEN** a reply or ACK might have committed before the connection failed
- **THEN** the result reports an unknown outcome and directs reconciliation of the original event and recipient, reusing the reply operation ID where applicable
- **AND** a temporarily unavailable service that provably received no request can advertise a retry of unchanged valid input

#### Scenario: The Same Operation Fails Through Different Clients

- **WHEN** an authorized caller submits the same stale handle via the plugin HTTP API, `houmao-cccc`, or the manager’s supported signed JSON request path in JSON mode
- **THEN** all three expose the same safe error code, recovery action, and dispatch outcome, and the CLIs exit nonzero

### Requirement: Message Trace Inspection Is Explicit

An authorized operator or agent SHALL be able to run `houmao-cccc chat trace --handle HANDLE` through the managed gateway to inspect signed provenance for the selected event. Trace inspection SHALL require a separately authorized action. Ordinary inboxes, message details, history, delivery status, prompts, and error output SHALL omit signature bytes and authorization material.

#### Scenario: An Investigator Verifies a Reply

- **WHEN** an authorized investigator selects the reply’s handle for trace inspection
- **THEN** the result identifies the event, original parent, operation, signer fingerprint, and verification result and permits explicit inspection of the stored message signature
- **AND** a caller with ordinary chat access alone cannot retrieve the restricted evidence
