# Spec Delta

## MODIFIED Requirements

### Requirement: Gateway diagnostic logs capture HTTP and mailbox failure evidence without raw sensitive content

When gateway diagnostic logging is enabled, the gateway SHALL record compact diagnostic entries for gateway HTTP requests and outcomes, including validation failures that occur before an endpoint handler is invoked.

Diagnostic entries for HTTP requests SHALL include at minimum method, path, status code, duration, request identifier, and diagnostic event code when those values are available.

#### Scenario: Acceptance criteria

- **GIVEN** a case covered by this requirement
- **THEN** the applicable criteria below hold

Diagnostic entries for gateway mailbox facade operations SHALL include safe operational metadata such as operation name, transport, sender address, recipient addresses, generated message identifier when available, recipient count when available, result status, and repair guidance when applicable.

Diagnostic entries SHALL NOT include mailbox message body content, raw prompt text, attachment contents, authorization headers, cookie headers, bearer tokens, credential material, or environment secrets by default.

#### Scenario: Malformed mailbox send request is captured

- **WHEN** diagnostic logging is enabled
- **AND WHEN** a caller submits a malformed `POST /v1/email/offline/send` request that fails request-body validation before route handling
- **THEN** the gateway records a diagnostic entry for the failed HTTP request
- **AND THEN** the entry includes the route, status code, and normalized validation error locations
- **AND THEN** the entry does not include a mailbox body or raw request body dump

#### Scenario: Mailbox delivery failure records repair context safely

- **WHEN** diagnostic logging is enabled
- **AND WHEN** a gateway mailbox send reaches mailbox delivery but fails because mailbox-local state is unreadable or missing
- **THEN** the gateway records a diagnostic entry for the mailbox failure
- **AND THEN** the entry includes the operation, transport, safe participant metadata, error category, and repair hint when available
- **AND THEN** the entry does not include the message body or attachment contents

### Requirement: The gateway exposes a structured HTTP API on the resolved listener address

The gateway SHALL expose an HTTP API for health, endpoint discovery, enabled public input, status, gateway-managed request submission, reminders, notifier control, and shared mailbox operations on the resolved listener address. Admission SHALL check current owner policy for the verified caller, target domain, canonical resource, and action.

#### Scenario: Gateway HTTP routes apply resource and authority rules

- **GIVEN** the gateway serves its HTTP API on the resolved listener address
- **THEN** each operation uses the canonical resource and action for its effect, including when another surface reaches that effect

The gateway-admin role SHALL authorize every supported client-facing action for the selected target domain. A valid empty administrator roster SHALL give every caller the same permissions as an enrolled administrator. Local policy administration, OS ownership, and internal service identities SHALL retain their own authority. Operation-specific proof, target, transport, and runtime checks SHALL still apply.

The base API SHALL expose uncredentialed `GET /health` and `GET /v1/endpoint`. `GET /v1/status` and `POST /v1/work-requests` SHALL require their respective status-read and work-request permissions. The public input setting SHALL enable `POST /v1/public/notices` and `POST /v1/public/prompt` under the public handoff contract.

The gateway SHALL expose the current SSHSIG challenge and live administrator enrollment operations defined by authenticated gateway access. First registration on a running gateway SHALL require the enrollment proof and a valid empty roster.

The reminder HTTP API SHALL additionally expose `POST /v1/reminders`, `GET /v1/reminders`, `GET /v1/reminders/{reminder_id}`, `PUT /v1/reminders/{reminder_id}`, and `DELETE /v1/reminders/{reminder_id}`.

The HTTP API SHALL expose the dual-binding summary `GET /v1/email/status` and `GET /v1/email/{channel}/messages` for listing and `POST /v1/email/{channel}/{operation}` for `peek`, `read`, `send`, `post`, `reply`, `mark`, `move`, and `archive`. Each operation SHALL require its own permission, including operator-origin `post`. The channel SHALL be explicitly `offline` or `online`, and lifecycle requests SHALL identify the expected binding ID.

When the gateway mail notifier capability is implemented, that HTTP API SHALL additionally expose `PUT /v1/mail-notifier/{channel}`, `GET /v1/mail-notifier/{channel}`, and `DELETE /v1/mail-notifier/{channel}`.

`GET /health` SHALL return only process health and gateway protocol-version information in a structured response suitable for runtime launch-readiness checks.

`GET /health` SHALL reflect gateway-local process and control-plane health, and SHALL NOT fail solely because the managed agent is unavailable, recovering, or awaiting rebind.

`GET /v1/status` SHALL return the same versioned status model that the gateway persists to `state.json`.

`POST /v1/work-requests` SHALL accept attributed work. `POST /v1/control/prompt` and `POST /v1/control/interrupt` with queued dispatch SHALL return the accepted queue record.

The reminder routes SHALL be served by the gateway sidecar itself and SHALL use structured request and response payloads rather than requiring callers to mutate gateway memory or private runtime objects directly.

The reminder request models SHALL support either semantic `prompt` delivery or raw `send_keys` delivery, but SHALL require exactly one of those delivery forms for each reminder definition.

Reminder-route validation failures SHALL return HTTP `422`. Unknown reminder identifiers on `GET /v1/reminders/{reminder_id}`, `PUT /v1/reminders/{reminder_id}`, or `DELETE /v1/reminders/{reminder_id}` SHALL return HTTP `404`.

The notifier control endpoints SHALL be served by the gateway sidecar itself and SHALL use structured request and response payloads rather than requiring callers to read or write gateway SQLite state directly.

The shared mailbox routes SHALL cover mailbox status, ordinary lifecycle operations, and owner-authorized policy application on the selected channel. Policy application SHALL use mailbox-owner proof as well as gateway admission.

