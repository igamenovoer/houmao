# Spec Delta

## MODIFIED Requirements

### Requirement: `houmao-agent-email-comms` routes shared gateway and fallback mailbox actions

`houmao-agent-email-comms` SHALL organize ordinary mailbox operations through internal action pages or equivalent internal subdocuments rather than through separate top-level installed mailbox skills.

At minimum, the unified skill SHALL provide internal guidance for:

- `resolve-live`
- `status`
- `list`
- `peek`
- `read`
- `send`
- `post`
- `reply`
- `mark`
- `move`
- `archive`

#### Scenario: Acceptance criteria

- **GIVEN** a case covered by this requirement
- **THEN** the applicable criteria below hold

When current prompt or recent mailbox context already provides the exact current `gateway.base_url`, the skill SHALL use that value directly for shared `/v1/email/*` operations.

When current prompt or recent mailbox context does not provide the exact live gateway endpoint, the skill SHALL direct the agent to `houmao-mgr agents self email resolve-live` for the current managed session or `houmao-mgr agents single --agent-name|--agent-id ... email resolve-live` for a selected managed agent.

When the resolved session has `gateway_mode: managed` and its gateway is dead, the skill SHALL treat the agent as dead (`gateway_dead`), report the failure, and direct recovery to `relaunch` rather than falling back to local mailbox execution or TUI submission. Only when `gateway_mode: bare` (`--no-gateway`) SHALL the skill direct the agent to one-off `houmao-mgr agents self email ...` polling and sending through the shared mailbox adapter, noting that barebone mode provides no `mail-notifier` and no credential or sandbox isolation.

The skill SHALL continue to treat `message_ref` and `thread_ref` as opaque shared-mailbox references across all of those actions.

The skill SHALL direct ordinary state and placement actions according to the selected binding's capabilities. On protected bindings, backend placement control SHALL apply to both gatewayed and barebone paths.

The skill's `SKILL-MAIN.md`, `commands/resolve-live.md`, `commands/status.md`, and `references/endpoint-contract.md` SHALL use the selected channel's effective capabilities, `gateway_mode`, and `expected_binding_id`. The `archive`, `move`, and `mark` action pages and `references/scoped-cli.md` SHALL explain which operations require placement authority. Ordinary read and answered flags SHALL remain distinct from changes to archived state or folder membership.

The endpoint reference SHALL document binding-scoped send, reply, post, and owner-file attachment permissions under the Write Permissions anchor used by the action pages. It SHALL describe sender-address blocking and direct Archive placement as recipient backend rules for new deliveries. An ordinary sender SHALL use its own binding irrespective of the recipient's gateway role or whether the recipient has a gateway. Mail rule administration SHALL route to the independently authorized mailbox-owner workflow.

#### Scenario: Context-provided gateway URL avoids redundant discovery

- **WHEN** a current verified round already supplies its gateway, channel and expected binding
- **THEN** the manager reuses the pinned authority for the same email operation and avoids a redundant discovery tour
- **AND** an explicit HTTP integration can use the corresponding `/v1/email/` operation, preserving proof and binding checks

#### Scenario: No-gateway session uses the fallback surface

- **WHEN** an explicitly `--no-gateway` (`gateway_mode: bare`) agent follows `houmao-agent-email-comms` for ordinary email polling or sending
- **THEN** the skill directs the agent to `houmao-mgr agents self email ...` via the shared mailbox adapter under the process's own OS permissions
- **AND THEN** a `gateway_mode: managed` session whose gateway is dead fails closed with `gateway_dead` instead of using barebone execution

#### Scenario: Archive action is the ordinary completion reference

- **WHEN** an agent follows `houmao-agent-email-comms` after successfully processing a message on a binding that supports ordinary archive
- **THEN** the skill directs the agent to the `archive` action for completion
- **AND THEN** it describes `mark-read` as a read-state change

#### Scenario: Ordinary agent work uses a protected binding

- **WHEN** an agent processes mail on a protected binding
- **THEN** the skill directs the agent to reply when appropriate and leave filing to the backend under independent mailbox-owner authority
- **AND THEN** the agent completes the task without ordinary archive, move, or placement-changing mark
- **AND THEN** binding restrictions apply to both gatewayed and barebone paths

#### Scenario: A Sender Uses Ordinary Mail Independently of Gateway Access

- **WHEN** a caller with a verified sender binding needs to email a peer
- **THEN** the skill uses that sender binding and the selected transport's authority for submission or deposit
- **AND THEN** it explains that the recipient's backend applies its rules to new deliveries and reports the same sender-facing acceptance for Inbox and Archive placement

### Requirement: `houmao-agent-email-comms` uses direct scoped command snippets for managed-agent mail fallback commands

The packaged `houmao-agent-email-comms` skill SHALL document supported scoped `email` commands as direct fenced `bash` snippets or equivalent explicit command shapes for both gatewayed and explicitly barebone (`--no-gateway`) sessions.

At minimum, covered commands SHALL include `resolve-live`, `status`, `list`, `peek`, `read`, `send`, `post`, `reply`, `mark`, `move`, and `archive`.

For bindings that permit ordinary move, the skill SHALL document email move with the current destination option:

```bash
houmao-mgr agents self email move --message-ref <message_ref> --destination-box <box>
```

#### Scenario: Acceptance criteria

- **GIVEN** a case covered by this requirement
- **THEN** the applicable criteria below hold

The skill SHALL NOT reference `houmao-mgr internals command-templates`, command-template ids, template blockers, command-template support, or retired `tui_submission` (`authoritative: false`) fallback when explaining managed-agent email commands.

Examples in `references/scoped-cli.md` SHALL pin the resolved channel and binding. `archive`, `move`, and `mark` examples that change archived state SHALL apply only when the binding and caller allow the action. A placement refusal SHALL preserve the operation outcome and selected binding.

#### Scenario: Fallback move uses destination-box

- **WHEN** a user asks the skill to move a mailbox message to another box on a binding that permits ordinary move
- **THEN** the skill guidance shows `email move --message-ref <message_ref> --destination-box <box>`
- **AND THEN** it does not show the stale `mail move --message-ref <message_ref> --box <box>` command shape

### Requirement: Ordinary email skill preserves channel separation, binding pinning, and pagination invariants

`houmao-agent-email-comms` SHALL distinguish admin `post` from agent `self email`, enforce channel separation, binding pins from `resolve-live`, permanent `gateway_mode` routing (gatewayed fail-closed vs. barebone shared-adapter polling/sending), schema v3 pagination, `content_complete`, and `mail.attachment.owner_file`. Protected bindings reserve filing for the mailbox owner.

#### Scenario: Cross-channel address translation and unpinned mutations remain prohibited

- **WHEN** an agent operates on dual offline and online bindings
- **THEN** it never bridges channels or guesses addresses across `offline` and `online`, pins `expected_binding_id` on every channel-scoped lifecycle call, and omits `include_body` from `/v1/email/{channel}/messages`

#### Scenario: Unread Email Uses a Typed Filter

- **WHEN** an agent asks how to list its unread online mailbox
- **THEN** the example uses `houmao-mgr agents self email list --channel online --read-state unread` and the authorized GET query with `read_state=unread`
- **AND** the response is bounded metadata, and a binding conflict stops that round
