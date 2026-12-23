# Spec Delta

## ADDED Requirements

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
- **THEN** each complete serialized response, including metadata, continuation and any receipt, fits the budget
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

The gateway SHALL expose `POST /v1/plugins/{instance}/chat/ack` and `houmao-cccc chat ack --receipt RECEIPT`. The final detail page for an addressed item SHALL provide a receipt for that exact event and recipient. Only explicit acknowledgment or the equivalent confirmed direct read SHALL mark the retained item read. Reply creation SHALL preserve its own operation identity and native parent.

#### Scenario: A Peer Acknowledges the Second of Three Messages

- **WHEN** the peer finishes reading the second message and acknowledges its receipt
- **THEN** only the second entry leaves that peer’s unread inbox and the other recipients retain their own state

#### Scenario: The Ack Response Is Lost

- **WHEN** the peer repeats its acknowledgment after a lost result or gateway reattachment to the same binding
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

## MODIFIED Requirements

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

A send or reply SHALL preserve its native event ID and report each recipient’s inbox availability independently of notice handoff, body retrieval, acknowledgment, and task completion. Sender-visible receipts SHALL distinguish definite, pending, failed, and uncertain observations without revealing another recipient’s backlog.

#### Scenario: Message Is Stored but Recipient Is Busy

- **WHEN** a message commits for a busy recipient
- **THEN** it is available in that recipient’s inbox before a prompt can be admitted
- **AND** a later confirmed notice updates only notification evidence and leaves the item unread

#### Scenario: Broadcast Has Different Recipient Outcomes

- **WHEN** one addressed peer acknowledges while another remains offline
- **THEN** the sender sees independent results for the two concrete recipients

#### Scenario: A Direct Result Is Acknowledged

- **WHEN** a direct client acknowledges a retrieved batch
- **THEN** CCCC records a direct read for exactly those recipient deliveries, independently of notice handoff and task completion

### Requirement: Event References Preserve Native Reply Ancestry

Inbox listing and authorized history SHALL issue short gateway handles scoped to the owner, instance, binding, current gateway and receiver generation, and lifetime. Details and replies SHALL resolve the exact referenced event under that scope. Explicit results SHALL preserve native event IDs and authorized ancestry. Direct pull SHALL continue to issue CCCC references usable across CLI invocations by the same registration.

#### Scenario: Agent Replies to an Incoming Event

- **WHEN** an agent submits text, an operation ID, and the valid handle for one message to `POST /v1/plugins/{instance}/chat/reply`
- **THEN** CCCC records that message's original native event as the structured reply parent
- **AND THEN** the reply sender remains the Actor bound to the gateway

#### Scenario: Agent Requests the Details of One Batched Message

- **WHEN** the agent selects one live inbox handle
- **THEN** it receives a bounded page of that event’s content, recorded sender, timestamp, mode, and authorized parent reference
- **AND** other entries retain distinct handles and unread state

#### Scenario: A Gateway Handle Expires or Crosses Its Scope

- **WHEN** a detail or reply call uses an expired handle, a handle from before restart or reconnect, or a handle for a different owner, instance, or Actor binding
- **THEN** the gateway returns a typed HTTP 409 conflict before reading or mutating chat through that handle
- **AND THEN** it guides the caller to authorized history lookup

#### Scenario: Caller Selects a History Event After Its Handle Expires

- **WHEN** an authorized caller explicitly selects one exact Actor-visible history event
- **THEN** the gateway issues a fresh handle for that event under the current scope
- **AND THEN** repeating a reply with the same operation ID, native parent, and normalized text reconciles the original provider result even if it uses the fresh handle

#### Scenario: Old Reference Targets Recreated Actor

- **WHEN** an operation uses a reference issued before the Actor registration was replaced
- **THEN** it fails instead of interpreting the same native ID in the replacement scope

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

### Requirement: The Installed CCCC CLI Explains Common Commands

`houmao-cccc --version` SHALL report the installed distribution version and exit successfully. Top-level and command-specific help SHALL explain managed inbox, detail, acknowledgment, send and reply operations and distinguish direct-profile usage. Help and version SHALL run offline without identity or service resolution.

