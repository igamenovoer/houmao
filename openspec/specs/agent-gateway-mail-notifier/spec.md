# agent-gateway-mail-notifier Specification

## Purpose
Define the gateway-owned mail notifier control and polling contract for shared mailbox sessions.
## Requirements
### Requirement: Gateway mail notifier keeps notification bookkeeping separate from mailbox read state
The gateway SHALL treat notification bookkeeping and mailbox read state as separate concerns.

The notifier MAY persist gateway-owned metadata such as last poll time or last notification attempt under gateway-owned persistence, but it SHALL NOT redefine mailbox read state from that metadata.

The notifier SHALL NOT require gateway-owned reminder deduplication or reminder-resolution state in order to decide whether unread mail is eligible for another reminder.

#### Scenario: Acceptance criteria

- **GIVEN** a case covered by this requirement
- **THEN** the applicable criteria below hold

Mailbox read or unread truth SHALL come from the selected mailbox transport through the gateway mailbox facade rather than from gateway-owned transport-local persistence.

The gateway SHALL NOT mark a message read merely because:

- unread mail was detected,
- a notifier prompt was accepted into the queue,
- a notifier prompt was delivered successfully to the managed agent.

#### Scenario: Delivered reminder does not auto-mark unread mail as read
- **WHEN** the gateway successfully delivers a mail notification prompt to the managed agent
- **THEN** the underlying unread messages remain unread until mailbox state is updated explicitly through the selected transport
- **AND THEN** notifier bookkeeping does not itself change mailbox read state

#### Scenario: Gateway restart does not turn notifier bookkeeping into unread suppression truth
- **WHEN** the gateway restarts after previously notifying the managed agent about unread mail
- **THEN** the gateway may recover observational notifier metadata such as last poll time or last notification time
- **AND THEN** mailbox read or unread truth still comes from the selected mailbox transport through the gateway mailbox facade rather than from gateway-owned notifier records
- **AND THEN** future reminder eligibility still depends on current unread mail plus live prompt readiness rather than on restored reminder-dedup history

### Requirement: Server-managed notifier control projects the same gateway-owned notifier state
When notifier control is exposed through server-owned managed-agent gateway routes, those server routes SHALL read and write the same gateway-owned notifier configuration and runtime state used by the direct gateway `/v1/mail-notifier/{channel}` routes.

The server projection SHALL NOT create a second notifier state store, a second unread-state source, or a second deduplication history separate from the gateway-owned notifier records.

#### Scenario: Acceptance criteria

- **GIVEN** a case covered by this requirement
- **THEN** the applicable criteria below hold

The gateway sidecar SHALL remain the source of truth for notifier configuration, polling history, and per-poll audit evidence.

The channel SHALL be explicit and SHALL be `offline` or `online`. Each channel SHALL keep its own configuration, appendix, polling observations, compaction eligibility, and audit scope. Changing one channel SHALL preserve the other. Mailbox binding discovery SHALL use the current revision-owned runtime state rather than process environment snapshots.

#### Scenario: Enabling notifier through the server route is visible through the direct gateway route
- **WHEN** a caller enables notifier behavior through a server-owned managed-agent gateway route
- **THEN** the corresponding direct gateway `/v1/mail-notifier/{channel}` read returns the same enabled configuration
- **AND THEN** the system does not maintain separate server-only and gateway-only notifier state

#### Scenario: Disabling notifier through the direct gateway route is visible through the server route
- **WHEN** a caller disables notifier behavior through the direct gateway `/v1/mail-notifier/{channel}` surface
- **THEN** a later read through the server-owned managed-agent gateway route reports notifier as disabled
- **AND THEN** both surfaces continue reflecting the same gateway-owned notifier truth

### Requirement: Gateway mail notifier polls open inbox work

The gateway mail notifier SHALL inspect open work in the bound mailbox backend's authoritative Inbox through the gateway-owned shared mailbox facade. The backend SHALL determine mailbox placement. The notifier SHALL exclude archived and closed mail. Read and answered Inbox messages remain eligible in `any_inbox` mode. The notifier SHALL preserve readiness and queue-admission checks and audit the eligible open-work count and set identity or equivalent summary.

#### Scenario: Acceptance criteria

- **GIVEN** a notifier polling the selected mailbox for open inbox work
- **THEN** it applies the notification mode to the backend's authoritative Inbox before identifying any work
- **AND THEN** it preserves readiness and queue-admission gates and audits the eligible set or its bounded summary

#### Scenario: Answered inbox mail remains notifier-eligible

- **WHEN** a notifier poll in `any_inbox` mode finds an Inbox message that is `read=true`, `answered=true`, and `archived=false`
- **AND WHEN** the managed session is eligible for a notifier prompt
- **THEN** the notifier treats that message as open inbox work
- **AND THEN** it can enqueue a reminder prompt through the gateway's durable internal request path

#### Scenario: Archived mail is not notifier-eligible

- **WHEN** a notifier poll finds a message only in the archive box
- **THEN** the notifier does not treat that message as open inbox work
- **AND THEN** it does not enqueue a prompt solely because that archived message exists

#### Scenario: An Unblock Affects Future Inbox Delivery

- **GIVEN** the backend archived a message at delivery under the current block rule
- **WHEN** the owner removes the rule and the backend delivers a new message from the same sender to Inbox
- **THEN** the notifier evaluates the new Inbox message under the selected mode and current admission
- **AND THEN** the earlier message remains in Archive and outside reminder work

### Requirement: Gateway notifier wake-up prompts instruct archive-after-processing workflow

When the gateway mail notifier enqueues a reminder for open Inbox work, the prompt SHALL announce Inbox mail and select the public processing route when both required public skills are installed. It SHALL direct the agent to list Inbox work through the gateway mailbox API, process relevant mail, follow the binding's authorized completion path for successfully processed messages, and stop after the round.

#### Scenario: Acceptance criteria

- **GIVEN** a case covered by this requirement
- **THEN** the applicable criteria below hold

The prompt SHALL distinguish safe triage from mutating reads. It SHALL summarize the applicable gateway routes for `list`, `peek`, `read`, `send`, `post`, `reply`, `mark`, `move`, and `archive` according to the selected binding's capabilities and the session's authority.

The prompt SHALL reserve runtime archive for bindings that authorize it. On a protected binding, it SHALL direct the agent to report successfully processed mail for independently authorized owner archive through the backend. It SHALL omit runtime placement operations from the available routes and keep reading and marking read separate from completion.

#### Scenario: Prompt names archive as completion

- **WHEN** the notifier enqueues a wake-up prompt for open Inbox work
- **THEN** the prompt identifies archive of successfully processed mail as completion through the binding's authorized path
- **AND THEN** it keeps mark-read as a read-state change

#### Scenario: Prompt advertises peek and read separately

- **WHEN** the notifier prompt provides the current mailbox gateway operation contract and the binding supports both peek and read
- **THEN** it lists separate routes or action names for peeking and reading mail
- **AND THEN** it communicates that peeking leaves read state unchanged

#### Scenario: Protected Binding Directs Processed Mail to Owner Archive

- **WHEN** the notifier renders a prompt for a protected mailbox binding
- **THEN** it directs the agent to report successfully processed mail for independently authorized owner archive
- **AND THEN** the advertised runtime routes exclude ordinary archive, move, and archived-state updates

