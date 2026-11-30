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

When current prompt or recent mailbox context does not provide the exact live gateway endpoint, the skill SHALL direct the agent to `houmao-mgr agents self email resolve-live` for the current managed session or `houmao-mgr agents single --agent-name|--agent-id ... mail resolve-live` for a selected managed agent.

When the resolved mailbox binding reports no live gateway facade, the skill SHALL direct the agent to the supported no-gateway fallback surface for the active transport instead of guessing a gateway endpoint.

The skill SHALL continue to treat `message_ref` and `thread_ref` as opaque shared-mailbox references across all of those actions.

The skill SHALL direct ordinary state and placement actions according to the selected binding's capabilities. On protected bindings, backend placement control SHALL apply to shared gateway calls, manager fallback, and direct transport access.

The skill's `SKILL-MAIN.md`, `commands/resolve-live.md`, `commands/status.md`, and `references/endpoint-contract.md` SHALL use the selected channel's effective capabilities and `expected_binding_id`. The `archive`, `move`, and `mark` action pages and `references/managed-agent-fallback.md` SHALL explain which operations require placement authority. Ordinary read and answered flags SHALL remain distinct from changes to archived state or folder membership.

The endpoint reference SHALL document binding-scoped send, reply, post, and owner-file attachment permissions under the Write Permissions anchor used by the action pages. It SHALL describe sender-address blocking and direct Archive placement as recipient backend rules for new deliveries. An ordinary sender SHALL use its own binding irrespective of the recipient's gateway role or whether the recipient gateway is attached. Mail rule administration SHALL route to the independently authorized mailbox-owner workflow.

#### Scenario: Context-provided gateway URL avoids redundant discovery

- **WHEN** a current verified round already supplies its gateway, channel and expected binding
- **THEN** the manager reuses the pinned authority for the same email operation and avoids a redundant discovery tour
- **AND** an explicit HTTP integration can use the corresponding `/v1/email/` operation, preserving proof and binding checks

#### Scenario: No-gateway session uses the fallback surface

- **WHEN** an agent follows `houmao-agent-email-comms` for ordinary mailbox work
- **AND WHEN** `houmao-mgr agents self email resolve-live` reports `gateway: null`
- **THEN** the skill directs the agent to the supported fallback surface for the resolved transport
- **AND THEN** it does not guess a localhost port or invent a direct shared-gateway endpoint

#### Scenario: Archive action is the ordinary completion reference

- **WHEN** an agent follows `houmao-agent-email-comms` after successfully processing a message on a binding that supports ordinary archive
- **THEN** the skill directs the agent to the `archive` action for completion
- **AND THEN** it describes `mark-read` as a read-state change

#### Scenario: Ordinary agent work uses a protected binding

- **WHEN** an agent processes mail on a protected binding
- **THEN** the skill directs the agent to reply when appropriate and leave filing to the backend under independent mailbox-owner authority
- **AND THEN** the agent completes the task without ordinary archive, move, or placement-changing mark
- **AND THEN** binding restrictions apply to every ordinary path, including no-gateway fallback

#### Scenario: A Sender Uses Ordinary Mail Independently of Gateway Access

- **WHEN** a caller with a verified sender binding needs to email a peer
- **THEN** the skill uses that sender binding and the selected transport's authority for submission or deposit
- **AND THEN** it explains that the recipient's backend applies its rules to new deliveries and reports the same sender-facing acceptance for Inbox and Archive placement

### Requirement: `houmao-agent-email-comms` uses direct scoped command snippets for managed-agent mail fallback commands

The packaged `houmao-agent-email-comms` skill SHALL document supported managed-agent mail fallback commands as direct fenced `bash` snippets or equivalent explicit command shapes.

At minimum, covered fallback commands SHALL include `resolve-live`, `status`, `list`, `peek`, `read`, `send`, `post`, `reply`, `mark`, `move`, and `archive`.

For bindings that permit ordinary move, the skill SHALL document fallback mail move with the current destination option:

```bash
houmao-mgr agents self email move --message-ref <message_ref> --destination-box <box>
```

#### Scenario: Acceptance criteria

- **GIVEN** a case covered by this requirement
- **THEN** the applicable criteria below hold

The skill SHALL NOT reference `houmao-mgr internals command-templates`, command-template ids, template blockers, or command-template support when explaining managed-agent mail fallback commands.

Examples in `references/managed-agent-fallback.md` and `references/scoped-cli.md` SHALL pin the resolved channel and binding. `archive`, `move`, and `mark` examples that change archived state SHALL apply only when the binding and caller allow the action. A placement refusal SHALL preserve the operation outcome and selected binding.

#### Scenario: Fallback move uses destination-box

- **WHEN** a user asks the skill to move a mailbox message to another box on a binding that permits ordinary move without a live gateway facade
- **THEN** the skill guidance shows `mail move --message-ref <message_ref> --destination-box <box>`
- **AND THEN** it does not show the stale `mail move --message-ref <message_ref> --box <box>` command shape

### Requirement: Ordinary email skill preserves channel separation, binding pinning, and pagination invariants

`houmao-agent-email-comms` SHALL distinguish admin `post` from agent `self mail`. It SHALL teach channel separation, binding pins from `resolve-live`, reconciliation of `authoritative: false`, bounded schema v3 pagination, `content_complete` checks, and `mail.attachment.owner_file`. Ordinary archive follows successful required replies where the binding permits it. Protected bindings reserve filing for the independently authorized mailbox owner.

#### Scenario: Cross-channel address translation and unpinned mutations remain prohibited

- **WHEN** an agent operates on dual offline and online bindings
- **THEN** it never bridges channels or guesses addresses across `offline` and `online`, pins `expected_binding_id` on every channel-scoped lifecycle call, and omits `include_body` from `/v1/email/{channel}/messages`

#### Scenario: Unread Email Uses a Typed Filter

- **WHEN** an agent asks how to list its unread online mailbox
- **THEN** the example uses `houmao-mgr agents self email list --channel online --read-state unread` and the authorized GET query with `read_state=unread`
- **AND** the response is bounded metadata, and a binding conflict stops that round
