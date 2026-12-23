## ADDED Requirements

### Requirement: Agents single remove deletes stopped or forced agent sessions and updates the registry

`houmao-mgr agents single --agent-id <id> remove` SHALL delete the session envelope (and Hermes named-profile ownership) while preserving managed memory. It SHALL require a non-live target by default and transition its registry record to `retired`, accept `--force` to stop healthy or broken `active` agents first, accept `--purge` to delete the record, and support `--dry-run`. `agents single ... cleanup` SHALL retain `logs` and `mailbox` and retire `cleanup session`.

#### Scenario: Remove retires a stopped agent by default and preserves memory

- **GIVEN** a `stopped` managed agent `<id>`
- **WHEN** an operator runs `houmao-mgr agents single --agent-id <id> remove`
- **THEN** Houmao deletes the session root and updates the registry record to `lifecycle.state = "retired"` and `relaunchable = false`
- **AND THEN** the managed agent's memory root, memo file, and pages directory remain intact

#### Scenario: Remove with force and purge tears down a live or broken agent and deletes its record

- **GIVEN** an `active` (healthy, degraded, or stale) managed agent `<id>`
- **WHEN** an operator runs `houmao-mgr agents single --agent-id <id> remove` without `--force`
- **THEN** the command fails without removing live artifacts
- **AND WHEN** the operator runs `houmao-mgr agents single --agent-id <id> remove --force --purge`
- **THEN** Houmao stops any verified live or remnant session, removes the session artifacts, and deletes the registry record

#### Scenario: Cleanup logs and mailbox remain available while cleanup session is retired

- **WHEN** an operator runs `houmao-mgr agents single --agent-id <id> cleanup logs` or `cleanup mailbox`
- **THEN** those session-scoped maintenance commands continue to operate as before
- **AND WHEN** an operator runs `agents single --agent-id <id> cleanup session`
- **THEN** the CLI directs the operator to `agents single --agent-id <id> remove`

## REMOVED Requirements

### Requirement: `houmao-mgr agents cleanup session` removes stopped session envelopes without job-dir cleanup
**Reason**: Session deletion is consolidated into the primary process-lifecycle verb `houmao-mgr agents single ... remove`.
**Migration**: Use `houmao-mgr agents single --agent-id <id> remove [--dry-run] [--force] [--purge]`.

### Requirement: Managed-session cleanup retires or purges stopped registry records
**Reason**: Registry retirement and purge behavior moved to `houmao-mgr agents single ... remove` and `remove --purge`.
**Migration**: Use `houmao-mgr agents single --agent-id <id> remove` to retire or `remove --purge` to delete the registry record.

### Requirement: Managed-session cleanup can purge broken active local authority
**Reason**: Broken active teardown and registry purge moved to `houmao-mgr agents single ... remove --force --purge`.
**Migration**: Use `houmao-mgr agents single --agent-id <id> remove --force --purge`.
