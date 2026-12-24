# docs-degraded-stale-recovery Specification

## Purpose
Define the documentation requirements for the degraded and stale active tmux-backed managed agent recovery reference page.

## Requirements

### Requirement: Degraded and stale recovery documented

The run-phase reference SHALL explain how to recover a local tmux-backed agent whose registry still says `active` after its session or primary surface disappears. It SHALL use the maintained `houmao-mgr agents single` commands and distinguish lifecycle state from availability.

#### Scenario: Reader understands when recovery triggers

- **WHEN** a reader opens the degraded-stale recovery page
- **THEN** they learn when to use `stop`, `restart`, or `remove --force` on a broken active agent
- **AND** they learn that `start` is the recovery command once the agent is stopped

### Requirement: Probe classification documented

The recovery page SHALL distinguish `healthy`, `degraded_missing_primary`, `stale_missing_session`, and inspection unavailable. It SHALL describe the evidence required to confirm exit of a Houmao-managed server and the limits of the saved startup policy.

#### Scenario: Reader understands probe outcomes

- **WHEN** a reader examines the probe-classification section
- **THEN** they see how a healthy primary, a missing primary on a surviving session, and a confirmed missing session lead to different actions
- **AND** the page explains why a verified server exit allows recovery without a control session

#### Scenario: Reader distinguishes an unavailable probe from a missing session

- **WHEN** a reader looks up a permission error, socket refusal, or inconclusive inspection
- **THEN** the page explains why an error alone cannot establish session loss
- **AND** it identifies the recorded execution owner as the place to verify the runtime before retrying
- **AND** it warns against switching servers or treating a missing socket file as proof of process exit

### Requirement: Recovery paths documented

The recovery page SHALL document the effects of `agents single` stop and restart for degraded and stale agents. It SHALL describe the handling of background gateways, preserved relaunch authority, failed revival, and exit status.

#### Scenario: Recovery page specifies stop and relaunch effects by session classification

- **GIVEN** an operator looks up recovery for a degraded or stale session
- **THEN** the page identifies when `stop` preserves a stopped record and when `restart` restores availability
- **AND** it explains how a failed action returns a nonzero status while preserving the result, and when a later `start` can retry

#### Scenario: Reader understands degraded recovery

- **WHEN** a reader reads the degraded recovery section
- **THEN** they learn how Houmao verifies and stops the surviving remnant, preserves relaunch authority when available, and restores the primary and configured gateway on restart

#### Scenario: Reader understands stale recovery

- **WHEN** a reader reads the stale recovery section
- **THEN** they learn how recovery settles a surviving detached gateway and reuses the home, agent ID, and recorded socket when authorized
- **AND** the page explains the separate outcome when relaunch authority is unavailable and the conditions for safe removal and fresh `project agents launch`

### Requirement: Cleanup purge-registry documented

The recovery page SHALL document `agents single --agent-id <id> remove`, `--force`, `--purge`, and `--dry-run`. It SHALL explain the ownership and shutdown checks required for deletion, the effect on managed memory, and how to handle a partial failure.

#### Scenario: Reader understands purge-registry semantics

- **WHEN** a reader reads the cleanup integration section
- **THEN** they understand that default removal retires the agent, `--purge` deletes its record, and both preserve managed memory
- **AND** the page explains that `--force` requires verified shutdown and `--dry-run` performs no removal
- **AND** it distinguishes retrying a verified interrupted removal from overriding a changed owner
