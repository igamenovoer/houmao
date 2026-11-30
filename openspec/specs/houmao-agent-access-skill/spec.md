# houmao-agent-access-skill Specification

## Purpose

Guide operators and managed peers through retained gateway policy, SSH key enrollment, and authorized calls to a selected agent.

## Requirements

### Requirement: The Agent Access Routine Preserves Actor and Target Scope
Houmao SHALL expose `agent-access` as the `houmao-agent-access` child of `houmao-shared-routines` for both actor entrypoints. It SHALL provide read-only help and distinguish execution-owner policy changes, live gateway administrator operations, and verified peer operations.

#### Scenario: Managed Agent Requests a Grant
- **WHEN** a caller in the managed-agent frame asks to grant itself access to a peer
- **THEN** the routine explains the target owner's enrollment and grant workflow
- **AND THEN** it preserves the managed-agent frame and avoids attempting owner-local administration

#### Scenario: User Asks Where to Configure a Model Credential
- **WHEN** the task concerns a model-provider login or API credential
- **THEN** the routine hands off to the provider credential workflow without changing gateway policy

### Requirement: Owner Policy Guidance Uses the Retained Target Policy
The routine SHALL teach selection of the target by identity and execution owner, explicit initialization, principal and public-key enrollment, scoped grants and roles, inspection, explanation, revocation, and rotation. It SHALL identify which owner-local operations are available with the gateway detached.

#### Scenario: Owner Grants a Peer Permission to Read a Mount
- **WHEN** the target owner supplies a verified peer public key and an exact mount resource
- **THEN** the routine guides the owner through retaining the principal, enrolling the key, granting `files.read` on `files:<mount-id>`, and checking the grant with `access explain`
- **AND THEN** it distinguishes retained policy from whether the live gateway can verify the mount

### Requirement: Roster Guidance Describes Open and Keyed Modes
The routine SHALL teach that a verified initialized empty roster grants all supported gateway permissions to reachable callers, subject to operation prerequisites. It SHALL describe the first-key and last-key transitions, proof of possession, and the distinction between administrator qualification and credential enrollment.

#### Scenario: Operator Rotates the Only Administrator Key
- **WHEN** the operator intends to keep the gateway in keyed mode during rotation
- **THEN** the routine teaches adding the replacement administrator before removing the old qualification
- **AND THEN** it identifies revocation separately when the old key must lose all ability to prove its principal

### Requirement: Peer Guidance Uses Verified Gateway Coordinates

The access routine SHALL explain public identity and verified gateway coordinates. Ordinary operations SHALL use the canonical manager command with harness signing. Explicit integrations SHALL use `houmao-mgr internals gateway call`, trusted base URL, owner, context, generation, presence and applicable TLS authority. The skill SHALL keep credential material out of prompts, diagnostics and ordinary results.

#### Scenario: Managed Peer Calls a Gateway Across Accounts

- **WHEN** a peer needs to perform an authorized routine operation on an explicit target
- **THEN** the skill resolves its canonical managed command and verifies source and target independently
- **AND** a caller explicitly requesting integration-level signed HTTP receives the scoped integration client and exact canonical route

### Requirement: Access Guidance Binds Resource Templates Explicitly

The access routine SHALL teach `role-put --template --resource` and subsequent role assignment for exact skill mounts, mailbox bindings, AG-UI threads, and plugin instances. It SHALL expose concrete effects and template version through policy inspection.

#### Scenario: Alice Proposes a Skill Update and Bob Publishes It

- **WHEN** Bob delegates editing but retains publication authority
- **THEN** the routine binds `skill-editor` to Bob's exact discovered `files:<mount-id>` for Alice and shows how a separate `skill-publisher` assignment on that mount authorizes publication
- **AND THEN** it routes draft, commit, and publication operations to `houmao-agent-files`

#### Scenario: Alice Reviews a Skill and Keeps Ordinary Contact

