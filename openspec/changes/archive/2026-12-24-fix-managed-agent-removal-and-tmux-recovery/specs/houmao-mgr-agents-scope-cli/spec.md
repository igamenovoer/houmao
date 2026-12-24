# Spec Delta

## ADDED Requirements

### Requirement: Selected-Agent Lifecycle Exit Status Reflects the Action Result

When `houmao-mgr agents single` returns an action result for `start`, `stop`, or `restart`, the CLI SHALL emit the result once and exit 0 for `success: true` or 1 for `success: false`. This contract SHALL hold for local and delegated results across plain, fancy, and JSON output. Failures before an action result exists SHALL retain their existing nonzero diagnostic behavior.

#### Scenario: An Unsuccessful Restart Returns JSON

- **WHEN** a restart returns an unsuccessful action result with `--print-json`
- **THEN** the process exits 1 and stdout contains exactly one JSON result with `success: false`, the tracked agent ID, and the original detail
- **AND** any warnings stay on stderr and no second error envelope replaces the result

#### Scenario: Start or Stop Reports an Action Failure

- **WHEN** a selected agent returns `success: false` from `start` or `stop` in a human-readable output mode
- **THEN** the operator sees the action detail and the process exits 1

#### Scenario: Delegated Outcomes Reach the Calling Shell

- **WHEN** the execution owner returns a lifecycle result through a delegated route
- **THEN** the invoking CLI applies the same success and failure exit codes and preserves the owner’s result without retrying the operation

#### Scenario: Warnings Accompany a Successful Action

- **WHEN** a lifecycle action returns success with a warning
- **THEN** the CLI exits 0 and preserves the successful result separately from the warning

#### Scenario: Target Resolution Fails Before Dispatch

- **WHEN** the owner cannot inspect an agent’s terminal and no action result exists
- **THEN** the CLI retains its nonzero diagnostic and does not manufacture a success or dispatch a second attempt
