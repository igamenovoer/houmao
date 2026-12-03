# codex-app-server-control Specification

## Purpose

Define Houmao's managed Codex app-server adapter, including protocol negotiation, exact thread continuity, and correlated turn control and lifecycle.

## Requirements

### Requirement: Codex service completes the native handshake

The adapter SHALL admit eligible Codex versions at or above 0.169.0 and start an owner-private app-server over stdio. It SHALL complete `initialize` and `initialized`, verify the selected private home, protocol, and executable identity, and record the actual peer version before reporting ready. A managed agent SHALL own its provider instance and logical thread.

#### Scenario: The peer fails initialization

- **WHEN** a Codex build rejects the handshake or lacks the required protocol shape
- **THEN** launch identifies the failed check and cleans up owned resources without submitting application traffic

#### Scenario: Another app-server is already running

- **WHEN** an unrelated daemon or listener exists in the selected environment
- **THEN** a new managed launch cannot bind to it as the agent's authority

#### Scenario: A newer Codex peer passes startup verification

- **WHEN** a Codex version above 0.169.0 completes the required handshake and verifies its home and thread binding
- **THEN** the service becomes ready and records the newer version

#### Scenario: An eligible peer reports a different home or build

- **WHEN** the peer's private home or reported version does not match the launch identity
- **THEN** launch reports the mismatch and withholds readiness

### Requirement: Codex thread and turn control follow the qualified wire contract

The adapter SHALL verify a saved thread in the private home and workspace before exact resume. It SHALL recheck admission immediately before sending `turn/start` with `threadId` and typed input. The returned turn binds native events and terminal status to a managed request. Interruption SHALL target the verified active thread and turn.

#### Scenario: A turn returns a handle before completion

- **WHEN** the app-server acknowledges `turn/start` and subsequently emits item and completion notifications
- **THEN** the managed receipt distinguishes the handle from settlement and reports completion only from evidence for that thread and turn

#### Scenario: A notification precedes the handle response

- **WHEN** the peer emits turn or item notifications before `turn/start` returns its handle
- **THEN** bounded buffering admits only those notifications that match the verified thread and returned turn

#### Scenario: An interrupt or notification references foreign work

- **WHEN** the thread, turn, service incarnation, or managed generation differs
- **THEN** it cannot operate on or complete the current managed request

#### Scenario: An exact thread cannot resume

- **WHEN** a continued launch cannot bind the requested thread in its saved home and workspace
- **THEN** the launch fails without a new thread or prompt replay

### Requirement: Provider requests and uncertain outcomes are bounded

Codex server-initiated requests SHALL be handled according to the selected approval policy and qualified methods. Unsupported requests SHALL receive a bounded response. A lost connection after admission SHALL leave the original turn uncertain until verified evidence reconciles it.

#### Scenario: The server asks for approval

- **WHEN** a supported approval request arrives during a managed turn
- **THEN** the owner answers according to policy and continues draining that turn's notifications

#### Scenario: The connection breaks after dispatch

- **WHEN** the owner cannot tell whether Codex admitted or completed a turn
- **THEN** recovery reports the available evidence without starting or sending another turn

### Requirement: Codex service streams live turn activity and honors configurable turn budgets

During an active Codex app-server turn, correlated item-start, item-completion, reasoning, and assistant-delta notifications SHALL advance shared live turn activity without exposing raw tool inputs or outputs. The adapter SHALL default `turn_timeout_seconds` and `inactivity_timeout_seconds` to unbounded while healthy, and SHALL send verified thread-and-turn `turn/interrupt` before degrading to `uncertain` on configured timeouts.

#### Scenario: Long Codex app-server turn completes past 300 seconds

- **WHEN** a Codex app-server turn runs with default unbounded timeouts and emits correlated item and delta notifications past 300 seconds before `turn/completed`
- **THEN** live observations report advancing activity and active tool counts during execution
- **AND THEN** the turn settles as `completed` without timing out as `uncertain`

#### Scenario: Configured Codex timeout interrupts cleanly

- **WHEN** a caller-configured `turn_timeout_seconds` or `inactivity_timeout_seconds` expires during an active Codex turn
- **THEN** the adapter sends `turn/interrupt` for the bound thread and turn and settles as `interrupted` with a timeout diagnostic when Codex reports turn interruption
