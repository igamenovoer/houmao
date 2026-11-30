# Spec Delta

## MODIFIED Requirements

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

## ADDED Requirements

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
