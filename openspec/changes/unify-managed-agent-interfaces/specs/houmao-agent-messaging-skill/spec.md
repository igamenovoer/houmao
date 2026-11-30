# Spec Delta

## MODIFIED Requirements

### Requirement: Houmao provides a packaged `houmao-agent-messaging` system skill

The system SHALL package a Houmao-owned system skill named `houmao-agent-messaging` as a parent-scoped child of `houmao-shared-routines`.

#### Scenario: Acceptance criteria

- **GIVEN** a case covered by this requirement
- **THEN** the applicable criteria below hold

That skill SHALL instruct agents to communicate with already-existing Houmao-managed agents through these scoped manager and HTTP surfaces:

- `agents single ... state` or verified `agents self state`
- `agents single ... work submit` for attributed work requests
- scoped `gateway status`, `email resolve-live`, `control prompt`, and `control interrupt`
- scoped `control prompt`, `control interrupt`, and `gateway send-keys`
- scoped `gateway tui state|history|note-prompt`
- managed-agent HTTP routes under `/houmao/agents/*`

The child `SKILL-MAIN.md` SHALL route to one local action-specific document for `discover`, `request`, `prompt`, `interrupt`, `gateway-queue`, `send-keys`, `mail`, or `reset-context`. The skill SHALL use one email handoff that points to the managed email operation.

That packaged skill SHALL remain the canonical Houmao-owned skill for communication with already-running managed agents whether the caller is another managed agent or an external operator.

That packaged skill SHALL delegate the following operations to their owning routines:

- managed-agent launch, stop, relaunch, and cleanup
- project specialist and project agent authoring and lifecycle commands
- ordinary mailbox status, reads, writes, and archive
- filesystem or Stalwart mailbox transport internals
- launch-time gateway posture and gateway-only services (reminders, mail-notifier, web/terminal entry)

#### Scenario: Installed skill points the agent at supported communication surfaces

- **WHEN** an agent opens the installed `houmao-agent-messaging` skill through its parent
- **THEN** the skill directs the agent to supported work-request, direct prompt, interrupt, gateway, mailbox-discovery, and managed-agent HTTP surfaces

#### Scenario: Installed skill routes to action-specific local guidance

- **WHEN** an agent reads the installed `houmao-agent-messaging` skill
- **THEN** `SKILL-MAIN.md` directs the agent to the local document for the requested action
- **AND THEN** `mail` and `mail-handoff` select the same mailbox handoff document

#### Scenario: Installed skill keeps lifecycle and mailbox-operation internals out of scope

- **WHEN** an agent reads the installed `houmao-agent-messaging` skill
- **THEN** it delegates managed-agent lifecycle, ordinary mailbox work, and mailbox transport internals

### Requirement: `houmao-agent-messaging` delegates generic managed-agent inspection to `houmao-agent-inspect`

The packaged `houmao-agent-messaging` skill SHALL treat generic requests to inspect managed-agent liveness, transport detail, mailbox posture, runtime artifacts, logs, or direct tmux backing as outside its primary ownership.

For those generic inspection requests, the packaged skill SHALL direct the caller to `houmao-agent-inspect`.

#### Scenario: Acceptance criteria

- **GIVEN** a case covered by this requirement
- **THEN** the applicable criteria below hold

For inspection needed during messaging, the packaged skill MAY use scoped `state`, `gateway status`, `email resolve-live`, or gateway-owned TUI observation. These operations can establish readiness, queue state or prompt provenance.

#### Scenario: Generic inspection request routes to the inspect skill

- **WHEN** a caller asks the messaging skill to inspect what one managed agent is doing, which pane backs it, or which logs and artifacts should be examined
- **THEN** the skill directs the caller to `houmao-agent-inspect`
- **AND THEN** it does not present generic managed-agent inspection as primary messaging guidance

#### Scenario: Queue-specific tracker inspection stays available inside messaging

