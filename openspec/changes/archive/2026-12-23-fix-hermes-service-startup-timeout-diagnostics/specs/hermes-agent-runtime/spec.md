# Hermes Agent Runtime Spec Delta

## ADDED Requirements

### Requirement: Hermes Service Startup Timeouts Report the Last Known Step

When a managed Hermes service launch or explicit relaunch reaches its per-service readiness deadline, the owner-side manager SHALL report the wait duration and the last startup step recorded for that attempt. If the step is unavailable, it SHALL identify the outstanding wait for service readiness. Only a verified binding to the expected native session SHALL establish readiness.

#### Scenario: ACP Session Binding Stalls

- **WHEN** the shared host is ready, the supervisor reports that it entered ACP session binding, and the 45-second service deadline expires while the manager awaits readiness or an explicit failure
- **THEN** the launch error identifies the 45-second wait and names ACP session binding as the last reported step
- **AND** the original deadline still applies after a progress update and the service remains unavailable for prompts

#### Scenario: Native Setup Finishes Before Readiness Publication Stalls

- **WHEN** the supervisor finishes native setup, reports that it is publishing service readiness, and the service deadline expires before the manager receives a terminal startup result
- **THEN** the error identifies readiness publication as the last reported step

#### Scenario: Current Progress Is Unavailable

- **WHEN** the service deadline expires and the available progress is missing, unreadable, unrecognized, or belongs to an earlier generation or service incarnation
- **THEN** the error says that the manager was waiting for this service to publish readiness and that its last step is unavailable

#### Scenario: An Explicit Failure Arrives at the Final Check

- **WHEN** the manager finds a specific startup failure at its final observation of the current attempt
- **THEN** it reports that failure even if the supervisor also reported a step in progress

#### Scenario: Readiness Arrives at the Final Check

- **WHEN** the manager finds a readiness signal at its final observation, sees no explicit failure, and the probe confirms the expected native session
- **THEN** launch succeeds through the normal readiness check

### Requirement: Hermes Service Timeout Logs Remain Available to the Execution Owner

When the timed-out service attempt has a verified owner-private provider log, the owner-side manager SHALL include its owner-local path in the error and preserve the file through startup rollback. The timeout detail SHALL keep raw native output, endpoints, and credentials private.

#### Scenario: Fresh-Launch Rollback Preserves the Advertised Log

- **WHEN** the individual service times out after opening its private provider log and fresh-launch rollback completes
- **THEN** the operator can open that same owner-private file at the path printed by the manager
- **AND** provider stderr stays in the private file, and rollback releases the failed launch's acquired resources

#### Scenario: A Log Exists Without a Verified Step

- **WHEN** an explicit relaunch times out with a verified log for its new attempt and the latest startup step is unavailable
- **THEN** the relaunch error identifies the outstanding readiness wait and points to the new attempt's log

#### Scenario: The Provider Log Is Missing or Unsafe to Reference

- **WHEN** the service times out before the provider log opens, or its candidate path cannot be verified as this attempt's private regular file
- **THEN** the manager omits the log path and reports the last verified step or the outstanding readiness wait
