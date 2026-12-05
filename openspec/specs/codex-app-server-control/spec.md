# codex-app-server-control Specification

## Purpose

Define Houmao's managed Codex app-server adapter, including protocol negotiation, exact thread continuity, and correlated turn control and lifecycle.

## Requirements

### Requirement: Codex service completes the native handshake

The adapter SHALL admit Codex versions at or above `0.170.0` and start an owner-private app-server over stdio (`codex_app_server`) or Unix-socket WebSocket (`--listen unix://` for `codex_app_server_tui`). It SHALL complete `initialize` and `initialized`, verify private home, protocol, and executable identity, and record the peer version before reporting ready. A managed agent SHALL own its provider instance and logical thread.

#### Scenario: The peer fails initialization

- **WHEN** a Codex build rejects the handshake or lacks the required protocol shape
- **THEN** launch identifies the failed check and cleans up owned resources without submitting application traffic

#### Scenario: Below-floor Codex version is rejected

- **WHEN** a Codex build below `0.170.0` (including `0.169.0`) attempts to start an app-server service or app-server TUI
- **THEN** launch fails compatibility verification before starting the provider or submitting application traffic

#### Scenario: Another app-server is already running

- **WHEN** an unrelated daemon or listener exists in the selected environment
- **THEN** a new managed launch cannot bind to it as the agent's authority

#### Scenario: A newer Codex peer passes startup verification

- **WHEN** a Codex version at or above 0.170.0 completes the required handshake and verifies its home and thread binding
- **THEN** the service becomes ready and records the actual version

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

Codex server-initiated requests SHALL follow the selected approval policy, run mode, and qualified methods. Headless `codex_app_server` mode SHALL issue bounded declines for interactive requests; `codex_app_server_tui` `as_is` mode SHALL leave supported approvals pending for the human TUI until `serverRequest/resolved`. Unsupported requests SHALL receive a bounded error response, and connection loss after admission SHALL leave the turn uncertain until verified evidence reconciles it.

#### Scenario: The server asks for approval

- **WHEN** a supported approval request arrives during a managed turn in `codex_app_server` service mode
- **THEN** the owner answers according to policy and continues draining that turn's notifications

#### Scenario: The server asks for approval in interactive TUI mode

- **WHEN** a supported approval or user-input request arrives during a turn in `codex_app_server_tui` `as_is` mode
- **THEN** the owner does not auto-decline the request, reports pending approval state, and continues draining notifications until `serverRequest/resolved` clears the pending wait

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

### Requirement: Multi-client Codex app-server transport preserves single-owner attribution

When operating over `--listen unix://` for `codex_app_server_tui`, the adapter SHALL connect over WebSocket-over-Unix-domain-socket using the owner-private `CODEX_HOME` control socket, maintain a persistent subscription to the bound thread, and ignore foreign turns or notifications when attributing managed requests.

#### Scenario: External client turn notifications do not corrupt managed attribution

- **WHEN** a second client attached to the same owned app-server (such as the stock Codex TUI) initiates a turn on the bound thread
- **THEN** the adapter updates thread busy status and external active turn state without mistaking that foreign turn for a managed request or settling an unrelated request