- **WHEN** a caller explicitly needs gateway-owned TUI state or history as part of queued prompt, queued interrupt, or prompt-provenance work
- **THEN** the skill may still direct the caller to the supported gateway TUI tracker surfaces inside the messaging workflow
- **AND THEN** it does not claim ownership of generic managed-agent inspection outside that messaging-specific context

### Requirement: Agent messaging rewrites request.md stub and covers DSH, service/web, and CCCC distinctions

The packaged messaging guidance SHALL teach `work submit --text TEXT` with the verified managed caller, explicit peer target and chosen trusted endpoint. It SHALL document distinct service, Web and terminal capabilities, required control permissions, and CCCC Actor chat. Integration selectors and credential configuration belong in scoped integration guidance.

#### Scenario: Request subcommand provides full conforming workflow and CCCC boundaries stay clear

- **WHEN** an agent or operator invokes `houmao-agent-messaging->request()` or `prompt()`
- **THEN** `commands/request.md` follows `imsight-agent-skill-handling` with numbered `## Workflow`, fallback, `## Guardrails`, neutral caller/target prose, required `--text`, and automatic current managed-session peer signing when `--source-agent-id` and `--unsigned` are omitted
- **AND THEN** `commands/prompt.md` covers `dsh`, `service`/`web` outcomes, and `agent-operator` authority while distinguishing `agents self chat` chat from Houmao prompt/mail

### Requirement: Agent messaging preserves peer posture, channel separation, and admission policies

`houmao-agent-messaging` SHALL preserve `## Actor Frame Gate`, peer-directed messaging in `actor_kind=agent`, strict channel separation (`request` vs `prompt` vs `gateway-queue` vs `send-keys` vs `mail` vs `reset-context`), `--admission-policy` (`ready-only`, `if-no-pending`, `always`), and no silent cross-channel retries.

#### Scenario: Denied or failed work request does not fall back to direct prompt or mail

- **WHEN** `agents single ... work submit` fails admission or is refused by target policy
- **THEN** `houmao-agent-messaging` reports the exact refusal without retrying via `prompt`, `send-keys`, `--unsigned`, or `mail`

### Requirement: Messaging Selects a Route by Intent and Reports the Selected Outcome

The packaged `houmao-agent-messaging` skill SHALL tell the agent to recover omitted target selectors from the current user prompt first and from recent chat context second when those values were stated explicitly.

The skill SHALL NOT guess a missing required target or messaging intent that is not explicit in current or recent conversation context.

#### Scenario: Acceptance criteria

- **GIVEN** a case covered by this requirement
- **THEN** the applicable criteria below hold

The skill SHALL select commands by communication intent:

- use `houmao-mgr agents single ... work submit` to ask a peer to perform work as an attributed request
- use scoped `control prompt` for an explicitly intended synchronous conversational turn through verified native execution authority
- use scoped `control interrupt` for the transport-neutral interrupt path with its applicable authority
- use the typed control operation with `--dispatch queued` for explicitly requested durable queue behavior
- use scoped `control prompt|interrupt` or the applicable signed direct gateway route for explicit gateway controls
- use scoped `gateway send-keys` for authorized exact raw control input
- use scoped `email resolve-live` when the task needs mailbox discovery, current mailbox capability, or the exact live `gateway.base_url` before mailbox handoff
- use scoped `state` when the next action needs current runtime posture and `gateway status` when it needs verified gateway status

For outbound agent mail, `commands/mail.md` SHALL use a known or resolved recipient address for the explicit channel and act through the sending agent's verified mailbox binding. It SHALL report the selected transport's outcome with recipient mail rules, placement, notification, and processing left unspecified.

The skill SHALL prefer `houmao-mgr agents ...` and managed-agent `/houmao/agents/*` routes over direct gateway listener URLs when those higher-level surfaces already satisfy the current task.

#### Scenario: Ordinary conversation uses the default prompt path

- **WHEN** a user explicitly requests a verbatim native turn for an authorized agent
- **THEN** the skill points to the selected `control prompt --text TEXT` and reports the admitted outcome

#### Scenario: Raw terminal shaping uses send-keys instead of prompt submission