### Requirement: Gateway mail notifier supports notification modes
Each configured channel's gateway mail notifier SHALL support its own durable notification mode with values `any_inbox` and `unread_only`.

When callers enable or reconfigure the notifier without specifying a mode, the gateway SHALL use `any_inbox`.

The notifier status payload SHALL report the effective mode for both enabled and disabled notifier states.

#### Scenario: Acceptance criteria

- **GIVEN** a case covered by this requirement
- **THEN** the applicable criteria below hold

The notifier poll SHALL select from the backend's authoritative Inbox for the current principal and exclude archived and closed mail. The mode SHALL determine the read-state selection:

- `any_inbox` SHALL poll with `read_state=any` so read or answered unarchived Inbox mail remains notifier-eligible.
- `unread_only` SHALL poll with `read_state=unread` so only unread unarchived Inbox mail is notifier-eligible.

The notifier SHALL preserve the existing gateway readiness, prompt-readiness, busy-skip, and internal request-queue admission gates in both modes.

#### Scenario: Omitted mode enables any-inbox notification
- **WHEN** a caller sends `PUT /v1/mail-notifier/{channel}` with `enabled=true` and `interval_seconds=60` but no `mode`
- **THEN** the gateway stores the notifier as enabled with mode `any_inbox`
- **AND THEN** subsequent `GET /v1/mail-notifier/{channel}` responses report `mode=any_inbox`

#### Scenario: Any-inbox mode notifies for read answered inbox mail
- **WHEN** the notifier mode is `any_inbox`
- **AND WHEN** a notifier poll finds an Inbox message with `read=true`, `answered=true`, and `archived=false`
- **AND WHEN** the gateway is eligible to enqueue a notifier prompt
- **THEN** the notifier treats that message as notification-eligible
- **AND THEN** it may enqueue one internal mail notification request through the gateway queue

#### Scenario: Unread-only mode ignores read inbox mail
- **WHEN** the notifier mode is `unread_only`
- **AND WHEN** a notifier poll finds an Inbox message with `read=true` and `archived=false`
- **THEN** the notifier does not treat that message as notification-eligible solely because it remains in the inbox
- **AND THEN** it does not enqueue a prompt solely because of that read message

#### Scenario: Unread-only mode notifies for unread inbox mail
- **WHEN** the notifier mode is `unread_only`
- **AND WHEN** a notifier poll finds an Inbox message with `read=false` and `archived=false`
- **AND WHEN** the gateway is eligible to enqueue a notifier prompt
- **THEN** the notifier treats that message as notification-eligible
- **AND THEN** it may enqueue one internal mail notification request through the gateway queue

#### Scenario: Archived mail is not notifier-eligible in either mode
- **WHEN** the notifier mode is `any_inbox` or `unread_only`
- **AND WHEN** a notifier poll finds a message only in the archive box
- **THEN** the notifier does not treat that message as notification-eligible
- **AND THEN** it does not enqueue a prompt solely because that archived message exists

### Requirement: Gateway notifier prompt is mode-aware and preserves archive completion

When the gateway mail notifier enqueues an internal prompt, the prompt SHALL describe the effective notification mode in mailbox workflow terms. In `any_inbox` mode it SHALL announce open Inbox work and direct the agent to list open Inbox mail. In `unread_only` mode it SHALL announce that unread Inbox mail triggered the notification and direct the agent to start from unread Inbox mail.

#### Scenario: Acceptance criteria

- **GIVEN** a case covered by this requirement
- **THEN** the applicable criteria below hold

In either mode, the prompt SHALL keep archive as the completion action for successfully processed mail. It SHALL direct the agent to runtime archive only when the binding and session authorize it. On protected bindings it SHALL direct the agent to independently authorized owner archive. Reading and marking read SHALL remain read-state changes.

#### Scenario: Any-inbox prompt names open inbox work

- **WHEN** the notifier enqueues a prompt in mode `any_inbox`
- **THEN** the prompt tells the agent that open Inbox mail exists
- **AND THEN** it directs the agent to the applicable archive completion path for successfully processed mail

#### Scenario: Unread-only prompt names unread inbox trigger

- **WHEN** the notifier enqueues a prompt in mode `unread_only`
- **THEN** the prompt tells the agent that unread Inbox mail triggered the notification
- **AND THEN** it directs the agent to the applicable archive completion path for successfully processed mail

#### Scenario: Prompt does not restore mark-read completion

- **WHEN** the notifier enqueues a prompt in either mode
- **THEN** the prompt describes reading and marking read as read-state changes
- **AND THEN** the prompt keeps archive as the completion action for successfully processed mail

#### Scenario: Processed Inbox Mail Awaits Owner Archive

- **GIVEN** a protected binding has successfully processed mail that remains in Inbox awaiting owner archive
- **WHEN** later notifier cycles observe that same mail
- **THEN** `any_inbox` can continue to remind while that mail remains eligible and admission permits it
- **AND THEN** `unread_only` still requires unread Inbox mail to trigger a reminder

### Requirement: Gateway notifier readiness honors style-classified Claude suggestions
For parser-backed TUI gateway targets, the mail notifier SHALL continue using the tracked prompt-readiness contract to decide whether notifier prompt enqueueing is safe.

When eligible inbox work exists, queue admission gates pass, and the tracked state reports ready posture because the only visible Claude prompt payload is a style-classified ghost suggestion, the notifier SHALL NOT defer solely because stripped prompt text is non-empty.

#### Scenario: Acceptance criteria

- **GIVEN** a case covered by this requirement
- **THEN** the applicable criteria below hold

The notifier SHALL NOT add exact-text heuristics for Claude suggestions. Provider-specific suggestion recognition SHALL remain in the selected tracked-TUI profile.

When the tracked state reports real draft editing, the notifier SHALL continue to defer rather than overwriting operator-authored prompt input.

#### Scenario: Notifier enqueues while Claude shows only a styled suggestion
- **WHEN** a TUI-backed Claude gateway target has eligible inbox work
- **AND WHEN** queue admission gates pass
- **AND WHEN** the tracked state reports `turn.phase=ready`, `surface.editing_input=no`, and `surface.ready_posture=yes` for a prompt containing only a style-classified ghost suggestion
- **THEN** the notifier may enqueue the ordinary mail notification prompt
- **AND THEN** it does not record a busy skip solely because the stripped prompt line contains suggestion text

#### Scenario: Notifier still defers over a real draft
- **WHEN** a TUI-backed Claude gateway target has eligible inbox work
- **AND WHEN** the tracked state reports `surface.editing_input=yes` for real operator draft input
- **THEN** the notifier defers notifier prompt enqueueing
- **AND THEN** it preserves the operator's prompt input instead of overwriting it

#### Scenario: Suggestion text wording is not a notifier concern
- **WHEN** Claude Code changes the text of an auto-suggestion while the tracked profile still classifies it as ghost suggestion content from styling
- **THEN** notifier readiness behavior remains based on the tracked readiness fields
- **AND THEN** the notifier does not require a literal suggestion-text allowlist

#### Scenario: Hermes Notifier Uses Native Readiness

- **WHEN** Inbox work is eligible for a Hermes TUI agent
- **THEN** the notifier uses the owner's fresh native idle check before submission
- **AND THEN** known busy or unavailable state defers the reminder without a native submission

