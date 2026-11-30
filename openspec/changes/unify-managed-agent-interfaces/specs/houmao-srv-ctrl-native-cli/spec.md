# Spec Delta

## MODIFIED Requirements

### Requirement: `houmao-mgr agents gateway` exposes gateway lifecycle and gateway-mediated request commands

`houmao-mgr` SHALL expose scoped gateway lifecycle and raw gateway-specific controls. The canonical verbatim prompt and interrupt leaves SHALL be `control prompt` and `control interrupt` on the selected or verified-self scope.

#### Scenario: Gateway operations are exposed

- **WHEN** a caller chooses the scoped gateway family
- **THEN** the family provides attach, detach, status, raw keys and notifier controls, while help routes prompt and interrupt intent to control

#### Scenario: Gateway prompt and interrupt select live routes

- **WHEN** a caller selects control prompt or interrupt
- **THEN** the manager dispatches the typed operation under its own authorization and documents immediate and queued semantics

#### Scenario: Gateway keys and notifier select dedicated controls

- **WHEN** a caller uses `agents gateway send-keys` or `mail-notifier`
- **THEN** `send-keys` uses live raw control input without queueing, prompt-readiness gating, or busy gating
- **AND THEN** `mail-notifier` uses the live gateway notifier control instead of foreground managed-agent mail

#### Scenario: Operator attaches a gateway through the native `agents gateway` tree

- **WHEN** an operator runs `houmao-mgr agents gateway attach --agent-id abc123`
- **THEN** `houmao-mgr` resolves that managed agent through the supported authority for that target
- **AND THEN** the command attaches or reuses the live gateway for that managed agent

#### Scenario: Operator submits a gateway-controlled prompt through the native `agents gateway` tree

- **WHEN** an operator runs `houmao-mgr agents single --agent-id abc123 control prompt --text TEXT`
- **THEN** the selected agent’s authorized control route admits the operation with its declared dispatch policy and the manager verifies the endpoint internally

#### Scenario: Operator submits raw control input through the native `agents gateway` tree

- **WHEN** an operator runs `houmao-mgr agents gateway send-keys --agent-id abc123 --sequence "/model<[Enter]>"`
- **THEN** `houmao-mgr` delivers that request through the managed agent's dedicated live gateway raw control-input path
- **AND THEN** the command does not reinterpret that raw control input as a queued semantic prompt request

#### Scenario: Operator enables mail notifier through the native `agents gateway` tree

- **WHEN** an operator runs `houmao-mgr agents gateway mail-notifier enable --agent-id abc123 --interval-seconds 60`
- **THEN** `houmao-mgr` delivers that request through the managed agent's live gateway mail-notifier control path
- **AND THEN** the command does not require the operator to discover or address the gateway listener endpoint directly

#### Scenario: Ordinary prompt guidance points operators to the transport-neutral path by default

- **WHEN** an agent asks which surface submits a verbatim native turn
- **THEN** the documented command is `control prompt` with the explicit target and supported dispatch policy
- **AND** a wrapped work request remains under `work submit`

### Requirement: `houmao-mgr agents mail` exposes pair-native mailbox follow-up commands

`houmao-mgr` SHALL expose managed-agent mailbox discovery and follow-up under `agents single ... email` and `agents self email`. It SHALL resolve mailbox execution from the selected managed-agent authority.

#### Scenario: Scoped mail exposes discovery and lifecycle operations

- **WHEN** a caller selects `agents single ... email` or `agents self email`
- **THEN** the scope exposes `resolve-live`, `status`, `list`, `peek`, `read`, `send`, `post`, `reply`, `mark`, `move`, and `archive`
- **AND THEN** `resolve-live` returns machine-readable mailbox binding and live gateway discovery data

#### Scenario: Scoped selection follows the chosen identity

- **WHEN** a caller runs a scoped mail command
- **THEN** `agents single` requires `--agent-id` or `--agent-name` before `mail` and preserves that explicit target inside another managed session
- **AND THEN** `agents self` uses the verified current runtime, including its owning tmux session or a supported runtime-owned locator and native authority
- **AND THEN** self targeting fails when managed authority cannot be verified

#### Scenario: The CLI selects mailbox authority for the resolved agent

- **WHEN** a command has resolved the managed agent
- **THEN** pair-managed targets use pair-owned mail authority
- **AND THEN** local targets use verified manager-owned or gateway-backed execution when available
- **AND THEN** verified local execution does not require prompting the agent to interpret mailbox instructions
- **AND THEN** the caller does not have to discover or call a gateway endpoint

#### Scenario: TUI fallback preserves uncertainty

- **WHEN** a local live-TUI target lacks verified direct or gateway authority for an ordinary mailbox action such as `list`, `send`, `reply`, or `archive`
- **THEN** the CLI may use TUI-mediated submission but reports an non-authoritative submission result instead of claiming mailbox success
- **AND THEN** operator-origin `post` fails explicitly without verified manager-owned, pair-owned, or gateway-backed mail authority and never uses TUI submission

