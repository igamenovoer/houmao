# Spec Delta

## MODIFIED Requirements

### Requirement: Runtime-owned gateway email processing skill defines round-oriented notified email workflow

The system SHALL provide a projected runtime-owned mailbox skill `houmao-process-emails-via-gateway` that defines the workflow for processing gateway-notified Inbox work in bounded rounds.

The `houmao-process-emails-via-gateway/SKILL-MAIN.md` router and `commands/process-round.md` SHALL require the notifier prompt's exact `gateway_base_url`, explicit `offline|online` channel, and `expected_binding_id` for the current round.

#### Scenario: Acceptance criteria

- **GIVEN** a case covered by this requirement
- **THEN** the applicable criteria below hold

The workflow SHALL start by using the shared gateway mailbox API itself to inspect current mailbox state for the round, including listing Inbox mail according to the prompt's notification mode through the shared `/v1/email/*` surface.

That workflow SHALL start from current mode-eligible metadata such as sender identity, subject, timestamps, and opaque message references before deciding which listed emails are relevant for the current round.

The workflow MAY use additional non-body metadata or lightweight gateway-visible detail to shortlist candidate emails, but it SHALL treat message-body inspection as a later step rather than as part of the initial reminder summary.

Once the workflow selects one or more task-relevant emails for the current round, it SHALL direct the agent to inspect all selected emails needed to decide and complete the work for that round.

Where inspection must leave read state intact until work succeeds, the workflow SHALL use non-mutating `peek`. Deferred or unfinished mail SHALL remain unread in `unread_only` rounds when it started unread.

In an `unread_only` round, the agent SHALL mark successfully processed mail read if it remains unread and the selected binding supports that state change. The workflow SHALL keep read-state changes separate from filing.

The workflow SHALL leave unread emails that were deferred, skipped, or not completed in the unread set for later notifier-driven rounds.

After the agent completes the selected round of work, the workflow SHALL direct the agent to stop and wait for the next notifier wake-up rather than proactively checking for new mail on its own.

The workflow SHALL treat upstream gateway polling, unread snapshot updates, and mailbox-selection rules as outside the agent’s concern for that completed round.

Missing notifier coordinates or a stale binding SHALL end the round with its contract or binding error. The workflow SHALL keep the selected gateway, channel, and binding for all effects during the round.

`commands/process-round.md` SHALL confirm required replies through the compact write receipt and use `peek` on the same channel and binding for any needed read-only reconciliation. On `mail.reply` or `mail.attachment.owner_file` refusal, it SHALL report the exact refusal and leave the message open. A submission-only or uncertain required reply SHALL leave the work open until confirmed.

`references/reply-hardening.md` SHALL preserve optional, lowest-priority `one_off` reminder guidance. It SHALL retain the exact notifier coordinates and reply reference and require a read-only reply-state check before retrying. The round SHALL remove unfired reply reminders after a confirmed ordinary reply and use the binding's authorized completion path for successfully completed messages.

#### Scenario: Metadata-first triage follows an agent-run unread listing step

- **WHEN** the agent begins a notifier-driven email processing round in `unread_only` mode
- **THEN** the workflow directs the agent to inspect current unread mail through the shared gateway mailbox API
- **AND THEN** the workflow starts triage from current unread metadata such as sender, subject, timestamps, and opaque references
- **AND THEN** the agent does not need notifier-rendered unread summaries to start the round

#### Scenario: Selected round-relevant emails are fully inspected before action

- **WHEN** the workflow selects one or more unread emails as relevant to the current round
- **THEN** the workflow directs the agent to inspect all selected emails needed to decide and perform the work for that round
- **AND THEN** the workflow does not require unrelated unread emails to be fully inspected first

#### Scenario: Successfully processed emails are marked read while deferred emails remain unread

- **WHEN** the agent completes work for some but not all unread emails during an `unread_only` round
- **THEN** the workflow directs the agent to mark only successfully processed emails that remain unread when marking is supported
- **AND THEN** deferred or unfinished emails remain unread for later notifier-driven handling

#### Scenario: Completed round waits for the next notification

- **WHEN** the agent finishes the selected work for one email-processing round
- **THEN** the workflow directs the agent to stop rather than proactively polling for more mail
- **AND THEN** the agent waits for the next notifier-triggered wake-up to begin another round

