## ADDED Requirements

### Requirement: Kimi service streams live ACP activity and honors configurable turn budgets

During an active turn, the Kimi adapter SHALL ingest correlated ACP `session/update` notifications (`agent_thought_chunk`, `agent_message_chunk`, `tool_call`, `tool_call_update`) into live turn activity while isolating pre-admission `session/load` or `session/resume` replay and preserving journal-authoritative replies and usage. It SHALL default turn and inactivity budgets to unbounded and send `session/cancel` before degrading to `uncertain` on configured timeouts.

#### Scenario: Long Kimi turn streams thinking chunks past 300 seconds

- **WHEN** a Kimi ACP turn runs with default unbounded timeouts and emits `agent_thought_chunk` and `tool_call` updates for 600 seconds before settling with `end_turn` and matching journal closure
- **THEN** live observations report `thinking` and `tool_running` activity with advancing `activity_sequence` and fresh `last_activity_at_utc`
- **AND THEN** the turn settles as `completed` without triggering `control_prompt_uncertain` or `blocked_reconciliation`

#### Scenario: Configured timeout triggers Kimi session cancel before uncertainty

- **WHEN** a Kimi ACP prompt specifies a finite `turn_timeout_seconds` that expires while Kimi is still running
- **THEN** the adapter sends `session/cancel` for the bound session and waits up to the bounded cancellation window
- **AND THEN** if Kimi settles with `cancelled` and matching journal closure, the turn finishes as `interrupted` with a timeout diagnostic and the service remains open for the next prompt

#### Scenario: Session load replay remains isolated from live Kimi turn activity

- **WHEN** Kimi replays historical `session/update` chunks during `session/load` or `session/resume` before a managed prompt is admitted
- **THEN** those replayed chunks do not mutate active turn counters, timestamps, or per-turn journal usage attribution