- **WHEN** the user requests slash-command menus, arrow navigation, `Escape`, or partial typing in a live TUI session
- **THEN** the skill directs an authorized caller to scoped `gateway send-keys`
- **AND THEN** it identifies this as raw terminal shaping with its own authority

#### Scenario: Queued control uses the gateway request surface

- **WHEN** the user explicitly requests durable queued prompt or interrupt execution
- **THEN** the skill selects the same typed control command with `--dispatch queued`
- **AND** its queue receipt is separate from a native handoff or completed turn

#### Scenario: Mailbox work uses discovery before handoff

- **WHEN** the user asks for mailbox-related work against a managed agent
- **THEN** the skill directs the agent to use scoped `email resolve-live` or the equivalent managed-agent discovery route first when current mailbox posture or `gateway.base_url` is needed
- **AND THEN** it hands ordinary mailbox operations off to the applicable mailbox skill after discovery

#### Scenario: Missing target requires a user question

- **WHEN** the selected messaging action still lacks a required target after checking the current prompt and recent chat context
- **THEN** the skill tells the agent to ask the user for the missing selector before proceeding
- **AND THEN** it does not guess the target managed agent

#### Scenario: Recipient contact is enough for ordinary mail

- **WHEN** a managed agent needs to send ordinary mail to a named peer
- **THEN** the skill uses the peer's known address or the peer's `email resolve-live` result for the requested channel
- **AND THEN** the skill sends through `agents self email send` using the sender's verified binding without preflighting the recipient gateway's roles
- **AND THEN** it describes online confirmation as provider-confirmed submission and offline confirmation as transport-confirmed deposit
- **AND THEN** it reports transport confirmation without inferring the backend's placement, agent notification, or processing

#### Scenario: The Mail Transport Refuses Submission or Deposit

- **WHEN** verified Alice submits ordinary mail to Bob and the selected transport refuses submission or deposit
- **THEN** the skill reports that transport's refusal and keeps Alice as the sender
- **AND THEN** it performs no retry through a different recipient channel or Bob's delegated mailbox sender identity

#### Scenario: Bob's Backend Applies His Mailbox Policy

- **WHEN** Bob asks how his mailbox policy affects an ordinary incoming message
- **THEN** the skill explains that his mailbox backend checks sender metadata at delivery and files matching new messages directly into Archive outside ordinary Inbox work and reminders
- **AND THEN** it explains that rule changes leave existing Inbox mail in place and that unblocking leaves archived mail in Archive
- **AND THEN** it preserves the same sender-facing acceptance receipt whether the backend files the message in Inbox or Archive and treats sender metadata separately from verified gateway identity

#### Scenario: Gateway is detached for a normal prompt

- **WHEN** a direct conversational turn is requested against a `gateway_mode: managed` target whose gateway is dead
- **THEN** the skill reports `gateway_dead` and directs recovery to `relaunch` without falling back to local execution
- **AND THEN** when targeting an explicitly `--no-gateway` (`gateway_mode: bare`) local agent, the skill uses unserialized immediate `control prompt` and never sends `work submit` or queued dispatch

### Requirement: Messaging Guidance Distinguishes Typed Requests From Direct Control

The skill's `commands/request.md` SHALL route `work submit` exclusively through a target's live verified gateway (directly or via passive gateway proxy), allowing barebone agents to act as senders while rejecting barebone or dead-gateway targets. Direct prompts, native slash commands, interruption, raw keys, and overrides SHALL keep their distinct intent and authorization.

#### Scenario: Alice Requests That Bob Review a Patch

- **WHEN** Alice has `builtin:agent-requester` or a higher cumulative peer role on Bob and wants to ask Bob to review a patch
- **THEN** the skill routes the work through `agents single --agent-id <bob-id> work submit --text <text>` with the stable peer signer
- **AND THEN** it reports the available request admission or handoff evidence and relies on separately authorized surfaces for any later output

#### Scenario: New Alice Contacts Bob Through the Default Group

