# Spec Delta

## ADDED Requirements

### Requirement: `houmao-agent-instance` launch guidance defaults to permanent foreground gateways

The packaged `houmao-agent-instance` skill SHALL teach permanent gatewayed launch (`gateway_mode: managed`) as default across all launch lanes with same-session foreground tmux execution unless the user explicitly asks for `--gateway-background` or barebone `--no-gateway`. It SHALL explain that `gateway attach`/`detach` are retired and dead gateways require `relaunch`.

#### Scenario: Default managed launch starts with a foreground gateway

- **WHEN** an agent follows `houmao-agent-instance` launch guidance without an explicit barebone or background request
- **THEN** the guidance launches a `gateway_mode: managed` agent with default foreground auxiliary-window gateway execution
- **AND THEN** it does not add `--gateway-background` or `--no-gateway` or instruct a post-launch `gateway attach`

#### Scenario: Explicit barebone launch documents trimmed capabilities

- **WHEN** a user explicitly requests a barebone agent without a gateway
- **THEN** the guidance uses `--no-gateway` (`gateway_mode: bare`) and states that the agent has no authorization boundary, no queues/reminders/mail-notifier, no CCCC, and cannot attach a gateway later, while still able to act as an outbound `houmao-mgr` sender and poll/send email locally

#### Scenario: Dead gateway routes to relaunch rather than attach

- **WHEN** a `gateway_mode: managed` agent's gateway dies
- **THEN** `houmao-agent-instance` directs the operator to inspect persisted artifacts if needed and run `houmao-mgr agents single --agent-id <id> relaunch`
- **AND THEN** it does not direct the caller to retired `gateway attach`

## REMOVED Requirements

### Requirement: `houmao-agent-instance` launch guidance preserves foreground-first gateway posture

**Reason**: Replaced by `` `houmao-agent-instance` launch guidance defaults to permanent foreground gateways ``, retiring post-launch `gateway attach` handoffs under permanent launch-time `gateway_mode`.

**Migration**: Launch agents with the default foreground gateway (or explicit `--gateway-background` / `--no-gateway`) and recover a dead gateway through `relaunch`.