### Requirement: Mail notifier continues current context for recoverable degraded sessions
For prompt-ready sessions, recoverable degraded chat context SHALL NOT by itself cause an ordinary notifier busy skip and SHALL NOT by itself require clean-context notifier work.

When open inbox work is eligible and all existing readiness, notifier-mode, and queue-admission gates pass, the notifier SHALL enqueue or deliver the normal notifier prompt through current-context prompt work even if recoverable degraded context is present.

#### Scenario: Acceptance criteria

- **GIVEN** a case covered by this requirement
- **THEN** the applicable criteria below hold

Generic current-error diagnostics that do not carry recoverable degraded chat-context evidence SHALL also remain ordinary prompt-ready diagnostics rather than a reason to reset context or busy-skip when the prompt-ready and queue-admission gates pass.

The notifier SHALL preserve explicit clean-context behavior only when a future caller-configured notifier policy or prompt-control request explicitly asks for clean context. It SHALL NOT infer that policy solely from recoverable degraded context.

Notifier audit records MAY include degraded-context detail for diagnostics, but SHALL NOT report clean-context outcomes unless a clean-context workflow actually ran.

#### Scenario: Prompt-ready degraded session gets notifier prompt
- **GIVEN** a gateway mail notifier has open inbox work for the managed session
- **AND GIVEN** the managed session is prompt-ready and its chat context is recoverably degraded
- **AND GIVEN** the notifier's existing queue-admission gates pass
- **WHEN** the notifier poll runs
- **THEN** the notifier enqueues or delivers the normal notifier prompt through current-context prompt work
- **AND THEN** the notifier does not record an ordinary busy skip solely because degraded context is present

#### Scenario: TUI notifier does not reset for degraded context alone
- **GIVEN** a TUI-backed gateway target is prompt-ready with recoverable degraded chat context
- **AND GIVEN** the notifier has eligible open inbox work
- **WHEN** the notifier poll creates notifier work
- **THEN** the notifier does not first send `/new`, `/clear`, or another context-reset signal solely because degraded context is present
- **AND THEN** the notifier audit outcome does not claim clean-context enqueue unless an explicit clean-context workflow ran

#### Scenario: Headless notifier does not force new chat for degraded context alone
- **GIVEN** a native headless gateway target has recoverable degraded chat context
- **AND GIVEN** the notifier has eligible open inbox work and all admission gates pass
- **WHEN** the notifier creates prompt work
- **THEN** the prompt work does not include `chat_session.mode = new` solely because degraded context is present

#### Scenario: Prompt-ready generic error surface receives normal notifier work
- **WHEN** a notifier poll finds open inbox work for a TUI-backed session
- **AND WHEN** the gateway-owned TUI state satisfies the prompt-ready contract while also reporting previous-turn generic error evidence
- **AND WHEN** queue admission passes
- **THEN** the notifier enqueues the normal notifier prompt without first resetting context
- **AND THEN** it does not record a busy skip solely because the previous visible turn contains a generic error

### Requirement: Gateway notifier prompt appends configured runtime appendix text
When the gateway mail notifier enqueues an internal prompt, it SHALL append the configured runtime appendix text only when notifier state currently stores a non-empty `appendix_text`.

The appended appendix text SHALL be rendered after the gateway-owned wake-up context and SHALL remain additive prompt context rather than a replacement for notifier mode, gateway base URL, mailbox API summary, or mailbox-processing skill guidance.

#### Scenario: Acceptance criteria

- **GIVEN** a case covered by this requirement
- **THEN** the applicable criteria below hold

When `appendix_text` is the empty string, the notifier SHALL render no appendix block.

#### Scenario: Non-empty appendix appears in notifier prompt
- **WHEN** notifier state stores non-empty `appendix_text`
- **AND WHEN** the gateway enqueues a notifier prompt
- **THEN** the prompt includes that appendix text as an appended runtime guidance block
- **AND THEN** the prompt still includes the gateway-owned notifier context

#### Scenario: Empty appendix does not render an appendix block
- **WHEN** notifier state stores `appendix_text=""`
- **AND WHEN** the gateway enqueues a notifier prompt
- **THEN** the prompt does not include an appendix block
- **AND THEN** the prompt remains otherwise valid notifier output

### Requirement: Gateway mail notifier exposes context recovery policy
Gateway mail notifier configuration SHALL include an explicit context-error policy and an explicit pre-notification context action.

#### Scenario: Acceptance criteria

- **GIVEN** a case covered by this requirement
- **THEN** the applicable criteria below hold

The context-error policy SHALL support:

- `continue_current`, the default, which preserves current-context notifier delivery even when recoverable degraded chat context is present.
- `clear_context`, an opt-in policy that allows the notifier to start the notifier prompt from clean context when the current degraded diagnostic is a recognized compaction error for the owning CLI tool.

The pre-notification context action SHALL support:

- `none`, the default, which performs no context preflight before notifier prompt delivery.
- `compact`, an opt-in action that runs a supported CLI-tool-specific compaction preflight before notifier prompt delivery.

Notifier status responses SHALL report the effective context-error policy and pre-notification context action for enabled and disabled notifier states.

Existing notifier configurations that do not store these fields SHALL behave as `context_error_policy=continue_current` and `pre_notification_context_action=none`.

#### Scenario: Omitted context policies preserve current behavior
- **WHEN** a caller enables the mail notifier without specifying context recovery fields
- **THEN** the gateway stores or reports `context_error_policy=continue_current`
- **AND THEN** it stores or reports `pre_notification_context_action=none`
- **AND THEN** recoverable degraded context remains eligible for ordinary current-context notifier prompt delivery

#### Scenario: Status reports explicit context policies
- **WHEN** a caller enables the mail notifier with `context_error_policy=clear_context` and `pre_notification_context_action=compact`
- **THEN** subsequent notifier status responses report those effective values
- **AND THEN** the response does not require callers to infer policy from appendix text, logs, or audit rows

### Requirement: Pre-notification compaction runs only for supported CLI tools
When `pre_notification_context_action=compact` is configured, the notifier SHALL run a CLI-tool-specific compaction preflight before submitting the semantic mailbox notification prompt.

For Codex TUI-backed gateway targets, the v1 compaction preflight SHALL use Codex's interactive `/compact` command and wait for the tracked surface to return to prompt-ready posture before continuing.

#### Scenario: Acceptance criteria

- **GIVEN** a case covered by this requirement
- **THEN** the applicable criteria below hold

For CLI tools or backend modes that do not define a supported notifier compaction preflight, notifier enablement or the first affected poll SHALL fail explicitly with a support error. The gateway SHALL NOT silently ignore the `compact` policy.

The compaction preflight SHALL be audited separately from mailbox prompt delivery. A failed compaction preflight SHALL NOT mark mail read, answered, moved, or archived.

#### Scenario: Codex TUI notifier compacts before notification
- **GIVEN** a Codex TUI-backed gateway target supports notifier compaction preflight
- **AND GIVEN** the mail notifier is configured with `pre_notification_context_action=compact`
- **AND GIVEN** eligible open inbox work exists
- **WHEN** the notifier poll reaches prompt delivery
- **THEN** the gateway submits Codex `/compact` before the mailbox notification prompt
- **AND THEN** it waits for prompt-ready posture before submitting the mailbox notification prompt
- **AND THEN** notifier audit records that a compaction preflight was attempted