- **WHEN** Alice has no explicit `builtin:` group assignment on Bob, qualifies for fallback, and needs to submit a work request
- **THEN** the skill selects the verified target and uses the typed request command without requiring enrollment on Bob
- **AND THEN** it uses independently verified identity when available on the selected path, or uses explicit `--unsigned` when the caller has selected anonymous submission and the operation permits it
- **AND THEN** it reports unsupported proof or verification refusal as applicable and preserves the selected caller attribution
- **AND THEN** it reports the target's admission outcome and preserves the distinction between verified and anonymous attribution

#### Scenario: Bob Refuses a Signed Work Request from Status-Only Alice

- **WHEN** Alice has Bob's exact status grant and default fallback is disabled for her verified identity
- **THEN** the skill reports Bob's refusal of an ungranted work request
- **AND THEN** it preserves the signed refusal even if the configured default would authorize a separate unsigned request

#### Scenario: Alice Intentionally Submits an Unsigned Work Request

- **WHEN** Alice explicitly chooses unsigned submission before contacting Bob and Bob's current default permits the typed request
- **THEN** `commands/request.md` uses `--unsigned` and reports anonymous attribution
- **AND THEN** it explains that Bob's verified per-principal fallback restriction applies to requests carrying Alice's proof

#### Scenario: Alice Submits a Slash Command as Request Content

- **WHEN** a work request contains the text `/compact`
- **THEN** the skill explains that Bob receives attributed request content
- **AND THEN** it reserves native slash invocation for the explicitly authorized direct lane

#### Scenario: Alice Has Direct Turn Control

- **WHEN** Alice intends to send text verbatim, invoke a supported slash command, or interrupt Bob's current turn
- **THEN** the skill uses the corresponding supported direct operation under the same selected target and applicable caller proof
- **AND THEN** it identifies `builtin:agent-operator` or separate direct grants as the applicable authority
- **AND THEN** raw keys and session, model, or admission overrides retain their own authorization

#### Scenario: Alice Maintains Bob's Common Plugins

- **WHEN** Alice has `builtin:agent-maintainer` on Bob and asks Bob to act on a plugin change
- **THEN** the skill routes communication through the attributed work-request command
- **AND THEN** it hands qualified skill and MCP editing and publication to the file-edit workflow
- **AND THEN** the common-plugin role alone does not authorize a direct prompt, slash command, or interruption

#### Scenario: The Work Request Cannot Be Admitted

- **WHEN** Alice's selected request path is unavailable or denies her work request
- **THEN** the skill preserves the requested operation and reports the reason
- **AND THEN** it performs no direct prompt, raw-key, unsigned, mail, or other-path retry

#### Scenario: Carol Sends Wrapped Work to Bob Through the Passive Server

- **WHEN** Carol (including a `gateway_mode: bare` sender) submits `work submit` for gatewayed Bob through the passive server's gateway proxy
- **THEN** the routine forwards through Bob's live gateway and preserves the distinction among accepted work, confirmed handoff, and eventual task completion
- **AND THEN** if Bob's gateway is dead or Bob is barebone, the routine reports the refusal without any detached direct-passive fallback

#### Scenario: Carol Contacts Bob While His Gateway Is Detached

- **WHEN** Carol wants to reach `gateway_mode: managed` Bob while Bob's gateway is dead
- **THEN** `work submit` and `control prompt` fail closed with `gateway_dead`
- **AND THEN** if Carol chooses ordinary email instead, the routine sends through Carol's own sender binding to Bob's verified mailbox address while Bob's backend applies its configured placement policy independently of Bob's gateway

## ADDED Requirements

### Requirement: Messaging Help Describes How Much Text an Operation Returns

The agent-facing intent matrix SHALL describe preview, full-read and status results, and identify each actual effect on unread state. Instructions SHALL show one minimal command under the verified managed target for each routine task.

#### Scenario: A Peer Reads an Unread Notice and Wants to Reply

- **WHEN** it follows the normal messaging skill
- **THEN** it lists previews, optionally runs `get-body HANDLE`, and can reply using the same handle and new text
- **AND** only `mark-read HANDLE` acknowledges its inbox copy, and progress lookups do not send chat