#### Scenario: Operator Checks an Installed Build

- **WHEN** an operator runs `houmao-cccc --version` from the installed distribution without a subcommand or connection configuration
- **THEN** the CLI reports the installed `houmao-cccc` distribution version and exits zero

#### Scenario: Agent Looks Up Common Gateway Commands

- **WHEN** an agent runs `houmao-cccc --help` or `houmao-cccc chat inbox --help`
- **THEN** help gives working managed-self examples, shows handle selection and the fresh reply operation ID, and identifies inbox versus group history
- **AND** top-level help covers binding, members, deliveries, optional explicit send token, and separately scoped direct-profile commands

#### Scenario: Agent Checks Which Receipt Target to Supply

- **WHEN** an agent runs `houmao-cccc chat deliveries --help`
- **THEN** help identifies `--handle` and `--event-ref` as gateway targets and `--event-id` as the direct target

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

Each automatic managed chat prompt SHALL contain only the unread count and one host-authored concise guide to listing messages, reading a chosen handle, and replying with a caller-owned operation ID. The complete rendered notice SHALL fit 1,024 UTF-8 bytes and remain independent of body lengths and number of senders.

#### Scenario: The Header Identifies the Recipient and Its Gateway APIs

- **WHEN** the default verified instance reports 12 unread messages
- **THEN** the notice says `You have 12 unread CCCC messages.` and shows `houmao-cccc chat inbox`, `houmao-cccc chat details --handle HANDLE`, and `houmao-cccc chat reply --handle HANDLE --operation-id REPLY_ID --text "your reply"`
- **AND** guidance identifies HANDLE as a value from the inbox and advises using a fresh reply ID for a new reply and the same ID for a retry

#### Scenario: Agent Replies Through a Nondefault Instance

- **WHEN** the notice belongs to an instance named `team`
- **THEN** its list command is `houmao-cccc --instance team chat inbox`
- **AND** the selected handle routes subsequent details and reply through that verified instance

#### Scenario: A Batch Contains Messages With Different Senders and Times

- **WHEN** one or thousands of addressed messages are pending
- **THEN** the only variable values in the prompt are the unread count and the validated instance selector when needed

#### Scenario: The Gateway Delivers a Single Message

- **WHEN** the current pending count is one
- **THEN** the host uses singular wording and includes the same list, read, and reply guide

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

## REMOVED Requirements

### Requirement: Agents Can Peek at Staged CCCC Chat

**Reason**: The old preview injected complete staged bodies into a tool result.

**Migration**: Use `chat inbox` to list headers and `chat details` to fetch a selected body.

### Requirement: The Gateway Selects Each Chat Pop Batch

**Reason**: A whole FIFO batch can exceed a safe agent read budget.

**Migration**: Select any listed handle and page through its body.

### Requirement: Pop and Automatic Delivery Share a Claim

**Reason**: A count notice has no claim on message bodies.

**Migration**: Read and acknowledge individual inbox entries.

### Requirement: Gateway Tool Reads Have Exact Reconciliation

**Reason**: Exact pop claims cease to be the managed read unit.

**Migration**: Retry a bounded detail page and reconcile an explicit exact-message acknowledgment.

### Requirement: Queue Access Uses the Selected Plugin Authority

**Reason**: The managed queue routes are replaced by scoped inbox operations.

**Migration**: Authorize inbox and detail inspection separately from recipient acknowledgment.

### Requirement: Scheduled Pull Defines One Batch per Snapshot

**Reason**: Scheduled gateway polling observes per-recipient counts and watermarks.

**Migration**: Apply the existing polling interval to inbox notification timing.

### Requirement: Push ASAP Delivers Individual Messages in Order

**Reason**: Prompt-per-message delivery would replay the backlog.

**Migration**: Use ASAP notice timing and read entries in the inbox.

### Requirement: Push Batching Uses Quiet and Maximum Wait Deadlines

**Reason**: Gateway batching now coalesces count notices.

**Migration**: Apply quiet and maximum wait settings to notice eligibility and retrieve messages individually.
