# Spec Delta

## MODIFIED Requirements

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

## ADDED Requirements

### Requirement: Passive server forwards interrupts exclusively to live gateways

The passive server SHALL authorize interrupt requests against the resolved target domain and forward them exclusively to a `gateway_mode: managed` agent's live gateway (`POST /houmao/agents/{agent_ref}/gateway/control/interrupt`). Targeting a dead gateway or barebone (`--no-gateway`) agent SHALL return HTTP 502 without detached local controller interruption.

#### Scenario: Interrupt forwarded through live gateway

- **WHEN** an admitted caller sends an interrupt for a `gateway_mode: managed` agent with a live gateway
- **THEN** the passive server forwards the interrupt to the live gateway and returns HTTP 200 with the gateway's interrupt outcome

#### Scenario: Dead gateway or barebone target returns 502

- **WHEN** an admitted caller sends an interrupt for a dead-gateway or barebone target
- **THEN** the response status code is 502 and no detached local interruption is attempted

## REMOVED Requirements

### Requirement: Passive server accepts interrupt requests

**Reason**: Replaced by `Passive server forwards interrupts exclusively to live gateways`, removing detached passive local-controller interrupt bypasses under permanent launch-time `gateway_mode`.

**Migration**: Launch agents with the default gateway enabled and forward interrupts through `/houmao/agents/{agent_ref}/gateway/control/interrupt`.

### Requirement: Gateway attach and detach return 501 directing to houmao-mgr

**Reason**: Live `gateway attach` and `gateway detach` are retired globally under permanent launch-time `gateway_mode`.

**Migration**: Launch agents with the default gateway enabled (or explicit `--no-gateway` for barebone) and recover a dead gateway through `houmao-mgr agents single --agent-id <id> relaunch`.