#### Scenario: Mailbox mutations and notifier controls require a channel

- **WHEN** a caller runs a mail lifecycle operation or notifier control
- **THEN** the command requires `--channel offline|online` and rejects missing input without inferring it from canonical mail precedence
- **AND THEN** only summary `email status` and `resolve-live` return both channels without a selection

#### Scenario: Same-session resolve-live succeeds without explicit selectors

- **WHEN** an operator or projected skill runs `houmao-mgr agents self email resolve-live` inside the owning managed tmux session
- **AND WHEN** that tmux session publishes valid manifest-first discovery metadata
- **THEN** `houmao-mgr` resolves the current managed agent through that tmux-local discovery contract
- **AND THEN** the command returns the current mailbox binding and any live gateway discovery data without requiring `--agent-id` or `--agent-name`

#### Scenario: Explicit selector wins over same-session discovery

- **WHEN** an operator runs `houmao-mgr agents single --agent-name alice email status` from inside a different managed tmux session
- **THEN** `houmao-mgr` targets the explicitly selected managed agent
- **AND THEN** the command does not silently replace that explicit target with the caller's current session

#### Scenario: Outside-tmux mail discovery fails without explicit selectors

- **WHEN** an operator runs `houmao-mgr agents self email resolve-live` outside tmux
- **AND WHEN** the caller has no verified managed runtime authority
- **THEN** the command fails explicitly
- **AND THEN** it does not guess a managed-agent target from cwd, gateway listener bindings, or ambient shell state

#### Scenario: Local mail list uses manager-owned direct mailbox execution

- **WHEN** an operator runs `houmao-mgr agents single --agent-name alice email list --channel offline`
- **AND WHEN** `alice` resolves to local managed-agent authority on the current host
- **THEN** `houmao-mgr` performs mailbox follow-up through manager-owned local mail authority
- **AND THEN** the command does not require prompting the target agent to interpret mailbox instructions for that ordinary mailbox list

#### Scenario: Local live-TUI send without verified direct authority returns submission-only fallback

- **WHEN** an operator runs `houmao-mgr agents single --agent-name alice email send --channel offline --to bob@houmao.localhost --subject "..." --body-content "..."`
- **AND WHEN** `alice` resolves to a local live-TUI managed-agent target
- **AND WHEN** verified manager-owned or gateway-backed mail execution is unavailable for that action
- **THEN** `houmao-mgr` returns a non-authoritative submission result for that mailbox request
- **AND THEN** the command does not claim verified mailbox success solely from TUI transcript recovery

#### Scenario: Local live-TUI post without verified authority fails explicitly

- **WHEN** an operator runs `houmao-mgr agents single --agent-name alice email post --channel offline --subject "..." --body-content "..."`
- **AND WHEN** `alice` resolves to a local live-TUI managed-agent target
- **AND WHEN** verified manager-owned or gateway-backed mail execution is unavailable for that action
- **THEN** the command fails explicitly instead of returning a submission-only mailbox result
- **AND THEN** it does not ask the target agent to impersonate `HOUMAO-operator@houmao.localhost`

#### Scenario: Pair-managed target still uses pair-owned mail authority

- **WHEN** an operator runs `houmao-mgr agents single --agent-id abc123 email post --channel offline --subject "..." --body-content "..."`
- **AND WHEN** `abc123` resolves through pair authority
- **THEN** `houmao-mgr` dispatches that mailbox action through the supported pair-owned mail authority
- **AND THEN** the operator does not need to discover or address the pair-owned gateway endpoint directly

#### Scenario: A Detached Hermes Tool Resolves and Uses Its Own Mailbox

- **WHEN** an authorized tool of a current managed Hermes TUI or service runs `agents self email resolve-live` outside tmux
- **THEN** the command reports the current agent's mailbox binding and available gateway discovery data without explicit selectors
- **AND THEN** its supported follow-up operations use the selected binding and the established self authorization

### Requirement: `houmao-mgr` renders expected mailbox-related operator failures without Python tracebacks

Expected operator-facing mailbox-management and gateway notifier failures SHALL produce explicit CLI errors and a non-zero exit without a Python traceback.

#### Scenario: Mailbox error formatting covers every named command

- **WHEN** an expected Click usage, manifest/runtime readiness, or gateway readiness failure reaches the root wrapper
- **THEN** offline `join`, `leave`, and `status` under `agents single ... mailbox offline`, scoped `agents self email`, and selected-agent `gateway mail-notifier status|enable|disable` all retain non-zero exit behavior
- **AND THEN** the CLI surfaces the explicit failure reason without claiming success

#### Scenario: Joined mailbox registration failure renders as a clean CLI error

