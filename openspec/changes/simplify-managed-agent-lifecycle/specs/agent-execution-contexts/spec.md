## ADDED Requirements

### Requirement: Execution delegation routes create, rebuild, start, restart, and remove through the owner context

`--executor` delegation SHALL support `project agents create`, `project agents rebuild`, and selected-agent `start`, `restart`, and `remove` in the admitted execution owner context. On `create`, the operator SHALL publish an `ExecutorAgentLocatorV1` even when `native_surface` is `null` (including `web` and `tui` modes). Subsequent `rebuild`, `start`, `restart`, `stop`, and `remove` operations SHALL preserve the saved execution binding without migrating contexts.

#### Scenario: Delegated create publishes operator locator without a live native surface

- **WHEN** an operator runs `houmao-mgr project agents create --profile reviewer --mode web --executor worker-alice`
- **THEN** the execution owner materializes the home and `stopped` (`stop_reason = "created"`) record under `worker-alice` without starting a web server
- **AND THEN** the operator publishes `ExecutorAgentLocatorV1` for the returned `agent_id`, `tool`, `mode = "web"`, and `backend` with `native_surface = null`

#### Scenario: Delegated rebuild, start, restart, and remove execute on the bound owner

- **GIVEN** an agent created under `--executor worker-alice`
- **WHEN** the operator runs `project agents rebuild --agent-id <id> --profile reviewer --executor worker-alice`, then `agents single --agent-id <id> start`, `restart`, and `remove --force --purge`
- **THEN** every operation routes through `worker-alice`, verifies the saved execution binding, and completes without caller-local preparation or fallback
