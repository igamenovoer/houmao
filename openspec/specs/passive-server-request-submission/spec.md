# passive-server-request-submission Specification

## Purpose
Define how clients address agents through the passive server to submit prompts, interrupt work, or stop sessions. Cover gateway forwarding, stable references for server-managed headless agents, and the access rules that guard state changes.

## Requirements

### Requirement: Passive server accepts gateway-mediated prompt requests

The passive server SHALL authorize prompt requests against the target domain and forward them exclusively to a `gateway_mode: managed` agent's live gateway (`POST /houmao/agents/{agent_ref}/gateway/control/prompt`), rejecting legacy `/requests` with migration guidance. Targeting a dead gateway or barebone (`--no-gateway`) agent SHALL return HTTP 502 with zero detached fallback.

#### Scenario: Prompt forwarded through gateway

- **WHEN** an admitted caller sends a typed prompt request through the passive server for a `gateway_mode: managed` agent with a live gateway
- **THEN** the passive server forwards the request to the live gateway and returns its admission or handoff result

#### Scenario: No gateway returns 502

- **WHEN** an admitted caller sends a prompt request through the passive server for a `gateway_mode: managed` agent whose gateway is dead or for a `gateway_mode: bare` agent
- **THEN** the response status code is 502
- **AND THEN** the server performs no detached local fallback

#### Scenario: Agent not found returns 404

- **WHEN** a caller sends a prompt request for a nonexistent agent
- **THEN** the response status code is 404

#### Scenario: Self cannot use the passive prompt route for admin control

- **WHEN** a caller proves its managed identity without holding the selected agent's prompt submission permission
- **THEN** the response is HTTP 403 before forwarding a request

### Requirement: Passive server resolves server-managed headless agents through stable managed references
For follow-up on a server-managed headless agent, the passive server SHALL resolve the `tracked_agent_id` and the published shared-registry `agent_id` through the same server-owned managed authority. Turn submission, interrupt, and stop SHALL use the same resolved target domain and resource when either reference is supplied.

#### Scenario: Custom published agent id still resolves to managed headless turn submission
- **WHEN** a caller launches a passive-server headless agent with an explicit `agent_id` different from `tracked_agent_id`
- **THEN** a later `POST /houmao/agents/{agent_ref}/turns` using that published `agent_id` with the required permission succeeds through the server-managed headless path

#### Scenario: Managed tracked id still resolves after launch
- **WHEN** a caller uses the returned `tracked_agent_id` from `POST /houmao/agents/headless/launches`
- **THEN** later `POST /houmao/agents/{agent_ref}/interrupt` and `POST /houmao/agents/{agent_ref}/stop` calls resolve the same server-managed headless authority

### Requirement: Passive server can stop agents by killing tmux sessions

The passive server SHALL expose `POST /houmao/agents/{agent_ref}/stop`. The server SHALL authorize the stop action against the resolved configured target domain before effects.

#### Scenario: Acceptance criteria

- **GIVEN** a case covered by this requirement
- **THEN** the applicable criteria below hold

For agents launched by this passive server, the endpoint SHALL resolve managed-headless authority first. After admission it SHALL stop the managed session, clear the shared registry record, clean up the active `ManagedHeadlessStore` record, and remove the in-memory handle. For a discovered-only agent, it SHALL terminate its tmux session and clear its registry record after admission. Retained owner access settings SHALL survive live-record cleanup.

#### Scenario: Stop kills tmux session and clears registry

- **WHEN** an admitted caller sends a stop request for a discovered agent
- **THEN** the response status code is 200
- **AND THEN** the server terminates the target's tmux session and clears its shared registry record

#### Scenario: Stop cleans up managed headless state

- **WHEN** an admitted caller sends a stop request for a managed headless agent
- **THEN** the authoritative managed session stops
- **AND THEN** the active managed record and in-memory handle are removed

#### Scenario: Managed stop prefers server-owned control

- **WHEN** an admitted caller sends a stop request for a passive-server-launched headless agent
- **THEN** the passive server uses the server-owned managed-headless control path and cleans up its live state

#### Scenario: Agent not found returns 404

- **WHEN** a caller sends a stop request for a nonexistent agent
- **THEN** the response status code is 404

### Requirement: Passive server forwards interrupts exclusively to live gateways

The passive server SHALL authorize interrupt requests against the resolved target domain and forward them exclusively to a `gateway_mode: managed` agent's live gateway (`POST /houmao/agents/{agent_ref}/gateway/control/interrupt`). Targeting a dead gateway or barebone (`--no-gateway`) agent SHALL return HTTP 502 without detached local controller interruption.

#### Scenario: Interrupt forwarded through live gateway

- **WHEN** an admitted caller sends an interrupt for a `gateway_mode: managed` agent with a live gateway
- **THEN** the passive server forwards the interrupt to the live gateway and returns HTTP 200 with the gateway's interrupt outcome

#### Scenario: Dead gateway or barebone target returns 502

- **WHEN** an admitted caller sends an interrupt for a dead-gateway or barebone target
- **THEN** the response status code is 502 and no detached local interruption is attempted
