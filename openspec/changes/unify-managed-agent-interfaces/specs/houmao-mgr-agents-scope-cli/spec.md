# Spec Delta

## MODIFIED Requirements

### Requirement: Agents single scope owns explicitly selected one-agent operations

`agents single` SHALL use one group-level agent ID or name. Local gateway commands also accept a unique fresh tmux alias. Nested commands SHALL use the selected target without inferring it from the caller's session.

#### Scenario: Acceptance criteria

- **WHEN** a caller selects an agent for state, control, work, lifecycle, email or inspection
- **THEN** the command uses its group-level target and never guesses from the caller’s runtime

#### Scenario: Single prompt uses group-level selector

- **WHEN** the caller uses `houmao-mgr agents single --agent-id agent-123 control prompt --text ping`
- **THEN** the typed verbatim control operation targets only agent-123

#### Scenario: Single stop uses explicit selected-agent authority

- **WHEN** an operator runs `houmao-mgr agents single --agent-id agent-123 stop`
- **THEN** the command targets managed agent `agent-123` through the explicit selected-agent selector
- **AND THEN** the command does not infer or target the caller's current tmux session

#### Scenario: Single mail read uses group-level selector

- **WHEN** an operator runs `houmao-mgr agents single --agent-name worker-a email read --message-ref msg-1`
- **THEN** the command reads message `msg-1` for managed agent `worker-a`
- **AND THEN** it does not resolve the target from the caller's current tmux session

#### Scenario: Single scope does not expose current-session join

- **WHEN** an operator runs `houmao-mgr agents single --agent-id agent-123 join`
- **THEN** the command is not a maintained public path
- **AND THEN** the invocation fails without selecting or adopting a tmux session

#### Scenario: Single command rejects missing selector inside tmux

- **WHEN** an operator runs `houmao-mgr agents single control prompt --text ping` inside a managed tmux session without a group-level selector
- **THEN** the command fails clearly because `agents single` requires an explicit selected agent
- **AND THEN** the diagnostic points the operator to either supply a single-agent selector or use `houmao-mgr agents self control prompt`

### Requirement: Current-session gateway and mail behavior moves to agents self

Verified self and explicitly selected agent operations SHALL use `agents self` and `agents single --agent-id ID` or the supported name selector respectively. Use `control` for native input, `email` for ordinary mailbox lifecycle and `gateway` for gateway services. Administration and direct-provider targeting SHALL have distinct scopes.

#### Scenario: Self gateway prompt replaces implicit selected-agent prompt

- **WHEN** an agent wants to prompt its own managed session from inside the owning tmux session
- **THEN** the maintained command path is `houmao-mgr agents self control prompt`
- **AND THEN** `houmao-mgr agents single control prompt` requires an explicit group-level selector

#### Scenario: Self mail read replaces implicit agents mail read

- **WHEN** an agent wants to read its own mailbox message from inside the owning tmux session
- **THEN** the maintained command path is `houmao-mgr agents self email read --message-ref <ref>`
- **AND THEN** no `--agent-id`, `--agent-name`, or `--current-session` option is required

### Requirement: Self mail uses verified runtime routing for notifier rounds

`agents self email` SHALL route strictly by the verified manifest's immutable `gateway_mode` and current mailbox binding: `gateway_mode: managed` runs exclusively via `/v1/email/*` (failing closed when dead, with zero local or TUI fallback), while `gateway_mode: bare` runs one-off polling and sending via the shared mailbox adapter under local OS permissions. Both modes SHALL honor protected-binding placement controls.

#### Scenario: A Web agent completes a notifier round after launch

- **WHEN** a managed Web agent (`gateway_mode: managed`) with a live gateway verifies identity and processes its notified mail with the definition directory unavailable
- **THEN** `agents self email` reports status, lists, reads, and replies exclusively through the gateway using the current binding
- **AND THEN** ordinary archive succeeds only where the selected binding permits ordinary placement changes
- **AND THEN** mailbox commands use the verified runtime and current binding to establish the target

#### Scenario: The notified mailbox binding changes

- **WHEN** a mailbox request carries a stale expected binding ID
- **THEN** the command rejects the request before operating on the replacement mailbox

#### Scenario: Ordinary CLI archive targets a protected binding