- **WHEN** an operator runs `houmao-mgr agents single --agent-name alice mailbox offline join --mailbox-root /tmp/shared-mail`
- **AND WHEN** the command fails with an expected operator-facing mailbox-registration error
- **THEN** `houmao-mgr` exits non-zero
- **AND THEN** stderr reports the failure as clean CLI error text without a Python traceback

#### Scenario: Gateway mail-notifier enable failure renders as a clean CLI error

- **WHEN** an operator runs `houmao-mgr agents single --agent-name alice gateway mail-notifier enable --channel offline --interval-seconds 60`
- **AND WHEN** the command fails with an expected operator-facing gateway notifier readiness error
- **THEN** `houmao-mgr` exits non-zero
- **AND THEN** stderr reports the failure as clean CLI error text without a Python traceback

### Requirement: `houmao-mgr agents turn` exposes managed headless turn commands

The scoped `turn` family SHALL provide headless turn status, events, stdout and stderr. Headless submission SHALL use `control prompt`, whose receipt supplies the qualified turn reference. Saved turn artifacts SHALL remain accessible under existing generation and authority rules.

#### Scenario: Operator submits a managed headless turn through the native `agents turn` tree

- **WHEN** an operator submits a supported prompt to a headless target
- **THEN** the control receipt provides the applicable native turn reference for subsequent `turn status`, `events`, `stdout` or `stderr`

#### Scenario: TUI-backed agent rejects native headless turn submission

- **WHEN** a TUI target lacks persisted headless turn artifacts or a requested headless execution override
- **THEN** the operation reports an unsupported capability while qualified native prompt submission remains available

### Requirement: Server-backed managed-agent commands accept passive server pair authorities

`houmao-mgr` server-backed managed-agent command paths SHALL accept `houmao-passive-server` as a supported pair authority and SHALL resolve their managed client through the pair-authority factory.

This SHALL cover the scoped `agents` commands, including email and retained turn inspection whenever those commands are operating through an explicit pair authority instead of a resumed local controller.

#### Scenario: Managed-agent summary inspection works through a passive server

- **WHEN** an operator runs `houmao-mgr agents state --agent-id abc123 --port 9891`
- **AND WHEN** the addressed pair authority identifies `houmao-passive-server`
- **THEN** `houmao-mgr` returns the managed-agent summary view for `abc123`
- **AND THEN** the command does not fail only because the selected pair authority is passive

#### Scenario: Headless turn submission works through a passive server

- **WHEN** an operator runs `houmao-mgr agents single --agent-id abc123 control prompt --text "..." `
- **AND WHEN** the addressed pair authority identifies `houmao-passive-server`
- **THEN** `houmao-mgr` submits the turn through the passive server
- **AND THEN** the command returns the accepted turn identity needed for later inspection

### Requirement: `houmao-mgr mailbox messages` reports structural mailbox message inspection

`houmao-mgr mailbox messages list` and `get` SHALL inspect the structure of one filesystem mailbox root and one selected address. Participant-local follow-up state SHALL use a supported scope.

#### Scenario: Structural inspection reports canonical and projection metadata

- **WHEN** a caller inspects messages for the selected address
- **THEN** the command may show message and thread identity, projection folder and path, canonical path, sender and recipient metadata, body, headers, and attachments
- **AND THEN** its output omits mutable participant-local fields such as `read`, `starred`, `archived`, and `deleted`

#### Scenario: Read state uses an actor-scoped command

- **WHEN** a caller needs participant-local read or unread state
- **THEN** the supported surface is actor-scoped mail, such as `houmao-mgr agents self email ...`, or a future explicitly address-scoped state surface

#### Scenario: Root mailbox message list omits participant-local view-state flags

- **WHEN** an operator runs `houmao-mgr mailbox messages list --mailbox-root /tmp/shared-mail --address alice@agents.localhost`
- **THEN** the command returns structural message summaries for the selected address projection
- **AND THEN** each message summary may include fields such as `message_id`, `thread_id`, `subject`, `sender_address`, `folder`, `projection_path`, and `canonical_path`
- **AND THEN** the payload does not include `read`, `starred`, `archived`, or `deleted`

#### Scenario: Root mailbox message get omits participant-local view-state flags

- **WHEN** an operator runs `houmao-mgr mailbox messages get --mailbox-root /tmp/shared-mail --address alice@agents.localhost --message-id msg-123`
- **THEN** the command returns canonical message details together with the selected address projection metadata
- **AND THEN** the payload may include sender, recipients, headers, body content, attachments, `folder`, and `projection_path`
- **AND THEN** the payload does not claim a single authoritative participant-local read, starred, archived, or deleted state

### Requirement: Native managed-agent local resume failures render as clean CLI errors

Native `houmao-mgr agents` commands SHALL report expected local realm-controller resume or recovery failures as explicit CLI errors without Python tracebacks.

#### Scenario: Local resume failures use clean CLI errors

