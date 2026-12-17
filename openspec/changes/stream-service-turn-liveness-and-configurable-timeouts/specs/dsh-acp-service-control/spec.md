## ADDED Requirements

### Requirement: DSH service streams live ACP activity and honors configurable turn budgets

During an active turn, the DSH adapter SHALL stream correlated ACP `session/update` notifications (`agent_thought_chunk`, `agent_message_chunk`, `tool_call`, `tool_call_update`, `usage_update`) into live turn activity instead of waiting for post-turn flush. It SHALL default turn and inactivity budgets to unbounded while healthy, and SHALL send session-scoped `session/cancel` before degrading to `uncertain` on configured timeouts.

#### Scenario: DSH streams mid-turn thinking and tool activity past 300 seconds

- **WHEN** a DSH ACP turn runs with default unbounded timeouts and emits `agent_thought_chunk`, `tool_call`, and `tool_call_update` frames for more than 300 seconds before returning `end_turn`
- **THEN** live observations reflect advancing activity phases and fresh timestamps throughout the turn
- **AND THEN** the turn completes normally without an artificial 300-second protocol failure

#### Scenario: Configured DSH timeout cancels cleanly

- **WHEN** a caller-configured `turn_timeout_seconds` or `inactivity_timeout_seconds` expires during a pending DSH ACP turn
- **THEN** the adapter issues `session/cancel` for the bound session and settles as `interrupted` with a timeout diagnostic when DSH confirms cancellation