#### Scenario: Unsupported compact policy fails explicitly
- **GIVEN** a gateway target has no supported notifier compaction preflight for its CLI tool and backend mode
- **WHEN** a caller configures or triggers `pre_notification_context_action=compact`
- **THEN** the gateway reports an explicit support error for that policy
- **AND THEN** it does not claim that pre-notification compaction is active or completed

#### Scenario: Failed compaction preflight does not mutate mailbox state
- **GIVEN** the notifier attempts a pre-notification compaction preflight
- **AND GIVEN** that preflight fails or produces a degraded compaction diagnostic
- **WHEN** the gateway records the notifier poll outcome
- **THEN** unread inbox mail remains unread unless mailbox state is changed through an explicit mailbox operation
- **AND THEN** the failed preflight does not move or archive any mailbox message

### Requirement: Mail notifier clears context only for explicit compaction-error policy
Recoverable degraded chat context SHALL NOT by itself cause mail-notifier clean-context recovery.

When `context_error_policy=clear_context` is configured and the current degraded diagnostic is a recognized compaction error for the owning CLI tool, the notifier SHALL use clean-context prompt delivery before submitting the semantic mailbox notification prompt.

#### Scenario: Acceptance criteria

- **GIVEN** a case covered by this requirement
- **THEN** the applicable criteria below hold

When `context_error_policy=continue_current` is configured, the notifier SHALL use ordinary current-context delivery even if a recognized degraded compaction diagnostic is present, provided existing prompt-readiness and queue-admission gates pass.

When no recognized compaction-error diagnostic is present, `context_error_policy=clear_context` SHALL NOT clear context solely because generic current-error or degraded evidence exists.

#### Scenario: Default policy continues after Codex compaction error
- **GIVEN** a Codex TUI-backed gateway target is prompt-ready with a Codex-specific degraded compaction diagnostic
- **AND GIVEN** the notifier uses the default `context_error_policy=continue_current`
- **WHEN** a notifier poll finds eligible open inbox work and queue admission passes
- **THEN** the notifier submits the mailbox notification prompt through ordinary current-context delivery
- **AND THEN** it does not first send `/new`, `/clear`, or another context-reset signal

#### Scenario: Clear-context policy consumes recognized compaction error
- **GIVEN** a gateway target is prompt-ready with a recognized degraded compaction diagnostic for its owning CLI tool
- **AND GIVEN** the notifier is configured with `context_error_policy=clear_context`
- **WHEN** a notifier poll finds eligible open inbox work and queue admission passes
- **THEN** the notifier runs the supported clean-context workflow before submitting the mailbox notification prompt
- **AND THEN** notifier audit records that clean-context recovery was policy-selected

#### Scenario: Clear-context policy does not reset for generic error
- **GIVEN** a gateway target is prompt-ready with generic current-error evidence but no recognized compaction-error degraded diagnostic
- **AND GIVEN** the notifier is configured with `context_error_policy=clear_context`
- **WHEN** a notifier poll finds eligible open inbox work and queue admission passes
- **THEN** the notifier does not clear context solely because that generic error is visible
- **AND THEN** it either continues current-context delivery or records a non-compaction diagnostic according to the remaining readiness gates

### Requirement: Notifier audit records context policy decisions
Gateway notifier audit records SHALL include enough structured evidence to explain context policy behavior for each poll that reaches context preflight or prompt delivery.

#### Scenario: Acceptance criteria

- **GIVEN** a case covered by this requirement
- **THEN** the applicable criteria below hold

The audit evidence SHALL identify:

- the effective context-error policy,
- the effective pre-notification context action,
- whether compaction preflight was attempted,
- whether clean-context recovery was attempted,
- the owning CLI tool for any degraded diagnostic,
- the tool-scoped degraded error type when present,
- the recovery outcome or failure detail.

Audit outcomes SHALL NOT claim clean-context notification success unless a clean-context workflow actually completed and the mailbox notification prompt was accepted afterward.

#### Scenario: Audit records ordinary current-context decision
- **GIVEN** the notifier is configured with default context policies
- **AND GIVEN** eligible open inbox work is delivered through current-context prompt work
- **WHEN** a caller inspects notifier audit history
- **THEN** the audit evidence identifies `context_error_policy=continue_current`
- **AND THEN** it identifies `pre_notification_context_action=none`
- **AND THEN** it does not claim clean-context recovery

#### Scenario: Audit records policy-selected recovery failure
- **GIVEN** the notifier is configured to clear context for recognized compaction errors
- **AND GIVEN** clean-context recovery fails before the mailbox notification prompt is accepted
- **WHEN** the gateway records the notifier poll
- **THEN** notifier audit records the recovery failure detail
- **AND THEN** it does not report the mailbox notification prompt as successfully enqueued after clean-context recovery

### Requirement: Pre-notification compaction runs at most once per continuously eligible mail item
When `pre_notification_context_action=compact` is configured, the gateway mail notifier SHALL treat compaction as a one-shot preflight for each mail item's current eligibility stretch rather than as an action that repeats on every later notifier cycle.

#### Scenario: Acceptance criteria

- **GIVEN** a case covered by this requirement
- **THEN** the applicable criteria below hold

For this requirement, a mail item's eligibility stretch lasts only while that message satisfies the authoritative backend Inbox state for the notifier's current mode:

- in `any_inbox`, while the message remains an unarchived inbox item,
- in `unread_only`, while the message remains unread and unarchived in the inbox.

The notifier SHALL remember which currently eligible `message_ref` values have already triggered successful pre-notification compaction during their current eligibility stretch.

When a later notifier cycle sees only previously remembered eligible mail, the notifier MAY still enqueue or deliver the semantic mailbox wake-up prompt according to the existing readiness and queue-admission rules, but it SHALL NOT run another pre-notification compaction solely because that same eligible mail remains present.

When a later notifier cycle sees at least one newly eligible mail item that has not yet triggered compaction during its current eligibility stretch, the notifier SHALL run at most one additional compaction preflight for that cycle before continuing with ordinary notifier prompt behavior.

When backend observations confirm that a previously remembered mail item has stopped satisfying the mailbox state for the selected mode, the notifier SHALL forget that item's compaction state. A future re-entry into eligibility begins a new eligibility stretch.

This compaction bookkeeping SHALL remain separate from mailbox read state, prompt-dedup decisions, and `last_notified_digest`-style notification timing metadata.

#### Scenario: Unchanged any-inbox mail does not re-trigger compaction
- **GIVEN** the notifier mode is `any_inbox`
- **AND GIVEN** message `A` remains the same unarchived eligible inbox mail across multiple notifier cycles
- **AND GIVEN** `A` already triggered one successful pre-notification compaction during its current eligibility stretch
- **WHEN** a later notifier cycle runs while `A` is still eligible
- **THEN** the notifier does not run another pre-notification compaction solely because `A` is still present
- **AND THEN** any repeated wake-up prompt behavior follows the existing readiness and queue-admission rules without a second compaction for `A`