- **WHEN** registry-first discovery resolves a local target for `stop`, `prompt`, `interrupt`, or `relaunch` and controller resume or recovery fails with an expected runtime-domain error
- **THEN** the CLI prints a clean error
- **AND THEN** commands without a degraded-recovery contract also report stale or unusable tmux authority as a clean error

#### Scenario: Lifecycle commands attempt broken-authority recovery first

- **WHEN** `stop` or `relaunch` encounters degraded-active or stale-active authority
- **THEN** the CLI attempts the supported recovery path before reporting a contextual CLI error
- **AND THEN** a `stop` failure includes known target context and exact supported follow-up commands when available

#### Scenario: Degraded active local stop succeeds without traceback

- **WHEN** an operator runs `houmao-mgr agents stop --agent-name alice`
- **AND WHEN** registry-first local discovery resolves managed agent `alice`
- **AND WHEN** local tmux inspection shows that the tmux session still exists but the contractual primary surface is missing
- **THEN** `houmao-mgr` uses degraded-active recovery instead of exiting on the first resume failure
- **AND THEN** the stop result is rendered without a Python traceback

#### Scenario: Stale active local stop succeeds without traceback

- **WHEN** an operator runs `houmao-mgr agents stop --agent-name alice`
- **AND WHEN** registry-first local discovery resolves managed agent `alice`
- **AND WHEN** local tmux inspection shows that the recorded tmux session no longer exists
- **THEN** `houmao-mgr` uses stale-active recovery instead of exiting on the first resume failure
- **AND THEN** the stop result is rendered without a Python traceback

#### Scenario: Local stop recovery failure includes guidance instead of traceback

- **WHEN** an operator runs `houmao-mgr agents stop --agent-id agent-123`
- **AND WHEN** registry-first local discovery resolves that managed agent
- **AND WHEN** local stop recovery fails with an expected realm-controller runtime-domain error
- **THEN** `houmao-mgr` exits non-zero
- **AND THEN** stderr reports the failure as explicit CLI error text for that managed agent
- **AND THEN** stderr includes a supported follow-up command for inspection, cleanup, retry, or recovery when one can be derived
- **AND THEN** stderr does not include a Python traceback

#### Scenario: Local prompt target runtime failure still renders as CLI error text

- **WHEN** an operator runs `houmao-mgr agents single --agent-id agent-123 control prompt --text "hello"`
- **AND WHEN** registry-first local discovery resolves that managed agent
- **AND WHEN** local controller resume fails with an expected realm-controller runtime-domain error
- **THEN** `houmao-mgr` exits non-zero
- **AND THEN** stderr reports the failure as explicit CLI error text for that managed agent
- **AND THEN** stderr does not include a Python traceback

### Requirement: `houmao-mgr` headless prompt commands expose request-scoped execution override flags

The scoped `control prompt` command SHALL accept `--model` and `--reasoning-level` for qualified headless targets. It SHALL apply overrides to the selected turn and dispatch policy only, and reject unsupported target effects.

#### Scenario: Override requests preserve inherited fields

- **WHEN** a caller provides either execution override
- **THEN** the CLI constructs `execution.model` with only supplied subfields so launch-resolved defaults can supply the remainder
- **AND THEN** the one scoped `control prompt` operation returns the available turn reference for either supported dispatch policy

#### Scenario: Execution flags fail when unsupported

- **WHEN** a caller supplies execution overrides to `control prompt`
- **THEN** the CLI resolves the target before dispatch and rejects the flags on TUI-backed targets with a clear error

#### Scenario: Reasoning level validation permits backend-specific ranges

- **WHEN** a caller supplies `--reasoning-level`
- **THEN** the CLI rejects a negative value and does not impose a portable `1..10` upper bound

#### Scenario: Managed headless turn submit accepts both execution flags

- **WHEN** an operator runs `houmao-mgr agents single --agent-id abc123 control prompt --text "review this" --model gpt-5.4-mini --reasoning-level 3`
- **THEN** `houmao-mgr` submits the managed headless turn successfully
- **AND THEN** the request includes `execution.model.name = "gpt-5.4-mini"` and `execution.model.reasoning.level = 3`

#### Scenario: Transport-neutral prompt forwards partial execution override for a headless target

- **WHEN** an operator runs `houmao-mgr agents single --agent-id abc123 control prompt --text "review this" --reasoning-level 12`
- **AND WHEN** the resolved managed agent is headless
- **THEN** `houmao-mgr` submits that prompt through the selected target’s control prompt operation
- **AND THEN** the request includes only the partial execution override for reasoning level `12`

#### Scenario: Gateway prompt rejects execution override for a TUI target

- **WHEN** an operator runs `houmao-mgr agents single --agent-id abc123 control prompt --text "review this" --model gpt-5.4-mini`
- **AND WHEN** the resolved managed agent is TUI-backed
- **THEN** `houmao-mgr` fails that command clearly
- **AND THEN** it does not silently send a TUI gateway prompt while dropping the requested model override

