# Spec Delta

## ADDED Requirements

### Requirement: Removal Stays Bound to the Verified Generation

A registry retirement or purge associated with session deletion SHALL affect only the agent, generation, execution owner, lifecycle, and runtime selected and verified for removal. Deleting a verified session SHALL preserve the authority to complete that removal alone. An absent manifest by itself SHALL NOT confer this authority.

#### Scenario: Removal Consumes Its Own Manifest

- **GIVEN** a matching stopped record and owned session, including the Web execution identity when present
- **WHEN** removal deletes that session and completes the selected registry action
- **THEN** the registry accepts retirement or purge for that verified generation without requiring the deleted manifest
- **AND** an ordinary attempt to publish an active record without a matching manifest still fails

#### Scenario: The Owner Changes Before Deletion

- **WHEN** the registry generation, owner, lifecycle, terminal binding, session root, or manifest identity changes between selection and destructive action
- **THEN** the stale operation fails without deleting the replacement session or changing its record
- **AND** a same-name or same-ID replacement cannot satisfy the earlier selection

#### Scenario: A Concurrent Start Races Removal

- **WHEN** `start` and `remove` target the same stopped generation concurrently
- **THEN** at most one operation succeeds
- **AND** the outcome cannot leave a newly active agent without its session or an old cleanup operation able to retire its successor

#### Scenario: An Interrupted Removal Is Retried

- **GIVEN** a verified removal deleted its session but could not complete the registry action
- **WHEN** the owner retries the same action for the unchanged record and the removed session remains absent
- **THEN** the registry can finish that action without launching a provider or recreating the manifest
- **AND** the same evidence cannot authorize another generation, a different action, or deleting a reappeared directory