- **WHEN** Bob assigns Alice `skill-reviewer` on one mount and keeps the requester default
- **THEN** the routine explains that the reviewer role adds exact mount access and leaves Alice eligible for default work-request authority under her verified identity
- **AND THEN** it shows how disabling fallback for Alice removes default-derived effects while keeping her review access

#### Scenario: Alice Sends Ordinary Email to Bob

- **WHEN** Alice needs to email Bob from Alice's address
- **THEN** the routine routes the send through Alice's own verified mailbox and Bob's recipient address
- **AND THEN** it explains that the selected transport handles submission or deposit and that Bob's mailbox backend owns placement
- **AND THEN** it explains that the `mailbox-sender` template delegates sending with Bob's exact binding

#### Scenario: Bob Applies His Mailbox Placement Policy

- **WHEN** Bob wants to see Alice's gateway status grant separately from his rule for Alice's mail
- **THEN** the routine shows gateway policy inspection for the verified principal and mailbox policy inspection for the explicit sender address on the selected backend binding
- **AND THEN** it explains that the backend matches sender metadata and that gateway grants depend on verified gateway identities
- **AND THEN** it explains that the gateway can relay an owner-signed rule update through `POST /v1/mail/{channel}/policy/apply` and that a capable backend independently verifies the operation before applying it
- **AND THEN** it directs the mailbox owner to independently verify the applied revision and outcome through the authorized backend or its trusted connector
- **AND THEN** it explains that the backend files matching new mail directly into Archive, leaves existing Inbox items in place when a rule changes, and leaves archived items in Archive when a sender is unblocked
- **AND THEN** it explains that an authorized native mailbox view shows the same backend placement and that a protected binding keeps placement authority outside ordinary gateway credentials

#### Scenario: Bob Delegates Plugin Access

- **WHEN** Bob's owner selects a plugin instance and an exact declared action such as reading the CCCC binding
- **THEN** the routine places the selected action on the one canonical instance resource with `--template plugin-actions` and `--action`
- **AND THEN** it explains the difference between retained role membership and current live applicability

### Requirement: Access Guidance Explains Managed-Self Registration

The access routine SHALL present `managed-self` registration, stable peer enrollment, and `agent-admin` qualification as separate sources of authority. It SHALL teach automatic signing with the verified generation's key in the owner-private SQLite credential store. Environment variables SHALL serve only as runtime locators. The routine SHALL preserve the empty-roster rule regardless of managed-self registration.

#### Scenario: Bob Registers While the Roster Is Empty

- **WHEN** Bob's owner provisions the public registration for his managed generation
- **THEN** the routine explains that the gateway remains open until an administrator key is added
- **AND THEN** it explains that later keyed self calls use the current runtime credential for supported own-agent non-admin effects and their ordinary eligibility checks

#### Scenario: Alice Needs Access to a Peer

- **WHEN** Alice presents a managed-self registration for her own runtime while seeking access to Bob
- **THEN** the routine keeps that registration scoped to Alice's own runtime and guides her toward Bob's default or a stable peer credential for an explicitly assigned effect
- **AND THEN** it explains that Bob's default requires no Bob-side enrollment
- **AND THEN** it keeps the self private key in Alice's owner-private SQLite credential store and omits it from command output

#### Scenario: A New Worker Continues in Bob's Current Generation

- **WHEN** Bob's next headless turn starts a new worker or Bob recovers a process within the same verified generation
- **THEN** the routine directs Bob to the same self commands, which load the currently registered key from the owner-private database automatically
- **AND THEN** it explains that gateway detach and reattach preserve this key and a new generation receives a fresh key

#### Scenario: Bob Rotates a Managed-Self Key