#### Scenario: Negative reasoning-level flag is rejected clearly

- **WHEN** an operator runs `houmao-mgr agents single --agent-id abc123 control prompt --text "review this" --reasoning-level -1`
- **THEN** `houmao-mgr` rejects that input clearly
- **AND THEN** the CLI does not construct or send an invalid request payload

### Requirement: `houmao-mgr agents mail post` defaults to operator mailbox replies

`agents single ... email post` SHALL accept and default `--reply-policy` to `operator_mailbox`. It SHALL also accept `none` and document `operator_mailbox` as the default.

#### Scenario: Reply policy controls operator-origin message handling

- **WHEN** an operator posts a message
- **THEN** the default or explicit `operator_mailbox` permits later replies to `HOUMAO-operator@houmao.localhost`
- **AND THEN** explicit `none` creates a no-reply message and replies against that message fail explicitly

#### Scenario: Omitted CLI reply policy creates a reply-enabled operator-origin post

- **WHEN** an operator runs `houmao-mgr agents single --agent-name alice email post --channel offline --subject "..." --body-content "..."` without `--reply-policy`
- **THEN** `houmao-mgr` dispatches the post with reply policy `operator_mailbox`
- **AND THEN** the resulting operator-origin message accepts replies to `HOUMAO-operator@houmao.localhost`

#### Scenario: Explicit CLI no-reply policy remains supported

- **WHEN** an operator runs `houmao-mgr agents single --agent-name alice email post --channel offline --subject "..." --body-content "..." --reply-policy none`
- **THEN** `houmao-mgr` dispatches the post with reply policy `none`
- **AND THEN** a later reply against that operator-origin message is rejected explicitly

#### Scenario: CLI help reflects the new default

- **WHEN** an operator reads help for `houmao-mgr agents single ... email post`
- **THEN** the `--reply-policy` option reports `operator_mailbox` as the default
- **AND THEN** it still lists `none` as the no-reply opt-out value

### Requirement: `houmao-mgr agents mail` exposes mailbox lifecycle commands

Scoped `agents single` and `agents self` email commands SHALL provide lifecycle controls for the selected mailbox. Result reporting SHALL distinguish verified execution from non-authoritative fallback submission.

#### Scenario: Scoped mail exposes its lifecycle operations

- **WHEN** an operator opens the mail family
- **THEN** it includes `resolve-live`, `status`, `list`, `peek`, `read`, `send`, `post`, `reply`, `mark`, `move`, and `archive`
- **AND THEN** `list` accepts a mailbox box and defaults to the inbox

#### Scenario: Reading and replying record only the applicable changes

- **WHEN** a caller retrieves or replies to one message
- **THEN** `peek` retrieves it without marking it read, while `read` retrieves it and marks it read
- **AND THEN** a successful `reply` marks the replied message answered

#### Scenario: Lifecycle commands update selected messages

- **WHEN** a caller changes message state
- **THEN** `mark` explicitly sets supported fields such as `read` and `answered`, `move` transfers selected messages among supported mailbox boxes, and `archive` is the shortcut for marking selected processed mail archived

#### Scenario: Lifecycle and notifier requests use an explicit channel

- **WHEN** a caller runs a mail lifecycle operation or notifier control
- **THEN** the command requires `--channel offline|online` and rejects omission without inferring from canonical mail precedence
- **AND THEN** only summary `email status` and `resolve-live` return both channels without selection

#### Scenario: Operator archives selected mail from the CLI

- **WHEN** an operator runs `houmao-mgr agents single ... email archive --channel offline` with one or more message refs
- **THEN** the command resolves the target mailbox binding through the supported managed-agent selector contract
- **AND THEN** it archives the selected messages through the live gateway or manager-owned fallback surface

#### Scenario: CLI peek does not mark a message read

- **WHEN** an operator runs `houmao-mgr agents single ... email peek --channel offline --message-ref <ref>`
- **THEN** the command returns the selected message content
- **AND THEN** the selected message is not marked read merely because of that peek operation

#### Scenario: CLI read marks a message read

- **WHEN** an operator runs `houmao-mgr agents single ... email read --channel offline --message-ref <ref>`
- **THEN** the command returns the selected message content
- **AND THEN** the selected message is marked read for the target mailbox principal

### Requirement: Native gateway mail-notifier CLI configures notification mode

Scoped `gateway mail-notifier enable` SHALL accept the mode `any_inbox` or `unread_only` and optional `--appendix-text`. Notifier `status` and `enable` results SHALL show the effective mode and `appendix_text` returned by the gateway.

#### Scenario: Notifier enable sends the selected mode and appendix

- **WHEN** a caller enables a notifier
- **THEN** the CLI sends `any_inbox` when mode is omitted and `unread_only` when requested
- **AND THEN** an omitted `--appendix-text` leaves the request field absent so the stored value remains
- **AND THEN** a non-empty appendix is sent verbatim and an explicit empty string clears the stored appendix