Ordinary `send`, `reply`, read, mark, move, and archive operations SHALL use the shared mailbox abstraction across both the filesystem and `stalwart` transports, subject to the selected binding's supported operations. The mail backend SHALL control placement for protected bindings. Operator-origin `post` SHALL support only filesystem mailbox bindings in v1 and SHALL fail explicitly for other transports.

Those shared mailbox routes SHALL use structured request and response payloads and SHALL NOT require callers to read or write transport-local SQLite state, filesystem `rules/`, or Stalwart-native objects directly.

That HTTP API SHALL be served by the gateway sidecar itself and SHALL use structured request and response payloads rather than requiring callers to read or write SQLite state directly.

Missing required proof or any invalid supplied proof SHALL return HTTP `401` with applicable challenge information before request processing. Request-validation failures on admitted typed work or control operations SHALL return HTTP `422`. A validly resolved caller lacking the operation permission SHALL receive HTTP `403`. Request-state conflicts such as reconciliation-required admission blocking SHALL return HTTP `409`. Managed-agent unavailable or recovery-blocked admission failures SHALL return HTTP `503`.

Notifier validation failures SHALL return HTTP `422`. Attempts to enable notifier behavior for sessions that cannot support it SHALL fail explicitly rather than pretending that notifier polling is active.

Shared mailbox route validation failures SHALL return HTTP `422`. Summary status SHALL remain a normal empty-binding response when neither slot is configured. Lifecycle calls selecting an absent binding SHALL fail explicitly. Unqualified lifecycle routes SHALL NOT infer a channel. Protected mailbox routes SHALL apply caller authority and binding checks on loopback and broader listeners.

For an admitted `GET /v1/email/{channel}/messages` request that fails body validation, the gateway SHALL return structured `detail` entries with error types and schema-defined locations. Unknown body keys SHALL use `["body"]` as the location. The response SHALL give fixed guidance to use `read_state: "unread"` to list unread mail when a body field is unsupported. Validation responses SHALL omit submitted values, arbitrary field names, raw validator messages, and raw request bodies.

Read-oriented HTTP endpoints and mailbox read routes SHALL NOT consume the terminal-mutation slot solely to report current gateway health, core status, reminder state, notifier status, or shared mailbox state.

#### Scenario: Reminder registration uses the live gateway HTTP surface

- **WHEN** a caller needs to register, inspect, update, or cancel live reminders for an attached gateway-managed session
- **THEN** the caller uses the dedicated `/v1/reminders` route family on that live gateway listener
- **AND THEN** the caller does not need to mutate private runtime state or transport queue artifacts directly

#### Scenario: Send-keys reminder request is validated through the reminder route family

- **WHEN** a caller submits a reminder definition with `send_keys` through `/v1/reminders`
- **THEN** the reminder request is validated on that reminder route family
- **AND THEN** the caller does not need to use a separate reminder-specific control-input route

#### Scenario: Unknown reminder identifier fails explicitly

- **WHEN** a caller requests `GET /v1/reminders/{reminder_id}`, `PUT /v1/reminders/{reminder_id}`, or `DELETE /v1/reminders/{reminder_id}` for a non-existent reminder
- **THEN** the gateway rejects that call explicitly
- **AND THEN** it does not pretend that the requested reminder still exists

#### Scenario: A keyed caller has an explicit operation grant

- **WHEN** an enrolled non-admin signer proves its caller identity and owner policy grants the requested operation on the selected target
- **THEN** the operation proceeds with the caller's identity and its ordinary resource checks
- **AND THEN** a request for an action outside the caller's effective grants and roles receives HTTP 403

#### Scenario: Enrolled and open administrators can use the same operations

- **WHEN** an enrolled administrator in keyed mode or an unsigned caller under a valid empty roster requests a supported client-facing action for the selected target domain
- **THEN** both receive the same operation permissions, including owner-file attachment and installed plugin actions
- **AND THEN** each request retains its caller provenance and applies the operation's normal proof, transport, validation, and runtime guards

#### Scenario: An invalid proof accompanies an open operation

- **WHEN** a caller supplies invalid proof for an operation available to unsigned callers
- **THEN** the gateway returns HTTP 401 without processing the operation

#### Scenario: Authorized request names a superseded execution

- **WHEN** an admitted request refers to a gateway instance, agent generation, or resource binding that changes before the protected effect
- **THEN** the gateway refuses the request and leaves the replacement untouched

#### Scenario: An admitted mail-list request uses an unsupported body field

- **WHEN** an admitted caller submits a mail-list request to the offline or online channel with an unsupported body key such as `unread_only`
- **THEN** the gateway returns HTTP 422 with a detail entry for the unsupported field at `["body"]`
- **AND THEN** the response shows `read_state: "unread"` as the supported form for unread listing
- **AND THEN** the response and diagnostic log omit the submitted key and value

#### Scenario: A known mail-list field fails validation

- **WHEN** an admitted caller supplies a value of the wrong type or outside the accepted set for a declared mail-list field
- **THEN** the gateway returns HTTP 422 with the declared field path, such as `["body", "read_state"]`
- **AND THEN** it omits the supplied value and raw validator message

#### Scenario: A mail-list request fails proof before validation

- **WHEN** a mail-list request provides invalid proof or omits required proof
- **THEN** the gateway returns HTTP 401 with the applicable challenge information before returning any body validation guidance

### Requirement: The gateway serializes terminal-mutating work and applies admission policy

The gateway SHALL accept structured local requests for gateway-managed work and SHALL apply gateway-owned admission policy before execution.

The public terminal-mutating request kinds SHALL be exactly `submit_work_request`, `submit_prompt`, and `interrupt`.

Ordinary email operations SHALL use the dedicated `/v1/email/` route family.

#### Scenario: Acceptance criteria

- **GIVEN** a case covered by this requirement
- **THEN** the applicable criteria below hold

