# managed-agent-operation-discovery Specification

## Purpose

Help managed agents discover, invoke, and recover the one supported operation for an intent across the manager, installed services, gateway HTTP, and runtime guidance.

## Requirements

### Requirement: Each Managed Intent Has One Authoritative Operation

Each managed operation SHALL have a stable ID, audience, target, one canonical CLI invocation, parameter definitions, effects, return shape, and recovery guidance. A gateway-backed operation SHALL declare one method and route template. Offline help, installed guidance, notices, and the gateway SHALL agree on this contract. Local-only operations SHALL identify their local authority.

#### Scenario: An agent decides where to send a message

- **WHEN** a peer starts at `houmao-mgr agents self --help`
- **THEN** help points to self chat for CCCC Actor recipients, self email for an address on a selected channel, and selected-agent work submission for a Houmao agent ID
- **AND** privileged verbatim turn control and public notifications identify their distinct effects and callers

#### Scenario: A package registers a competing operation

- **WHEN** two contributions claim the same managed intent ID, command path or gateway method and path in the same instance namespace
- **THEN** the conflicting contribution fails with a named diagnostic and core operations remain accessible
- **AND** a second spelling for a retired operation can return corrective help but cannot dispatch

#### Scenario: A core operation has no gateway dependency

- **WHEN** an agent asks who it is while its gateway is offline
- **THEN** `agents self identity` verifies its runtime locally and help states that the operation uses the managed identity authority

#### Scenario: An Agent Discovers an Existing Core Operation

- **WHEN** an agent looks for runtime state, usage, a file mount, its memory memo, or reminders
- **THEN** each supported effect has a canonical entry giving its actual scope, method and resource where applicable, read or mutation effect, return class, and minimal command
- **AND** state help covers supported detached managed runtimes, while gateway health and native readiness identify their separate evidence

### Requirement: Static Help Precedes Live Target Selection

Managed help SHALL work without identity, credentials, network, target selectors, or service startup. It SHALL give an intent, legal inputs, a minimal invocation, an observable success effect, and the amount of content returned. Help for managed chat SHALL exclude provider-direct commands.

#### Scenario: An agent explores nested help from an empty directory

- **WHEN** the caller opens selected-agent work help or installed managed chat help
- **THEN** it can discover the correct target, flags, return size and examples without proving identity or contacting a provider
- **AND** a core-only installation can explain that team chat requires an optional installed command contribution

### Requirement: Live Capabilities Describe the Verified Target

`houmao-mgr agents self capabilities` and policy-protected `GET /v1/capabilities` SHALL report bounded, read-only caller-visible operations, instances, command templates, routes, and readiness for gatewayed agents (`gateway_mode: managed`), failing closed when the gateway is dead. On barebone agents (`gateway_mode: bare`), `agents self capabilities` SHALL return a static bare-mode summary without a second policy engine.

#### Scenario: Two authorized chat bindings exist

- **WHEN** a managed agent has access to two CCCC instances and initiates a new send without selecting one
- **THEN** it gets an ambiguity error and the exact invocation for each permitted instance before any message is sent
- **AND** a handle from one instance pins subsequent operations to it, and an explicitly conflicting instance fails closed

#### Scenario: Attachment is healthy while the provider is offline

- **WHEN** the caller can inspect an instance whose qualified operation currently lacks a provider connection
- **THEN** capabilities distinguishes the unavailable service from missing permission or an empty inbox
- **AND** a caller without visibility cannot learn the identity of another caller’s instances, recipients, or grants

#### Scenario: A barebone agent checks its capabilities

- **WHEN** an agent launched explicitly with `--no-gateway` (`gateway_mode: bare`) runs `houmao-mgr agents self capabilities`
- **THEN** the command returns `gateway_mode: bare` with only its supported one-off local email polling/sending, outbound sender, and host inspection commands
- **AND** it reports gateway-backed capabilities such as CCCC chat, work requests, files, reminders, and mail-notifier as unavailable without contacting a gateway

#### Scenario: A gatewayed agent checks capabilities after its gateway dies

- **WHEN** an agent launched with `gateway_mode: managed` has a dead gateway and runs `houmao-mgr agents self capabilities`
- **THEN** the command fails closed with `gateway_dead` and directs the caller to persisted artifacts or `relaunch`
- **AND** it does not synthesize barebone capabilities for that dead gatewayed agent

#### Scenario: A caller uses a remote gateway behind a path prefix

- **WHEN** an integration supplies a verified gateway base URL with its configured HTTPS path prefix
- **THEN** the client appends the canonical operation path exactly once and verifies the expected owner, generation and listener
- **AND** presenting a complete plugin URL as a base yields a safe correction before dispatch

### Requirement: Placement Follows Permanent Gateway Mode and Process Continuity

Every capability SHALL belong to one ownership tier: Host Control Plane (`houmao-mgr` lifecycle, provisioning, policy, `self identity`, persisted artifacts), Gateway Runtime (`agent-gateway` and plugins for all live gatewayed operations, AuthZ, queues, leases, and HTTP), or Barebone One-Off Client (`houmao-mgr` outbound sender and shared-adapter email strictly for `--no-gateway` agents). Direct provider CLIs stay outside managed commands.

#### Scenario: A gatewayed agent invokes a live capability

- **WHEN** a caller invokes any live runtime operation (`email`, `chat`, `cccc-mail`, `work submit`, `control prompt`, `control interrupt`, `memory`, `files`, `reminders`, `mail-notifier`, or `capabilities`) against a `gateway_mode: managed` agent
- **THEN** `houmao-mgr` dispatches solely through that agent’s live gateway without duplicating domain logic or falling back to local execution when the gateway is dead

#### Scenario: A barebone agent acts as a one-off sender or email client

- **WHEN** a `gateway_mode: bare` agent runs `houmao-mgr` to submit work to a gatewayed peer, send an immediate local prompt to another bare target, or poll/send email through the shared mailbox adapter
- **THEN** `houmao-mgr` executes that one-off interaction without requiring a gateway on the barebone caller
- **AND** operations that require a gateway daemon, AuthZ perimeter, or lease (such as CCCC chat, `work submit` targeting the bare agent, `files`, `memory`, `reminders`, or `mail-notifier`) fail explicitly before side effects

### Requirement: Discovery Can Be Qualified Independently of Coaching

Qualification SHALL exercise the installed manager, production notices, and the real optional integration. A discovery run SHALL distinguish operations learned from help, notices, and typed errors from commands supplied in the test instructions.

#### Scenario: Four peers discover team communication during a real task

- **WHEN** four Qwen 3.8 agents receive a team objective and manager entrypoint without prewritten chat commands
- **THEN** the tester records how each peer finds recipients, exchanges introductions and requested conversational acknowledgments, and uses the communication channel during the 20-minute CUDA window
- **AND** native command and outcome evidence records successful uncoached discovery and recovery separately from communication delivery, team selection, and CUDA correctness

#### Scenario: Known agent mistakes are replayed

- **WHEN** qualification replays a wrong send mode, gateway-only pull, pasted plugin URL, misplaced scope selector, and unsupported unread filter
- **THEN** each correction leads to the right usable command or field on the next attempt, with zero unintended writes or disclosure of submitted values