#### Scenario: Newly eligible mail causes one new compaction for the expanded set
- **GIVEN** the notifier has already recorded successful compaction for currently eligible message `A`
- **AND GIVEN** a later notifier cycle sees eligible messages `A` and `B`, where `B` has newly entered the eligible set
- **WHEN** the notifier prepares the next wake-up cycle
- **THEN** the notifier runs at most one additional pre-notification compaction for that cycle
- **AND THEN** it records that both `A` and `B` have now triggered compaction during their current eligibility stretch

#### Scenario: Unread-only eligibility reset allows a future fresh compaction
- **GIVEN** the notifier mode is `unread_only`
- **AND GIVEN** message `A` previously triggered one successful pre-notification compaction while unread and unarchived
- **AND GIVEN** `A` later becomes ineligible because it is no longer unread or no longer in Inbox
- **WHEN** `A` later becomes eligible again in a new eligibility stretch
- **THEN** the notifier may run one fresh pre-notification compaction for `A`
- **AND THEN** it does not treat the earlier eligibility stretch as permanent suppression

### Requirement: Gateway notifier renders sender-marked notification blocks at the requested placement
When the gateway notifier wakes a managed-agent target with one or more eligible unread mailbox messages whose canonical envelopes carry a non-null `notify_block`, the notifier prompt SHALL surface the `notify_block.text` of each rendered message at the position dictated by `notify_block.placement`.

#### Scenario: Acceptance criteria

- **GIVEN** a case covered by this requirement
- **THEN** the applicable criteria below hold

The notifier prompt template SHALL expose two slots:

- `{{NOTIFY_BLOCKS_PREPEND}}` — rendered before the existing `"You have mail in inbox."` opener,
- `{{NOTIFY_BLOCKS_APPEND}}` — rendered after the existing mailbox API summary and notifier appendix block.

For each eligible unread message whose canonical envelope is rendered, the notifier SHALL emit one entry into the slot matching `notify_block.placement`. Entries SHALL be ordered oldest-first within each slot to match existing notifier nomination ordering.

Each rendered entry SHALL include a sender-attribution prefix that names the canonical sender principal address and the rendered `notify_block.text`. The prefix SHALL make it visually clear that the rendered text is sender-supplied content, not Houmao-owned notifier guidance.

When no eligible unread message carries a non-null `notify_block`, both slots SHALL render as empty content and SHALL NOT emit empty section headers.

The notifier SHALL apply two size caps when rendering:

- a per-message cap, defaulting to 512 characters and matching the canonical envelope's stored cap,
- a per-prompt aggregate cap across all rendered blocks, defaulting to 2048 characters.

When the aggregate cap is reached, additional eligible blocks SHALL be summarized as `"+ N more sender notice(s) — open inbox to read"` rather than truncated mid-content.

#### Scenario: Single unread mail with prepend placement renders before the inbox opener
- **WHEN** the gateway notifier wakes a managed-agent target with exactly one eligible unread mailbox message whose canonical envelope sets `notify_block.text="continue current task"` and `notify_block.placement="prepend"`
- **AND WHEN** the configured verifier is `none` and `notify_block_auth_mode` is `permissive-log`
- **THEN** the rendered notifier prompt contains the text `"continue current task"` before the line `"You have mail in inbox."`
- **AND THEN** the rendered prompt names the canonical sender principal address as the source of that notice

#### Scenario: Append placement renders after the mailbox API summary
- **WHEN** the gateway notifier wakes a managed-agent target with exactly one eligible unread mailbox message whose canonical envelope sets `notify_block.text="re-run on official path"` and `notify_block.placement="append"`
- **THEN** the rendered notifier prompt contains the text `"re-run on official path"` after the mailbox API summary
- **AND THEN** the rendered prompt names the canonical sender principal address as the source of that notice

#### Scenario: Multiple notify blocks cluster by placement and respect aggregate cap
- **WHEN** the gateway notifier wakes a managed-agent target with five eligible unread mailbox messages whose canonical envelopes each carry a non-null `notify_block` with mixed placement values, where the cumulative rendered text exceeds the aggregate cap
- **THEN** prepend-placement entries appear together before the inbox opener and append-placement entries appear together after the mailbox API summary
- **AND THEN** entries beyond the aggregate cap are summarized as a `"+ N more sender notice(s) — open inbox to read"` line
- **AND THEN** entries are ordered oldest-first within each placement cluster

#### Scenario: No eligible notify_block content yields no extra slot output
- **WHEN** the gateway notifier wakes a managed-agent target with eligible unread mailbox messages that all have `notify_block=None`
- **THEN** the rendered notifier prompt contains no extra prepend or append section headers
- **AND THEN** the prompt shape matches the prior content-free notifier baseline

### Requirement: Gateway notifier verifies notify_auth through a pluggable verifier interface
The gateway notifier SHALL run a configurable verifier against each eligible message's `notify_auth` value before rendering its `notify_block` content.

The verifier interface SHALL accept the canonical message and its `notify_auth` value (which MAY be `None`) and SHALL return a structured outcome with fields `passed: bool`, `detail: str | None`, and `scheme: str` so notifier audit can record both the configured scheme and the per-message verification result.

#### Scenario: Acceptance criteria

- **GIVEN** a case covered by this requirement
- **THEN** the applicable criteria below hold

The system SHALL ship two built-in verifier implementations:

- `PermissiveVerifier` — always returns `passed=true`. This implementation is the default when `notify_block_auth_verifier=none` is configured. It records `scheme="none"` and a stable `detail` value indicating that no verification was performed.
- `SharedTokenVerifier` — compares `notify_auth.token` against a configured allowlist of shared-secret tokens. When the supplied token matches an allowlist entry, the verifier returns `passed=true` with `scheme="shared-token"`. When the token is missing, blank, or unrecognized, it returns `passed=false` with a `detail` value explaining the rejection without echoing the supplied token value.

Other reserved schemes (`hmac-sha256`, `jws`) SHALL remain rejected by the canonical envelope validator in this protocol version; no shipping verifier consumes them.

#### Scenario: PermissiveVerifier accepts every notify_block and reports skipped scheme
- **WHEN** the gateway notifier renders an eligible mailbox message with `notify_auth=None` and `notify_block_auth_verifier=none`
- **THEN** the verifier outcome records `passed=true`, `scheme="none"`, and a non-null `detail` value
- **AND THEN** the rendered notifier prompt includes the `notify_block.text`

#### Scenario: SharedTokenVerifier accepts an allowlisted token
- **WHEN** the gateway notifier renders an eligible mailbox message with `notify_auth.scheme="none"`, `notify_auth.token="bearer-xyz"`, and `notify_block_auth_verifier=shared-token` configured with `bearer-xyz` in the allowlist
- **THEN** the verifier outcome records `passed=true`, `scheme="shared-token"`, and a non-null `detail` value
- **AND THEN** the rendered notifier prompt includes the `notify_block.text`

#### Scenario: SharedTokenVerifier rejects an unrecognized token without echoing it
- **WHEN** the gateway notifier renders an eligible mailbox message with a `notify_auth.token` value not present in the allowlist and `notify_block_auth_verifier=shared-token` configured
- **THEN** the verifier outcome records `passed=false`, `scheme="shared-token"`, and a `detail` value that does not include the rejected token text

### Requirement: Gateway notifier trust posture is configurable through `notify_block_auth_mode`
The gateway notifier SHALL accept `permissive-log` and `required` for `notify_block_auth_mode`. It SHALL also let operators enable or disable `notify_block` rendering through `notify_block_render`.

