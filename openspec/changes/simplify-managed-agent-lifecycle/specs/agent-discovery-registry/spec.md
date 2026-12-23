## ADDED Requirements

### Requirement: Shared registry restricts lifecycle states to active, stopped, and retired

The shared registry `LifecycleState` contract SHALL permit only `active`, `stopped`, and `retired`, removing unused `relaunching`. `project agents create` and `project agents rebuild` SHALL publish secret-free `stopped` records with `relaunchable = true`, `stop_reason = "created"` or `"rebuilt"`, `liveness = null`, `gateway = null`, `native_surface = null`, and planned `terminal` metadata (`current_session_name = null`).

#### Scenario: Created and rebuilt agents appear in stopped and all listings but not active listings

- **WHEN** an operator creates an agent with `houmao-mgr project agents create --profile reviewer`
- **THEN** `houmao-mgr agents global list` (default `active`) omits the agent
- **AND THEN** `houmao-mgr agents global list --state stopped` and `--state all` report `lifecycle_state = "stopped"`, `relaunchable = true`, and `stop_reason = "created"`
- **AND WHEN** the operator later runs `project agents rebuild --agent-id <id> --profile reviewer`
- **THEN** the stopped record updates `stop_reason = "rebuilt"` while remaining excluded from active-only discovery

#### Scenario: Relaunching state is rejected by registry validation and CLI filters

- **WHEN** a registry record declares `lifecycle.state = "relaunching"` or a caller runs `houmao-mgr agents global list --state relaunching`
- **THEN** validation and CLI option parsing reject `relaunching` as an invalid lifecycle state