#### Scenario: Missing base URL is treated as a notifier-round contract failure

- **WHEN** the agent begins the notifier-driven workflow for one round
- **AND WHEN** the current round context does not provide the gateway base URL
- **THEN** the workflow does not silently switch to manager-based rediscovery for that round
- **AND THEN** the missing gateway bootstrap is treated as a contract failure for the current wake-up

#### Scenario: A Required Reply Remains Unconfirmed or Is Refused

- **WHEN** a required reply produces a submission-only receipt, remains uncertain, or is refused
- **THEN** the round reports the result and leaves the message open while the reply remains unconfirmed
- **AND THEN** any reply-state check stays on the original channel and binding and any later reply still requires the same authority

#### Scenario: The Notifier Uses the Canonical List Operation

- **WHEN** a notifier selects the current online or offline binding for a bounded round
- **THEN** it uses the managed email list command or its corresponding signed `GET /v1/email/{channel}/messages` operation with the pinned binding
- **AND** a missing grant or stale binding produces a corrective result without switching servers, channels, or caller identity

### Requirement: Mailbox system skills use a stable resolver contract for current mailbox discovery

Projected mailbox skills SHALL discover current mail state through the scoped `houmao-mgr agents self email resolve-live` or explicitly targeted `agents single` equivalent. The result SHALL expose both optional bindings, owner/channel/binding scope, revisions, canonical mail identity, safe operational information, and the current validated gateway endpoint. It SHALL not depend on inherited mailbox environment snapshots or expose credential material.

#### Scenario: Filesystem mailbox skill resolves current mailbox state through the manager-owned resolver

- **WHEN** an agent resolves its configured offline mail
- **THEN** it receives the current offline binding and selected registry context
- **AND THEN** it can use the supported facade without scraping tmux environment or raw manifests

#### Scenario: Stalwart mailbox skill resolves current mailbox state through the manager-owned resolver

- **WHEN** an agent resolves its configured Stalwart online mail
- **THEN** it receives the online provider identity and current binding revision alongside any offline binding
- **AND THEN** ordinary mailbox work does not require receiving a password or credential-file path

### Requirement: Tmux-backed mailbox system skills resolve current mailbox bindings through a runtime-owned live resolver

For tmux-backed managed sessions, projected mailbox system skills SHALL resolve current mailbox bindings through the runtime-owned live resolver exposed by `houmao-mgr agents self email resolve-live` rather than relying on the provider process's inherited mailbox env snapshot, mailbox-specific tmux env, or a direct Python-module entrypoint.

#### Scenario: Acceptance criteria

- **GIVEN** a case covered by this requirement
- **THEN** the applicable criteria below hold

That live resolver SHALL:

- support same-session discovery when selectors are omitted inside the owning managed tmux session,
- use `HOUMAO_MANIFEST_PATH` as the primary current-session discovery source with `HOUMAO_AGENT_ID` as fallback,
- derive current mailbox state from the durable session mailbox binding instead of from targeted mailbox tmux env keys,
- surface safe current information for both optional bindings, their scopes and revisions, without credential material,
- surface the current validated gateway mail-facade binding for the session when a live gateway is attached,
- avoid requiring the agent to parse raw manifest JSON or enumerate unrelated tmux env vars manually.

When a live gateway is attached, the resolver SHALL return the exact current `gateway.base_url` needed for attached shared-mailbox work.

#### Scenario: Filesystem mailbox skill observes late-registered binding without provider relaunch

- **WHEN** a tmux-backed filesystem mailbox session receives a mailbox task after late registration updated the durable session mailbox binding
- **THEN** the projected mailbox system skill resolves the current mailbox binding through `houmao-mgr agents self email resolve-live`
- **AND THEN** the skill observes the refreshed filesystem mailbox state without requiring provider relaunch or mailbox-specific tmux env refresh

#### Scenario: Attached mailbox skill resolves the live gateway mail facade through `houmao-mgr agents mail`

- **WHEN** a tmux-backed mailbox-enabled session has a live attached gateway exposing `/v1/email/*`
- **THEN** `houmao-mgr agents self email resolve-live` returns both the current mailbox binding and the validated live gateway mail-facade binding for that same session
- **AND THEN** the projected mailbox system skill can obtain the exact current gateway `base_url` for attached mailbox work without scraping tmux env or guessing a default port

