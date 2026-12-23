## ADDED Requirements

### Requirement: Delegated launch supports `--no-start` preparation and locator publication without a live surface

Delegated `houmao-mgr project agents launch --executor <name> --no-start` SHALL forward `--no-start` to the admitted execution owner, materialize the home and stopped relaunchable record inside the owner context, and publish the operator `ExecutorAgentLocatorV1` even when `native_surface` is `null`. Subsequent operator commands SHALL route through that locator without migrating contexts.

#### Scenario: Delegated Web-mode `--no-start` publishes operator locator without live web surface

- **WHEN** an operator runs `houmao-mgr project agents launch --profile reviewer --mode web --no-start --executor worker-alice`
- **THEN** the target execution owner prepares the home and stopped relaunchable registry record under `worker-alice` without starting a web server
- **AND THEN** the operator publishes an `ExecutorAgentLocatorV1` for the returned `agent_id`, `tool`, `mode = "web"`, and `backend` even though `native_surface` is `null`

#### Scenario: Delegated prepared agent starts later via selected-agent relaunch

- **GIVEN** an agent prepared under `--executor worker-alice` with `--no-start`
- **WHEN** the operator runs `houmao-mgr agents single --agent-id <id> relaunch`
- **THEN** Houmao routes the relaunch through `worker-alice` using the saved execution binding
- **AND THEN** the owner starts the prepared agent and returns the live active result while preserving the original `agent_id` and execution binding
