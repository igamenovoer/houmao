# Spec Delta

## MODIFIED Requirements

### Requirement: Local tmux-backed managed runtime derives authority health separately from lifecycle state
For local tmux-backed managed-agent sessions, the runtime SHALL derive local tmux-authority health from checked owner-side observations. An inconclusive observation SHALL preserve the selected lifecycle state and SHALL NOT authorize recovery.

#### Scenario: Acceptance criteria

- **GIVEN** a case covered by this requirement
- **THEN** the applicable criteria below hold

At minimum, the derived local authority health model SHALL distinguish:

- `healthy`: the tmux session exists and the contractual primary window `0` and pane `0` exist
- `degraded_missing_primary`: the tmux session exists but the contractual primary surface is missing
- `stale_missing_session`: the persisted active authority points at a tmux session that no longer exists

This derived health classification SHALL be host-local runtime state. The shared registry lifecycle state SHALL remain limited to `active`, `stopped`, and `retired`.

#### Scenario: Existing tmux session missing the primary agent surface is classified as degraded
- **WHEN** a local tmux-backed managed-agent record still points at an existing tmux session
- **AND WHEN** tmux inspection shows that primary window `0` or pane `0` is missing for that session
- **THEN** the runtime classifies the local authority as `degraded_missing_primary`
- **AND THEN** it does not persist a new shared lifecycle-state value for that host-local condition

#### Scenario: Missing tmux session behind an active record is classified as stale
- **WHEN** a local tmux-backed managed-agent record still claims lifecycle state `active`
- **AND WHEN** tmux inspection shows that the recorded tmux session no longer exists
- **THEN** the runtime classifies the local authority as `stale_missing_session`
- **AND THEN** the shared lifecycle state remains a separate concern from that derived local health result

#### Scenario: The Execution Owner Verifies That Its Managed Server Exited

- **WHEN** the owner confirms the original managed tmux server exited and the saved address has no server under the managed-server recovery rules
- **THEN** the explicit lifecycle operation treats the selected terminal as `stale_missing_session`
- **AND** read-only inspection alone leaves the registry and the server unchanged

## ADDED Requirements

### Requirement: Broken Session Recovery Settles the Previous Execution

For a confirmed missing session or missing primary surface, owner-side `stop` and `restart` SHALL settle the selected generation’s gateway and provider before reporting a stopped agent or activating another generation. Teardown SHALL work without a live tmux session. Operations SHALL preserve the owner, verified home, managed memory and configured gateway posture.

#### Scenario: Session Loss Leaves a Detached Gateway

- **GIVEN** a Web or service agent lost its entire tmux session while a sibling session and its detached gateway survived
- **WHEN** the operator runs `restart` with a readable saved manifest
- **THEN** the old gateway exits without requiring any writes to the missing session and the sibling remains untouched
- **AND** the same agent ID returns active with a fresh generation, a verified provider session, and exactly one healthy gateway on the configured listener
- **AND** terminal discovery identifies the new session on the recorded socket

#### Scenario: Stop After Server Exit Requires No Manual Bootstrap

- **GIVEN** the execution owner confirmed loss of the managed server and retained the relaunchable manifest
- **WHEN** the operator runs `stop`
- **THEN** the agent becomes `stopped` and relaunchable with no live gateway, provider, or terminal claim
- **AND** the operation leaves the server down

#### Scenario: Direct Restart After Server Exit Reuses the Address

- **WHEN** the operator runs `restart` on a confirmed stale agent whose saved binding permits managed server startup
- **THEN** the same agent returns available on its original home and socket, with its saved gateway configuration and the selected chat-session policy
- **AND** no manual server creation, profile edit, or prompt replay is required

#### Scenario: A Previous Failed Restart Left a Stopped Record and Live Gateway

- **GIVEN** a stopped record, an intact manifest, and a verified surviving gateway for that same generation
- **WHEN** the operator runs `start`
- **THEN** startup retires the old gateway and restores the selected agent without requiring an operator to signal the process

#### Scenario: The Previous Gateway Has Already Exited

- **WHEN** an agent has lost its session and the owner verifies that the gateway also exited
- **THEN** `restart` succeeds without requiring a live predecessor or creating a duplicate listener
- **AND** an agent configured without a gateway remains bare

#### Scenario: A Process Cannot Be Attributed to the Selected Generation

- **WHEN** the process identity, owner, or generation is ambiguous or changes during recovery
- **THEN** recovery refuses to signal an unverified process, delete its evidence, or launch a replacement
- **AND** the operator receives a nonzero outcome identifying the blocked step

### Requirement: Failed Revival Preserves a Retryable Stopped Agent

If the previous execution has been settled and successor startup fails, the runtime SHALL undo the resources created by this attempt, preserve the original error, and leave the same stopped generation usable for retry. Any incomplete rollback SHALL be reported separately and prevent unverified reuse.

#### Scenario: Service Recovery Fails Before a New Provider Starts

- **WHEN** service recovery fails after stopping the predecessor and before starting a new service owner
- **THEN** the diagnostic identifies the original failure without a spurious missing-generation cleanup error
- **AND** a subsequent `start` can retry from the preserved home and manifest

#### Scenario: Successor Gateway Fails Readiness

- **WHEN** the replacement provider starts but its required gateway cannot reach readiness
- **THEN** the operation reports failure and cleans up only that attempt’s processes, session, and live advertisements
- **AND** successful rollback restores the stopped record and manifest without overwriting a newer owner