#### Scenario: Stalwart no-gateway mailbox work uses the live resolver instead of stale process env

- **WHEN** a tmux-backed `stalwart` mailbox session performs mailbox work without a live gateway mailbox facade
- **THEN** the projected mailbox system skill resolves the current binding set through `houmao-mgr agents self email resolve-live`
- **AND THEN** the skill uses the current mailbox binding returned by that manager-owned discovery surface rather than assuming the provider process inherited still-current values at launch

### Requirement: Runtime-owned mailbox skill guidance keeps tmux integration behind the runtime-owned helper boundary

Projected mailbox system skills for tmux-backed sessions SHALL keep raw tmux integration details behind the runtime-owned helper boundary exposed through `houmao-mgr`.

#### Scenario: Acceptance criteria

- **GIVEN** a case covered by this requirement
- **THEN** the applicable criteria below hold

The skill guidance SHALL NOT require the agent to:

- list all tmux session environment variables,
- guess which tmux session to inspect,
- parse raw `show-environment` output structure,
- parse mailbox binding state directly from the session manifest when the runtime-owned helper is available,
- invoke `python -m houmao.agents.mailbox_runtime_support ...` directly as part of ordinary mailbox work.

#### Scenario: Filesystem mailbox skill does not ask the agent to scrape tmux state or call a Python module directly

- **WHEN** a tmux-backed filesystem mailbox session uses the projected mailbox system skill for mailbox work
- **THEN** that skill points the agent at `houmao-mgr agents self email resolve-live`
- **AND THEN** the skill does not instruct the agent to enumerate unrelated tmux environment state or invoke a direct Python-module resolver entrypoint

### Requirement: Projected mailbox system skills keep routine attached-session actions on the shared gateway facade

When a live gateway exposes the shared `/v1/email/*` mailbox surface for a mailbox-enabled session, the projected mailbox system skills SHALL use the shared gateway facade for ordinary mailbox work.

#### Scenario: Acceptance criteria

- **GIVEN** a case covered by this requirement
- **THEN** the applicable criteria below hold

Projected mailbox system skills for filesystem and `stalwart` SHALL resolve current mailbox state through `houmao-mgr agents self email resolve-live` and use a runtime-owned client for live calls. Managed self commands SHALL sign the challenge with the current generation's key. Scoped admins SHALL use an explicit signing key. Skill text, resolver output, and shell examples SHALL omit keys, proof material, and private credential references.

The skills SHALL use the existing separately authorized manager path for ordinary mailbox work when the live gateway is absent. Ordinary mailbox calls through this path SHALL respect the backend's placement restrictions on a protected binding. An admission refusal or unavailable policy from a protected gateway SHALL end the request. Lifecycle actions SHALL retain the selected channel and expected binding. Manager lifecycle commands SHALL include `--channel offline|online`.

Ordinary mailbox work includes:

- checking unread mail
- sending one new message
- replying to one existing message
- marking one processed message read

When projected mailbox skills use `houmao-mgr agents self email ...` without a live gateway, they SHALL preserve the manager command's authority-aware result:

- `authoritative: true` means Houmao verified the mailbox outcome through manager-owned or gateway-backed execution
- `authoritative: false` means Houmao submitted the request through a TUI-mediated path and separate verification is required

Thin session-local helpers SHALL delegate to the runtime-owned gateway client or maintained `houmao-mgr` mailbox commands. For attached filesystem and `stalwart` sessions, the routine fallback SHALL be manager-owned and transport-neutral.

#### Scenario: Attached mailbox session uses the shared gateway facade when available

- **WHEN** a mailbox-enabled session has a live attached gateway exposing `/v1/email/*`
- **THEN** the skill resolves the current endpoint through `houmao-mgr agents self email resolve-live`
- **AND THEN** its runtime-owned client signs the request challenge with the current generation's self key

#### Scenario: Mailbox session without gateway falls back to `houmao-mgr agents mail`

- **WHEN** a mailbox-enabled session has no live shared gateway mailbox facade and the caller has existing manager authority
- **THEN** the skill directs the agent to use `houmao-mgr agents self email ...` for routine mailbox work
- **AND THEN** the manager uses the established transport-neutral path

#### Scenario: Protected gateway refuses mailbox access