- **WHEN** an agent tries an ordinary move, archive, or placement-changing mark on a protected binding
- **THEN** the CLI reports that the selected binding reserves placement for its backend
- **AND THEN** both gatewayed and barebone paths leave the backend's placement controls in force

#### Scenario: A managed agent’s gateway dies before self email runs

- **WHEN** a `gateway_mode: managed` agent’s gateway process is dead and the agent runs `agents self email list --channel offline`
- **THEN** the command fails closed with `gateway_dead` and does not fall back to local mailbox execution or TUI submission

#### Scenario: A barebone agent polls and sends email directly

- **WHEN** an explicitly `--no-gateway` (`gateway_mode: bare`) agent runs `agents self email list --channel offline` or `email send --channel offline`
- **THEN** `houmao-mgr` executes the one-off operation directly through the shared mailbox adapter under the agent process’s own OS permissions

### Requirement: Single Scope Sends Work Requests Without Recipient Enrollment

`agents single --agent-id ID work submit --text TEXT` SHALL submit an attributed task exclusively to a `gateway_mode: managed` target's live verified gateway (directly or via passive gateway proxy), preserving caller proof, requester policy, and attribution. Barebone (`--no-gateway`) agents MAY act as senders against gatewayed targets; targeting a barebone agent or dead gateway SHALL fail before dispatch.

#### Scenario: Alice Requests Work From Bob Across Accounts

- **WHEN** Alice runs `houmao-mgr agents single --agent-id <bob-id> work submit --text "Review PR 42"` with Bob's trusted endpoint coordinates as needed
- **THEN** the command verifies Bob's gateway and signs with Alice's configured peer credential
- **AND THEN** it reports the request reference and known admission or handoff without including Bob's private output

#### Scenario: An Operator Chooses a Source Explicitly

- **WHEN** the verified source owner passes `--source-agent-id` for a configured peer signer
- **THEN** the CLI can use that signer independently of the selected target and the source gateway's availability

#### Scenario: A New Agent Submits an Unsigned Work Request

- **WHEN** a new Alice invokes the request command on keyed Bob using an explicit unsigned selection or with no applicable signing source selected
- **THEN** the command verifies Bob's endpoint and submits one typed request without requiring Bob to enroll Alice
- **AND THEN** Bob evaluates his current policy, and the CLI reports admission or refusal under the existing request and handoff disclosure contract

#### Scenario: Carol Requests Work From Detached Bob Through Passive Ingress

- **WHEN** Carol invokes `work submit` targeting a `gateway_mode: bare` Bob or a `gateway_mode: managed` Bob whose gateway is dead (directly or through a passive endpoint)
- **THEN** the CLI fails with `gateway_required` (pointing to local `control prompt` or gatewayed launch) or `gateway_dead` (pointing to `relaunch`)
- **AND THEN** it performs no detached direct-passive fallback, unsigned retry, native prompt, terminal input, or mail retry

#### Scenario: A Barebone Agent Sends a Work Request to a Gatewayed Peer

- **WHEN** a `gateway_mode: bare` agent invokes `houmao-mgr agents single --agent-id <bob-id> work submit --text "Review PR 42"` targeting gatewayed Bob
- **THEN** `houmao-mgr` uses its normal gateway client path to verify Bob's gateway and submit the attributed work request under Bob's access policy

#### Scenario: The Request Lane Is Unavailable

- **WHEN** the selected gateway path is unavailable, the selected proof fails, or the target refuses the work-request effect
- **THEN** the CLI reports the outcome on that path
- **AND THEN** it performs no unsigned, other-path, native prompt, terminal input, or mail retry

### Requirement: Agents self scope operates on the verified current managed runtime

`houmao-mgr agents self` SHALL target the verified managed runtime. Its maintained families include identity, state, capabilities, control, relaunch, gateway, email, mailbox, memory, files, turn inspection and operation reconciliation. Installed compatible plugins can contribute chat and deferred Mail. Control and email commands SHALL require no explicit self selector.

#### Scenario: Acceptance criteria

- **GIVEN** a case covered by this requirement
- **THEN** the applicable criteria below hold

Commands that act on a terminal SHALL verify the owning tmux session. Supported headless self commands SHALL accept their verified runtime-owned manifest locator without tmux. Hermes service and TUI self commands that use native runtime authority SHALL accept verified detached daemon callers.

