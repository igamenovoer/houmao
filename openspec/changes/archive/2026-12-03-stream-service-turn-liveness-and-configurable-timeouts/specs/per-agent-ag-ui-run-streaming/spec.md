## ADDED Requirements

### Requirement: Service run streams publish live activity and default to unbounded observation

For service targets, the AG-UI stream SHALL emit `ACTIVITY_SNAPSHOT` updates whenever correlated `activity_sequence` advances during `handed_off` and stream correlated tool, progress, and policy-permitted reasoning events without duplicating final assistant text. `AgUiRunService` observation timeout SHALL default to unbounded (`None`) until a terminal event or client disconnect unless explicitly configured.

#### Scenario: Long service run streams live thinking and tool activity past 300 seconds

- **WHEN** an AG-UI client submits a run against a service-mode agent with default unbounded observation timeout
- **AND WHEN** the service remains in `handed_off` for eight minutes while advancing `activity_sequence` across `thinking`, `tool_running`, and `responding` phases
- **THEN** the SSE stream emits updated `ACTIVITY_SNAPSHOT` and correlated incremental progress events as activity advances
- **AND THEN** the stream does not terminate with a 300-second observation timeout and emits `RUN_FINISHED` once the turn settles

#### Scenario: Client disconnect does not cancel the underlying service turn

- **WHEN** an AG-UI client disconnects while observing an unbounded long-running service turn
- **THEN** the SSE observation loop ends cleanly without cancelling or marking the underlying managed service turn uncertain
