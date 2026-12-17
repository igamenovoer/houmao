## ADDED Requirements

### Requirement: Hermes Service Streams Live ACP Activity and Honors Configurable Turn Budgets

During an active Hermes ACP turn, the adapter SHALL publish correlated live `session/update` activity (`tool_call`, `tool_call_update`, `agent_message_chunk`, and `agent_thought_chunk` when emitted) into shared turn activity while omitting private tool titles, inputs, and outputs. It SHALL default `turn_timeout_seconds` and `inactivity_timeout_seconds` to unbounded while healthy, and SHALL send `session/cancel` before degrading to `uncertain` on configured timeouts.

#### Scenario: Hermes Service Publishes Live Tool and Thinking Progress Past 300 Seconds

- **WHEN** a Hermes ACP turn runs with default unbounded timeouts and emits correlated `tool_call`, `tool_call_update`, and message or thought chunks for more than 300 seconds
- **THEN** live observations report active phase transitions, active tool counts, and advancing `activity_sequence` while omitting private tool arguments and outputs
- **AND THEN** the turn completes cleanly without a 300-second settlement timeout

#### Scenario: Configured Hermes Service Timeout Cancels Cleanly

- **WHEN** a caller-configured `turn_timeout_seconds` or `inactivity_timeout_seconds` expires during an active Hermes ACP turn
- **THEN** the adapter sends `session/cancel` for the bound session and settles as `interrupted` with a timeout diagnostic when Hermes confirms cancellation