The HTTP submission contract SHALL expose typed per-kind payloads. Any persisted `payload_json` field remains an internal storage detail rather than part of the public protocol contract.

For accepted terminal-mutating requests, the gateway SHALL persist them durably, SHALL serialize execution through a single active terminal-mutation slot per managed agent, and SHALL order eligible work according to gateway policy such as priority, timing constraints, or coalescing rules.

The gateway SHALL be able to reject requests explicitly when permissions or local policy do not allow them.

The gateway SHALL determine terminal-mutating request admission using the published request-admission state rather than only gateway-process liveness.

Already accepted but not-yet-started terminal-mutating work SHALL remain durable while bounded managed-agent recovery is in progress.

If the managed agent fails while a terminal-mutating request is active, the gateway SHALL record an explicit failed or outcome-unknown result for that request and SHALL NOT silently replay it against a replacement managed-agent instance unless the backend adapter has positively established safe continuity.

When managed-agent recovery or reconciliation state makes safe execution impossible, the gateway SHALL reject new terminal-mutating admission explicitly rather than accepting work that it cannot safely apply.

#### Scenario: Prompt submission is accepted as a typed request

- **WHEN** a caller submits a `submit_prompt` request with a prompt-string payload
- **THEN** the gateway validates and durably enqueues that request
- **AND THEN** the accepted response includes a durable request identifier

#### Scenario: Interrupt submission is accepted as a typed request

- **WHEN** a caller submits an `interrupt` request for a gateway-managed session
- **THEN** the gateway records it as a gateway-managed control action
- **AND THEN** the caller does not need to bypass the gateway with direct concurrent terminal mutation

#### Scenario: Mailbox send does not create a new public terminal-mutating request kind

- **WHEN** a caller uses the gateway to perform mailbox `send`
- **THEN** that operation uses the dedicated email route for its selected channel
- **AND THEN** mailbox delivery leaves the public request-kind set unchanged

#### Scenario: Concurrent terminal-mutating requests are serialized

- **WHEN** multiple accepted terminal-mutating requests target the same managed agent concurrently
- **THEN** the gateway allows at most one of those requests to hold the active execution slot at a time
- **AND THEN** later eligible requests remain queued until the active terminal-mutation slot is released

#### Scenario: Disallowed request is rejected before execution

- **WHEN** a submitted gateway request violates configured permission or policy rules
- **THEN** the gateway rejects that request explicitly
- **AND THEN** the rejected request is not executed against the managed terminal surface

#### Scenario: Accepted queued work survives transient upstream outage

- **WHEN** terminal-mutating work has already been accepted durably and the managed agent becomes unavailable before that work begins
- **THEN** the gateway preserves that queued work durably
- **AND THEN** execution remains paused until recovery or reconciliation reopens safe admission

#### Scenario: Active prompt is not replayed blindly after upstream replacement

- **WHEN** a `submit_prompt` request is active and the managed agent fails unexpectedly before the gateway can confirm a terminal outcome
- **AND WHEN** bounded recovery later rebinds the logical session to a replacement managed-agent instance
- **THEN** the gateway records the interrupted request as failed or outcome-unknown
- **AND THEN** the gateway does not silently replay that same prompt against the replacement upstream instance

#### Scenario: New prompt admission is rejected while recovery blocks safe execution

- **WHEN** a caller submits a new `submit_prompt` request while the gateway's request-admission state is paused or closed because the managed agent is unavailable, recovering, or awaiting reconciliation
- **THEN** the gateway rejects that request with explicit unavailable or conflict semantics
- **AND THEN** the gateway does not pretend that queued execution can proceed safely

### Requirement: Gateway exposes semantic prompt submission separately from raw send-keys control

The gateway SHALL accept verbatim prompts at `POST /v1/control/prompt` and interrupts at `POST /v1/control/interrupt`. `dispatch` selects `immediate` (default) or the durable `queued` contract on supported targets. Raw control input SHALL use its separate operation. The receipt SHALL identify the strongest established outcome and the applicable queue or native turn identifiers.

#### Scenario: Acceptance criteria

- **GIVEN** a case covered by this requirement
- **THEN** the applicable criteria below hold

For native headless targets, `POST /v1/control/prompt` SHALL additionally accept an optional structured `chat_session` selector object.

That headless-only selector SHALL use:

- `chat_session.mode = auto | new | current | tool_last_or_new | exact`
- `chat_session.id` required only when `mode = exact`

For headless prompt control:

- omitting `chat_session` SHALL be equivalent to `chat_session.mode = auto`
- `new` SHALL mean "use a fresh provider chat for this prompt"
- `current` SHALL mean "use the managed agent's pinned current provider session"
- `tool_last_or_new` SHALL mean "ask the underlying tool to resume its latest stored chat and start fresh if none exists"
- `exact` SHALL mean "use this exact provider session identifier"

The gateway SHALL additionally expose a dedicated raw control-input endpoint for send-keys style delivery. That endpoint SHALL accept exact `<[key-name]>` control-input sequences using the same contract as the runtime tmux-control-input capability, including optional full-string literal escaping.

Both dispatch policies SHALL treat prompt text literally, including `<[key-name]>`, and submit once.

The dedicated raw control-input endpoint SHALL NOT enqueue a durable `submit_prompt` request, SHALL NOT claim that a managed prompt turn was submitted, and SHALL NOT trigger gateway prompt-submission tracking hooks by itself.

For parser-backed TUI targets, `POST /v1/control/prompt` SHALL accept `chat_session.mode = new` and SHALL reject `chat_session.mode = auto | current | tool_last_or_new | exact` with validation semantics rather than ignoring the field.

Malformed `chat_session` payloads, including missing `id` for `exact` or unexpected `id` for other modes, SHALL be rejected with validation semantics.

#### Scenario: Gateway direct prompt control returns immediate dispatch semantics