#### Scenario: Acceptance criteria

- **GIVEN** a case covered by this requirement
- **THEN** the applicable criteria below hold

The gateway notifier SHALL accept a `notify_block_auth_mode` configuration value with two supported settings:

- `permissive-log` — the verifier runs and the result is captured in audit, but rendering proceeds regardless of the verification outcome. This is the default mode shipped in this change.
- `required` — the verifier runs and rendering proceeds only when the verification outcome reports `passed=true`. When `passed=false`, the notify_block content SHALL be suppressed from the rendered prompt and the audit row SHALL record the suppression.

The notifier SHALL also accept a `notify_block_render` configuration value with two supported settings:

- `enabled` — notify_block rendering proceeds per the rules above. This is the default.
- `disabled` — notify_block rendering is fully suppressed and audit rows record `rendered=false` with detail `"render disabled"`. The verifier SHALL still run when configured so audit captures consistent data.

#### Scenario: Permissive-log renders notify_block even when verification fails
- **WHEN** the gateway notifier configuration sets `notify_block_auth_mode=permissive-log` and `notify_block_auth_verifier=shared-token` with an empty allowlist
- **AND WHEN** an eligible mailbox message arrives with a non-null `notify_auth` whose token is not allowlisted
- **THEN** the rendered notifier prompt includes the `notify_block.text`
- **AND THEN** the audit row records `auth_outcome="failed"` for that message

#### Scenario: Required mode suppresses notify_block content on verification failure
- **WHEN** the gateway notifier configuration sets `notify_block_auth_mode=required` and `notify_block_auth_verifier=shared-token` with an empty allowlist
- **AND WHEN** an eligible mailbox message arrives with a non-null `notify_auth` whose token is not allowlisted
- **THEN** the rendered notifier prompt does not include the `notify_block.text` for that message
- **AND THEN** the audit row records `auth_outcome="failed"` and `rendered=false` for that message

#### Scenario: Disabled rendering suppresses notify_block content unconditionally
- **WHEN** the gateway notifier configuration sets `notify_block_render=disabled`
- **AND WHEN** an eligible mailbox message arrives with a non-null `notify_block` and `notify_auth.scheme="none"`
- **THEN** the rendered notifier prompt does not include the `notify_block.text`
- **AND THEN** the audit row records `rendered=false` with `auth_detail="render disabled"`

### Requirement: Gateway notifier audit rows record per-rendered-block verification outcomes
The gateway notifier audit record SHALL grow per-rendered-block entries that capture the verification outcome and rendered-content metadata for every eligible mailbox message whose canonical envelope carried a non-null `notify_block`.

#### Scenario: Acceptance criteria

- **GIVEN** a case covered by this requirement
- **THEN** the applicable criteria below hold

Each per-block audit entry SHALL include:

- `message_ref` — opaque message reference for the rendered message,
- `rendered: bool` — whether the rendered notifier prompt actually included this block's text,
- `auth_scheme: str` — verifier scheme name reported by the verifier outcome,
- `auth_outcome: "skipped" | "passed" | "failed"` — verification result, where `skipped` indicates the configured verifier was the permissive default and the message had no `notify_auth`,
- `auth_detail: str | None` — non-secret diagnostic for the verification outcome,
- `block_chars: int` — length of the rendered text in characters after truncation,
- `block_truncated: bool` — whether the per-message size cap truncated the rendered text.

Eligible messages whose canonical envelope had `notify_block=None` SHALL NOT generate per-block audit entries. The notifier SHALL continue to emit the existing per-poll audit summary for the entire wake-up cycle in addition to the new per-block entries.

#### Scenario: Audit rows record per-rendered-block verifier outcome
- **WHEN** the gateway notifier wakes a target with two eligible mailbox messages, one with `notify_block` populated and one without
- **AND WHEN** the configured verifier passes for the populated message
- **THEN** the per-poll audit row contains exactly one per-block entry for the populated message with `rendered=true`, `auth_outcome="skipped"` or `auth_outcome="passed"` depending on configured verifier, and the rendered `block_chars` value
- **AND THEN** the audit row does not contain a per-block entry for the message without `notify_block`

### Requirement: Gateway notifier has no Gemini prompt specialization
Gateway mail-notifier prompt rendering SHALL NOT contain Gemini-specific skill invocation, destination paths, or provider branches.

#### Scenario: Maintained notifier providers exclude Gemini
- **WHEN** notifier guidance is rendered for a maintained provider
- **THEN** it uses the applicable native skill guidance for that provider
- **AND THEN** no Gemini prompt branch is selectable
### Requirement: Both mail channels preserve periodic reminder semantics
Each enabled channel SHALL continue periodic reminders while mode-eligible inbox work remains, even when that work is unchanged. Duplicate suppression SHALL apply to overlapping attempts or repeated admission within one reminder cycle, not permanent per-message notification history. Body readiness and existing queue-admission gates SHALL coordinate both channels.

#### Scenario: Unchanged mail generates later reminders
- **WHEN** eligible offline or online work remains across configured reminder intervals
- **AND WHEN** body readiness and admission gates pass
- **THEN** later intervals can each generate a reminder without requiring a new message

#### Scenario: Simultaneous channel reminders respect body admission
- **WHEN** both channels have eligible work at the same time
- **THEN** reminders retain their channel and binding context
- **AND THEN** gateway admission prevents overlapping terminal mutations and preserves pending-input guards

### Requirement: Notifier channel and compaction state remain independent
A notifier prompt SHALL identify its selected channel and current gateway endpoint. Delivery SHALL not mark mail read or archived. Compaction eligibility SHALL remain distinct from prompt deduplication and metadata caching; changing canonical mail identity or evicting cached metadata SHALL not reset eligibility for unchanged mail.

#### Scenario: Online attachment does not reset offline compaction history
- **WHEN** an offline message remains eligible after the agent gains online mail
- **THEN** its existing one-shot compaction bookkeeping remains associated with the offline binding
- **AND THEN** later periodic reminders do not repeat compaction solely because the canonical address changed

### Requirement: Online notifier observes bounded metadata work
Online notifier cycles SHALL use bounded metadata/change queries and derived eligible views. They SHALL not fetch full bodies or scan all retained inbox/archive history to decide whether a reminder is due. Readiness refusal SHALL not discard synchronized work. Audit summaries SHALL identify bounded samples or lower bounds rather than claim an incomplete sample is the complete inbox.

#### Scenario: Large retained history does not trigger body scans
- **WHEN** the online notifier polls an account with a large archive and eligible inbox work
- **THEN** its requests and metadata transfer respect the configured cycle budget
- **AND THEN** no message body values are requested merely for notification

#### Scenario: Body is busy after metadata synchronization
- **WHEN** a cycle observes eligible mail but body admission refuses a reminder
- **THEN** it records the readiness outcome without marking the mail processed
- **AND THEN** later intervals can remind for the same unchanged work

### Requirement: Reminder deduplication remains cycle-scoped
The notifier SHALL permit periodic reminders for unchanged eligible work under change 01's channel contract. It SHALL prevent overlapping attempts and duplicate admission of the same owner/channel/binding cycle. For a Hermes TUI, the notifier SHALL retain the exact native admission while its accepted reminder is queued, active, or unresolved. Sync checkpoints SHALL describe observed mailbox changes, not notification delivery or processing acknowledgements.

