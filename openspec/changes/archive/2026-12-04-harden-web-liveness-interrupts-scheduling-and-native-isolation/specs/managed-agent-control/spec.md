# Spec Delta

## ADDED Requirements

### Requirement: Emergency Interruption Remains Available During Reconciliation-Blocked Prompt Admission

Across all managed run modes with native interruption support, `blocked_reconciliation` SHALL block new prompt, work-request, reminder, and mail-notifier admission without blocking an authorized operator interruption targeting a connected, verified live execution.

#### Scenario: Connected Target Accepts Interrupt While Blocked for Reconciliation

- **WHEN** a managed service, headless, native TUI, or Web agent enters `blocked_reconciliation` while its underlying host or process remains connected and verified
- **THEN** new prompt submissions are rejected pending reconciliation
- **AND THEN** an authorized interruption reaches the live target to cancel active native work

#### Scenario: Disconnected Target Still Rejects Interruption as Unavailable

- **WHEN** a managed agent is disconnected or its verified execution identity is unavailable
- **THEN** an interruption request fails with explicit unavailable semantics rather than claiming cancellation succeeded

## MODIFIED Requirements

### Requirement: Operations publish their evidence and support

Managed control SHALL report resolved mode, available operations, readiness, active work, and observation freshness, distinguishing queue acceptance, native handoff, completion, and uncertainty. Active service and qualified Web observations and snapshots SHALL publish bounded live activity (`activity_phase`, `last_activity_at_utc`, `activity_sequence`, `active_tool_count`) without secrets or private payloads. Adapters SHALL report unsupported operations and correlation strength.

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

#### Scenario: Operator polls state during a long DSH Web turn

- **WHEN** an operator inspects manager state, gateway status, or Web control state while a DSH Web turn has been reasoning or running a tool for six minutes
- **THEN** the observation reports the active request ID, active turn identifier, `activity_phase`, `active_tool_count`, `activity_sequence`, and a fresh `last_activity_at_utc`
- **AND THEN** the operator can verify live progress without reading raw reasoning or tool payloads

### Requirement: Prompt submission supports configurable unbounded-by-default turn timeouts

Manager and gateway prompt contracts SHALL accept optional `turn_timeout_seconds` for service and Web modes and `inactivity_timeout_seconds` for service and DSH Web modes, defaulting to unbounded (`null`) or launch defaults. Pre-handoff dispatch fences SHALL remain finite. Non-positive, boolean, or non-finite values and unsupported mode overrides SHALL fail validation explicitly before dispatch.

#### Scenario: Prompt omits timeout overrides

- **WHEN** a caller submits a service or Web prompt via manager CLI or gateway HTTP without `turn_timeout_seconds` or `inactivity_timeout_seconds`
- **THEN** the request inherits the agent's launch default (unbounded when unset) and does not enforce a 300-second turn cutoff

#### Scenario: Prompt specifies invalid timeout value

- **WHEN** a caller submits `turn_timeout_seconds` equal to `0`, `-5`, `NaN`, or a boolean
- **THEN** request validation rejects the submission before reserving or dispatching native work

#### Scenario: Prompt specifies finite per-turn timeout override

- **WHEN** a caller submits a service or Web prompt with `turn_timeout_seconds: 600`
- **THEN** the gateway and runtime bind that 600-second budget strictly to that request without altering the agent's default for subsequent turns

#### Scenario: Unsupported mode rejects timeout overrides explicitly

- **WHEN** a caller submits `turn_timeout_seconds` to a TUI or headless mode, or submits `inactivity_timeout_seconds` to Kimi Web
- **THEN** request validation fails explicitly with an unsupported-control error before reserving or dispatching native work
