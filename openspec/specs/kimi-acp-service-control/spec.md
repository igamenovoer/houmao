# kimi-acp-service-control Specification

## Purpose

Specify the qualified Kimi Code ACP adapter for Houmao service mode, including native session identity, protocol capabilities, and attributable turn evidence.

## Requirements

### Requirement: Kimi service negotiates its own ACP capabilities

Kimi service SHALL admit eligible versions at or above 2.6.0 and start `kimi acp` over owner-private stdio with the selected home, workspace, environment, and operator policy. The adapter SHALL verify the protocol and executable identity, record the actual peer version and capabilities, and advertise only client capabilities within the owner's authority.

#### Scenario: A maintained Kimi ACP build starts

- **WHEN** a build at the minimum or above initializes and binds the selected session successfully
- **THEN** the service becomes ready with the actual Kimi version and capabilities and no terminal or Web handoff

#### Scenario: A requested capability is unavailable

- **WHEN** the selected Kimi build lacks a required session operation or asks for an unsupported client facility
- **THEN** the adapter reports the limitation without invoking a different mode or granting undeclared access

#### Scenario: A newer ACP peer fails protocol or identity verification

- **WHEN** an eligible executable starts and the peer reports an unsupported protocol or a version inconsistent with the selected executable
- **THEN** startup reports the failed verification and withholds readiness

### Requirement: Kimi continuation and history preserve exact identity

The adapter SHALL create sessions only for explicit new-conversation selection and SHALL verify the recorded Kimi session in the private home and workspace before requesting continuation. It SHALL negotiate the appropriate resume or load operation and distinguish replayed history from new prompt output, native admission, and accounting. The ACP binding response and a session listing alone SHALL NOT establish workspace identity.

#### Scenario: Resume succeeds after service relaunch

- **WHEN** the saved Kimi session exists in the selected home and workspace
- **THEN** the new incarnation binds that session and the next request continues its conversation

#### Scenario: Load replays history

- **WHEN** a qualified load method emits messages before any new prompt is admitted
- **THEN** those messages are classified as historical and cannot settle a new request or create duplicate usage

#### Scenario: A saved session is missing

- **WHEN** a launch requests continuation for an inaccessible session
- **THEN** the adapter reports failure without selecting a recent session or creating a replacement

### Requirement: Kimi service uses shared admission and native settlement

Kimi input, cancellation and interactions SHALL use the verified service binding. The owner SHALL recheck admission immediately before input and persist the write attempt. The adapter SHALL preserve event identity and stop reasons, apply the selected interaction policy, and expose uncertainty when it loses the native outcome. Ordinary success SHALL require a correlated reply and matching new native journal evidence.

#### Scenario: An approval arrives during a turn

- **WHEN** Kimi requests permission or another supported interaction while a gateway prompt is pending
- **THEN** the owner applies the authorized policy while updates continue and the same prompt reaches its actual outcome

#### Scenario: A stale cancel follows a second prompt

- **WHEN** the prior request has settled and a new prompt is active on the same session
- **THEN** the stale operation cannot cancel the new turn

#### Scenario: The correlated reply has no native turn

- **WHEN** an ordinary prompt receives `end_turn` and the new native journal cannot prove a matching turn
- **THEN** the owner preserves the attempted handoff and reports failure or uncertainty without repeating the prompt

#### Scenario: Gateway restarts between prompts

- **WHEN** the gateway reattaches to a healthy Kimi service
- **THEN** its next ordinary submission uses the same native process and session

### Requirement: Kimi service accounts for attributable native usage

The adapter SHALL derive managed per-turn usage from the exact native journal interval. Replay and session-scoped context occupancy SHALL NOT enter the per-turn usage ledger.

#### Scenario: Context occupancy arrives after settlement

- **WHEN** Kimi emits a delayed ACP usage update with session context totals
- **THEN** it cannot alter the original request's accounting or create usage for a newer request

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