- **WHEN** Bob needs to replace the one registered key for his current generation
- **THEN** the routine explains how proof with the registered key or current admin authority can approve the replacement
- **AND THEN** if the registered key is missing, invalid, or revoked, it directs Bob to explicit admin recovery or an authorized relaunch for a new generation
### Requirement: Agent access covers self-key lifecycle, detached default-group, and immediate admission feedback
`houmao-agent-access` SHALL document `agents single ... access self-key {rotate|revoke}`, `access default-group set --passive-url`, `access list` roster, default, and fallback inspection, grant/revoke admission feedback on stderr, the three assignable peer roles, the five named default choices, and exact-resource role templates. It SHALL teach an exact status grant with disabled verified fallback.

#### Scenario: Owner or peer inspects default group, rotates self-key, or applies role templates
- **WHEN** an owner sets `default-group` on a detached target, rotates a `managed-self` key, or creates a scoped mount/plugin role
- **THEN** `commands/policy.md` and `SKILL-MAIN.md` cover `self-key {rotate|revoke}`, `--passive-url`, `access list`, stderr admission feedback, the five default choices, the three assignable peer roles, and `--template --resource`

### Requirement: Agent access fixes policy.md formatting, replaces informal names, and normalizes subcommand table
`houmao-agent-access` SHALL keep a blank line before the built-in group heading in `commands/policy.md`, use neutral operator/caller/target terminology in the policy examples, and remove `()` from the `Subcommand` column of `SKILL-MAIN.md`'s `## Subcommands` table (`help`, `provision`, etc.).

#### Scenario: Formatting and terminology match suite-wide standards
- **WHEN** a reviewer inspects `houmao-agent-access/SKILL-MAIN.md` and `commands/policy.md`
- **THEN** `commands/policy.md` has clean Markdown spacing before headings and neutral caller/target wording
- **AND THEN** `SKILL-MAIN.md` `## Subcommands` uses bare subcommand names in the `Subcommand` column while keeping `X->cmd()` syntax in prose designators

### Requirement: Agent access preserves authority separation, roster transitions, rotation order, and secret safety
`houmao-agent-access` SHALL preserve `## Actor Frame Gate`, authority separation (execution owner, live admin, managed peer, operator), empty-roster open mode vs keyed mode, enrolling replacement admin key before revoking sole admin key, and non-disclosure of private keys, proofs, or owner-private files, plus `references/access-scope.md`.

#### Scenario: Sole administrator rotation preserves keyed mode without leaking keys
- **WHEN** an operator rotates the sole administrator key in `houmao-agent-access`
- **THEN** the workflow enrolls and qualifies the replacement key before revoking the old key and never prints private keys or proof material
### Requirement: Access Guidance Teaches Peer Roles and Exact Status Access

The access routine SHALL teach explicit target-scoped assignment, inspection, expiry, and revocation of the cumulative `agent-requester`, `agent-maintainer`, and `agent-operator` roles. Its examples SHALL identify the exact effect, verified actor, and target. The routine SHALL teach an explicit `agent.status.read` grant and disabled principal fallback for status-only access.

#### Scenario: Alice Has an Exact Status Grant

- **WHEN** Bob's owner needs to let verified Alice inspect readiness under a keyed policy
- **THEN** the routine's `commands/policy.md` shows `access grant alice agent agent.status.read` and `access default-fallback set alice disabled` for Bob
- **AND THEN** it uses `access explain` to verify the exact grant and the refusal of inherited work-request authority
- **AND THEN** detailed state, usage, transcripts, and artifacts require separate authority

#### Scenario: Alice Can Request Work

- **WHEN** Bob's owner wants Alice to submit attributed work requests in addition to reading status
- **THEN** the routine uses `builtin:agent-requester` and explains how to inspect `agent.status.read` and `agent.request.submit`
- **AND THEN** it explains that ordinary mail uses the sender's verified mailbox and that Bob's mailbox backend applies its own placement rules

#### Scenario: Alice Can Maintain Common Plugins

- **WHEN** Bob's owner wants Alice to update qualified common skills and MCP resources as well as communicate through requester routes
- **THEN** the routine uses `builtin:agent-maintainer` and explains its draft, commit, and publish effects on qualified common resources
- **AND THEN** it keeps gateway plugin instance access, opaque native-special plugins, and direct session control outside the role