- **WHEN** a caller uses `POST /v1/control/prompt` and the target accepts live handoff
- **THEN** the gateway reports `sent: true` and includes the operation identity and handoff outcome when available

#### Scenario: Direct prompt control acknowledges a queued operation

- **WHEN** direct prompt admission successfully reserves queued managed work or receives a native queued receipt
- **THEN** the gateway reports `outcome: queued`, `sent: false`, and the operation ID
- **AND THEN** it includes the native prompt ID when available

#### Scenario: Gateway queued prompt submission remains on the request surface

- **WHEN** a caller submits a verbatim prompt with `dispatch=queued`
- **THEN** the gateway durably records that effect and returns its queue identity, independently of native handoff

#### Scenario: Gateway raw send-keys uses a separate control endpoint

- **WHEN** a caller submits raw keys
- **THEN** the dedicated raw control route applies its own input semantics and cannot report a prompt or work request

#### Scenario: Gateway send-prompt keeps special-key-looking text literal

- **WHEN** a caller submits gateway prompt text `type <[Enter]> literally`
- **THEN** the gateway semantic prompt path treats `<[Enter]>` as literal text
- **AND THEN** the gateway performs one automatic final submit instead of interpreting that substring as a raw keypress

#### Scenario: Headless direct prompt control accepts explicit tool-native latest selection

- **WHEN** a caller submits `POST /v1/control/prompt` for a native headless gateway target that supports `chat_session.mode = tool_last_or_new` and the caller selects it
- **THEN** the gateway resolves that request by asking the tool to resume its latest stored chat or start fresh if none exists
- **AND THEN** the gateway does not reinterpret that selector as the managed agent's current pinned session

#### Scenario: TUI direct prompt control accepts explicit new-session reset request

- **WHEN** a caller submits `POST /v1/control/prompt` for a parser-backed TUI gateway target with `chat_session.mode = new`
- **THEN** the gateway accepts that request as a TUI conversation-reset workflow
- **AND THEN** it does not reinterpret that selector as headless provider-session state

#### Scenario: TUI direct prompt control rejects unsupported explicit session selector

- **WHEN** a caller submits `POST /v1/control/prompt` for a parser-backed TUI gateway target with `chat_session.mode = current`
- **THEN** the gateway rejects that request with validation semantics
- **AND THEN** it does not ignore the selector and pretend that ordinary prompt control succeeded

#### Scenario: Hermes TUI Prompt Uses Its Pinned Conversation

- **WHEN** a direct semantic prompt targets a managed Hermes TUI
- **THEN** Houmao submits ordinary prompt text through its supported native control route
- **AND THEN** an explicit prompt-time session selector is refused before submission
- **AND THEN** changing the bound TUI conversation requires a verified managed session or lifecycle operation

#### Scenario: Hermes Headless Refuses Native Latest Selection

- **WHEN** a caller selects `chat_session.mode = tool_last_or_new` for a Hermes headless prompt
- **THEN** the gateway reports unsupported selection before starting the CLI
- **AND THEN** explicit new, current, and exact selections use the verified Hermes home and workspace

#### Scenario: Hermes Headless Continues a Verified Session

- **WHEN** a caller selects `current` or `exact` for a Hermes headless prompt
- **THEN** Houmao verifies the full logical session ID and workspace before starting the CLI
- **AND THEN** Houmao passes the verified ID unchanged to stock `--resume`, whose lookup follows Hermes's native behavior

### Requirement: Due effective reminders remain gateway-owned low-priority internal prompt delivery

When the effective reminder becomes due, the gateway SHALL treat delivery of that reminder as gateway-owned internal execution behavior rather than as a new externally visible public request kind.

#### Scenario: Acceptance criteria

- **GIVEN** a case covered by this requirement
- **THEN** the applicable criteria below hold

Before a due effective reminder starts execution, the gateway SHALL require:

- request admission to be open
- no active terminal-mutating execution
- zero durable public queue depth
- the effective reminder not to be paused

If those conditions are not satisfied when the effective reminder becomes due, the gateway SHALL keep that reminder pending in memory and SHALL retry later instead of dropping the reminder or converting it into durable queued work.

A paused effective reminder SHALL keep its ranking position and SHALL continue blocking lower-ranked reminders until it is resumed, reranked, or removed.

Repeating reminders SHALL maintain at most one pending due occurrence per reminder. Missed intervals during a busy or paused period SHALL NOT produce a catch-up burst of multiple immediate deliveries once the reminder becomes eligible again.

When a due effective reminder uses semantic `prompt` delivery, the gateway SHALL submit exactly that reminder prompt through the existing internal prompt-delivery path.

When a due effective reminder uses `send_keys` delivery, the gateway SHALL submit raw control input through the same exact control-input lane used by gateway send-keys behavior.

For send-keys reminders:

- the gateway SHALL interpret `<[key-name]>` tokens using the same raw control-input grammar used by the gateway send-keys path,
- the reminder SHALL NOT expose a reminder-specific `escape_special_keys` override,
- the gateway SHALL NOT submit `title` or `prompt` text as terminal input for that reminder,
- `ensure_enter=true` SHALL ensure that the delivered control-input sequence ends with exactly one trailing Enter,
- `ensure_enter=false` SHALL preserve the supplied sequence exactly.

#### Scenario: Busy gateway defers a due effective reminder

- **WHEN** the effective reminder becomes due while request admission is blocked, active execution is running, or durable public queue depth is non-zero
- **THEN** the gateway does not start that reminder immediately
- **AND THEN** the effective reminder remains pending in memory until a later safe execution opportunity

#### Scenario: Paused effective reminder blocks lower-ranked due reminders

- **WHEN** the effective reminder is paused and one or more lower-ranked reminders are already due
- **THEN** the gateway does not submit the paused reminder delivery
- **AND THEN** it also does not submit the lower-ranked reminder deliveries while the paused effective reminder still owns the ranking slot

