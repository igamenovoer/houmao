## ADDED Requirements

### Requirement: Shared registry represents prepared non-live managed agents as stopped relaunchable records

Materializing a managed agent with `--no-start` SHALL publish a secret-free local registry record with `lifecycle.state = "stopped"`, `relaunchable = true`, `stop_reason = "prepared"`, `liveness = null`, `gateway = null`, `native_surface = null`, and planned `terminal` metadata (`current_session_name = null`). Prepared records SHALL stay excluded from active-only discovery while supporting stopped listing, inspection, relaunch, `--reuse-home`, and cleanup.

#### Scenario: Prepared agent appears in stopped and all listings but not active listings

- **WHEN** an operator prepares a managed agent with `houmao-mgr project agents launch --profile reviewer --no-start`
- **THEN** `houmao-mgr agents global list` (default active state) omits the prepared agent
- **AND THEN** `houmao-mgr agents global list --state stopped` and `houmao-mgr agents global list --state all` list the prepared agent with `lifecycle_state = "stopped"`, `relaunchable = true`, and `stop_reason = "prepared"`

#### Scenario: Prepared agent exposes home and state inspection and supports session cleanup

- **GIVEN** a managed agent prepared with `--no-start`
- **WHEN** the operator runs `houmao-mgr agents single --agent-id <id> home` or `state`
- **THEN** Houmao returns the materialized home path, manifest metadata, and non-live stopped status without starting any process
- **AND WHEN** the operator runs `houmao-mgr agents single --agent-id <id> cleanup session`
- **THEN** Houmao removes the prepared session, home/Hermes artifacts per normal stopped-session cleanup rules, and its registry entry