#### Scenario: Scoped notifier controls require an explicit channel

- **WHEN** a caller uses mail lifecycle operations or notifier controls under `agents single` or `agents self`
- **THEN** the CLI requires `--channel offline|online` and rejects omission without applying canonical mail precedence
- **AND THEN** only summary `email status` and `resolve-live` return both channels without a selection

#### Scenario: CLI enable defaults to any-inbox mode

- **WHEN** an operator runs `houmao-mgr agents single --agent-id abc123 gateway mail-notifier enable --channel offline --interval-seconds 60` without a mode option
- **THEN** the CLI sends a notifier enable request with mode `any_inbox`
- **AND THEN** the emitted result includes the gateway-reported `mode`

#### Scenario: CLI enable accepts unread-only mode

- **WHEN** an operator runs `houmao-mgr agents single --agent-id abc123 gateway mail-notifier enable --channel offline --interval-seconds 60 --mode unread_only`
- **THEN** the CLI sends a notifier enable request with mode `unread_only`
- **AND THEN** it does not require the operator to address the raw `/v1/mail-notifier/{channel}` route directly

#### Scenario: CLI rejects invalid notifier mode

- **WHEN** an operator runs `houmao-mgr agents single ... gateway mail-notifier enable --channel offline --interval-seconds 60 --mode read`
- **THEN** the CLI rejects the invocation as invalid input
- **AND THEN** it does not send a notifier enable request with an unknown mode value

#### Scenario: CLI omits appendix field when not provided

- **WHEN** an operator runs `houmao-mgr agents single --agent-id abc123 gateway mail-notifier enable --channel offline --interval-seconds 60` without `--appendix-text`
- **THEN** the CLI sends the notifier enable request without an appendix field
- **AND THEN** the gateway can preserve previously stored appendix text unchanged

#### Scenario: CLI forwards non-empty appendix text

- **WHEN** an operator runs `houmao-mgr agents single --agent-id abc123 gateway mail-notifier enable --channel offline --interval-seconds 60 --appendix-text "Watch for high-priority mailbox work first."`
- **THEN** the CLI sends that exact string as notifier `appendix_text`
- **AND THEN** the emitted result includes the gateway-reported effective appendix text

#### Scenario: CLI forwards empty appendix text to clear appendix

- **WHEN** an operator runs `houmao-mgr agents single --agent-id abc123 gateway mail-notifier enable --channel offline --interval-seconds 60 --appendix-text ""`
- **THEN** the CLI sends `appendix_text=""` to the gateway
- **AND THEN** it does not reinterpret the empty string as omitted input

### Requirement: `houmao-mgr agents mail send` and `post` accept `--notify-block` and respect the houmao-notify body fence

`agents single ... email send` and `post` SHALL support canonical `notify_block` composition through an optional `--notify-block` or a `houmao-notify` body fence. The explicit flag SHALL take precedence.

#### Scenario: Explicit notification text forms a typed envelope field

- **WHEN** the caller supplies `--notify-block <text>`
- **THEN** the CLI submits the text and `--notify-block-placement [append|prepend]` as `notify_block.text` and `notify_block.placement`, defaulting to `append`
- **AND THEN** composition synthesizes a `houmao-notify` fence in `body_markdown` at the requested placement if one is absent
- **AND THEN** the CLI does not independently extract a body fence over the explicit field

#### Scenario: A body fence follows canonical extraction rules

- **WHEN** the caller omits `--notify-block` and `--body-content` or its equivalent contains a `houmao-notify` fence
- **THEN** the CLI ignores `--notify-block-placement` and sends the body unchanged through canonical composition
- **AND THEN** the extractor takes the first matching fence and defaults placement to `append`

#### Scenario: Notification failures are clean CLI errors

- **WHEN** canonical composition reports the 512-character truncation outcome or a `verifier not yet supported` rejection
- **THEN** the CLI gives an explicit command-line error without a traceback

#### Scenario: Notification authentication remains part of programmatic composition

- **WHEN** a caller prepares a normal `send` or `post` request
- **THEN** the CLI accepts omitted `notify_auth` and treats it as no authentication metadata
- **AND THEN** callers supplying `notify_auth` use programmatic composition because the CLI has no `--notify-auth-*` flag family

#### Scenario: Operator supplies an explicit notify-block on send with default placement

- **WHEN** an operator runs `houmao-mgr agents single --agent-name alice email send --channel offline --to bob@houmao.localhost --subject "..." --body-content "..." --notify-block "re-run on official path"`
- **AND WHEN** the resolved managed-agent authority supports verified mail execution for that send
- **THEN** the canonical mail message stores `notify_block.text="re-run on official path"` and `notify_block.placement="append"`
- **AND THEN** the persisted `body_markdown` contains a `houmao-notify` fenced block matching that text appended after the supplied body content