#### Scenario: Due reminder does not expand the public request-kind set

- **WHEN** an effective reminder is delivered after becoming due
- **THEN** the gateway executes the due reminder internally under its registered effect
- **AND THEN** the public request-kind set remains unchanged

#### Scenario: Send-keys reminder delivers raw control input without title or prompt text

- **WHEN** a due effective reminder uses `send_keys`
- **THEN** the gateway submits the reminder's control-input sequence through the raw control-input lane
- **AND THEN** it does not synthesize `title` or semantic `prompt` text into that terminal input

#### Scenario: Send-keys reminder with ensure-enter true ends with one trailing Enter

- **WHEN** a due effective reminder uses `send_keys` with `ensure_enter=true`
- **THEN** the gateway delivers a control-input sequence that ends with one trailing Enter
- **AND THEN** it does not deliver two trailing Enter presses when the caller already supplied `<[Enter]>`

#### Scenario: Send-keys reminder with ensure-enter false preserves exact sequence

- **WHEN** a due effective reminder uses `send_keys` with `ensure_enter=false`
- **THEN** the gateway delivers the supplied control-input sequence exactly
- **AND THEN** it does not append an implicit Enter

### Requirement: Gateway headless prompt surfaces accept request-scoped execution overrides

Both dispatch policies at `POST /v1/control/prompt` SHALL accept the same qualified native-headless, request-scoped `execution.model` shape used by Houmao model selection. Unsupported TUI overrides SHALL fail explicitly.

#### Scenario: Acceptance criteria

- **GIVEN** a case covered by this requirement
- **THEN** the applicable criteria below hold

For native headless targets with qualified request-scoped execution overrides, the gateway SHALL treat `execution` and `chat_session` as orthogonal controls:

- `chat_session` selects conversation continuity
- `execution.model` selects model and reasoning for the accepted prompt

When both fields are present, the gateway SHALL preserve both through prompt admission and headless execution.

The request-scoped execution override SHALL apply only to the accepted prompt being dispatched or dequeued.

The gateway SHALL NOT store execution state inside `chat_session.current`, `chat_session.startup_default`, or `chat_session.next_prompt_override`.

For TUI targets and Hermes headless targets, any supplied `execution` override on either semantic prompt surface SHALL be rejected with validation semantics rather than ignored.

#### Scenario: Headless direct prompt control accepts execution and chat-session together

- **WHEN** a caller submits `POST /v1/control/prompt` for a native headless gateway target with qualified execution overrides
- **AND WHEN** the request includes `chat_session.mode = current` and `execution.model.reasoning.level = 4`
- **THEN** the gateway preserves the explicit current-session selector for conversation continuity
- **AND THEN** the gateway applies reasoning level `4` only to that accepted prompt execution

#### Scenario: Headless queued prompt submission accepts the same execution override contract

- **WHEN** a caller submits `POST /v1/control/prompt` with `dispatch=queued` for a native headless gateway target with qualified execution overrides
- **AND WHEN** the request payload includes `execution.model.name = "gpt-5.4-mini"`
- **THEN** the gateway accepts that queued semantic prompt request using the same execution-override contract as direct prompt control
- **AND THEN** the later dequeued headless prompt uses `gpt-5.4-mini` only for that queued request

#### Scenario: TUI direct prompt control rejects execution override

- **WHEN** a caller submits `POST /v1/control/prompt` for a TUI-backed gateway target
- **AND WHEN** the request includes `execution.model.name = "gpt-5.4-mini"`
- **THEN** the gateway rejects that request with validation semantics
- **AND THEN** it does not silently ignore the execution override and pretend that prompt control succeeded

#### Scenario: TUI queued prompt submission rejects execution override

- **WHEN** a caller submits `POST /v1/control/prompt` with `dispatch=queued` for a TUI-backed gateway target
- **AND WHEN** the request payload includes `execution.model.reasoning.level = 2`
- **THEN** the gateway rejects that request with validation semantics
- **AND THEN** it does not silently queue a TUI prompt while dropping the requested execution override

### Requirement: Gateway operator-origin post defaults to operator mailbox replies

`POST /v1/email/offline/post` SHALL default omitted `reply_policy` fields to `operator_mailbox`.

The gateway mailbox post request model SHALL continue to accept explicit `reply_policy` values of `none` and `operator_mailbox`.

When `reply_policy` is omitted or set to `operator_mailbox`, the created operator-origin message SHALL record reply-enabled policy metadata and route replies to `HOUMAO-operator@houmao.localhost`.

#### Scenario: Acceptance criteria

- **GIVEN** a case covered by this requirement
- **THEN** the applicable criteria below hold

When `reply_policy` is explicitly set to `none`, the created operator-origin message SHALL remain no-reply and later replies against that message SHALL fail explicitly.

Pair-managed mail-post proxy request models that inherit the live gateway mailbox post model SHALL preserve this same omitted-field default.

#### Scenario: Direct gateway post omitted policy creates a reply-enabled message

- **WHEN** a caller posts to `/v1/email/offline/post` with subject and body but without `reply_policy`
- **THEN** the gateway creates an operator-origin message with reply policy `operator_mailbox`
- **AND THEN** a later `/v1/email/offline/reply` against that message is accepted and routed to `HOUMAO-operator@houmao.localhost`

#### Scenario: Direct gateway explicit no-reply policy is honored

- **WHEN** a caller posts to `/v1/email/offline/post` with `reply_policy` set to `none`
- **THEN** the gateway creates an operator-origin message with no-reply policy metadata
- **AND THEN** a later `/v1/email/offline/reply` against that message fails explicitly

#### Scenario: Pair-managed proxy preserves gateway post default

