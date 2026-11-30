# Spec Delta

## MODIFIED Requirements

### Requirement: Persist a session manifest JSON

The system SHALL persist a session manifest JSON (session handle) alongside the brain manifest for audit, resume, stop, gateway lifecycle authority, and tmux-backed relaunch authority. Every session manifest SHALL record an immutable `gateway_mode` (`managed` by default, or `bare` when launched explicitly with `--no-gateway`).

#### Scenario: Acceptance criteria

- **GIVEN** a case covered by this requirement
- **THEN** the applicable criteria below hold

For tmux-backed sessions, that manifest SHALL persist normalized session authority that includes at minimum:

- runtime-owned session identity and paths
- authoritative `agent_id` and canonical `agent_name`
- immutable `gateway_mode` (`managed` or `bare`)
- persisted tmux session identity
- agent process pid when a live agent worker process currently exists
- secret-free agent relaunch authority needed for later gateway-managed or CLI-managed relaunch
- the backend-specific runtime control authority needed for launch-coupled gateway operation or barebone local control

For native headless tmux-backed sessions, that manifest SHALL additionally persist enough authority for the gateway or barebone local controller to launch future headless turns from manifest-owned state even when no live worker process currently exists.

For tmux-backed supported surfaces, the manifest SHALL be the stable authority for launch-coupled gateway operation, persisted artifact inspection, and relaunch rather than relying on `gateway_manifest.json`, `attach.json`, or duplicated legacy `backend_state` blobs.

#### Scenario: Start session writes a manifest with normalized session authority

- **WHEN** a developer starts a managed session with default settings or explicit `--no-gateway`
- **THEN** the system writes a session manifest JSON recording immutable `gateway_mode: managed` (default) or `gateway_mode: bare` (`--no-gateway`), backend type, canonical session authority, persisted tmux session identity, and relaunch fields
- **AND THEN** no live operation can mutate `gateway_mode` after launch

#### Scenario: Native headless manifest remains attachable between turns

- **WHEN** a managed native headless tmux-backed session finishes a turn and no live headless worker process is currently running
- **THEN** the persisted manifest retains `gateway_mode` and the authority needed for future turns and relaunch
- **AND THEN** a missing live `agent_pid` does not invalidate that manifest

#### Scenario: Resume tmux-backed session uses manifest authority rather than gateway bootstrap publication

- **WHEN** a developer inspects or relaunches a tmux-backed session from a persisted session manifest
- **THEN** the system uses the manifest's persisted authority and `gateway_mode` as the source of truth
- **AND THEN** it does not require `gateway_manifest.json` or `attach.json` to remain authoritative

## ADDED Requirements

### Requirement: Managed launches couple gateway lifecycle permanently by default

All maintained managed-agent launches SHALL start a permanent gateway (`gateway_mode: managed`) by default unless `--no-gateway` selects a barebone agent (`gateway_mode: bare`). Gateway startup failure SHALL abort and clean up a gatewayed launch. Underlying body restarts SHALL occur behind a live gateway, while gateway death SHALL mark the agent dead with persisted artifacts left inspectable until restart or relaunch.

#### Scenario: Default managed launch couples gateway and agent startup

- **WHEN** an operator launches a managed agent without `--no-gateway`
- **THEN** the runtime starts both the agent body and its gateway as one `gateway_mode: managed` unit
- **AND THEN** if the gateway fails to reach readiness during launch, the runtime cleans up the started body and returns a launch failure instead of leaving a detached session

#### Scenario: Gateway death marks a managed agent dead without fallback

- **WHEN** the gateway process of a `gateway_mode: managed` agent dies while or after the underlying body ran
- **THEN** the runtime marks the agent dead for live operations, treats lost in-memory gateway state as unrecoverable without automatic replay, keeps persisted manifest/state/usage/turn artifacts readable, and requires `relaunch` or a fresh launch to restore live service

### Requirement: Runtime email commands follow permanent gateway mode without TUI fallback

The runtime SHALL route scoped `email` commands strictly by immutable `gateway_mode`: `gateway_mode: managed` sessions SHALL execute exclusively through their live gateway `/v1/email/*` facade and fail closed on gateway death, while `gateway_mode: bare` sessions SHALL execute directly through the shared mailbox adapter under local OS authority. Non-authoritative TUI-mediated mail submission SHALL be retired.

#### Scenario: Gatewayed runtime executes email only through its gateway

- **WHEN** a `gateway_mode: managed` session runs `email list`, `email send`, or `email reply`
- **THEN** execution routes through `/v1/email/*` on its live gateway and returns an authoritative receipt or fails closed with `gateway_dead` if the gateway is dead
- **AND THEN** the runtime never prompts the TUI to execute mailbox instructions as a fallback

#### Scenario: Barebone runtime executes one-off email through the shared mailbox adapter

- **WHEN** a `gateway_mode: bare` (`--no-gateway`) session runs `email list`, `email send`, or `email reply`
- **THEN** execution runs directly through the shared mailbox adapter under the calling process's own OS permissions and returns an authoritative result without prompting a TUI or requiring a gateway

## REMOVED Requirements

### Requirement: Runtime mail commands keep one operator surface while allowing gateway-backed shared mailbox interaction

**Reason**: Replaced by `Runtime email commands follow permanent gateway mode without TUI fallback`, retiring non-authoritative TUI-mediated mailbox submission and dead-gateway fallback.

**Migration**: Route gatewayed sessions through `/v1/email/*` (fail closed on dead gateway) and restrict shared-adapter direct email to explicit `--no-gateway` barebone launches.
