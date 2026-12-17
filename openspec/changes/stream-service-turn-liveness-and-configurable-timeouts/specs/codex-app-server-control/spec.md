## ADDED Requirements

### Requirement: Codex service streams live turn activity and honors configurable turn budgets

During an active Codex app-server turn, correlated item-start, item-completion, reasoning, and assistant-delta notifications SHALL advance shared live turn activity without exposing raw tool inputs or outputs. The adapter SHALL default `turn_timeout_seconds` and `inactivity_timeout_seconds` to unbounded while healthy, and SHALL send verified thread-and-turn `turn/interrupt` before degrading to `uncertain` on configured timeouts.

#### Scenario: Long Codex app-server turn completes past 300 seconds

- **WHEN** a Codex app-server turn runs with default unbounded timeouts and emits correlated item and delta notifications past 300 seconds before `turn/completed`
- **THEN** live observations report advancing activity and active tool counts during execution
- **AND THEN** the turn settles as `completed` without timing out as `uncertain`

#### Scenario: Configured Codex timeout interrupts cleanly

- **WHEN** a caller-configured `turn_timeout_seconds` or `inactivity_timeout_seconds` expires during an active Codex turn
- **THEN** the adapter sends `turn/interrupt` for the bound thread and turn and settles as `interrupted` with a timeout diagnostic when Codex reports turn interruption