#### Scenario: Unchanged online mail repeats at later intervals
- **WHEN** online mail remains eligible across reminder intervals and the body is ready
- **THEN** separate due cycles can each admit a reminder
- **AND THEN** restored sync state does not permanently suppress that mail

#### Scenario: Same cycle is retried after reconnect
- **WHEN** two attempts represent one already-admitted reminder cycle
- **THEN** no second pending wakeup is admitted for that cycle

#### Scenario: A Human Turn Races a Hermes Reminder

- **WHEN** a Hermes TUI passes the final readiness check and commits the reminder to its native queue
- **THEN** the notifier records native acceptance for that reminder cycle and observes its settlement
- **AND THEN** later polls do not submit a duplicate or overlapping reminder while that admission is unresolved
- **AND THEN** native acceptance does not mark mail read, processed, or archived
- **AND THEN** unchanged eligible mail can trigger a later due reminder after settlement

### Requirement: Online notifier work is fenced to its binding
Notifier work SHALL carry channel, binding ID, and revision authority through observation, admission, and pending dispatch. Detach/replacement SHALL invalidate superseded observations and requests that have not reached native handoff. A verified Hermes queue receipt establishes native handoff even before the reminder starts. Prompts SHALL supply the expected binding ID so an already-running round cannot silently operate on a replacement account.

#### Scenario: Replacement occurs before queued reminder dispatch
- **WHEN** a pending reminder belongs to an account that is detached or replaced
- **THEN** it is cancelled or rejected before body dispatch
- **AND THEN** the new account is not contacted because of the old reminder

#### Scenario: Hermes Has Accepted a Reminder Before Replacement

- **WHEN** the binding changes after Hermes accepts the old binding's queued reminder
- **THEN** the notifier retains its original receipt and does not issue a second copy
- **AND THEN** the admitted text remains bound to the old binding so it cannot operate on the replacement account

### Requirement: Sync recovery preserves compaction eligibility truth
Metadata cache eviction, checkpoint rebase, and credential refresh SHALL not by themselves reset one-shot compaction state for continuously eligible mail. Clearing that state SHALL require confirmed loss of eligibility or a different binding. Recovery SHALL revalidate known compaction entries in bounded batches when eligibility is uncertain.

#### Scenario: Cached entry is evicted and rediscovered
- **WHEN** a continuously eligible message leaves the metadata window and later reappears
- **THEN** its prior successful compaction remains remembered
- **AND THEN** periodic reminders can continue without another compaction for that eligibility stretch
### Requirement: Notifier Observes Backend Inbox Placement

The notifier SHALL use bounded observations of the backend's authoritative Inbox for eligible counts, compaction, and prompt content. Before native handoff it SHALL recheck current Inbox eligibility under the existing binding and readiness rules. Mail in backend Archive falls outside notifier work.

#### Scenario: Mail Archived at Delivery Is Outside the Notifier Inbox

- **WHEN** the bound backend files a blocked new message directly into Archive and the Inbox has no eligible items
- **THEN** the notifier records no eligible work and enqueues no reminder or compaction
- **AND THEN** the gateway leaves the archived message in its backend folder

#### Scenario: The Backend Moves Mail Before Queued Handoff

- **GIVEN** a reminder represents an Inbox message from a recent notifier observation
- **WHEN** the backend moves that message out of Inbox before dispatch
- **THEN** the gateway uses bounded backend evidence to omit that message from the reminder
- **AND THEN** it skips the reminder if no eligible work remains in it

#### Scenario: A Policy Revision Leaves Backend Inbox State Unchanged

- **WHEN** a backend policy revision leaves a message in Inbox with unchanged eligibility
- **THEN** the gateway observes the message under the selected notification mode and existing admission rules
- **AND THEN** the policy revision alone leaves any queued reminder and recorded compaction state intact

#### Scenario: Hermes Reminder Work Is Revalidated Before Native Submit

- **WHEN** a gateway-local pending reminder reaches dispatch for a Hermes TUI
- **THEN** the notifier revalidates Inbox eligibility and binding before the native submit
- **AND THEN** a later native queued status does not authorize a second handoff or change mailbox placement
### Requirement: Supported Managed Runtimes Configure Gateway Mail Notifiers Through Dedicated HTTP Routes
The system SHALL provide a gateway-owned mail notifier capability for each configured mail channel through dedicated HTTP routes served by the gateway sidecar.

That notifier surface SHALL include:

- `PUT /v1/mail-notifier/{channel}` to enable or reconfigure notifier behavior,
- `GET /v1/mail-notifier/{channel}` to inspect notifier configuration and runtime status,
- `DELETE /v1/mail-notifier/{channel}` to disable notifier behavior.

#### Scenario: Acceptance criteria

- **GIVEN** a case covered by this requirement
- **THEN** the applicable criteria below hold

Notifier configuration SHALL include at minimum:

- whether notifier is enabled,
- the unread-mail polling interval in seconds,
- the effective notification mode,
- the effective appendix text as a string, defaulting to the empty string.

If the selected channel has no configured binding, notifier enablement SHALL fail explicitly rather than silently enabling a broken poll loop.

The gateway SHALL determine notifier support from two inputs:

- the selected channel binding published in the runtime-owned session manifest referenced by the attach contract's `manifest_path`,
- the current actionable mailbox state derived from that durable mailbox binding.

The gateway SHALL continue using the manifest as the durable mailbox capability source and SHALL NOT introduce a second persisted mailbox-capability flag in gateway-owned attach or notifier state.

For tmux-backed sessions, current mailbox actionability SHALL be evaluated from runtime-owned validation of the manifest-backed mailbox binding rather than from mailbox-specific `AGENTSYS_MAILBOX_*` projection in the owning tmux session environment.

A manifest for a retired manual adoption SHALL confer no notifier authority, even when the channel binding remains actionable or the notifier was previously enabled.

If that manifest pointer is missing, unreadable, unparsable, or its launch plan has no binding for the selected channel, enabling notifier behavior SHALL fail explicitly and SHALL leave notifier inactive.

If the manifest exposes durable mailbox capability but the resulting mailbox binding cannot be validated as actionable for notifier work, notifier enablement SHALL fail explicitly and SHALL leave notifier inactive.

When a caller omits `appendix_text` from `PUT /v1/mail-notifier/{channel}`, the gateway SHALL preserve the currently stored appendix text unchanged.

When a caller provides non-empty `appendix_text`, the gateway SHALL replace the stored appendix text with that exact string.

When a caller provides `appendix_text=""`, the gateway SHALL clear the stored appendix text.

`DELETE /v1/mail-notifier/{channel}` SHALL disable polling without erasing the stored appendix text.

The channel SHALL be explicit and SHALL be `offline` or `online`. Each channel SHALL keep its own configuration, appendix, polling observations, compaction eligibility, and audit scope. Changing one channel SHALL preserve the other. Mailbox binding discovery SHALL use the current revision-owned runtime state rather than process environment snapshots.

#### Scenario: Mail notifier is enabled with an explicit interval
- **WHEN** a caller sends `PUT /v1/mail-notifier/{channel}` with `enabled=true` and `interval_seconds=60`
- **THEN** the gateway stores that notifier configuration durably
- **AND THEN** subsequent notifier status reads report notifier as enabled with the configured interval