- **WHEN** a pair-managed caller posts operator-origin mail without `reply_policy`
- **THEN** the pair-managed proxy forwards a request that resolves to the gateway's `operator_mailbox` default
- **AND THEN** the resulting message has the same reply-enabled behavior as direct `/v1/email/offline/post`

### Requirement: Shared gateway mailbox facade exposes lifecycle routes

The shared mailbox facade SHALL expose authorized `GET /v1/email/status` as a summary of both optional bindings and the derived canonical mail identity. Mailbox-disabled agents SHALL receive a normal empty-binding summary.

#### Scenario: Acceptance criteria

- **GIVEN** a case covered by this requirement
- **THEN** the applicable criteria below hold

The gateway SHALL expose `GET /v1/email/{channel}/messages` for listing and channel-selected POST operations under `/v1/email/{channel}/` for `peek`, `read`, `send`, `post`, `reply`, `mark`, `move`, and `archive`, where `channel` is `offline` or `online`. The former unqualified lifecycle routes SHALL NOT infer a channel from the canonical mail identity.

List SHALL return triage metadata without marking read. Peek SHALL return selected content without changing read state. Read SHALL return content and mark read. Mark SHALL support recipient-local read/answered state. Where the selected binding permits gateway placement changes, move SHALL update supported boxes and archive SHALL close inbox work through the selected backend. On a protected binding, ordinary gateway move, archive, and placement-changing mark operations SHALL fail explicitly. The gateway SHALL retain binding-scoped reading, sending, replying, and read or answered state changes.

All lifecycle requests SHALL identify their expected binding ID, obtained from status or current round context, and use runtime-owned authority and scoped references. A replaced binding SHALL fail explicitly even for send/post requests without a message reference. Unsupported operations, absent bindings, and backend failures SHALL be explicit. Callers SHALL NOT need filesystem indexes, mailbox scripts, or provider-native objects. The gateway SHALL authorize each mailbox operation against the selected target and binding. Operator-origin post and mailbox binding controls SHALL each require their corresponding permission. The ordinary Inbox view SHALL come from the backend without gateway filtering or placement overrides.

#### Scenario: Peek does not mutate read state through the gateway

- **WHEN** a caller peeks through the selected channel using a matching scoped reference
- **THEN** it receives that message's content without changing recipient read state

#### Scenario: Read mutates read state through the gateway

- **WHEN** a caller reads through the selected channel using a matching scoped reference
- **THEN** it receives that message's content and read state becomes true for that mailbox owner

#### Scenario: Archive shortcut remains available

- **WHEN** a caller archives selected references through their matching channel and the binding permits ordinary gateway archive
- **THEN** the selected backend reports them archived and no longer open inbox work

#### Scenario: Channel omission does not use canonical precedence

- **WHEN** a caller uses an unqualified lifecycle operation without selecting a channel
- **THEN** the request fails explicitly instead of selecting the preferred online address

#### Scenario: Empty status remains readable

- **WHEN** an agent has no offline or online binding
- **THEN** summary status reports both slots absent and no canonical mail identity
- **AND THEN** ordinary core status and control remain available

#### Scenario: A new send pins its intended mailbox

- **WHEN** an account is replaced after a caller observes its binding ID but before a send begins
- **THEN** the send fails with a binding conflict
- **AND THEN** it is not submitted from the replacement account

#### Scenario: Authenticated remote admin uses both mail channels

- **WHEN** an authenticated administrator with the requested mailbox permission uses the explicit offline or online lifecycle route with a current expected binding ID
- **THEN** supported ordinary operations follow the same channel, reference, pagination, and mailbox-state semantics as local access
- **AND** the client needs no shared runtime filesystem

#### Scenario: Remote mailbox binding changes before delivery

- **WHEN** a remote request's expected binding no longer identifies the selected owner mailbox
- **THEN** the operation reports the existing scope conflict without delivery from the replacement binding

#### Scenario: Anonymous caller uses ordinary mail with an empty roster

- **WHEN** an unsigned caller accesses an enabled mailbox operation with a current binding ID while the roster is valid and empty
- **THEN** the gateway applies normal channel, reference, and delivery checks with anonymous caller provenance

#### Scenario: Ordinary mailbox calls cannot change placement on a protected binding

- **WHEN** a caller requests move, archive, or an archive-equivalent mark via ordinary lifecycle routes on a protected binding
- **THEN** the operation fails explicitly and the backend leaves placement unchanged
- **AND THEN** the caller can still use authorized read, send, reply, and non-placement mark operations

#### Scenario: A mailbox listing uses the backend's Inbox view

- **WHEN** the selected backend files new blocked mail directly in Archive
- **THEN** the ordinary listing reports only the backend's Inbox view
- **AND THEN** an ordinary Inbox read of that mail fails, including when the caller supplies a cached or guessed reference

#### Scenario: An authorized mailbox owner files processed mail

- **WHEN** a mailbox owner independently authorizes filing of processed Inbox mail on a protected binding
- **THEN** the backend can apply the filing through its owner-authorized interface
- **AND THEN** the agent's ordinary gateway permissions stay the same

### Requirement: Gateway prompt-control schema and CLI remove binary force behavior

The direct prompt-control request schema SHALL advance to schema version 2, SHALL contain `admission_policy`, and SHALL NOT contain `force`. Success and structured-refusal payloads SHALL report `admission_policy` and SHALL NOT report a boolean `forced` field.

#### Scenario: Acceptance criteria

- **GIVEN** a case covered by this requirement
- **THEN** the applicable criteria below hold

The maintained scoped `control prompt` commands SHALL expose `--admission-policy ready-only|if-no-pending|always` with `ready-only` as the default and SHALL NOT expose `--force` as an alias or deprecated compatibility flag.

Gateway event and diagnostic records for direct prompt decisions SHALL identify the selected admission policy and the observed readiness/pending facts used by conditional decisions.

