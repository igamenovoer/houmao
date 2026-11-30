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

### Requirement: Managed Launch Requires Verified Managed-Self Registration

The owner runtime SHALL provision the managed-self key and registration before native startup. A managed launch SHALL validate its registration before declaring combined readiness.

#### Scenario: Managed-self registration fails before gateway readiness

- **WHEN** the launcher cannot validate the generation's private key and matching registration
- **THEN** the runtime aborts the launch and cleans up the resources acquired by that attempt

#### Scenario: An explicitly bare agent starts

- **WHEN** the caller requests `--no-gateway`
- **THEN** the runtime provisions the agent's outbound signing identity and persists bare mode

#### Scenario: A headless worker exits or a native process restarts

- **WHEN** Houmao verifies that a later turn or recovered process still belongs to Bob's same live managed generation
- **THEN** self commands can use the previously registered key from SQLite without a new registration
- **AND THEN** an authorized relaunch that creates a new generation provisions a fresh key

### Requirement: Managed Runtime Startup Rolls Back Required Resources

If any required launch step fails, the runtime SHALL roll back resources acquired for that attempt, withdraw its partial discovery, and report the launch failure. Gateway readiness is required for managed launches. Cleanup SHALL remain scoped to the verified execution owner and generation.

#### Scenario: A local or delegated managed launch fails after native startup

- **WHEN** manifest publication, registration, or required gateway readiness fails
- **THEN** the owner cleans up its started body and gateway, preserves unrelated resources, and reports any incomplete cleanup
- **AND** a delegated owner returns a correlated failure and the caller does not publish a live locator or repeat the launch

#### Scenario: Manifest write fails after the backend starts
- **WHEN** a new managed backend and its observer start but the runtime fails to write the session manifest
- **THEN** Houmao stops the backend and observer resources acquired for that attempt
- **AND THEN** the failed attempt has no live managed discovery record
- **AND THEN** a fresh launch can be attempted after the underlying error is resolved

#### Scenario: Required publication fails after a session manifest is created
- **WHEN** a managed launch writes its manifest but fails to publish required gateway capability or readiness authority
- **THEN** Houmao rolls back the new launch resources and withdraws any partial discovery owned by that generation
- **AND THEN** another generation, preexisting provider resources, operator-owned paths, and the shared tmux server remain intact
- **AND THEN** the result identifies the startup failure and reports any incomplete cleanup

### Requirement: Managed launches couple gateway lifecycle permanently by default

All maintained managed-agent launches SHALL start a permanent gateway (`gateway_mode: managed`) by default unless `--no-gateway` selects a barebone agent (`gateway_mode: bare`). Gateway startup failure SHALL abort and clean up a gatewayed launch. Underlying body restarts SHALL occur behind a live gateway, while gateway death SHALL mark the agent dead with persisted artifacts left inspectable until restart or relaunch.

#### Scenario: Default managed launch couples gateway and agent startup

- **WHEN** an operator launches a managed agent without `--no-gateway`
- **THEN** the runtime starts both the agent body and its gateway as one `gateway_mode: managed` unit
- **AND THEN** if the gateway fails to reach readiness during launch, the runtime cleans up the started body and returns a launch failure instead of leaving a detached session

#### Scenario: Gateway death marks a managed agent dead without fallback

- **WHEN** the gateway process of a `gateway_mode: managed` agent dies while or after the underlying body ran
- **THEN** the runtime marks the agent dead for live operations, treats lost in-memory gateway state as unrecoverable without automatic replay, keeps persisted manifest/state/usage/turn artifacts readable, and requires `relaunch` or a fresh launch to restore live service

#### Scenario: Owner recovers a surviving body and CCCC registration

- **WHEN** the gateway dies and the owner explicitly invokes `relaunch`
- **AND** the runtime verifies the original native execution, managed-self registration, and CCCC Actor registration
- **THEN** it starts a new listener in the original managed generation with the original self-signing key
- **AND** the listener rejects previous listener proofs and discards pending gateway work without replay

#### Scenario: Owner selects a full relaunch

- **WHEN** an owner requests a full relaunch or replaces the native execution
- **THEN** the runtime provisions a new managed generation and self-signing key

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

### Requirement: Launch-Time Gateway Attach Requires Managed-Self Registration

**Reason**: Managed launch requires a verified registration before readiness and rolls back the entire attempt on failure.

**Migration**: Follow `Managed Launch Requires Verified Managed-Self Registration`.

### Requirement: Required runtime startup releases resources on failure

**Reason**: The optional-gateway exception conflicts with required managed gateway readiness.

**Migration**: Follow `Managed Runtime Startup Rolls Back Required Resources` for both local and delegated launches.


### Requirement: Runtime supports optional launch-time auto-attach for supported backends

**Reason**: Managed launch commits only after gateway readiness.

**Migration**: Select bare mode at launch for a runtime without a gateway.

### Requirement: Runtime-owned tmux sessions may publish gateway attachability independently from a running gateway

**Reason**: Gateway mode is immutable and live attachment is retired.

**Migration**: Use the manifest to inspect saved state or explicitly relaunch the selected agent.


### Requirement: Runtime mail commands keep one operator surface while allowing gateway-backed shared mailbox interaction

**Reason**: Replaced by `Runtime email commands follow permanent gateway mode without TUI fallback`, retiring non-authoritative TUI-mediated mailbox submission and dead-gateway fallback.

**Migration**: Route gatewayed sessions through `/v1/email/*` (fail closed on dead gateway) and restrict shared-adapter direct email to explicit `--no-gateway` barebone launches.