#### Scenario: Alice Can Control the Turn

- **WHEN** Bob's owner also wants to permit verbatim prompts, supported native slash commands, or interruption
- **THEN** the routine uses `builtin:agent-operator` and shows its inherited communication and common-plugin maintenance permissions
- **AND THEN** it keeps raw keys and session, model, or admission overrides separately authorized

#### Scenario: Alice Is Delegated Agent Administration

- **WHEN** Bob's owner intends to authorize Alice for `agent-admin` on Bob
- **THEN** the routine guides qualification of Alice's intended SSH key on Bob's existing administrator roster
- **AND THEN** it keeps retained policy administration in Bob's verified execution-owner context

#### Scenario: The Access Entry Page Summarizes the Current Catalog

- **WHEN** a caller asks the access routine for help through `SKILL-MAIN.md`
- **THEN** the help identifies `agent-requester`, `agent-maintainer`, and `agent-operator` as the three assignable peer roles
- **AND THEN** it distinguishes system-controlled `managed-self` and `agent-admin` membership from default selection and routes exact status-only access to `commands/policy.md`

### Requirement: Access Guidance Teaches Default and Principal Fallback Administration

The access routine SHALL teach the retained default, initial `agent-requester` group, and admin-exclusive `access default-group set <group>` and `access default-fallback set <principal> enabled|disabled` commands. It SHALL teach how policy inspection distinguishes signed identity, explicit permissions, per-principal suppression, unsigned admission, open-roster administration, and default-derived permissions.

#### Scenario: Alice Contacts Bob Without Enrollment

- **WHEN** Alice has no explicit assignment or enrollment with keyed Bob
- **THEN** the routine describes the available `agent-requester` default effects and verifies the selected target and operation
- **AND THEN** it explains that a retained `builtin:` group assignment or disabled fallback suppresses the default for the verified caller and that eligible unsigned input uses the configured default
- **AND THEN** it explains that independently verified attribution depends on the selected transport's proof support

#### Scenario: Bob Inspects the Default for Unsigned Work Requests

- **WHEN** Bob's owner inspects Alice's exact status grant and disabled fallback alongside the `agent-requester` default
- **THEN** `commands/policy.md` explains that Bob denies work requests under Alice's verified status-only policy and admits eligible unsigned work requests under the default
- **AND THEN** it identifies unsigned admission as a separate target policy decision and explains that ordinary mail follows its own backend rules

#### Scenario: Bob Changes the Default Through Agent Administration

- **WHEN** Bob's admin wants to change the default
- **THEN** the routine uses the verified target and `access default-group set <group>` with a current canonical built-in name
- **AND THEN** `commands/policy.md` lists the three peer groups, `managed-self`, and `agent-admin` as the five current defaults, subject to each operation's prerequisites
- **AND THEN** it checks the committed setting and explains that an `agent-admin` default gives otherwise-unassigned eligible callers the setter permission without qualifying an admin key

#### Scenario: Bob's Admin Updates Fallback While He Is Stopped

- **WHEN** Bob's admin needs to change the retained default or a principal's fallback setting while Bob is stopped or his gateway is detached
- **THEN** the routine selects the explicit owner-local or verified direct passive path and uses the same effective admin requirement
- **AND THEN** it explains that the update governs subsequent gateway permission decisions without starting Bob or attaching a gateway

#### Scenario: A Built-in Assignment Expires

- **WHEN** Bob's owner inspects Alice's expired explicit `builtin:` group assignment
- **THEN** the routine distinguishes expiration of assigned effects from removal of the retained assignment
- **AND THEN** it explains that default fallback can apply after the last retained `builtin:` assignment is removed if fallback is enabled for Alice

#### Scenario: Bob Inspects a Migrated Status-Only Default

- **WHEN** Bob's owner inspects an earlier observer default retained as an exact status-only policy
- **THEN** the routine explains the status-only effects shown by inspection
- **AND THEN** it uses the current catalog for any replacement