- **WHEN** the runtime-owned client receives an authentication or authorization failure for a protected mailbox operation
- **THEN** it surfaces the refusal as the request outcome
- **AND THEN** neither a local transport nor an admin binding is used as fallback

#### Scenario: Non-authoritative manager fallback result triggers explicit verification

- **WHEN** the manager returns `authoritative: false` for routine send or reply
- **THEN** the skill treats the result as submission-only
- **AND THEN** it verifies the result through supported mailbox state before treating delivery as complete

#### Scenario: Thin shell helpers stay wrappers over supported surfaces

- **WHEN** a projected mailbox skill provides a shell helper for local gateway work
- **THEN** that helper delegates to the runtime-owned client or maintained scoped mailbox commands
- **AND THEN** the same target and credential selection governs the operation

### Requirement: Unified ordinary-mailbox skill uses the manager-owned live resolver as the ordinary gateway discovery contract

Projected runtime-owned mailbox skills SHALL direct agents to the manager-owned live resolver `houmao-mgr agents self email resolve-live` only when current prompt or context does not already provide the exact current gateway base URL needed for shared `/v1/email/*` mailbox operations.

#### Scenario: Acceptance criteria

- **GIVEN** a case covered by this requirement
- **THEN** the applicable criteria below hold

When current prompt or context already provides the exact current gateway base URL, runtime-owned mailbox skills SHALL treat that URL as the authoritative endpoint prefix for the current mailbox work and SHALL NOT require redundant manager-based rediscovery.

When the manager-owned live resolver returns a `gateway` object, runtime-owned mailbox skills SHALL treat `gateway.base_url` as the exact current endpoint prefix for channel-selected `/v1/email/{channel}/` lifecycle operations. The routine SHALL preserve the selected channel and expected binding ID.

Projected runtime-owned mailbox skills SHALL NOT present `pixi run houmao-mgr agents self email resolve-live` as part of ordinary mailbox operation workflow.

Projected runtime-owned mailbox skills SHALL NOT present `python -m houmao.agents.mailbox_runtime_support resolve-live` as part of the ordinary mailbox operation workflow.

#### Scenario: Unified ordinary-mailbox skill obtains the current endpoint from prompt context when available

- **WHEN** an agent follows the runtime-owned unified ordinary-mailbox skill for shared mailbox work
- **AND WHEN** the current prompt or recent mailbox context already provides the exact current gateway base URL
- **THEN** the skill uses that context-provided base URL as the endpoint prefix for `/v1/email/*`
- **AND THEN** the agent does not need to rerun manager-based discovery first

#### Scenario: Unified ordinary-mailbox skill falls back to `houmao-mgr agents mail resolve-live`

- **WHEN** an agent follows the runtime-owned unified ordinary-mailbox skill for attached shared mailbox work
- **AND WHEN** the current prompt or recent mailbox context does not provide the exact current gateway base URL
- **THEN** the skill directs the agent to run `houmao-mgr agents self email resolve-live`
- **AND THEN** the agent obtains the exact live mailbox endpoint from the returned `gateway.base_url`

#### Scenario: Unified ordinary-mailbox skill avoids `pixi` and direct Python-module resolver guidance

- **WHEN** an agent follows the projected mailbox skills for ordinary mailbox work
- **THEN** those skills do not instruct the agent to use `pixi run houmao-mgr agents self email resolve-live`
- **AND THEN** they do not instruct the agent to invoke `python -m houmao.agents.mailbox_runtime_support resolve-live` directly

### Requirement: Gateway email-processing skill covers compact reply receipts and permission failure handling

`houmao-process-emails-via-gateway` SHALL document the compact CLI reply receipt and the `POST /v1/email/{channel}/reply` action response, with read-only reconciliation on the same binding and explicit fail-closed reporting on `mail.reply` or `mail.attachment.owner_file` authorization failures.

#### Scenario: Agent reconciles reply receipts and permission refusals during a round

- **WHEN** a managed agent replies to or attaches files for a notified email during a gateway round
- **THEN** the workflow uses the CLI `message_ref` or HTTP `message.message_ref` for a same-binding `peek` when needed, and treats offline deposit and provider submission as distinct transport outcomes
- **AND THEN** a `mail.reply` or `mail.attachment.owner_file` denial or an unconfirmed required reply leaves the message open for follow-up
