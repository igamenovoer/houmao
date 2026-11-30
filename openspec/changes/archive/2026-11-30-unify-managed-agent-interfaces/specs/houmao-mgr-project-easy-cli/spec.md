# Spec Delta

## ADDED Requirements

### Requirement: `project agents launch` starts a permanent gateway by default with explicit barebone opt-in

`houmao-mgr project agents launch` SHALL start a permanent gatewayed agent (`gateway_mode: managed`) on loopback with a system-assigned port and same-session foreground tmux execution by default unless `--no-gateway` explicitly requests a barebone agent (`gateway_mode: bare`). Explicit `--gateway-port` and `--gateway-background` overrides SHALL conflict with `--no-gateway`. Gateway startup failure SHALL fail and clean up a gatewayed launch.

#### Scenario: Default easy launch starts a loopback foreground gateway with a system-assigned port

- **WHEN** an operator runs `houmao-mgr project agents launch --specialist researcher --name repo-research-1`
- **AND WHEN** the addressed specialist launch resolves to a gateway-capable supported backend
- **THEN** the command launches a permanent `gateway_mode: managed` agent with loopback binding, a system-assigned port, and same-session foreground auxiliary-window execution
- **AND THEN** the launch result reports `gateway_mode: managed`, the resolved gateway host, bound gateway port, execution mode, and authoritative tmux window index

#### Scenario: Operator explicitly requests a barebone agent

- **WHEN** an operator runs `houmao-mgr project agents launch --specialist researcher --name repo-research-1 --no-gateway`
- **THEN** the command starts no gateway, records immutable `gateway_mode: bare` in the manifest, and reports that barebone agents have no gateway authorization, queues, or CCCC access and cannot attach a gateway later

#### Scenario: Operator requests a fixed gateway port for one easy launch

- **WHEN** an operator runs `houmao-mgr project agents launch --specialist researcher --name repo-research-1 --gateway-port 43123`
- **THEN** the command launches a `gateway_mode: managed` agent with gateway listener port `43123` instead of a system-assigned port
- **AND THEN** it uses same-session foreground auxiliary-window execution unless `--gateway-background` is also supplied

#### Scenario: Operator requests background gateway execution for one easy launch

- **WHEN** an operator runs `houmao-mgr project agents launch --specialist researcher --name repo-research-1 --gateway-background`
- **THEN** the command launches a `gateway_mode: managed` agent with detached background gateway execution instead of the default foreground auxiliary-window execution

#### Scenario: Conflicting gateway launch flags fail clearly

- **WHEN** an operator runs `houmao-mgr project agents launch --specialist researcher --name repo-research-1 --no-gateway --gateway-background`
- **THEN** the command fails explicitly before launch
- **AND THEN** the error states that `--no-gateway` cannot be combined with gateway launch options

#### Scenario: Gateway startup failure rolls back a gatewayed launch

- **WHEN** `houmao-mgr project agents launch` starts a `gateway_mode: managed` launch and gateway startup fails before readiness
- **THEN** the command stops and cleans up the newly started session, exits nonzero with the gateway startup diagnostic, and leaves no detached running session behind

## REMOVED Requirements

### Requirement: `project agents launch` defaults gateway attach with explicit per-launch overrides

**Reason**: Replaced by `` `project agents launch` starts a permanent gateway by default with explicit barebone opt-in ``, removing post-failure detached-session preservation because live `gateway attach` is retired.

**Migration**: Retry `project agents launch` after fixing gateway startup issues, or pass `--no-gateway` explicitly when a barebone agent is intended.
