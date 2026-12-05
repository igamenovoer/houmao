# Spec Delta

## MODIFIED Requirements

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

## ADDED Requirements

### Requirement: Multi-client Codex app-server transport preserves single-owner attribution

When operating over `--listen unix://` for `codex_app_server_tui`, the adapter SHALL connect over WebSocket-over-Unix-domain-socket using the owner-private `CODEX_HOME` control socket, maintain a persistent subscription to the bound thread, and ignore foreign turns or notifications when attributing managed requests.

#### Scenario: External client turn notifications do not corrupt managed attribution

- **WHEN** a second client attached to the same owned app-server (such as the stock Codex TUI) initiates a turn on the bound thread
- **THEN** the adapter updates thread busy status and external active turn state without mistaking that foreign turn for a managed request or settling an unrelated request