#### Scenario: Operator supplies notify-block with prepend placement on post

- **WHEN** an operator runs `houmao-mgr agents single --agent-name alice email post --channel offline --subject "..." --body-content "Operator note." --notify-block "OPERATOR DIRECTIVE" --notify-block-placement prepend`
- **AND WHEN** the resolved managed-agent authority supports verified operator-origin mail execution for that post
- **THEN** the canonical mail message stores `notify_block.text="OPERATOR DIRECTIVE"` and `notify_block.placement="prepend"`
- **AND THEN** the persisted `body_markdown` begins with a `houmao-notify` fenced block matching that text, followed by the supplied body content

#### Scenario: Operator authors notify content via body fence on post

- **WHEN** an operator runs `houmao-mgr agents single --agent-name alice email post --channel offline --subject "..." --body-content $'hello\n\n` ` ` `houmao-notify\ncontinue current task\n` ` ` `'`
- **AND WHEN** the operator does not pass `--notify-block`
- **AND WHEN** the resolved managed-agent authority supports verified operator-origin mail execution for that post
- **THEN** the canonical mail message stores `notify_block.text="continue current task"` and `notify_block.placement="append"`
- **AND THEN** the persisted `body_markdown` still contains the original fenced block

#### Scenario: Oversize notify-block surfaces a clean CLI error rather than a traceback

- **WHEN** an operator runs `houmao-mgr agents single ... email send` with `--notify-block` content longer than 512 characters
- **THEN** the canonical composition truncates per the protocol rule and the CLI reports the truncation outcome through explicit command-line output
- **AND THEN** the CLI does not leak a Python traceback from the top-level wrapper

#### Scenario: Unsupported notify-auth scheme surfaces a clean CLI error

- **WHEN** a programmatic composition path attached to a scoped `agents single` or `agents self` mail invocation supplies a `notify_auth.scheme` other than `none`
- **THEN** the CLI surfaces the canonical "verifier not yet supported" rejection as an explicit command-line error
- **AND THEN** the CLI does not leak a Python traceback from the top-level wrapper

### Requirement: Native mailbox listing is paged and metadata-only

Scoped `email list --channel offline|online` SHALL use a finite default `--limit`, enforce a maximum, accept `--cursor`, and return one metadata page with continuation and clearly scoped counts. It SHALL not fetch subsequent pages automatically. The removed `--include-body` flag SHALL fail clearly and point to peek/read.

#### Scenario: Operator continues an online metadata page

- **WHEN** a caller supplies the previous response's cursor with the same channel and filters
- **THEN** the command returns one bounded continued page without body retrieval

#### Scenario: Removed content-list flag is used

- **WHEN** a caller supplies `--include-body` to list
- **THEN** argument validation rejects it before mailbox I/O

### Requirement: Self-status commands observe established current-session authority

The manager SHALL obtain agent details for `agents self state` and `agents self email status` from the verified manifest. It SHALL observe state through its runtime bindings without reading launch definitions or writing registry, gateway, provider, or tmux state. Mailbox status SHALL retain existing signed gateway and local owner access rules.

#### Scenario: A DSH workspace-restricted process reads its own state

- **WHEN** an owned DSH headless session runs `houmao-mgr agents self state` with `workspace-write` and the registry outside the workspace
- **THEN** the command reports the current managed session's observed state
- **AND THEN** the query needs no write permission to the shared registry

#### Scenario: A DSH workspace-restricted process reads its mailbox status

- **WHEN** the current DSH session runs `houmao-mgr agents self email status` from that sandbox
- **THEN** the command reports the configured channels and their availability using the established authorization
- **AND THEN** resolving the session does not publish a registry record or create gateway capability files

#### Scenario: Self status is requested with invalid authority

- **WHEN** current-session discovery cannot verify a matching managed manifest or current identity
- **THEN** the command reports the resolution error without creating or reviving a session or retrying with broader authority

#### Scenario: The gateway is detached from a live current session

- **WHEN** an authorized managed session requests mailbox status and no live gateway is attached
- **THEN** the manager uses the supported local status source and identifies unavailable channels
- **AND THEN** the query does not attach a gateway

#### Scenario: A manifest is valid and its live observer is unavailable

- **WHEN** self state can verify the session and lacks fresh runtime evidence for an observation
- **THEN** the result preserves the manifest-backed identity and reports the observation's actual availability

### Requirement: Scoped mail creation commands report a write receipt

Scoped `email send`, `reply`, and `post` SHALL return an authoritative CLI version-1 receipt for each verified write. It SHALL include the opaque `message_ref`, the binding that owns it, and the actual envelope fields. It SHALL omit the nested message and its contents.

#### Scenario: A gateway-backed send reports confirmation

