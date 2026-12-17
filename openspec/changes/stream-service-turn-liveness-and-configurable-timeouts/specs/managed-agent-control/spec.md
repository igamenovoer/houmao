## MODIFIED Requirements

### Requirement: Operations publish their evidence and support

Managed control SHALL report resolved mode, available operations, readiness, active work, and observation freshness, distinguishing queue acceptance, native handoff, completion, and uncertainty. Active service observations and snapshots SHALL publish bounded live activity (`activity_phase`, `last_activity_at_utc`, `activity_sequence`, `active_tool_count`) without secrets or private payloads. Adapters SHALL report unsupported operations and correlation strength.

#### Scenario: Provider cannot confirm completion

- **WHEN** a TUI accepts keystrokes but supplies no turn-correlated native completion
- **THEN** the receipt reports its observed handoff or surface evidence and leaves native completion unconfirmed

#### Scenario: Native control disappears

- **WHEN** a supervisor remains alive after its service connection is lost
- **THEN** control reports unavailability or uncertainty and refuses new work whose ownership is unresolved

#### Scenario: An operation is unavailable

- **WHEN** a caller requests a mode-specific operation that the active adapter does not support
- **THEN** the response identifies the unsupported operation before provider mutation

#### Scenario: Operator polls state during a long service turn

- **WHEN** an operator inspects manager state, gateway status, or detailed state while a service turn has been thinking or running a tool for six minutes
- **THEN** the observation reports the active request ID, `activity_phase`, `active_tool_count`, `activity_sequence`, and a fresh `last_activity_at_utc`
- **AND THEN** the operator can verify the turn is actively progressing rather than stalled

## ADDED Requirements

### Requirement: Prompt submission supports configurable unbounded-by-default turn timeouts

Manager and gateway service prompt contracts SHALL accept optional `turn_timeout_seconds` and `inactivity_timeout_seconds` overrides, defaulting to unbounded when omitted or `null` and falling back to launch defaults. Pre-handoff dispatch fences SHALL remain finite. Non-positive, boolean, or non-finite values SHALL fail validation before dispatch, and unsupported overrides on non-service modes SHALL fail explicitly.

#### Scenario: Prompt omits timeout overrides

- **WHEN** a caller submits a service prompt via manager CLI or gateway HTTP without `turn_timeout_seconds` or `inactivity_timeout_seconds`
- **THEN** the request inherits the agent's launch default (unbounded when unset) and does not enforce a 300-second turn cutoff

#### Scenario: Prompt specifies invalid timeout value

- **WHEN** a caller submits `turn_timeout_seconds` equal to `0`, `-5`, `NaN`, or a boolean
- **THEN** request validation rejects the submission before reserving or dispatching native work

#### Scenario: Prompt specifies finite per-turn timeout override

- **WHEN** a caller submits a service prompt with `turn_timeout_seconds: 600`
- **THEN** the gateway and service owner bind that 600-second budget strictly to that request without altering the agent's default for subsequent turns