#### Scenario: Mail notifier can be disabled explicitly
- **WHEN** a caller sends `DELETE /v1/mail-notifier/{channel}` for a gateway-managed session whose notifier is enabled
- **THEN** the gateway disables further notifier polling for that session
- **AND THEN** subsequent notifier status reads report notifier as disabled

#### Scenario: Mail notifier enablement fails for a session without mailbox support
- **WHEN** a caller attempts to enable the mail notifier for a gateway-managed session whose launch plan has no binding for the selected channel
- **THEN** the gateway rejects that notifier enablement explicitly
- **AND THEN** it does not claim that notifier polling is active for that session

#### Scenario: Mail notifier enablement fails when manifest-backed capability discovery is unavailable
- **WHEN** a caller attempts to enable the mail notifier for a gateway-managed session whose attach contract lacks a readable runtime-owned session manifest
- **THEN** the gateway rejects that notifier enablement explicitly
- **AND THEN** it does not treat any gateway-owned attach or notifier artifact as a substitute mailbox-capability source

#### Scenario: Tmux-backed late registration becomes notifier-ready after durable binding validation
- **WHEN** a tmux-backed managed session has a durable mailbox binding in its manifest
- **AND WHEN** runtime-owned mailbox validation reports that binding as actionable for notifier work
- **THEN** the gateway treats notifier support as available for that session without requiring provider relaunch or mailbox-specific tmux env refresh
- **AND THEN** notifier enablement may proceed using that durable-plus-validated mailbox contract

#### Scenario: Retired Adoption Does Not Dispatch Mail Wakeups
- **WHEN** notifier enablement or a poll targets a retired adopted runtime with a previously actionable mailbox binding
- **THEN** Houmao refuses the target without polling or submitting a wakeup
- **AND THEN** it preserves the mailbox contents and retained notifier configuration

#### Scenario: Durable mailbox presence without actionable validation rejects notifier enablement
- **WHEN** a tmux-backed managed session has a durable mailbox binding in its manifest
- **AND WHEN** runtime-owned mailbox validation fails or required transport-local prerequisite material is unavailable for notifier work
- **THEN** the gateway rejects notifier enablement explicitly
- **AND THEN** notifier status reports that the session is not yet actionable for notifier work

#### Scenario: Omitted appendix preserves stored notifier appendix
- **WHEN** a caller has previously stored non-empty `appendix_text`
- **AND WHEN** the caller sends `PUT /v1/mail-notifier/{channel}` without an `appendix_text` field
- **THEN** the gateway preserves the previously stored appendix text unchanged
- **AND THEN** subsequent `GET /v1/mail-notifier/{channel}` responses return that preserved appendix text

#### Scenario: Provided appendix replaces stored notifier appendix
- **WHEN** a caller sends `PUT /v1/mail-notifier/{channel}` with non-empty `appendix_text`
- **THEN** the gateway stores that exact appendix text in notifier state
- **AND THEN** subsequent `GET /v1/mail-notifier/{channel}` responses return the updated appendix text

#### Scenario: Empty appendix clears stored notifier appendix
- **WHEN** a caller sends `PUT /v1/mail-notifier/{channel}` with `appendix_text=""`
- **THEN** the gateway clears the stored appendix text
- **AND THEN** subsequent `GET /v1/mail-notifier/{channel}` responses return `appendix_text=""`

#### Scenario: Disable preserves notifier appendix state
- **WHEN** a caller stores non-empty `appendix_text` and later sends `DELETE /v1/mail-notifier/{channel}`
- **THEN** the gateway disables notifier polling
- **AND THEN** later `GET /v1/mail-notifier/{channel}` responses still return the previously stored appendix text

### Requirement: Gateway notifier prompts use public native mailbox entrypoints

With both managed-agent routing siblings installed, a notifier prompt SHALL direct the agent to `houmao-agent-entrypoint` using the tool's native skill interface. It SHALL supply the processing route, current gateway base URL, selected `offline` or `online` channel, and current expected binding ID. It SHALL keep private skill files and protected child lookups out of the prompt.

#### Scenario: Codex notifier prompt uses a native installed-skill trigger

- **WHEN** the gateway renders a wake-up prompt for a mailbox-enabled Codex session with installed Houmao mailbox skills
- **THEN** the prompt uses Codex-native installed-skill invocation for `houmao-agent-entrypoint process-emails-via-gateway`
- **AND THEN** it does not mention `skills/mailbox/.../SKILL.md` or copied project-local skill paths

#### Scenario: Claude notifier prompt avoids project-local skill-document paths

- **WHEN** the gateway renders a wake-up prompt for a mailbox-enabled Claude session with installed Houmao mailbox skills
- **THEN** the prompt directs Claude to use the installed public `houmao-agent-entrypoint` through the native Claude skill surface
- **AND THEN** it does not mention `skills/.../SKILL.md` as the operational contract for that round

#### Scenario: Hermes opens the public mailbox entrypoint

- **WHEN** a managed Hermes session has both public skill siblings and receives a notifier prompt
- **THEN** the prompt instructs Hermes to load `houmao-agent-entrypoint` with `skill_view` and select `process-emails-via-gateway` with the current gateway URL, channel, and expected binding ID
- **AND THEN** it leaves the protected child to delegation through `houmao-shared-routines` after verified self
- **AND THEN** it identifies `agent-email-comms` as the public entrypoint route for ordinary mail outside the notified round

#### Scenario: An incomplete skill installation uses the selected mailbox API

- **WHEN** either required public skill sibling is missing from the target session
- **THEN** the prompt uses the supported mailbox API fallback for the supplied gateway URL, channel, and expected binding ID
- **AND THEN** it omits native skill lookup and makes no claim that the protected routine is available

### Requirement: Deferred Mail Notifier Channels Wake Promptly on Idle Transitions

When a mail-notifier poll observes mode-eligible open mail and defers with `busy_skip`, the gateway SHALL record an in-memory pending-wakeup state for that channel. Upon idle transition under open admission, the gateway SHALL wake the notifier promptly to re-verify live mailbox state and dispatch ahead of low-priority reminders without waiting a full poll interval, preserving transport unread truth, binding fences, and cycle deduplication.

#### Scenario: Busy-Skipped Mail Delivers Immediately Upon Turn Completion Ahead of Overdue Reminders

- **WHEN** an online or offline mail-notifier poll records `busy_skip` for eligible inbox mail during an active turn
- **AND WHEN** that active turn finishes while an overdue repeating gateway reminder is also waiting
- **THEN** the gateway wakes the mail notifier promptly upon returning to idle, re-verifies live eligible mail from the selected mailbox transport, and dispatches the mail notification before the overdue reminder can run
- **AND THEN** if live re-verification finds the inbox is now empty, the gateway clears the pending-wakeup flag and releases the idle slot to waiting reminders

#### Scenario: Disabling Notifier or Replacing Binding Clears Pending Wakeup

- **WHEN** a channel has a pending deferred-mail wakeup and the caller disables that channel's notifier or replaces its mailbox binding before idle transition
- **THEN** the gateway clears the stale pending-wakeup state and does not dispatch a notification for the retired configuration or binding