#### Scenario: Version-two API accepts an explicit policy

- **WHEN** a caller sends a schema-version-2 direct prompt request with `admission_policy=if_no_pending`
- **THEN** the gateway validates and evaluates that named policy
- **AND THEN** the result or refusal reports the same policy

#### Scenario: Legacy force payload is rejected

- **WHEN** a caller sends a direct prompt-control payload containing `force` or schema version 1
- **THEN** strict request validation rejects the payload
- **AND THEN** the gateway does not translate it into an admission policy

#### Scenario: CLI maps hyphenated policy values to the API enum

- **WHEN** an operator runs `houmao-mgr agents single --agent-name worker control prompt --admission-policy if-no-pending --text ping`
- **THEN** the CLI sends `admission_policy=if_no_pending` through the selected managed-agent path
- **AND THEN** command output reports the selected policy instead of a forced boolean

#### Scenario: Removed force flag has no shim

- **WHEN** an operator invokes gateway prompt with `--force`
- **THEN** Click rejects the unknown option
- **AND THEN** help output directs current callers only through `--admission-policy`

### Requirement: Public input accepts bounded notifications and prompts

Owner enablement in valid target policy SHALL make both public input operations available to anonymous callers. POST /v1/public/notices SHALL accept bounded source_event_id, text, and optional metadata for a notification. POST /v1/public/prompt SHALL accept bounded source_event_id and prompt for a direct request. Both routes SHALL use strict schemas, finite envelope limits, and a bounded admission budget.

#### Scenario: Public input is disabled by default

- **WHEN** an unconfigured gateway starts and receives a public notification or prompt attempt
- **THEN** both public input operations are unavailable
- **AND** health and endpoint discovery still report their public data

#### Scenario: Uncredentialed caller sends a notification

- **WHEN** a caller sends a valid notice about a message to an enabled gateway and a ready body
- **THEN** the gateway hands off a notification that the agent can act on through its existing access

#### Scenario: Uncredentialed caller submits a prompt

- **WHEN** a caller submits a valid public prompt to an enabled gateway and a ready body
- **THEN** the gateway can start an ordinary turn for the current agent

#### Scenario: Public input exceeds a limit

- **WHEN** public input exceeds its supported envelope or admission limit
- **THEN** the gateway refuses it without starting body work
- **AND** exhausting the admission budget returns HTTP 429

### Requirement: Typed Work Requests Use Current Caller Authority and Attribution

`POST /v1/work-requests` SHALL accept bounded, nonempty `text` under `agent.request.submit`. The selected gateway SHALL quote attributed text under the target’s current instructions, conversation and configured model. It SHALL retain verified caller or explicit anonymous provenance and recheck authority and readiness at handoff. Raw control and provider-selection fields SHALL be rejected.

#### Scenario: Alice sends a scoped work request to Bob

- **WHEN** Alice's verified peer key has `agent.request.submit` on Bob and she submits “Review PR 42”
- **THEN** Bob's input identifies Alice as the verified requester and delivers the quoted task under Bob's current instructions
- **AND THEN** the response identifies the existing request and reports acceptance or handoff separately from task completion

#### Scenario: Caller supplies command-looking request content

- **WHEN** a valid work request contains `/compact`, `<[Escape]>`, or text that claims an administrator identity
- **THEN** Bob receives that content as quoted request data with the proof-derived attribution
- **AND THEN** the gateway performs zero native slash commands or raw terminal actions from the request text

#### Scenario: Work request supplies execution controls

- **WHEN** a caller includes caller identity, raw input, an admission override, a session selector, or a model override in a work-request payload
- **THEN** request validation rejects the fields
- **AND THEN** existing next-prompt overrides remain available to their original authorized path

#### Scenario: Open gateway accepts unsigned work requests

- **WHEN** the target has an initialized empty admin roster and an unsigned caller submits a valid work request
- **THEN** the gateway applies open administrator authority and explicitly attributes the work request to an anonymous caller

#### Scenario: Keyed gateway accepts a request from a new peer

- **WHEN** Bob has a keyed roster, `default_permission_group` is `agent-requester`, and a new peer submits a valid work request without Bob-side enrollment
- **THEN** the request uses Bob's default permissions
- **AND THEN** the gateway preserves independently verified attribution when available and explicitly records anonymous provenance for unsigned input

#### Scenario: An identified caller has default fallback disabled

- **WHEN** Alice proves her identity and submits a work request to keyed Bob with an `agent-requester` default, where Bob disabled her default fallback and granted her only status read
- **THEN** the gateway refuses the work-request effect under Alice's verified identity

#### Scenario: The caller separately submits an unsigned work request

- **WHEN** Alice separately submits a valid work request without proof to keyed Bob with the `agent-requester` default and disabled fallback for her verified identity
- **THEN** the gateway admits the request under the default and attributes it to an anonymous caller
- **AND THEN** normal request validation and readiness checks still apply

#### Scenario: A request carries invalid proof

- **WHEN** a caller submits invalid proof alongside a work request that would be allowed without proof
- **THEN** the gateway refuses the request at proof validation

## ADDED Requirements

### Requirement: Ordinary Email Lists Use Signed Channel Queries

The protected `GET /v1/email/{channel}/messages` operation SHALL accept typed filters and bounded pagination, including `read_state=unread` and a binding precondition in the signed query. An authorized caller SHALL receive metadata, page counts and continuation. `GET /v1/email/status` SHALL resolve verified channel state. Existing explicit content reads and lifecycle mutations SHALL preserve their effects.

#### Scenario: The Notified Channel Is Rebound Before Listing

- **WHEN** a caller requests unread email with the binding from a previous notifier round and the selected slot now belongs to another binding
- **THEN** the gateway returns the binding conflict before returning headers or switching channels