- **WHEN** a scoped send returns a confirmed action response through the pair API or the current gateway
- **THEN** the receipt reports `operation: send`, `status: verified`, `authoritative: true`, and `execution_path: gateway_backed`
- **AND THEN** the CLI exposes `schema_version`, `channel`, `binding_id`, `transport`, `principal_id`, and `address` as top-level fields
- **AND THEN** it exposes the returned `sender_address`, `to`, `cc`, `subject`, `created_at_utc`, and exact `message_ref` as top-level fields

#### Scenario: A manager-direct send uses the same contract

- **WHEN** a manager-direct send succeeds through the selected mailbox binding
- **THEN** the receipt reports `execution_path: manager_direct` and the same verified fields as a gateway-backed send

#### Scenario: Reply distinguishes the new message and its parent

- **WHEN** a scoped reply creates a message
- **THEN** the receipt exposes the replying agent's binding and the returned envelope of the new reply
- **AND THEN** it supplies the input reference as `parent_message_ref` and the new reference as `message_ref`

#### Scenario: Operator post identifies the target binding

- **WHEN** a supported operator post creates a message
- **THEN** the receipt identifies the selected recipient's mailbox through `principal_id`, `address`, `channel`, and `binding_id`
- **AND THEN** it identifies the operator separately through `sender_address`

#### Scenario: Text and JSON give the same confirmation

- **WHEN** a caller selects plain, fancy, or JSON output for a send, reply, or post
- **THEN** that mode displays the same receipt fields and values, including actual recipient addresses and the entire reference
- **AND THEN** the command performs one write without a detail lookup to render that result

### Requirement: A mail receipt supports read-only inspection

The verified receipt's `message_ref` SHALL identify the created message for authorized `email peek` on the original channel and binding. Peeking SHALL preserve mailbox state.

#### Scenario: Read-only details follow a single send

- **WHEN** the sender peeks using the receipt's reference and original channel and binding
- **THEN** the CLI returns the selected sent message details
- **AND THEN** the message state stays unchanged and the recipient still has one copy from that send

#### Scenario: Reply and post use the binding that owns the receipt

- **WHEN** a caller needs the details of a verified reply or operator post
- **THEN** the reply reference resolves through the replying agent's binding
- **AND THEN** the post reference resolves through the selected recipient's binding, including if the message has since moved to archive

#### Scenario: A binding changes before the follow-up

- **WHEN** a caller uses a receipt reference against another agent, channel, or binding
- **THEN** the scoped lookup rejects the request before returning message content

### Requirement: `houmao-mgr agents` manages verified agents by identity through scoped commands

`houmao-mgr agents` SHALL be the preferred pair-native family for managing agents by identity. Local lifecycle authority SHALL come from a supported Houmao launch. `state` SHALL present the operational summary for managed-agent inspection.

#### Scenario: The agents family exposes managed operations

- **WHEN** a caller works through the native agents family
- **THEN** it exposes `list`, `state`, `prompt`, `interrupt`, `relaunch`, and `stop` through the appropriate agent scopes
- **AND THEN** managed-agent identity is the addressing model rather than raw `terminal_id` or a raw CAO session name
- **AND THEN** the family provides no manual session adoption command
- **AND THEN** managed-agent inspection does not require or advertise `show` or `history`

#### Scenario: Operator inspects managed-agent state through the native `agents` tree

- **WHEN** an operator runs `houmao-mgr agents state --agent-id abc123`
- **THEN** `houmao-mgr` resolves that managed-agent identity through registry-first discovery or the supported pair authority
- **AND THEN** the command returns the managed-agent state without requiring the operator to switch to raw CAO session or terminal identities

#### Scenario: Operator inspects an agent after managed launch

- **WHEN** an operator launches an agent named `coder` through a supported Houmao launch
- **THEN** `houmao-mgr agents single --agent-name coder state` resolves the managed agent without requiring a raw tmux session name or manual manifest-path discovery

#### Scenario: Operator submits a prompt through the native `agents` tree

- **WHEN** an operator runs `houmao-mgr agents single --agent-id abc123 control prompt --text "..." `
- **THEN** `houmao-mgr` submits that request through registry-first discovery or the pair-managed agent control authority
- **AND THEN** the command does not require the operator to know whether the agent is server-backed or locally-backed

#### Scenario: Operator relaunches a managed tmux-backed session through the native `agents` tree

- **WHEN** an operator runs `houmao-mgr agents relaunch --agent-id abc123`
- **THEN** `houmao-mgr` resolves that managed-agent identity through registry-first discovery or tmux-local current-session authority
- **AND THEN** the command relaunches the existing tmux-backed managed session rather than constructing a new launch

#### Scenario: Help output does not advertise retired inspection commands

- **WHEN** an operator runs `houmao-mgr agents --help`
- **THEN** the help output does not list `show` or `history`
- **AND THEN** supported inspection guidance points operators to `state`, `agents gateway tui ...`, or `agents turn ...` rather than removed managed-agent inspection commands
