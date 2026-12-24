# Spec Delta

## ADDED Requirements

### Requirement: Kimi Web Supervision Uses the Selected Kimi Home

Kimi Web launch, stopped startup, and restart SHALL use the selected private `KIMI_CODE_HOME` for native process preparation. They SHALL work without `DSH_HOME` and SHALL leave unrelated provider homes untouched. Owner identity, listener authentication, and workspace verification SHALL remain mandatory before readiness.

#### Scenario: An Unmodified Kimi Web Fixture Starts and Restarts

- **GIVEN** an eligible Kimi Code executable, a valid Kimi Web configuration, and no `DSH_HOME`
- **WHEN** the operator launches the agent, restarts it, then stops and starts it
- **THEN** every successful activation verifies the owned host, authenticated listener, and selected workspace in the same Kimi home
- **AND** no DSH configuration or placeholder directory is required

#### Scenario: Another Provider Home Is Present

- **GIVEN** an unrelated DSH directory is visible to the execution owner
- **WHEN** the supervisor prepares a Kimi Web process, including when an explicit native child identity is configured
- **THEN** the DSH directory and its contents retain their ownership, permissions, and data

#### Scenario: Required Kimi Home Is Unavailable

- **WHEN** a Kimi Web invocation lacks the required Kimi home or cannot prepare it safely
- **THEN** startup fails promptly with a diagnostic identifying the Kimi home problem
- **AND** no fallback to a different home, unverified listener, or credential-bearing diagnostic is permitted