`agents self` commands SHALL NOT accept `--agent-id`, `--agent-name`, or `--current-session` because the target is the current managed-agent identity by definition.

`agents self control prompt` and `agents self control interrupt` SHALL use the supported control path for the current managed session without accepting explicit agent selectors.

`agents self relaunch` SHALL refresh the active tmux-backed surface for the caller's current managed session. It SHALL require resolvable current-session manifest authority. It SHALL NOT perform selected-agent registry lookup, stopped relaunchable-record revival, degraded/stale active-record recovery, or cross-session targeting.

`agents self` SHALL NOT expose selected-agent lifecycle controls that terminate or clean up the caller's own tmux-backed runtime. In particular, `agents self stop` and `agents self cleanup` SHALL NOT be maintained public paths.

#### Scenario: Self identity requires an existing managed runtime

- **WHEN** an operator runs `houmao-mgr agents self identity` inside a manually started tmux session that lacks verified managed launch authority
- **THEN** the command fails and explains that a verified managed runtime is required
- **AND THEN** it leaves the manual process and its files untouched

#### Scenario: Self command resolves current tmux identity

- **WHEN** an agent runs `houmao-mgr agents self identity` inside its own registered managed tmux session
- **THEN** the command locates the runtime manifest through the current session and verifies it
- **AND THEN** the output reports the manifest's identity without requiring `--agent-id` or `--agent-name`

#### Scenario: Self relaunch refreshes active current session

- **WHEN** an agent runs `houmao-mgr agents self relaunch` inside its own registered managed tmux session
- **THEN** the command resolves current-session manifest authority
- **AND THEN** it refreshes the active tmux-backed primary surface for that current managed session
- **AND THEN** it does not perform selected-agent stopped-record revival or degraded/stale registry recovery

#### Scenario: Self command fails outside managed session

- **WHEN** an operator runs `houmao-mgr agents self email status` with no verified current managed runtime
- **THEN** the command fails clearly
- **AND THEN** the diagnostic explains what owning session or runtime-owned context is required

#### Scenario: Self scope omits destructive lifecycle controls

- **WHEN** an operator runs `houmao-mgr agents self --help`
- **THEN** the help output lists current-session `control` (`prompt`, `interrupt`) and `relaunch`
- **AND THEN** it omits manual adoption and destructive lifecycle commands `stop` and `cleanup`
- **AND THEN** the documentation directs selected-agent stopped/degraded relaunch recovery, stop, and cleanup to `houmao-mgr agents single --agent-id <id> ...` or `houmao-mgr agents single --agent-name <name> ...`

#### Scenario: A Detached Hermes Tool Uses the Self Scope

- **WHEN** a current managed Hermes service or TUI tool invokes `agents self identity`, `agents self state`, or a supported self email command outside tmux
- **THEN** the command targets the verified current managed runtime without accepting an explicit agent selector and routes live operations through its launch-coupled gateway (or shared adapter if launched with `--no-gateway`)
- **AND THEN** terminal-specific operations continue to require their own supported authority

## ADDED Requirements

### Requirement: Managed Target Selection Is Discoverable Before Dispatch

The manager SHALL expose actor-addressed group communication under verified self, peer work under an explicitly selected Houmao agent, and current usable operations under capabilities. It SHALL describe target types, exemplify required parameters and resolve ordinary managed endpoints and signing internally.

#### Scenario: A Peer Wants to Talk to B

- **WHEN** a managed caller selects `agents self chat send --to B --text TEXT`
- **THEN** the client selects its own gateway and names B as a CCCC Actor, with `chat members` identifying legal recipients

#### Scenario: A Peer Wants B to Do Work

- **WHEN** the caller selects `agents single --agent-id ID work submit --text TEXT`
- **THEN** the manager verifies the target Houmao agent and submits under the caller’s work-request authority

#### Scenario: A Managed Agent Runs a Retired Entry Point

- **WHEN** an agent attempts to use the former standalone gateway CLI, a duplicate prompt leaf, or generic signed HTTP as the normal command for one of these effects
- **THEN** the old managed spelling returns non-executing guidance to its canonical operation, and integration-only access requires its own explicit entrypoint
