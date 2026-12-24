# Spec Delta

## ADDED Requirements

### Requirement: Web Removal Completes the Requested Registry Action

For a verified stopped Web agent, `houmao-mgr agents single --agent-id <id> remove` SHALL complete the selected registry action even though the session manifest belongs to the deleted directory. Success SHALL require completion of both session removal and registry retirement or purge.

#### Scenario: The Only Web Agent in a Fresh Registry Is Removed

- **GIVEN** a healthy Kimi or DSH Web agent was the only agent in its registry and `stop` succeeded
- **WHEN** the operator runs `remove`
- **THEN** the command exits 0, the session root is absent, and the record has state `retired` with `relaunchable = false`
- **AND** the operator can still access the managed memory, memo, and pages
- **AND** `start` refuses the retired agent

#### Scenario: Purge Removes the Selected Record

- **GIVEN** a verified stopped Kimi or DSH Web agent and an unrelated record
- **WHEN** the operator runs `remove --purge`
- **THEN** the command exits 0 and removes the selected session and registry record
- **AND** the unrelated record and managed memory remain intact

#### Scenario: Dry Run Leaves the Session Usable

- **WHEN** the operator previews removal of a stopped agent with `--dry-run`, with or without `--purge`
- **THEN** the plan lists session removal and the corresponding registry action
- **AND** the manifest, registry record, memory, and processes remain unchanged

#### Scenario: Removal Cannot Complete Both Actions

- **WHEN** session deletion or the subsequent registry update fails
- **THEN** the command exits nonzero and identifies the agent, the failed action, and which effects took place
- **AND** it reports a safe next action without presenting a deleted session as usable
- **AND** a failed session deletion cannot by itself authorize a successful retirement or purge

#### Scenario: Forced Removal Cannot Abandon a Background Gateway

- **GIVEN** a broken active session with an independently running managed gateway
- **WHEN** the operator requests `remove --force` with or without `--purge`
- **THEN** cleanup requires confirmed shutdown of the selected gateway and provider before deleting the session
- **AND** uncertain ownership or shutdown blocks deletion and preserves the evidence needed for recovery