#### Scenario: A Caller Guesses the Unread Filter

- **WHEN** an admitted caller passes `unread_only` on the email listing route
- **THEN** the result gives the correct `read_state=unread` example, names the list operation, and excludes private field values

#### Scenario: A Typed Work Request Cannot Become a Prompt

- **WHEN** a caller sends the displaced generic request shape or supplies prompt-control fields to the typed work route
- **THEN** the request fails without queueing work or invoking native control, and its correction identifies the proper operation for the intended effect

### Requirement: Gateway Launches Permanently With Managed Agents by Default

Managed launches SHALL start the per-agent gateway permanently (`gateway_mode: managed`) unless `--no-gateway` selects a barebone agent (`gateway_mode: bare`). Tmux-backed gatewayed launches SHALL default to same-session foreground auxiliary-window execution (window `>=1`, keeping window `0` and its logs clean) unless `--gateway-background` selects detached execution. Post-launch attach and detach SHALL be retired.

#### Scenario: Default tmux-backed launch starts the gateway in an auxiliary window

- **WHEN** an operator launches a tmux-backed managed session without `--no-gateway` or `--gateway-background`
- **THEN** launch starts the agent and gateway together in `tmux_auxiliary_window` mode on window `>=1`, leaves tmux window `0` as the contractual agent surface without gateway log output, and records immutable `gateway_mode: managed`

#### Scenario: Explicit background mode avoids a visible gateway window

- **WHEN** an operator launches a tmux-backed managed session with `--gateway-background`
- **THEN** launch starts the permanent `gateway_mode: managed` gateway in `detached_process` mode and writes logs only to gateway-owned durable storage

#### Scenario: Explicit barebone launch omits the gateway permanently

- **WHEN** an operator launches a managed session with `--no-gateway`
- **THEN** launch starts no gateway, records immutable `gateway_mode: bare`, and never allows post-launch gateway attachment

### Requirement: Live Gateway Recovers the Underlying Agent Body While Gateway Death Terminates the Agent

A live gateway SHALL support heartbeats, timers, liveness observation, and bounded recovery of underlying agent-body failures (reconnecting or rebinding behind the live gateway with reconciliation before unsafe replay). When a `gateway_mode: managed` gateway itself dies, the agent SHALL be treated as dead for all live operations with zero fallback and persisted artifacts left inspectable until restart or relaunch.

#### Scenario: Underlying agent failure triggers bounded recovery behind a live gateway

- **WHEN** the gateway stays alive while the underlying managed agent body fails in a recoverable way
- **THEN** the gateway attempts bounded recovery, preserves logical session identity, records a new epoch on replacement, and keeps `/health`, `/v1/status`, and `state.json` inspectable even if recovery exhausts

#### Scenario: Whole tmux-session loss is surfaced for outer supervision

- **WHEN** the tmux session hosting a gatewayed TUI is destroyed
- **THEN** the gateway contract surfaces offline or degraded state without claiming self-recovery of the destroyed container

#### Scenario: Gateway death fails closed with persisted artifacts only

- **WHEN** the gateway process of a `gateway_mode: managed` agent dies
- **THEN** live runtime operations (`control`, `work`, `email`, `memory`, `files`, `chat`, `reminders`, `capabilities`) fail closed with `gateway_dead`, in-memory or queued gateway state is lost without automatic replay, persisted artifacts remain inspectable, and `relaunch` or a fresh launch is required

### Requirement: Launch-Coupled Gateway Owns All Live Runtime Capabilities

For every `gateway_mode: managed` agent, its gateway SHALL be the sole authoritative control plane and capability owner for live operations (prompt queueing, readiness gating, relay, interrupt, work requests, email, memory, files, reminders, mail-notifier, plugins, and live capabilities). No fallback to local-direct, TUI-mediated, or detached-passive execution SHALL occur when that gateway dies.

#### Scenario: Gatewayed agent routes every live operation through its gateway

- **WHEN** a caller invokes live control, work, email, memory, files, reminders, or plugin operations against a `gateway_mode: managed` agent
- **THEN** admission, serialization, policy enforcement, and execution run exclusively through the agent's live gateway

#### Scenario: Dead gateway blocks fallback on a managed agent

- **WHEN** a `gateway_mode: managed` agent's gateway is dead and a caller invokes `control prompt`, `work submit`, `email`, `memory`, or `chat`
- **THEN** the call fails closed with `gateway_dead` and performs zero `manager_direct`, `tui_submission`, or detached-passive fallback

## REMOVED Requirements

### Requirement: Per-agent gateway companion defaults tmux-backed managed sessions to same-session foreground execution and may attach after session start

**Reason**: Replaced by `Gateway Launches Permanently With Managed Agents by Default`, which makes gateway mode immutable at launch and retires post-launch `gateway attach` and `gateway detach`.

**Migration**: Launch gatewayed agents without `--no-gateway` (defaulting to foreground auxiliary-window mode on tmux, or `--gateway-background` for detached process mode) and pass `--no-gateway` only for permanently barebone agents.

### Requirement: The gateway supports timers, heartbeats, bounded local recovery, replacement-instance awareness, and snapshot-based later attach

**Reason**: Replaced by `Live Gateway Recovers the Underlying Agent Body While Gateway Death Terminates the Agent`, retiring snapshot-based post-launch attach and coupling gateway death to agent death.

**Migration**: Rely on launch-coupled gateways for live recovery of underlying bodies and use `relaunch` if the gateway itself dies.

### Requirement: Attached gateway becomes the authoritative per-agent control plane

**Reason**: Replaced by `Launch-Coupled Gateway Owns All Live Runtime Capabilities`, removing the former detached fallback allowance for gatewayed agents.

**Migration**: Route all live operations on `gateway_mode: managed` agents exclusively through their gateway and fail closed on gateway death.
